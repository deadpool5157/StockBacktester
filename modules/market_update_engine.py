"""End-to-end market update orchestration for StockBacktester."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from modules.data_loader import download_nse_equity_list, save_stocks_to_database
from modules.database import DATABASE_PATH, create_database
from modules.fundamentals import process_fundamentals
from modules.historical_backtester import run_historical_backtest, summarize_backtest_results
from modules.price_history import get_stock_symbols, import_price_history
from modules.reporting_engine import generate_reports
from modules.screener import screen_stocks
from modules.strategy_engine import analyze_strategy_signals, get_strategy_signals
from services.apify_client import run_actor_and_get_json

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "market_update_engine.log"

TOTAL_STEPS = 11


def _configure_logger() -> logging.Logger:
    """Configure the market update engine logger."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(__name__)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    if not logger.handlers:
        formatter = logging.Formatter(
            "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
        )
        file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger


logger = _configure_logger()


def _run_with_retries(action: Callable[[], Any], *, symbol: str, retries: int = 3) -> Any:
    """Run an external-API action with retry-on-failure semantics.

    Intended only for calls that cross the network (e.g. the Apify actor).
    Local/database operations should not be wrapped here since retrying
    them does not address transient failure causes the way it does for
    external services.
    """
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            return action()
        except Exception as exc:
            last_error = exc
            logger.warning(
                "Action failed for symbol=%s attempt=%s/%s: %s",
                symbol,
                attempt,
                retries,
                exc,
            )
            if attempt < retries:
                time.sleep(2 ** (attempt - 1))
    logger.error("Action permanently failed for symbol=%s error=%s", symbol, last_error)
    raise last_error if last_error is not None else RuntimeError(f"Action failed for {symbol}")


def _update_fundamentals(*, db_path: Path | str = DATABASE_PATH) -> dict[str, int]:
    """Fetch and store fundamentals for every known stock symbol.

    Each symbol is fetched from the Apify Screener actor independently so a
    failure for one stock never blocks the rest. Only the external Apify
    call is retried; mapping/saving failures are logged and skipped.
    """
    symbols = get_stock_symbols(db_path=db_path)
    processed = 0
    inserted = 0
    updated = 0
    skipped = 0
    failed = 0
    consecutive_fetch_failures = 0

    logger.info("Starting fundamentals update; total_symbols=%s", len(symbols))

    for current_index, symbol in enumerate(symbols, start=1):
        try:
            apify_record = _run_with_retries(
                lambda symbol=symbol: run_actor_and_get_json(
                    {
                        "companies": [symbol],
                        "financialsType": "consolidated",
                        "includeSections": [
                            "quarterlyResults",
                            "profitLoss",
                            "balanceSheet",
                            "cashFlow",
                            "ratios",
                            "shareholding",
                            "peers",
                        ],
                        "maxResults": 100,
                    }
                ),
                symbol=symbol,
                retries=1,
            )
            consecutive_fetch_failures = 0
        except Exception:
            failed += 1
            consecutive_fetch_failures += 1
            logger.exception("Fundamentals fetch failed for symbol=%s; skipping", symbol)
            if consecutive_fetch_failures >= 5 and processed == 0:
                logger.error(
                    "Stopping fundamentals update after %s consecutive fetch failures; "
                    "external fundamentals service appears unavailable.",
                    consecutive_fetch_failures,
                )
                break
            continue

        try:
            normalized_records = [
                record for record in apify_record if isinstance(record, dict)
            ] if isinstance(apify_record, list) else [apify_record]
            result = process_fundamentals(normalized_records, db_path=db_path)
            processed += result.processed
            inserted += result.inserted
            updated += result.updated
            skipped += result.skipped
        except Exception:
            failed += 1
            logger.exception("Fundamentals processing failed for symbol=%s; skipping", symbol)
            continue

        if current_index % 50 == 0 or current_index == len(symbols):
            logger.info(
                "Fundamentals progress; %s/%s symbols processed",
                current_index,
                len(symbols),
            )

    logger.info(
        "Completed fundamentals update; processed=%s inserted=%s updated=%s "
        "skipped=%s failed=%s",
        processed,
        inserted,
        updated,
        skipped,
        failed,
    )
    return {
        "processed": processed,
        "inserted": inserted,
        "updated": updated,
        "skipped": skipped,
        "failed": failed,
    }


def run_market_update(*, db_path: Path | str = DATABASE_PATH) -> dict[str, Any]:
    """Run the end-to-end market update workflow and return summary metrics.

    Steps:
        1. Update NSE stock list
        2. Save stocks
        3. Update fundamentals
        4. Update price history
        5. Run screener
        6. Run price range analyzer
        7. Run price acceptance analyzer
        8. Run strategy engine
        9. Run historical backtester
        10. Generate reports
        11. Print execution summary

    Steps 6 and 7 are performed as part of step 8: ``analyze_strategy_signals``
    already calls ``analyze_price_ranges`` and ``analyze_price_acceptance``
    internally for the screened symbols, so calling them again beforehand
    would duplicate work against the same data. Each step is isolated so a
    failure in one does not prevent the remaining steps from running; failed
    steps are reflected in the summary and logs instead of raising.
    """
    create_database(db_path)
    started_at = time.monotonic()

    nse_updated = 0
    fundamentals_summary = {"processed": 0, "inserted": 0, "updated": 0, "skipped": 0, "failed": 0}
    price_history_result = None
    screened_count = 0
    strategy_signal_count = 0
    backtests_completed = 0
    reports_generated = 0
    report_buy_rows_read = 0
    report_buy_rows_written = 0
    step_errors: list[str] = []

    def _step(index: int, label: str) -> None:
        print(f"[{index}/{TOTAL_STEPS}] {label}...")
        logger.info("Executing step %s/%s: %s", index, TOTAL_STEPS, label)

    # Step 1 & 2: Update NSE stock list and save stocks.
    _step(1, "Updating NSE stock list")
    try:
        stocks = download_nse_equity_list()
        _step(2, "Saving stocks")
        stock_result = save_stocks_to_database(stocks, db_path=db_path)
        nse_updated = stock_result.inserted + stock_result.updated
    except Exception as exc:
        step_errors.append(f"NSE stock list update failed: {exc}")
        logger.exception("NSE stock list update failed")

    # Step 3: Update fundamentals.
    _step(3, "Updating fundamentals")
    try:
        fundamentals_summary = _update_fundamentals(db_path=db_path)
    except Exception as exc:
        step_errors.append(f"Fundamentals update failed: {exc}")
        logger.exception("Fundamentals update failed")

    # Step 4: Update price history.
    _step(4, "Updating price history")
    try:
        price_history_result = import_price_history(db_path=db_path)
    except Exception as exc:
        step_errors.append(f"Price history update failed: {exc}")
        logger.exception("Price history update failed")

    # Step 5: Run screener.
    _step(5, "Running screener")
    screened_symbols: list[str] = []
    try:
        screened_stocks = screen_stocks(db_path=db_path)
        screened_symbols = [stock["symbol"] for stock in screened_stocks]
        screened_count = len(screened_symbols)
    except Exception as exc:
        step_errors.append(f"Screener failed: {exc}")
        logger.exception("Screener failed")
    print(f"[{5}/{TOTAL_STEPS}] Screened stocks: {screened_count}")

    # Steps 6-8: Price range analyzer, price acceptance analyzer, strategy engine.
    # analyze_strategy_signals runs the range and acceptance analyzers internally.
    _step(6, "Running price range analyzer")
    _step(7, "Running price acceptance analyzer")
    _step(8, "Running strategy engine")
    try:
        strategy_signals = analyze_strategy_signals(symbols=screened_symbols, db_path=db_path)
        strategy_signal_count = len(strategy_signals)
    except Exception as exc:
        step_errors.append(f"Strategy engine failed: {exc}")
        logger.exception("Strategy engine failed")
    buy_signal_count = len([
        row for row in get_strategy_signals(db_path=db_path)
        if str(row.get("buy_signal", "")).upper() == "BUY"
    ])
    print(f"[{8}/{TOTAL_STEPS}] Strategy signals: {strategy_signal_count}; BUY signals: {buy_signal_count}")

    # Step 9: Run historical backtester.
    _step(9, "Running historical backtester")
    try:
        backtest_results = run_historical_backtest(db_path=db_path)
        summarize_backtest_results(backtest_results)
        backtests_completed = len(backtest_results)
    except Exception as exc:
        step_errors.append(f"Historical backtester failed: {exc}")
        logger.exception("Historical backtester failed")

    # Step 10: Generate reports.
    _step(10, "Generating reports")
    try:
        report_paths = generate_reports(
            db_path=db_path,
            pipeline_execution_time=f"{round(time.monotonic() - started_at, 2)}s",
        )
        reports_generated = 1 if report_paths.get("workbook") else 0
        report_buy_rows_read = int(report_paths.get("buy_rows_read", 0) or 0)
        report_buy_rows_written = int(report_paths.get("buy_rows_written", 0) or 0)
    except Exception as exc:
        step_errors.append(f"Report generation failed: {exc}")
        logger.exception("Report generation failed")

    # Reconcile BUY-counts between strategy table and Excel workbook.
    strategy_buy_count = len([
        row for row in get_strategy_signals(db_path=db_path)
        if str(row.get("buy_signal", "")).upper() == "BUY"
    ])

    if strategy_buy_count == report_buy_rows_written:
        print("BUY reconciliation: verified; strategy table BUY count matches Excel BUY rows")
        logger.info(
            "BUY reconciliation verified; strategy_buy_count=%s report_buy_rows_read=%s report_buy_rows_written=%s",
            strategy_buy_count,
            report_buy_rows_read,
            report_buy_rows_written,
        )
    else:
        if strategy_buy_count != strategy_signal_count:
            boundary = "strategy->table"
        elif report_buy_rows_read != report_buy_rows_written:
            boundary = "reporting-read->Excel-write"
        else:
            boundary = "table->reporting-read"
        message = (
            f"BUY reconciliation warning; mismatch strategy_buy_count={strategy_buy_count} "
            f"report_buy_rows_read={report_buy_rows_read} report_buy_rows_written={report_buy_rows_written}; "
            f"drop at {boundary}"
        )
        print(message)
        logger.warning(message)
        step_errors.append(message)

    print("\nFunnel")
    print("======")
    print(f"Screened Stocks: {screened_count}")
    print(f"Strategy Signals: {strategy_signal_count}")
    print(f"BUY Signals: {strategy_buy_count}")
    print(f"Backtests: {backtests_completed}")
    print(f"Report BUY Rows: {report_buy_rows_written}")

    # Step 11: Print execution summary.
    _step(11, "Printing execution summary")
    execution_time = round(time.monotonic() - started_at, 2)
    final_summary: dict[str, Any] = {
        "NSE Stocks Updated": nse_updated,
        "Fundamentals Processed": fundamentals_summary["processed"],
        "Fundamentals Inserted": fundamentals_summary["inserted"],
        "Fundamentals Updated": fundamentals_summary["updated"],
        "Fundamentals Failed": fundamentals_summary["failed"],
        "Price Histories Downloaded": price_history_result.downloaded if price_history_result else 0,
        "Price Histories Inserted": price_history_result.inserted if price_history_result else 0,
        "Price Histories Updated": price_history_result.updated if price_history_result else 0,
        "Price Histories Failed": price_history_result.failed if price_history_result else 0,
        "Screened Stocks": screened_count,
        "Strategy Signals": strategy_signal_count,
        "BUY Signals": strategy_buy_count,
        "Backtests Completed": backtests_completed,
        "Reports Generated": reports_generated,
        "Execution Time": f"{execution_time}s",
    }
    if step_errors:
        final_summary["Step Errors"] = step_errors

    print("\nMarket Update Summary")
    print("====================")
    for key, value in final_summary.items():
        print(f"{key}: {value}")

    logger.info("Market update complete; summary=%s", final_summary)
    return final_summary

"""Reporting engine for exporting StockBacktester v1.0 results."""

from __future__ import annotations

import csv
import logging
from datetime import date
from pathlib import Path
from typing import Any

from modules.database import DATABASE_PATH, create_database, get_connection
from modules.repository import get_backtest_results
from modules.screener import (
    INDUSTRY_TOP_LIMIT,
    _has_no_yearly_losses_values,
    _industry_name,
    _net_profit_values_by_symbol,
    _positive_pat_stable_or_increasing_values,
    _top_industry_stocks,
    screen_stocks,
)
from modules.strategy_engine import get_strategy_signals

try:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
except ImportError as exc:  # pragma: no cover - environment fallback
    Workbook = None
    Font = None
    PatternFill = None
    _OPENPYXL_IMPORT_ERROR = exc
else:
    _OPENPYXL_IMPORT_ERROR = None

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "reporting_engine.log"
REPORTS_DIR = PROJECT_ROOT / "reports"

WORKBOOK_NAME = "StockBacktester.xlsx"
BUY_SIGNALS_CSV = "BuySignals.csv"
BACKTEST_RESULTS_CSV = "BacktestResults.csv"
SUMMARY_CSV = "Summary.csv"

CURRENCY_FORMAT = '#,##0.00'
PERCENT_FORMAT = '0.00'


def _configure_logger() -> logging.Logger:
    """Configure the reporting engine logger."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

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


def _load_eq_fundamental_rows(db_path: Path | str) -> list[dict[str, Any]]:
    """Return EQ stock fundamentals used by the screener."""
    connection = get_connection(db_path)
    try:
        rows = connection.execute(
            """
            SELECT
                s.symbol,
                s.company_name AS stock_company_name,
                f.company_name AS fundamental_company_name,
                f.sector,
                f.industry,
                f.price,
                f.market_cap,
                f.pat
            FROM stocks AS s
            LEFT JOIN fundamentals AS f ON f.symbol = s.symbol
            WHERE s.series = 'EQ'
            ORDER BY s.symbol
            """
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def _load_history_rows(db_path: Path | str) -> list[dict[str, Any]]:
    """Return yearly net profit rows for EQ stocks."""
    connection = get_connection(db_path)
    try:
        rows = connection.execute(
            """
            SELECT h.symbol, h.net_profit
            FROM fundamental_history AS h
            JOIN stocks AS s ON s.symbol = h.symbol
            WHERE s.series = 'EQ'
            ORDER BY h.symbol, h.financial_year DESC
            """
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def _total_nse_stocks(db_path: Path | str) -> int:
    """Return total NSE stock rows."""
    connection = get_connection(db_path)
    try:
        row = connection.execute("SELECT COUNT(*) AS total FROM stocks").fetchone()
        return int(row["total"]) if row else 0
    finally:
        connection.close()


def _company_name(row: dict[str, Any]) -> Any:
    """Return the best available company name from stock/fundamentals rows."""
    return row.get("fundamental_company_name") or row.get("stock_company_name")


def _top15_symbols(rows: list[dict[str, Any]]) -> set[str]:
    """Return symbols that survived the industry Top-15 gate."""
    rows_with_fundamentals = [row for row in rows if row.get("price") is not None or row.get("market_cap") is not None or row.get("pat") is not None]
    return {str(row["symbol"]).upper() for row in _top_industry_stocks(rows_with_fundamentals)}


def _rejection_reason(
    row: dict[str, Any],
    *,
    top_symbols: set[str],
    net_profit_by_symbol: dict[str, list[float]],
    screened_symbols: set[str],
) -> str | None:
    """Return the first screener rejection reason for a stock row."""
    symbol = str(row["symbol"]).upper()
    if symbol in screened_symbols:
        return None
    if symbol not in top_symbols:
        return "Not Top 15 Industry"

    price = row.get("price")
    market_cap = row.get("market_cap")
    pat = row.get("pat")
    if price is None:
        return "Missing Price"
    if float(price) <= 40:
        return "Price < 40"
    if market_cap is None:
        return "Missing Market Cap"
    if float(market_cap) < 10000:
        return "Market Cap < 10000"
    if pat is None:
        return "Missing PAT"
    if float(pat) <= 0:
        return "PAT Negative"

    net_profit_values = net_profit_by_symbol.get(symbol, [])
    if not _positive_pat_stable_or_increasing_values(net_profit_values):
        return "PAT Declining"
    if not _has_no_yearly_losses_values(net_profit_values):
        return "Yearly Losses"

    return "Rejected"


def _screening_context(db_path: Path | str) -> dict[str, Any]:
    """Build reusable screener/reporting context."""
    rows = _load_eq_fundamental_rows(db_path)
    history_rows = _load_history_rows(db_path)
    screened = screen_stocks(db_path=db_path)
    screened_symbols = {row["symbol"] for row in screened}
    top_symbols = _top15_symbols(rows)
    net_profit_by_symbol = _net_profit_values_by_symbol(history_rows)

    row_by_symbol = {str(row["symbol"]).upper(): row for row in rows}
    return {
        "rows": rows,
        "row_by_symbol": row_by_symbol,
        "screened": screened,
        "screened_symbols": screened_symbols,
        "top_symbols": top_symbols,
        "net_profit_by_symbol": net_profit_by_symbol,
        "industries": len({_industry_name(row.get("industry")) for row in rows if row.get("fundamental_company_name") is not None or row.get("price") is not None or row.get("market_cap") is not None or row.get("pat") is not None}),
    }


def _buy_signal_rows(context: dict[str, Any], db_path: Path | str) -> list[dict[str, Any]]:
    """Return sorted BUY signal report rows."""
    signals = [
        signal
        for signal in get_strategy_signals(db_path=db_path)
        if str(signal.get("buy_signal", "")).upper() == "BUY"
    ]
    logger.info("Reporting engine buy_rows_read=%s", len(signals))
    print(f"Reporting engine | buy_rows_read={len(signals)}")
    signals.sort(
        key=lambda row: (
            float(row.get("strategy_score") or 0.0),
            int(row.get("confidence") or 0),
        ),
        reverse=True,
    )

    rows: list[dict[str, Any]] = []
    row_by_symbol = context["row_by_symbol"]
    top_symbols = context["top_symbols"]
    for rank, signal in enumerate(signals, start=1):
        symbol = str(signal.get("symbol", "")).upper()
        stock_row = row_by_symbol.get(symbol, {})
        rows.append(
            {
                "Symbol": symbol,
                "Company": _company_name(stock_row),
                "Industry": _industry_name(stock_row.get("industry")),
                "Sector": stock_row.get("sector"),
                "Market Cap": stock_row.get("market_cap"),
                "Current Price": stock_row.get("price"),
                "Buy Signal": signal.get("buy_signal"),
                "Strategy Score": signal.get("strategy_score"),
            }
        )
    return rows


def _backtest_result_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return normalized backtest report rows."""
    logger.info("Reporting engine backtest_rows_read=%s", len(rows))
    print(f"Reporting engine | backtest_rows_read={len(rows)}")
    return [
        {
            "Symbol": row.get("symbol"),
            "Buy Date": row.get("buy_date"),
            "Sell Date": row.get("sell_date"),
            "Buy Price": row.get("buy_price"),
            "Sell Price": row.get("sell_price"),
            "Profit %": row.get("return_percent"),
            "Win/Loss": "Win" if float(row.get("profit_loss") or 0.0) > 0 else "Loss",
        }
        for row in rows
    ]


def _screened_stock_rows(context: dict[str, Any]) -> list[dict[str, Any]]:
    """Return every stock that passed the screener."""
    row_by_symbol = context["row_by_symbol"]
    top_symbols = context["top_symbols"]
    rows: list[dict[str, Any]] = []
    for stock in context["screened"]:
        symbol = stock["symbol"]
        stock_row = row_by_symbol.get(symbol, {})
        rows.append(
            {
                "Symbol": symbol,
                "Company": _company_name(stock_row) or stock.get("company_name"),
                "Industry": _industry_name(stock_row.get("industry")),
                "Current Price": stock.get("price"),
                "Market Cap": stock.get("market_cap"),
                "PAT": stock.get("pat"),
                f"Top {INDUSTRY_TOP_LIMIT} Industry": "Yes" if symbol in top_symbols else "No",
            }
        )
    return rows


def _rejected_stock_rows(context: dict[str, Any]) -> list[dict[str, Any]]:
    """Return every rejected EQ stock and its first rejection reason."""
    rejected: list[dict[str, Any]] = []
    for row in context["rows"]:
        reason = _rejection_reason(
            row,
            top_symbols=context["top_symbols"],
            net_profit_by_symbol=context["net_profit_by_symbol"],
            screened_symbols=context["screened_symbols"],
        )
        if reason is None:
            continue
        rejected.append(
            {
                "Symbol": str(row["symbol"]).upper(),
                "Company": _company_name(row),
                "Industry": _industry_name(row.get("industry")),
                "Current Price": row.get("price"),
                "Market Cap": row.get("market_cap"),
                "PAT": row.get("pat"),
                "Rejection Reason": reason,
            }
        )
    return rejected


def _trade_label(row: dict[str, Any] | None) -> str | None:
    """Return a compact trade label for summary cells."""
    if not row:
        return None
    return f"{row.get('symbol')} ({row.get('return_percent')}%)"


def _summary_rows(
    *,
    context: dict[str, Any],
    buy_rows: list[dict[str, Any]],
    backtest_rows: list[dict[str, Any]],
    db_path: Path | str,
    pipeline_execution_time: str | None = None,
) -> list[dict[str, Any]]:
    """Return summary report rows."""
    returns = [
        float(row["Profit %"])
        for row in backtest_rows
        if row.get("Profit %") is not None
    ]
    winning_trades = [
        row
        for row in backtest_rows
        if row.get("Win/Loss") == "Win"
    ]
    average_return = round(sum(returns) / len(returns), 4) if returns else 0.0
    win_rate = round((len(winning_trades) / len(backtest_rows)) * 100.0, 2) if backtest_rows else 0.0

    metrics = {
        "Total Stocks": _total_nse_stocks(db_path),
        "Stocks Screened": len(context["screened"]),
        "BUY Signals": len(buy_rows),
        "Win Rate": win_rate,
        "Average Return": average_return,
        "Total Return": round(sum(returns), 4) if returns else 0.0,
        "Pipeline Execution Time": pipeline_execution_time or "",
    }
    return [{"Metric": key, "Value": value} for key, value in metrics.items()]


def _write_csv(path: Path, rows: list[dict[str, Any]], headers: list[str]) -> None:
    """Write rows to a CSV file."""
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def _autosize_columns(worksheet: Any) -> None:
    """Auto-size worksheet columns based on rendered cell values."""
    for column_cells in worksheet.columns:
        max_length = 0
        column_letter = column_cells[0].column_letter
        for cell in column_cells:
            value = cell.value
            if value is None:
                continue
            max_length = max(max_length, len(str(value)))
        worksheet.column_dimensions[column_letter].width = min(max_length + 2, 60)


def _format_sheet(
    worksheet: Any,
    *,
    fill: Any | None = None,
    currency_columns: set[str] | None = None,
    percentage_columns: set[str] | None = None,
) -> None:
    """Apply standard worksheet formatting."""
    worksheet.freeze_panes = "A2"
    currency_columns = currency_columns or set()
    percentage_columns = percentage_columns or set()

    header_by_index = {}
    for cell in worksheet[1]:
        cell.font = Font(bold=True)
        header_by_index[cell.column] = str(cell.value)

    for row in worksheet.iter_rows(min_row=2):
        for cell in row:
            header = header_by_index.get(cell.column, "")
            if fill is not None:
                cell.fill = fill
            if header in currency_columns:
                cell.number_format = CURRENCY_FORMAT
            elif header in percentage_columns:
                cell.number_format = PERCENT_FORMAT

    _autosize_columns(worksheet)


def _append_table(worksheet: Any, headers: list[str], rows: list[dict[str, Any]]) -> None:
    """Append headers and row values to a worksheet."""
    worksheet.append(headers)
    for row in rows:
        worksheet.append([row.get(header) for header in headers])


def _write_excel(
    path: Path,
    *,
    buy_rows: list[dict[str, Any]],
    backtest_rows: list[dict[str, Any]],
    screened_rows: list[dict[str, Any]],
    rejected_rows: list[dict[str, Any]],
    summary_rows: list[dict[str, Any]],
) -> int:
    """Write the StockBacktester v1.0 XLSX workbook and return the BUY rows written."""
    if Workbook is None or Font is None or PatternFill is None:
        raise ImportError("openpyxl is required to write Excel reports") from _OPENPYXL_IMPORT_ERROR

    green_fill = PatternFill(fill_type="solid", fgColor="C6EFCE")
    red_fill = PatternFill(fill_type="solid", fgColor="FFC7CE")

    workbook = Workbook()
    workbook.remove(workbook.active)

    sheet_specs = [
        (
            "BUY Signals",
            [
                "Symbol",
                "Company",
                "Industry",
                "Sector",
                "Market Cap",
                "Current Price",
                "Buy Signal",
                "Strategy Score",
            ],
            buy_rows,
            green_fill,
        ),
        (
            "Backtest",
            [
                "Symbol",
                "Buy Date",
                "Sell Date",
                "Buy Price",
                "Sell Price",
                "Profit %",
                "Win/Loss",
            ],
            backtest_rows,
            None,
        ),
        ("Summary", ["Metric", "Value"], summary_rows, None),
    ]

    buy_rows_written = 0
    for sheet_name, headers, rows, fill in sheet_specs:
        worksheet = workbook.create_sheet(sheet_name)
        _append_table(worksheet, headers, rows)
        if sheet_name == "BUY Signals":
            buy_rows_written = len(rows)
        _format_sheet(
            worksheet,
            fill=fill,
            currency_columns={"Current Price", "Buy Price", "Sell Price", "Market Cap"},
            percentage_columns={"Profit %"},
        )

    logger.info("Reporting engine buy_rows_written=%s", buy_rows_written)
    print(f"Reporting engine | buy_rows_written={buy_rows_written}")
    workbook.save(path)
    return buy_rows_written


def generate_reports(
    *,
    db_path: Path | str = DATABASE_PATH,
    reports_dir: Path | str | None = None,
    pipeline_execution_time: str | None = None,
) -> dict[str, Path]:
    """Generate the StockBacktester v1.0 Excel workbook."""
    create_database(db_path)
    output_dir = Path(reports_dir or REPORTS_DIR)
    output_dir.mkdir(parents=True, exist_ok=True)

    context = _screening_context(db_path)
    buy_rows = _buy_signal_rows(context, db_path)
    buy_rows_read = len(buy_rows)
    backtest_rows = _backtest_result_rows(get_backtest_results(db_path=db_path))
    screened_rows = _screened_stock_rows(context)
    rejected_rows = _rejected_stock_rows(context)
    summary_rows = _summary_rows(
        context=context,
        buy_rows=buy_rows,
        backtest_rows=backtest_rows,
        db_path=db_path,
        pipeline_execution_time=pipeline_execution_time,
    )

    workbook_path = output_dir / WORKBOOK_NAME

    buy_rows_written = _write_excel(
        workbook_path,
        buy_rows=buy_rows,
        backtest_rows=backtest_rows,
        screened_rows=screened_rows,
        rejected_rows=rejected_rows,
        summary_rows=summary_rows,
    )

    logger.info(
        "Generated reporting workbook; workbook=%s buy_rows_read=%s buy_rows_written=%s",
        workbook_path,
        buy_rows_read,
        buy_rows_written,
    )
    return {
        "workbook": workbook_path,
        "excel": workbook_path,
        "csv": workbook_path,
        "summary": workbook_path,
        "buy_rows_read": buy_rows_read,
        "buy_rows_written": buy_rows_written,
    }

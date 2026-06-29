"""Historical backtesting for strategy BUY signals."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from modules.database import DATABASE_PATH, create_database, get_connection
from modules.repository import save_backtest_results

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "historical_backtester.log"


def _configure_logger() -> logging.Logger:
    """Configure the historical backtester logger."""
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


def _load_buy_signals(*, db_path: Path | str = DATABASE_PATH) -> list[dict[str, Any]]:
    """Return BUY strategy signals from SQLite."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        rows = connection.execute(
            "SELECT symbol FROM strategy_signals WHERE buy_signal = 'BUY' ORDER BY symbol"
        ).fetchall()
        return [{"symbol": str(row["symbol"]).upper()} for row in rows]
    finally:
        if connection is not None:
            connection.close()


def _load_price_history(symbol: str, *, db_path: Path | str = DATABASE_PATH) -> list[dict[str, Any]]:
    """Load price history rows for one symbol ordered by date."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        rows = connection.execute(
            """
            SELECT symbol, date, open, high, low, close, volume
            FROM price_history
            WHERE symbol = ?
            ORDER BY date
            """,
            (symbol.upper(),),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        if connection is not None:
            connection.close()


def _trade_metrics(
    buy_row: dict[str, Any],
    sell_row: dict[str, Any],
    holding_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Compute trade metrics from price rows."""

    buy_price = float(buy_row["close"])
    sell_price = float(sell_row["close"])
    buy_date = str(buy_row["date"])
    sell_date = str(sell_row["date"])

    if buy_price <= 0 or sell_price <= 0:
        raise ValueError(
            f"Invalid trade prices for {buy_row['symbol']} "
            f"(buy={buy_price}, sell={sell_price})"
        )

    buy_dt = datetime.strptime(buy_date, "%Y-%m-%d").date()
    sell_dt = datetime.strptime(sell_date, "%Y-%m-%d").date()
    holding_days = (sell_dt - buy_dt).days

    profit_loss = sell_price - buy_price
    return_percent = ((sell_price - buy_price) / buy_price) * 100.0

    window = holding_rows if holding_rows else [buy_row, sell_row]

    lowest_low = min(float(row["low"]) for row in window)
    highest_high = max(float(row["high"]) for row in window)

    max_drawdown = max(0.0, ((buy_price - lowest_low) / buy_price) * 100.0)
    max_gain = max(0.0, ((highest_high - buy_price) / buy_price) * 100.0)

    return {
        "symbol": str(buy_row["symbol"]).upper(),
        "buy_date": buy_date,
        "buy_price": buy_price,
        "sell_date": sell_date,
        "sell_price": sell_price,
        "holding_days": holding_days,
        "profit_loss": profit_loss,
        "return_percent": return_percent,
        "max_drawdown": max_drawdown,
        "max_gain": max_gain,
    }


def run_historical_backtest(*, db_path: Path | str = DATABASE_PATH) -> list[dict[str, Any]]:
    """Simulate trades for BUY signals using the trailing 1-year price history."""
    create_database(db_path)
    buy_signals = _load_buy_signals(db_path=db_path)
    results: list[dict[str, Any]] = []
    skipped_missing_history = 0

    for signal in buy_signals:
        symbol = signal["symbol"]

        history = _load_price_history(symbol, db_path=db_path)
        if not history:
            skipped_missing_history += 1
            logger.warning(
                "Skipping backtest for %s because price history is missing",
                symbol,
            )
            continue

        cutoff_date = (
            datetime.strptime(history[-1]["date"], "%Y-%m-%d").date()
            - timedelta(days=365)
        )

        eligible_rows = [
            row
            for row in history
            if datetime.strptime(str(row["date"]), "%Y-%m-%d").date() >= cutoff_date
        ]

        if not eligible_rows:
            continue

        buy_row = eligible_rows[0]
        sell_row = eligible_rows[-1]

        if sell_row["date"] == buy_row["date"]:
            continue

        try:
            trade = _trade_metrics(
                buy_row,
                sell_row,
                holding_rows=eligible_rows,
            )
            results.append(trade)

        except ValueError as exc:
            logger.warning(
                "Skipping backtest for %s: %s",
                symbol,
                exc,
            )
            continue

    save_backtest_results(results, db_path=db_path)

    logger.info(
        "Historical backtester buy_signals_loaded=%s trades_produced=%s skipped_missing_history=%s",
        len(buy_signals),
        len(results),
        skipped_missing_history,
    )
    print(
        f"Historical backtester | buy_signals_loaded={len(buy_signals)} trades_produced={len(results)} skipped_missing_history={skipped_missing_history}"
    )

    return results

def summarize_backtest_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize backtest trade metrics."""
    if not results:
        return {
            "total_trades": 0,
            "winning_trades": 0,
            "losing_trades": 0,
            "win_rate": 0.0,
            "average_return": 0.0,
            "total_return": 0.0,
            "best_trade": None,
            "worst_trade": None,
        }

    winning_trades = sum(1 for row in results if float(row["profit_loss"]) > 0)
    losing_trades = len(results) - winning_trades
    win_rate = (winning_trades / len(results)) * 100.0
    average_return = round(sum(float(row["return_percent"]) for row in results) / len(results), 8)
    total_return = round(
    sum(float(row["return_percent"]) for row in results),
    8,
)
    best_trade = max(results, key=lambda row: float(row["return_percent"]))
    worst_trade = min(results, key=lambda row: float(row["return_percent"]))

    return {
        "total_trades": len(results),
        "winning_trades": winning_trades,
        "losing_trades": losing_trades,
        "win_rate": win_rate,
        "average_return": average_return,
        "total_return": total_return,
        "best_trade": best_trade,
        "worst_trade": worst_trade,
    }

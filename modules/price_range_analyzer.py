"""Price range analysis helpers for StockBacktester."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from modules.database import DATABASE_PATH, create_database, get_connection

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "price_range_analyzer.log"


def _configure_logger() -> logging.Logger:
    """Configure and return the module logger."""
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


def _period_dates(period: str) -> tuple[str | None, str | None]:
    """Return start and end dates for a supported period."""
    end_date = date.today().isoformat()
    if period == "10y":
        start_date = (date.today() - timedelta(days=3650)).isoformat()
    elif period == "1y":
        start_date = (date.today() - timedelta(days=365)).isoformat()
    elif period == "3m":
        start_date = (date.today() - timedelta(days=90)).isoformat()
    elif period == "1m":
        start_date = (date.today() - timedelta(days=30)).isoformat()
    else:
        raise ValueError(f"Unsupported period: {period}")
    return start_date, end_date


def _price_stats_for_period(symbol: str, period: str, db_path: Path | str) -> dict[str, Any] | None:
    """Return computed price-range metrics for one symbol and period."""
    create_database(db_path)
    start_date, end_date = _period_dates(period)
    connection = None
    try:
        connection = get_connection(db_path)
        rows = connection.execute(
            """
            SELECT date, high, low, close
            FROM price_history
            WHERE symbol = ? AND date BETWEEN ? AND ?
            ORDER BY date ASC
            """,
            (symbol.upper(), start_date, end_date),
        ).fetchall()
    finally:
        if connection is not None:
            connection.close()

    if not rows:
        return None

    highs = [float(row["high"]) for row in rows if row["high"] is not None]
    lows = [float(row["low"]) for row in rows if row["low"] is not None]
    closes = [float(row["close"]) for row in rows if row["close"] is not None]

    if not highs or not lows or not closes:
        return None

    high = max(highs)
    low = min(lows)
    midpoint = (high + low) / 2.0
    current_price = closes[-1]
    position_percent = ((current_price - midpoint) / midpoint * 100.0) if midpoint else 0.0

    return {
        "symbol": symbol.upper(),
        "period": period,
        "high": high,
        "low": low,
        "midpoint": midpoint,
        "current_price": current_price,
        "position_percent": position_percent,
    }


def save_price_ranges(
    records: list[dict[str, Any]],
    *,
    db_path: Path | str = DATABASE_PATH,
) -> int:
    """Store price range analysis rows in SQLite using a transaction."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS price_ranges (
                symbol TEXT NOT NULL,
                period TEXT NOT NULL,
                high REAL NOT NULL,
                low REAL NOT NULL,
                midpoint REAL NOT NULL,
                current_price REAL NOT NULL,
                position_percent REAL NOT NULL,
                PRIMARY KEY (symbol, period)
            )
            """
        )
        connection.execute("DELETE FROM price_ranges")
        connection.executemany(
            """
            INSERT INTO price_ranges (
                symbol, period, high, low, midpoint, current_price, position_percent
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    record["symbol"],
                    record["period"],
                    record["high"],
                    record["low"],
                    record["midpoint"],
                    record["current_price"],
                    record["position_percent"],
                )
                for record in records
            ],
        )
        connection.commit()
        logger.info("Saved %s price range row(s)", len(records))
        return len(records)
    except Exception:
        if connection is not None:
            connection.rollback()
        logger.exception("Failed to save price ranges")
        raise
    finally:
        if connection is not None:
            connection.close()


def analyze_price_ranges(
    *,
    symbols: list[str] | None = None,
    db_path: Path | str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Analyze price ranges for screened stocks and return rows."""
    create_database(db_path)
    if symbols is None:
        from modules.screener import screen_stocks

        symbols = [stock["symbol"] for stock in screen_stocks(db_path=db_path)]

    records: list[dict[str, Any]] = []
    yielding_symbols: set[str] = set()
    for symbol in symbols:
        for period in ("10y", "1y", "3m", "1m"):
            stats = _price_stats_for_period(symbol, period, db_path)
            if stats is None:
                continue
            records.append(stats)
            yielding_symbols.add(str(symbol).upper())

    save_price_ranges(records, db_path=db_path)
    logger.info(
        "Price range analyzer input=%s yielding_symbols=%s rows_written=%s",
        len(symbols),
        len(yielding_symbols),
        len(records),
    )
    print(
        f"Price range analyzer | input_symbols={len(symbols)} yielding_symbols={len(yielding_symbols)} rows_written={len(records)}"
    )
    return records

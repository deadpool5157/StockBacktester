"""Price acceptance analysis helpers for StockBacktester."""

from __future__ import annotations

import logging
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from modules.database import DATABASE_PATH, create_database, get_connection

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "price_acceptance_analyzer.log"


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


def _price_bins(prices: list[float], bin_size: float = 5.0) -> list[tuple[float, float]]:
    """Return price bin ranges based on the provided bin size."""
    if not prices:
        return []

    minimum = min(prices)
    maximum = max(prices)
    lower = int(minimum // bin_size) * bin_size
    upper = int(maximum // bin_size) * bin_size + bin_size
    return [(start, start + bin_size) for start in [value for value in [lower + (index * bin_size) for index in range(int((upper - lower) / bin_size) + 1)] if value <= upper]]


def _build_bin_counts(prices: list[float], bin_size: float = 5.0) -> tuple[list[tuple[float, float]], list[int]]:
    """Return bins and counts for price observations."""
    bins = _price_bins(prices, bin_size=bin_size)
    if not bins:
        return [], []

    counts: list[int] = [0] * len(bins)
    for price in prices:
        for index, (lower, upper) in enumerate(bins):
            if lower <= price < upper:
                counts[index] += 1
                break
        else:
            counts[-1] += 1

    return bins, counts


def _acceptance_metrics(symbol: str, db_path: Path | str) -> dict[str, Any] | None:
    """Return price acceptance metrics for one symbol."""
    create_database(db_path)
    start_date = (date.today() - timedelta(days=3650)).isoformat()
    end_date = date.today().isoformat()
    connection = None
    try:
        connection = get_connection(db_path)
        rows = connection.execute(
            """
            SELECT close
            FROM price_history
            WHERE symbol = ? AND date BETWEEN ? AND ?
            ORDER BY date ASC
            """,
            (symbol.upper(), start_date, end_date),
        ).fetchall()
    finally:
        if connection is not None:
            connection.close()

    prices = [float(row["close"]) for row in rows if row["close"] is not None]
    if not prices:
        return None

    bins, counts = _build_bin_counts(prices)
    if not bins or not counts:
        return None

    most_common_index = max(range(len(counts)), key=lambda index: (counts[index], -index))
    most_accepted_price = sum(bins[most_common_index]) / 2.0
    lower_acceptance_zone = bins[most_common_index][0]
    upper_acceptance_zone = bins[most_common_index][1]
    acceptance_strength = counts[most_common_index] / len(prices)

    return {
        "symbol": symbol.upper(),
        "lower_acceptance_zone": lower_acceptance_zone,
        "upper_acceptance_zone": upper_acceptance_zone,
        "acceptance_strength": acceptance_strength,
        "most_accepted_price": most_accepted_price,
    }


def save_price_acceptance(
    records: list[dict[str, Any]],
    *,
    db_path: Path | str = DATABASE_PATH,
) -> int:
    """Store price acceptance rows in SQLite using a transaction."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS price_acceptance (
                symbol TEXT NOT NULL PRIMARY KEY,
                lower_acceptance_zone REAL NOT NULL,
                upper_acceptance_zone REAL NOT NULL,
                acceptance_strength REAL NOT NULL,
                most_accepted_price REAL NOT NULL
            )
            """
        )
        connection.execute("DELETE FROM price_acceptance")
        connection.executemany(
            """
            INSERT INTO price_acceptance (
                symbol, lower_acceptance_zone, upper_acceptance_zone,
                acceptance_strength, most_accepted_price
            ) VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    record["symbol"],
                    record["lower_acceptance_zone"],
                    record["upper_acceptance_zone"],
                    record["acceptance_strength"],
                    record["most_accepted_price"],
                )
                for record in records
            ],
        )
        connection.commit()
        logger.info("Saved %s price acceptance row(s)", len(records))
        return len(records)
    except Exception:
        if connection is not None:
            connection.rollback()
        logger.exception("Failed to save price acceptance")
        raise
    finally:
        if connection is not None:
            connection.close()


def get_price_acceptance(
    *,
    symbol: str | None = None,
    db_path: Path | str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Return saved price acceptance rows from SQLite."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        if symbol is None:
            rows = connection.execute(
                "SELECT symbol, lower_acceptance_zone, upper_acceptance_zone, acceptance_strength, most_accepted_price FROM price_acceptance ORDER BY symbol"
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT symbol, lower_acceptance_zone, upper_acceptance_zone, acceptance_strength, most_accepted_price FROM price_acceptance WHERE symbol = ?",
                (symbol.upper(),),
            ).fetchall()
        return [dict(row) for row in rows]
    finally:
        if connection is not None:
            connection.close()


def analyze_price_acceptance(
    *,
    symbols: list[str] | None = None,
    db_path: Path | str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Analyze price acceptance for screened stocks and store the results."""
    create_database(db_path)
    if symbols is None:
        from modules.screener import screen_stocks

        symbols = [stock["symbol"] for stock in screen_stocks(db_path=db_path)]

    records: list[dict[str, Any]] = []
    skipped_missing_history = 0
    for symbol in symbols:
        metrics = _acceptance_metrics(symbol, db_path)
        if metrics is not None:
            records.append(metrics)
        else:
            skipped_missing_history += 1

    save_price_acceptance(records, db_path=db_path)
    logger.info(
        "Price acceptance analyzer input=%s metrics_written=%s skipped_missing_history=%s",
        len(symbols),
        len(records),
        skipped_missing_history,
    )
    print(
        f"Price acceptance analyzer | input_symbols={len(symbols)} metrics_written={len(records)} skipped_missing_history={skipped_missing_history}"
    )
    return records

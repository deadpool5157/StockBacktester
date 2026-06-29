"""Stock screening helpers for StockBacktester."""

from __future__ import annotations

import logging
from collections import defaultdict
from pathlib import Path
from typing import Any

from modules.database import DATABASE_PATH, create_database, get_connection

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "screener.log"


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


UNKNOWN_INDUSTRY = "Unknown"
INDUSTRY_TOP_LIMIT = 15


def _positive_pat_stable_or_increasing(symbol: str, db_path: Path | str) -> bool:
    """Return True when the latest PAT is positive and not declining."""
    connection = None
    try:
        connection = get_connection(db_path)
        rows = connection.execute(
            """
            SELECT net_profit
            FROM fundamental_history
            WHERE symbol = ?
            ORDER BY financial_year DESC
            LIMIT 3
            """,
            (symbol.upper(),),
        ).fetchall()
    finally:
        if connection is not None:
            connection.close()

    values = [float(row["net_profit"]) for row in rows if row["net_profit"] is not None]
    if not values:
        return False

    latest = values[0]
    if latest <= 0:
        return False

    previous_values = values[1:]
    if not previous_values:
        return True

    return all(latest >= value for value in previous_values)


def _positive_pat_stable_or_increasing_values(values: list[float]) -> bool:
    """Return True when the latest PAT is positive and not declining."""
    values = values[:3]
    if not values:
        return False

    latest = values[0]
    if latest <= 0:
        return False

    previous_values = values[1:]
    if not previous_values:
        return True

    return all(latest >= value for value in previous_values)


def _has_no_yearly_losses(symbol: str, db_path: Path | str) -> bool:
    """Return True when all available yearly net profits are non-negative."""
    connection = None
    try:
        connection = get_connection(db_path)
        rows = connection.execute(
            """
            SELECT net_profit
            FROM fundamental_history
            WHERE symbol = ?
            ORDER BY financial_year DESC
            """,
            (symbol.upper(),),
        ).fetchall()
    finally:
        if connection is not None:
            connection.close()

    values = [float(row["net_profit"]) for row in rows if row["net_profit"] is not None]
    if not values:
        return False

    return all(value >= 0 for value in values)


def _has_no_yearly_losses_values(values: list[float]) -> bool:
    """Return True when all available yearly net profits are non-negative."""
    if not values:
        return False

    return all(value >= 0 for value in values)


def _industry_name(value: Any) -> str:
    """Return the screener industry bucket for a stock row."""
    if value is None:
        return UNKNOWN_INDUSTRY

    industry = str(value).strip()
    return industry or UNKNOWN_INDUSTRY


def _market_cap_sort_value(row: Any) -> tuple[int, float]:
    """Sort by market cap descending, with missing values at the end."""
    market_cap = row["market_cap"]
    if market_cap is None:
        return (1, 0.0)

    return (0, -float(market_cap))


def _top_industry_stocks(rows: list[Any], limit: int = INDUSTRY_TOP_LIMIT) -> list[Any]:
    """Return the top market-cap stocks per industry."""
    industries: dict[str, list[Any]] = defaultdict(list)
    for row in rows:
        industries[_industry_name(row["industry"])].append(row)

    top_rows: list[Any] = []
    for industry_rows in industries.values():
        top_rows.extend(sorted(industry_rows, key=_market_cap_sort_value)[:limit])

    return top_rows


def _net_profit_values_by_symbol(rows: list[Any]) -> dict[str, list[float]]:
    """Return yearly net profit values keyed by symbol, newest year first."""
    values_by_symbol: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        if row["net_profit"] is None:
            continue
        values_by_symbol[str(row["symbol"]).upper()].append(float(row["net_profit"]))

    return values_by_symbol


def screen_stocks(
    *,
    db_path: Path | str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Return EQ stocks matching the screener criteria."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        rows = connection.execute(
            """
            SELECT s.symbol, s.company_name, f.industry, f.price, f.market_cap, f.pat
            FROM stocks AS s
            JOIN fundamentals AS f ON f.symbol = s.symbol
            WHERE s.series = 'EQ'
            """
        ).fetchall()
        history_rows = connection.execute(
            """
            SELECT h.symbol, h.net_profit
            FROM fundamental_history AS h
            JOIN stocks AS s ON s.symbol = h.symbol
            WHERE s.series = 'EQ'
            ORDER BY h.symbol, h.financial_year DESC
            """
        ).fetchall()
    finally:
        if connection is not None:
            connection.close()

    top_industry_rows = _top_industry_stocks(rows)
    net_profit_by_symbol = _net_profit_values_by_symbol(history_rows)

    screened: list[dict[str, Any]] = []
    for row in top_industry_rows:
        symbol = str(row["symbol"]).upper()
        price = row["price"]
        market_cap = row["market_cap"]
        pat = row["pat"]

        if price is None or market_cap is None or pat is None:
            continue
        if float(price) <= 40:
            continue
        if float(market_cap) < 10000:
            continue
        if float(pat) <= 0:
            continue
        net_profit_values = net_profit_by_symbol.get(symbol, [])
        if not _positive_pat_stable_or_increasing_values(net_profit_values):
            continue
        if not _has_no_yearly_losses_values(net_profit_values):
            continue

        screened.append(
            {
                "symbol": symbol,
                "company_name": row["company_name"],
                "price": float(price),
                "market_cap": float(market_cap),
                "pat": float(pat),
            }
        )

    screened.sort(key=lambda item: item["symbol"])
    logger.info(
        "Industries: %s; Companies Before: %s; After Industry Top-%s: %s; "
        "After Screener: %s",
        len({_industry_name(row["industry"]) for row in rows}),
        len(rows),
        INDUSTRY_TOP_LIMIT,
        len(top_industry_rows),
        len(screened),
    )
    return screened

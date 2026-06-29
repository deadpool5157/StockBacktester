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
    return _positive_pat_stable_or_increasing_values(values)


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

    return latest >= min(previous_values)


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


def _emit_funnel_count(label: str, count: int) -> None:
    """Emit a screener funnel count to stdout and the logger."""
    message = f"Screener funnel | {label}: {count}"
    logger.info(message)
    print(message)


def _emit_query_details(label: str, query_text: str, rows: list[Any]) -> None:
    """Emit query SQL text and row count to stdout and the logger."""
    count = len(rows)
    logger.info("Screener query | %s | rows=%s", label, count)
    logger.info("Screener query SQL | %s | %s", label, query_text)
    print(f"Screener query | {label} | rows={count}")
    print(query_text)


def screen_stocks(
    *,
    db_path: Path | str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Return EQ stocks matching the screener criteria."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        fundamentals_query = """
            SELECT s.symbol, s.company_name, f.industry, f.price, f.market_cap, f.pat
            FROM stocks AS s
            JOIN fundamentals AS f ON f.symbol = s.symbol
            WHERE s.series = 'EQ'
            """
        rows = connection.execute(fundamentals_query).fetchall()
        history_query = """
            SELECT h.symbol, h.net_profit
            FROM fundamental_history AS h
            JOIN stocks AS s ON s.symbol = h.symbol
            WHERE s.series = 'EQ'
            ORDER BY h.symbol, h.financial_year DESC
            """
        history_rows = connection.execute(history_query).fetchall()
    finally:
        if connection is not None:
            connection.close()

    _emit_query_details("stocks with fundamentals", fundamentals_query, rows)
    _emit_query_details("fundamental history", history_query, history_rows)

    _emit_funnel_count("stocks with fundamentals", len(rows))

    top_industry_rows = _top_industry_stocks(rows)
    _emit_funnel_count("industry top-15 pre-filter", len(top_industry_rows))

    null_guard_rows: list[Any] = []
    for row in top_industry_rows:
        price = row["price"]
        market_cap = row["market_cap"]
        pat = row["pat"]
        if price is None or market_cap is None or pat is None:
            continue
        null_guard_rows.append(row)
    _emit_funnel_count("null guard", len(null_guard_rows))

    price_guard_rows: list[Any] = []
    for row in null_guard_rows:
        price = row["price"]
        if float(price) <= 40:
            continue
        price_guard_rows.append(row)
    _emit_funnel_count("price > 40", len(price_guard_rows))

    market_cap_guard_rows: list[Any] = []
    for row in price_guard_rows:
        market_cap = row["market_cap"]
        if float(market_cap) < 10000:
            continue
        market_cap_guard_rows.append(row)
    _emit_funnel_count("market_cap >= 10,000 Cr", len(market_cap_guard_rows))

    pat_guard_rows: list[Any] = []
    for row in market_cap_guard_rows:
        pat = row["pat"]
        if float(pat) <= 0:
            continue
        pat_guard_rows.append(row)
    _emit_funnel_count("PAT > 0", len(pat_guard_rows))

    net_profit_by_symbol = _net_profit_values_by_symbol(history_rows)
    stable_pat_rows: list[Any] = []
    for row in pat_guard_rows:
        symbol = str(row["symbol"]).upper()
        net_profit_values = net_profit_by_symbol.get(symbol, [])
        if not _positive_pat_stable_or_increasing_values(net_profit_values):
            continue
        stable_pat_rows.append(row)
    _emit_funnel_count("PAT stable/increasing", len(stable_pat_rows))

    no_losses_rows: list[Any] = []
    for row in stable_pat_rows:
        symbol = str(row["symbol"]).upper()
        net_profit_values = net_profit_by_symbol.get(symbol, [])
        if not _has_no_yearly_losses_values(net_profit_values):
            continue
        no_losses_rows.append(row)
    _emit_funnel_count("no-yearly-losses", len(no_losses_rows))

    screened: list[dict[str, Any]] = []
    for row in no_losses_rows:
        symbol = str(row["symbol"]).upper()
        price = row["price"]
        market_cap = row["market_cap"]
        pat = row["pat"]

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

"""Strategy signal generation for StockBacktester."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from modules.database import DATABASE_PATH, create_database, get_connection
from modules.price_acceptance_analyzer import analyze_price_acceptance, get_price_acceptance
from modules.price_range_analyzer import analyze_price_ranges
from modules.screener import screen_stocks

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "strategy_engine.log"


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


def _load_fundamentals(symbol: str, db_path: Path | str) -> dict[str, Any] | None:
    """Load fundamentals for one symbol from SQLite."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        row = connection.execute(
            "SELECT price, market_cap, pat FROM fundamentals WHERE symbol = ?",
            (symbol.upper(),),
        ).fetchone()
    finally:
        if connection is not None:
            connection.close()

    if row is None:
        return None

    return {
        "price": float(row["price"]) if row["price"] is not None else None,
        "market_cap": float(row["market_cap"]) if row["market_cap"] is not None else None,
        "pat": float(row["pat"]) if row["pat"] is not None else None,
    }


def _load_price_range_rows(symbol: str, db_path: Path | str) -> dict[str, float]:
    """Load computed price range rows for one symbol from SQLite."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        rows = connection.execute(
            "SELECT period, position_percent FROM price_ranges WHERE symbol = ?",
            (symbol.upper(),),
        ).fetchall()
    finally:
        if connection is not None:
            connection.close()

    return {row["period"]: float(row["position_percent"]) for row in rows}


def _score_for_symbol(symbol: str, db_path: Path | str) -> dict[str, Any] | None:
    """Compute a strategy score and signal for one symbol."""
    fundamentals = _load_fundamentals(symbol, db_path)
    if fundamentals is None:
        return None

    price_ranges = _load_price_range_rows(symbol, db_path)
    acceptance = get_price_acceptance(symbol=symbol, db_path=db_path)
    acceptance_row = acceptance[0] if acceptance else None

    score = 0
    reasons: list[str] = []

    price = fundamentals.get("price")
    market_cap = fundamentals.get("market_cap")
    pat = fundamentals.get("pat")

    if price is not None and price > 40:
        score += 5
        reasons.append("price > 40")
    if market_cap is not None and market_cap >= 10000:
        score += 10
        reasons.append("market cap >= 10000")
    if pat is not None and pat > 0:
        score += 10
        reasons.append("PAT positive")

    if pat is not None:
        from modules.screener import _positive_pat_stable_or_increasing, _has_no_yearly_losses

        if _positive_pat_stable_or_increasing(symbol, db_path) and _has_no_yearly_losses(symbol, db_path):
            score += 15
            reasons.append("PAT stable/increasing")

    if price_ranges.get("10y", 100.0) < 30:
        score += 15
        reasons.append("10Y range score < 30")
    if price_ranges.get("1y", 100.0) < 40:
        score += 10
        reasons.append("1Y range score < 40")
    if price_ranges.get("3m", 100.0) < 50:
        score += 10
        reasons.append("3M range score < 50")
    if price_ranges.get("1m", 100.0) < 50:
        score += 5
        reasons.append("1M range score < 50")

    if acceptance_row is not None and acceptance_row.get("lower_acceptance_zone") is not None and acceptance_row.get("upper_acceptance_zone") is not None:
        current_price = price if price is not None else 0.0
        if acceptance_row["lower_acceptance_zone"] <= current_price <= acceptance_row["upper_acceptance_zone"]:
            score += 15
            reasons.append("inside lower acceptance zone")

    if acceptance_row is not None and acceptance_row.get("acceptance_strength") is not None and float(acceptance_row["acceptance_strength"]) >= 0.1:
        score += 5
        reasons.append("strong acceptance")

    buy_signal = "BUY" if score >= 60 else "HOLD"
    confidence = min(100, max(0, int(score)))

    return {
        "symbol": symbol.upper(),
        "strategy_score": score,
        "buy_signal": buy_signal,
        "buy_reason": "; ".join(reasons) or "No signal",
        "confidence": confidence,
    }


def save_strategy_signals(
    records: list[dict[str, Any]],
    *,
    db_path: Path | str = DATABASE_PATH,
) -> int:
    """Store strategy signals in SQLite using a transaction."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS strategy_signals (
                symbol TEXT NOT NULL PRIMARY KEY,
                strategy_score REAL NOT NULL,
                buy_signal TEXT NOT NULL,
                buy_reason TEXT NOT NULL,
                confidence INTEGER NOT NULL
            )
            """
        )
        connection.execute("DELETE FROM strategy_signals")
        connection.executemany(
            """
            INSERT INTO strategy_signals (
                symbol, strategy_score, buy_signal, buy_reason, confidence
            ) VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    record["symbol"],
                    record["strategy_score"],
                    record["buy_signal"],
                    record["buy_reason"],
                    record["confidence"],
                )
                for record in records
            ],
        )
        connection.commit()
        logger.info("Saved %s strategy signal row(s)", len(records))
        return len(records)
    except Exception:
        if connection is not None:
            connection.rollback()
        logger.exception("Failed to save strategy signals")
        raise
    finally:
        if connection is not None:
            connection.close()


def get_strategy_signals(
    *,
    symbol: str | None = None,
    db_path: Path | str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Return stored strategy signals from SQLite."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS strategy_signals (
                symbol TEXT NOT NULL PRIMARY KEY,
                strategy_score REAL NOT NULL,
                buy_signal TEXT NOT NULL,
                buy_reason TEXT NOT NULL,
                confidence INTEGER NOT NULL
            )
            """
        )
        if symbol is None:
            rows = connection.execute(
                "SELECT symbol, strategy_score, buy_signal, buy_reason, confidence FROM strategy_signals ORDER BY symbol"
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT symbol, strategy_score, buy_signal, buy_reason, confidence FROM strategy_signals WHERE symbol = ?",
                (symbol.upper(),),
            ).fetchall()
        return [dict(row) for row in rows]
    finally:
        if connection is not None:
            connection.close()


def analyze_strategy_signals(
    *,
    symbols: list[str] | None = None,
    db_path: Path | str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Generate strategy signals for screened stocks and store the results."""
    create_database(db_path)
    if symbols is None:
        symbols = [stock["symbol"] for stock in screen_stocks(db_path=db_path)]

    analyze_price_ranges(symbols=symbols, db_path=db_path)
    analyze_price_acceptance(symbols=symbols, db_path=db_path)

    records: list[dict[str, Any]] = []
    for symbol in symbols:
        score = _score_for_symbol(symbol, db_path)
        if score is not None:
            records.append(score)

    save_strategy_signals(records, db_path=db_path)
    persisted_symbols = {str(row["symbol"]).upper() for row in get_strategy_signals(db_path=db_path)}
    buy_signals = [row for row in records if str(row.get("buy_signal", "")).upper() == "BUY"]
    hold_signals = [row for row in records if str(row.get("buy_signal", "")).upper() != "BUY"]
    logger.info(
        "Strategy engine scored_symbols=%s buy_signals=%s hold_signals=%s persisted_symbols=%s rows_written=%s",
        len(symbols),
        len(buy_signals),
        len(hold_signals),
        len(persisted_symbols),
        len(records),
    )
    print(
        f"Strategy engine | scored_symbols={len(symbols)} buy_signals={len(buy_signals)} hold_signals={len(hold_signals)} rows_written={len(records)}"
    )
    if set(str(row["symbol"]).upper() for row in records) != persisted_symbols:
        logger.warning(
            "Strategy signal persistence mismatch; scored_symbols=%s persisted_symbols=%s",
            len(set(str(row["symbol"]).upper() for row in records)),
            len(persisted_symbols),
        )
    return records

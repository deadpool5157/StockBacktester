"""SQLite repository functions for StockBacktester data."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from modules.database import DATABASE_PATH, create_database, get_connection


PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "repository.log"

FUNDAMENTAL_COLUMNS = (
    "symbol",
    "company_name",
    "sector",
    "industry",
    "price",
    "market_cap",
    "sales",
    "pat",
    "roe",
    "roce",
    "debt",
    "book_value",
    "face_value",
    "dividend_yield",
    "last_updated",
)
FUNDAMENTAL_HISTORY_COLUMNS = (
    "symbol",
    "financial_year",
    "sales",
    "operating_profit",
    "net_profit",
    "eps",
    "dividend_payout",
    "opm",
    "created_at",
)
PRICE_HISTORY_COLUMNS = (
    "symbol",
    "date",
    "open",
    "high",
    "low",
    "close",
    "volume",
)
BACKTEST_RESULT_COLUMNS = (
    "symbol",
    "buy_date",
    "buy_price",
    "sell_date",
    "sell_price",
    "holding_days",
    "profit_loss",
    "return_percent",
    "max_drawdown",
    "max_gain",
)


@dataclass(frozen=True)
class SaveResult:
    """Counts from a repository save operation."""

    inserted: int
    updated: int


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


def _record_tuple(record: dict[str, Any]) -> tuple[Any, ...]:
    """Return a database tuple for a fundamentals record."""
    return tuple(record.get(column) for column in FUNDAMENTAL_COLUMNS)


def _history_record_tuple(record: dict[str, Any]) -> tuple[Any, ...]:
    """Return a database tuple for a fundamental history record."""
    return tuple(record.get(column) for column in FUNDAMENTAL_HISTORY_COLUMNS)


def _price_record_tuple(record: dict[str, Any]) -> tuple[Any, ...]:
    """Return a database tuple for a price history record."""
    return tuple(record.get(column) for column in PRICE_HISTORY_COLUMNS)


def fundamentals_exist(symbol: str, db_path: Path | str = DATABASE_PATH) -> bool:
    """Return True when a fundamentals row exists for symbol."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        row = connection.execute(
            "SELECT 1 FROM fundamentals WHERE symbol = ? LIMIT 1",
            (symbol.upper(),),
        ).fetchone()
        return row is not None
    except Exception:
        logger.exception("Failed to check fundamentals existence for symbol=%s", symbol)
        raise
    finally:
        if connection is not None:
            connection.close()


def get_fundamentals(
    symbol: str | None = None,
    db_path: Path | str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Return fundamentals rows, optionally filtered by symbol."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        if symbol is None:
            rows = connection.execute(
                f"SELECT {', '.join(FUNDAMENTAL_COLUMNS)} FROM fundamentals"
            ).fetchall()
        else:
            rows = connection.execute(
                f"""
                SELECT {', '.join(FUNDAMENTAL_COLUMNS)}
                FROM fundamentals
                WHERE symbol = ?
                """,
                (symbol.upper(),),
            ).fetchall()

        return [dict(row) for row in rows]
    except Exception:
        logger.exception("Failed to get fundamentals")
        raise
    finally:
        if connection is not None:
            connection.close()


def save_fundamentals(
    records: list[dict[str, Any]],
    db_path: Path | str = DATABASE_PATH,
) -> SaveResult:
    """Insert or update fundamentals rows in SQLite."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        for record in records:
            symbol = str(record.get("symbol", "")).upper().strip()
            if not symbol:
                continue
            connection.execute(
                """
                INSERT OR IGNORE INTO stocks (symbol, company_name, series)
                VALUES (?, ?, 'EQ')
                """,
                (symbol, record.get("company_name") or symbol),
            )

        existing_rows = connection.execute(
            f"SELECT {', '.join(FUNDAMENTAL_COLUMNS)} FROM fundamentals"
        ).fetchall()
        existing = {row["symbol"]: tuple(row) for row in existing_rows}

        inserted = 0
        updated = 0
        changed_records: list[tuple[Any, ...]] = []
        for record in records:
            symbol = str(record.get("symbol", "")).upper()
            normalized_record = {column: record.get(column) for column in FUNDAMENTAL_COLUMNS}
            normalized_record["symbol"] = symbol
            record_tuple = _record_tuple(normalized_record)

            if symbol not in existing:
                inserted += 1
                changed_records.append(record_tuple)
            elif existing[symbol] != record_tuple:
                updated += 1
                changed_records.append(record_tuple)

        if changed_records:
            placeholders = ", ".join("?" for _ in FUNDAMENTAL_COLUMNS)
            update_columns = ", ".join(
                f"{column} = excluded.{column}"
                for column in FUNDAMENTAL_COLUMNS
                if column != "symbol"
            )
            connection.executemany(
                f"""
                INSERT INTO fundamentals ({', '.join(FUNDAMENTAL_COLUMNS)})
                VALUES ({placeholders})
                ON CONFLICT(symbol) DO UPDATE SET {update_columns}
                """,
                changed_records,
            )
            connection.commit()

        logger.info(
            "Saved fundamentals; inserted=%s updated=%s",
            inserted,
            updated,
        )
        return SaveResult(inserted=inserted, updated=updated)
    except Exception:
        if connection is not None:
            connection.rollback()
        logger.exception("Failed to save fundamentals")
        raise
    finally:
        if connection is not None:
            connection.close()


def history_exists(
    symbol: str,
    financial_year: str,
    db_path: Path | str = DATABASE_PATH,
) -> bool:
    """Return True when a fundamental history row exists."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        row = connection.execute(
            """
            SELECT 1
            FROM fundamental_history
            WHERE symbol = ? AND financial_year = ?
            LIMIT 1
            """,
            (symbol.upper(), financial_year),
        ).fetchone()
        return row is not None
    except Exception:
        logger.exception(
            "Failed to check fundamental history existence for symbol=%s year=%s",
            symbol,
            financial_year,
        )
        raise
    finally:
        if connection is not None:
            connection.close()


def get_fundamental_history(
    symbol: str | None = None,
    db_path: Path | str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Return fundamental history rows, optionally filtered by symbol."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        if symbol is None:
            rows = connection.execute(
                f"""
                SELECT {', '.join(FUNDAMENTAL_HISTORY_COLUMNS)}
                FROM fundamental_history
                ORDER BY symbol, financial_year
                """
            ).fetchall()
        else:
            rows = connection.execute(
                f"""
                SELECT {', '.join(FUNDAMENTAL_HISTORY_COLUMNS)}
                FROM fundamental_history
                WHERE symbol = ?
                ORDER BY financial_year
                """,
                (symbol.upper(),),
            ).fetchall()

        return [dict(row) for row in rows]
    except Exception:
        logger.exception("Failed to get fundamental history")
        raise
    finally:
        if connection is not None:
            connection.close()


def save_fundamental_history(
    records: list[dict[str, Any]],
    db_path: Path | str = DATABASE_PATH,
) -> SaveResult:
    """Insert or update yearly fundamental history rows in SQLite."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        for record in records:
            symbol = str(record.get("symbol", "")).upper().strip()
            if not symbol:
                continue
            connection.execute(
                """
                INSERT OR IGNORE INTO stocks (symbol, company_name, series)
                VALUES (?, ?, 'EQ')
                """,
                (symbol, symbol),
            )

        existing_rows = connection.execute(
            f"""
            SELECT {', '.join(FUNDAMENTAL_HISTORY_COLUMNS)}
            FROM fundamental_history
            """
        ).fetchall()
        existing = {
            (row["symbol"], row["financial_year"]): dict(row)
            for row in existing_rows
        }

        inserted = 0
        updated = 0
        changed_records: list[tuple[Any, ...]] = []
        for record in records:
            symbol = str(record.get("symbol", "")).upper()
            financial_year = str(record.get("financial_year", "")).strip()
            if not symbol or not financial_year:
                continue

            normalized_record = {
                column: record.get(column) for column in FUNDAMENTAL_HISTORY_COLUMNS
            }
            normalized_record["symbol"] = symbol
            normalized_record["financial_year"] = financial_year
            record_tuple = _history_record_tuple(normalized_record)
            key = (symbol, financial_year)

            comparable_columns = tuple(
                column
                for column in FUNDAMENTAL_HISTORY_COLUMNS
                if column != "created_at"
            )
            comparable_record = tuple(normalized_record.get(column) for column in comparable_columns)
            comparable_existing = tuple(
                existing[key].get(column) for column in comparable_columns
            ) if key in existing else None

            if key not in existing:
                inserted += 1
                changed_records.append(record_tuple)
            elif comparable_existing != comparable_record:
                updated += 1
                changed_records.append(record_tuple)

        if changed_records:
            placeholders = ", ".join("?" for _ in FUNDAMENTAL_HISTORY_COLUMNS)
            update_columns = ", ".join(
                f"{column} = excluded.{column}"
                for column in FUNDAMENTAL_HISTORY_COLUMNS
                if column not in {"symbol", "financial_year", "created_at"}
            )
            connection.executemany(
                f"""
                INSERT INTO fundamental_history (
                    {', '.join(FUNDAMENTAL_HISTORY_COLUMNS)}
                )
                VALUES ({placeholders})
                ON CONFLICT(symbol, financial_year) DO UPDATE SET {update_columns}
                """,
                changed_records,
            )
            connection.commit()

        logger.info(
            "Saved fundamental history; inserted=%s updated=%s",
            inserted,
            updated,
        )
        return SaveResult(inserted=inserted, updated=updated)
    except Exception:
        if connection is not None:
            connection.rollback()
        logger.exception("Failed to save fundamental history")
        raise
    finally:
        if connection is not None:
            connection.close()


def price_history_exists(
    symbol: str,
    date: str | None = None,
    db_path: Path | str = DATABASE_PATH,
) -> bool:
    """Return True when price history exists for symbol, optionally on date."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        if date is None:
            row = connection.execute(
                "SELECT 1 FROM price_history WHERE symbol = ? LIMIT 1",
                (symbol.upper(),),
            ).fetchone()
        else:
            row = connection.execute(
                """
                SELECT 1
                FROM price_history
                WHERE symbol = ? AND date = ?
                LIMIT 1
                """,
                (symbol.upper(), date),
            ).fetchone()
        return row is not None
    except Exception:
        logger.exception("Failed to check price history existence for symbol=%s", symbol)
        raise
    finally:
        if connection is not None:
            connection.close()


def get_last_price_date(
    symbol: str,
    db_path: Path | str = DATABASE_PATH,
) -> str | None:
    """Return the latest stored price date for symbol."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        row = connection.execute(
            """
            SELECT MAX(date) AS last_date
            FROM price_history
            WHERE symbol = ?
            """,
            (symbol.upper(),),
        ).fetchone()
        if row is None:
            return None
        return row["last_date"]
    except Exception:
        logger.exception("Failed to get last price date for symbol=%s", symbol)
        raise
    finally:
        if connection is not None:
            connection.close()


def get_price_history(
    symbol: str | None = None,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    db_path: Path | str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Return price history rows, optionally filtered by symbol and date range."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        where_clauses = []
        parameters: list[Any] = []
        if symbol is not None:
            where_clauses.append("symbol = ?")
            parameters.append(symbol.upper())
        if start_date is not None:
            where_clauses.append("date >= ?")
            parameters.append(start_date)
        if end_date is not None:
            where_clauses.append("date <= ?")
            parameters.append(end_date)

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        rows = connection.execute(
            f"""
            SELECT {', '.join(PRICE_HISTORY_COLUMNS)}
            FROM price_history
            {where_sql}
            ORDER BY symbol, date
            """,
            parameters,
        ).fetchall()
        return [dict(row) for row in rows]
    except Exception:
        logger.exception("Failed to get price history")
        raise
    finally:
        if connection is not None:
            connection.close()


def save_price_history(
    records: list[dict[str, Any]],
    db_path: Path | str = DATABASE_PATH,
) -> SaveResult:
    """Insert or update daily price history rows in SQLite."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        normalized_records: list[dict[str, Any]] = []
        keys: list[tuple[str, str]] = []
        seen_keys: set[tuple[str, str]] = set()

        for record in records:
            symbol = str(record.get("symbol", "")).strip().upper()
            date = str(record.get("date", "")).strip()
            if not symbol or not date:
                continue

            normalized_record = {column: record.get(column) for column in PRICE_HISTORY_COLUMNS}
            normalized_record["symbol"] = symbol
            normalized_record["date"] = date
            key = (symbol, date)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            keys.append(key)
            normalized_records.append(normalized_record)

        existing: dict[tuple[str, str], tuple[Any, ...]] = {}
        if keys:
            key_values = ", ".join("(?, ?)" for _ in keys)
            parameters = [value for key in keys for value in key]
            existing_rows = connection.execute(
                f"""
                SELECT {', '.join(PRICE_HISTORY_COLUMNS)}
                FROM price_history
                WHERE (symbol, date) IN ({key_values})
                """,
                parameters,
            ).fetchall()
            existing = {
                (row["symbol"], row["date"]): tuple(row)
                for row in existing_rows
            }

        inserted = 0
        updated = 0
        changed_records: list[tuple[Any, ...]] = []
        for record in normalized_records:
            key = (record["symbol"], record["date"])
            record_tuple = _price_record_tuple(record)
            if key not in existing:
                inserted += 1
                changed_records.append(record_tuple)
            elif existing[key] != record_tuple:
                updated += 1
                changed_records.append(record_tuple)

        if changed_records:
            placeholders = ", ".join("?" for _ in PRICE_HISTORY_COLUMNS)
            update_columns = ", ".join(
                f"{column} = excluded.{column}"
                for column in PRICE_HISTORY_COLUMNS
                if column not in {"symbol", "date"}
            )
            connection.executemany(
                f"""
                INSERT INTO price_history ({', '.join(PRICE_HISTORY_COLUMNS)})
                VALUES ({placeholders})
                ON CONFLICT(symbol, date) DO UPDATE SET {update_columns}
                """,
                changed_records,
            )
            connection.commit()

        logger.info(
            "Saved price history; inserted=%s updated=%s",
            inserted,
            updated,
        )
        return SaveResult(inserted=inserted, updated=updated)
    except Exception:
        if connection is not None:
            connection.rollback()
        logger.exception("Failed to save price history")
        raise
    finally:
        if connection is not None:
            connection.close()


def get_backtest_results(
    *,
    symbol: str | None = None,
    db_path: Path | str = DATABASE_PATH,
) -> list[dict[str, Any]]:
    """Return stored backtest results, optionally filtered by symbol."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        if symbol is None:
            rows = connection.execute(
                f"SELECT {', '.join(BACKTEST_RESULT_COLUMNS)} FROM backtest_results ORDER BY symbol, buy_date"
            ).fetchall()
        else:
            rows = connection.execute(
                f"""
                SELECT {', '.join(BACKTEST_RESULT_COLUMNS)}
                FROM backtest_results
                WHERE symbol = ?
                ORDER BY buy_date
                """,
                (symbol.upper(),),
            ).fetchall()
        return [dict(row) for row in rows]
    except Exception:
        logger.exception("Failed to load backtest results")
        raise
    finally:
        if connection is not None:
            connection.close()


def save_backtest_results(
    records: list[dict[str, Any]],
    *,
    db_path: Path | str = DATABASE_PATH,
) -> int:
    """Persist backtest trade rows in SQLite using a transaction."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        connection.execute("DELETE FROM backtest_results")
        connection.executemany(
            """
            INSERT INTO backtest_results (
                symbol, buy_date, buy_price, sell_date, sell_price,
                holding_days, profit_loss, return_percent, max_drawdown, max_gain
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    record["symbol"],
                    record["buy_date"],
                    record["buy_price"],
                    record["sell_date"],
                    record["sell_price"],
                    record["holding_days"],
                    record["profit_loss"],
                    record["return_percent"],
                    record["max_drawdown"],
                    record["max_gain"],
                )
                for record in records
            ],
        )
        connection.commit()
        logger.info("Saved %s backtest result row(s)", len(records))
        return len(records)
    except Exception:
        if connection is not None:
            connection.rollback()
        logger.exception("Failed to save backtest results")
        raise
    finally:
        if connection is not None:
            connection.close()

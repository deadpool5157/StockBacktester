"""SQLite database setup and query helpers for StockBacktester."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, cast


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATABASE_PATH = PROJECT_ROOT / "stockbacktester.db"
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "database.log"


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


SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS stocks (
        symbol TEXT PRIMARY KEY,
        company_name TEXT NOT NULL,
        series TEXT NOT NULL,
        listing_date TEXT,
        face_value REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS fundamentals (
        symbol TEXT PRIMARY KEY,
        company_name TEXT,
        sector TEXT,
        industry TEXT,
        price REAL,
        market_cap REAL,
        sales REAL,
        pat REAL,
        roe REAL,
        roce REAL,
        debt REAL,
        book_value REAL,
        face_value REAL,
        dividend_yield REAL,
        last_updated TEXT,
        FOREIGN KEY (symbol) REFERENCES stocks(symbol)
            ON UPDATE CASCADE
            ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS fundamental_history (
        symbol TEXT NOT NULL,
        financial_year TEXT NOT NULL,
        sales REAL,
        operating_profit REAL,
        net_profit REAL,
        eps REAL,
        dividend_payout REAL,
        opm REAL,
        created_at TEXT,
        PRIMARY KEY (symbol, financial_year),
        FOREIGN KEY (symbol) REFERENCES stocks(symbol)
            ON UPDATE CASCADE
            ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS price_history (
        symbol TEXT NOT NULL,
        date TEXT NOT NULL,
        open REAL NOT NULL,
        high REAL NOT NULL,
        low REAL NOT NULL,
        close REAL NOT NULL,
        volume INTEGER,
        PRIMARY KEY (symbol, date),
        FOREIGN KEY (symbol) REFERENCES stocks(symbol)
            ON UPDATE CASCADE
            ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS signals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        symbol TEXT NOT NULL,
        buy_date TEXT NOT NULL,
        buy_price REAL NOT NULL,
        sell_date TEXT,
        sell_price REAL,
        FOREIGN KEY (symbol) REFERENCES stocks(symbol)
            ON UPDATE CASCADE
            ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS backtest_results (
        symbol TEXT NOT NULL PRIMARY KEY,
        buy_date TEXT NOT NULL,
        buy_price REAL NOT NULL,
        sell_date TEXT NOT NULL,
        sell_price REAL NOT NULL,
        holding_days INTEGER NOT NULL,
        profit_loss REAL NOT NULL,
        return_percent REAL NOT NULL,
        max_drawdown REAL NOT NULL,
        max_gain REAL NOT NULL,
        FOREIGN KEY (symbol) REFERENCES stocks(symbol)
            ON UPDATE CASCADE
            ON DELETE CASCADE
    )
    """,
)


INDEX_STATEMENTS: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_stocks_series ON stocks(series)",
    "CREATE INDEX IF NOT EXISTS idx_fundamentals_market_cap ON fundamentals(market_cap)",
    "CREATE INDEX IF NOT EXISTS idx_fundamentals_sector ON fundamentals(sector)",
    "CREATE INDEX IF NOT EXISTS idx_fundamental_history_symbol ON fundamental_history(symbol)",
    "CREATE INDEX IF NOT EXISTS idx_fundamental_history_year ON fundamental_history(financial_year)",
    "CREATE INDEX IF NOT EXISTS idx_price_history_symbol_date ON price_history(symbol, date)",
    "CREATE INDEX IF NOT EXISTS idx_signals_symbol_buy_date ON signals(symbol, buy_date)",
    "CREATE INDEX IF NOT EXISTS idx_signals_symbol_sell_date ON signals(symbol, sell_date)",
    "CREATE INDEX IF NOT EXISTS idx_backtest_results_symbol ON backtest_results(symbol)",
)


MIGRATION_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE fundamentals ADD COLUMN company_name TEXT",
    "ALTER TABLE fundamentals ADD COLUMN sector TEXT",
    "ALTER TABLE fundamentals ADD COLUMN industry TEXT",
    "ALTER TABLE fundamentals ADD COLUMN book_value REAL",
    "ALTER TABLE fundamentals ADD COLUMN face_value REAL",
    "ALTER TABLE fundamentals ADD COLUMN dividend_yield REAL",
    "ALTER TABLE fundamentals ADD COLUMN last_updated TEXT",
)


def _repair_backtest_results_schema(connection: sqlite3.Connection) -> None:
    """Rebuild backtest_results if it has the legacy, incompatible shape.

    Some databases were created before backtest_results gained its current
    columns (buy_date, buy_price, sell_date, sell_price, profit_loss,
    max_drawdown, max_gain) and instead have a legacy shape with a spurious
    surrogate `id` column and a `profit` column. ALTER TABLE ADD COLUMN
    cannot drop columns or add NOT NULL constraints retroactively, so this
    performs a full rebuild. Existing rows are preserved for any columns
    that exist in both shapes; rows that cannot be fully mapped are logged
    instead of silently dropped or filled with invented values.
    """
    expected_columns = {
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
    }
    existing_columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(backtest_results)").fetchall()
    }
    if not existing_columns or existing_columns == expected_columns:
        return

    legacy_rows = connection.execute("SELECT * FROM backtest_results").fetchall()
    if legacy_rows:
        logger.warning(
            "backtest_results has a legacy schema with %s existing row(s); "
            "these cannot be safely migrated to the current schema because "
            "required columns (buy_date, sell_date, buy_price, sell_price) "
            "are missing from the legacy shape. Re-run the historical "
            "backtester after migration to regenerate results.",
            len(legacy_rows),
        )

    connection.execute("ALTER TABLE backtest_results RENAME TO backtest_results_legacy")
    connection.execute(
        """
        CREATE TABLE backtest_results (
            symbol TEXT NOT NULL PRIMARY KEY,
            buy_date TEXT NOT NULL,
            buy_price REAL NOT NULL,
            sell_date TEXT NOT NULL,
            sell_price REAL NOT NULL,
            holding_days INTEGER NOT NULL,
            profit_loss REAL NOT NULL,
            return_percent REAL NOT NULL,
            max_drawdown REAL NOT NULL,
            max_gain REAL NOT NULL,
            FOREIGN KEY (symbol) REFERENCES stocks(symbol)
                ON UPDATE CASCADE
                ON DELETE CASCADE
        )
        """
    )
    logger.info(
        "Rebuilt backtest_results with the current schema; legacy table "
        "preserved as backtest_results_legacy for manual inspection."
    )


def get_connection(db_path: Path | str = DATABASE_PATH) -> sqlite3.Connection:
    """Return a SQLite connection with foreign keys enabled."""
    try:
        connection = sqlite3.connect(Path(db_path))
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection
    except sqlite3.Error:
        logger.exception("Failed to connect to database: %s", db_path)
        raise


def create_database(db_path: Path | str = DATABASE_PATH) -> None:
    """Create the SQLite database, tables, and indexes if they do not exist."""
    connection: sqlite3.Connection | None = None
    try:
        connection = get_connection(db_path)
        for statement in SCHEMA_STATEMENTS:
            connection.execute(statement)

        _repair_backtest_results_schema(connection)

        existing_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(fundamentals)").fetchall()
        }
        for statement in MIGRATION_STATEMENTS:
            column_name = statement.rsplit(" ADD COLUMN ", maxsplit=1)[1].split()[0]
            if column_name not in existing_columns:
                connection.execute(statement)
                existing_columns.add(column_name)

        for statement in INDEX_STATEMENTS:
            connection.execute(statement)

        connection.commit()
        logger.info("Database initialized successfully: %s", db_path)
    except sqlite3.Error:
        logger.exception("Database initialization failed: %s", db_path)
        raise
    finally:
        if connection is not None:
            connection.close()


def execute_query(
    query: str,
    parameters: Sequence[Any] | None = None,
    db_path: Path | str = DATABASE_PATH,
) -> list[sqlite3.Row]:
    """Execute a SQL query and return fetched rows for read statements."""
    connection: sqlite3.Connection | None = None
    try:
        connection = get_connection(db_path)
        cursor = connection.execute(query, parameters or ())
        if cursor.description is None:
            connection.commit()
            logger.info("Query executed successfully")
            return []

        rows = cursor.fetchall()
        logger.info("Query returned %s row(s)", len(rows))
        return rows
    except sqlite3.Error:
        logger.exception("Query execution failed")
        raise
    finally:
        if connection is not None:
            connection.close()


def execute_many(
    query: str,
    parameters: Iterable[Sequence[Any]],
    db_path: Path | str = DATABASE_PATH,
) -> int:
    """Execute a SQL statement for multiple parameter sets."""
    connection: sqlite3.Connection | None = None
    try:
        connection = get_connection(db_path)
        cursor = connection.executemany(query, parameters)
        affected_rows = cursor.rowcount
        connection.commit()

        logger.info("Batch query executed successfully; affected rows: %s", affected_rows)
        return affected_rows
    except sqlite3.Error:
        logger.exception("Batch query execution failed")
        raise
    finally:
        if connection is not None:
            connection.close()

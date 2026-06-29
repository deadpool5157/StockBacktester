"""Download market data required by StockBacktester."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from modules.database import DATABASE_PATH, create_database, get_connection


PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "data_loader.log"

REQUIRED_STOCK_COLUMNS = {
    "SYMBOL": "symbol",
    "NAME OF COMPANY": "company_name",
    "SERIES": "series",
    "DATE OF LISTING": "listing_date",
    "FACE VALUE": "face_value",
}
COLUMN_ALIASES = {
    "COMPANY_NAME": "NAME OF COMPANY",
    "LISTING_DATE": "DATE OF LISTING",
    "FACE_VALUE": "FACE VALUE",
}


@dataclass(frozen=True)
class StockSaveResult:
    """Counts from saving normalized stock rows."""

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


def _normalize_column_name(column_name: object) -> str:
    """Normalize NSE column names while preserving their meaning."""
    return str(column_name).strip().upper()


def _clean_nse_equity_list(raw_stocks: pd.DataFrame) -> pd.DataFrame:
    """Return normalized NSE EQ stock rows ready for downstream processing."""
    if raw_stocks.empty:
        raise ValueError("NSE equity list download returned no rows.")

    stocks = raw_stocks.copy()
    stocks.columns = [_normalize_column_name(column) for column in stocks.columns]
    stocks = stocks.rename(columns=COLUMN_ALIASES)

    missing_columns = set(REQUIRED_STOCK_COLUMNS) - set(stocks.columns)
    if missing_columns:
        missing = ", ".join(sorted(missing_columns))
        raise ValueError(f"NSE equity list is missing required column(s): {missing}")

    stocks = stocks.rename(columns=REQUIRED_STOCK_COLUMNS)
    stocks["series"] = stocks["series"].astype(str).str.strip().str.upper()
    stocks = stocks[stocks["series"] == "EQ"].copy()

    stocks["symbol"] = stocks["symbol"].astype(str).str.strip().str.upper()
    stocks["company_name"] = stocks["company_name"].astype(str).str.strip()
    stocks["listing_date"] = stocks["listing_date"].astype(str).str.strip()
    stocks["face_value"] = pd.to_numeric(stocks["face_value"], errors="coerce")

    stocks = stocks[
        ["symbol", "company_name", "series", "listing_date", "face_value"]
    ].drop_duplicates(subset=["symbol"])

    return stocks.reset_index(drop=True)


def _download_nse_equity_list() -> pd.DataFrame:
    """Download the NSE equity list using nselib."""
    from nselib import capital_market

    return capital_market.equity_list()


def download_nse_equity_list(
    source: Callable[[], pd.DataFrame] | None = None,
) -> pd.DataFrame:
    """Download and return only NSE EQ stocks.

    The optional source argument makes the downloader testable without a network
    call. Production usage leaves it unset and downloads through nselib.
    """
    try:
        if source is None:
            source = _download_nse_equity_list

        logger.info("Downloading NSE equity list")
        stocks = _clean_nse_equity_list(source())
        logger.info("Downloaded %s NSE EQ stock(s)", len(stocks))
        return stocks
    except Exception:
        logger.exception("Failed to download NSE equity list")
        raise


def _to_sql_value(value: Any) -> Any:
    """Convert pandas missing values to SQLite-friendly None."""
    if pd.isna(value):
        return None
    return value


def _stock_records(stocks: pd.DataFrame) -> list[tuple[Any, ...]]:
    """Convert normalized stock rows to SQLite parameter tuples."""
    return [
        (
            _to_sql_value(row.symbol),
            _to_sql_value(row.company_name),
            _to_sql_value(row.series),
            _to_sql_value(row.listing_date),
            _to_sql_value(row.face_value),
        )
        for row in stocks.itertuples(index=False)
    ]


def save_stocks_to_database(
    stocks: pd.DataFrame,
    db_path: Path | str = DATABASE_PATH,
) -> StockSaveResult:
    """Insert or update normalized stock rows in SQLite."""
    normalized_stocks = _clean_nse_equity_list(stocks)
    records = _stock_records(normalized_stocks)

    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        existing_rows = connection.execute(
            """
            SELECT symbol, company_name, series, listing_date, face_value
            FROM stocks
            """
        ).fetchall()
        existing = {row["symbol"]: tuple(row) for row in existing_rows}

        inserted = 0
        updated = 0
        changed_records = []
        for record in records:
            symbol = record[0]
            if symbol not in existing:
                inserted += 1
                changed_records.append(record)
            elif existing[symbol] != record:
                updated += 1
                changed_records.append(record)

        if changed_records:
            connection.executemany(
                """
                INSERT INTO stocks (
                    symbol,
                    company_name,
                    series,
                    listing_date,
                    face_value
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    company_name = excluded.company_name,
                    series = excluded.series,
                    listing_date = excluded.listing_date,
                    face_value = excluded.face_value
                """,
                changed_records,
            )
            connection.commit()

        result = StockSaveResult(inserted=inserted, updated=updated)
        logger.info(
            "Saved NSE stocks; inserted=%s updated=%s",
            result.inserted,
            result.updated,
        )
        return result
    except Exception:
        if connection is not None:
            connection.rollback()
        logger.exception("Failed to save NSE stocks")
        raise
    finally:
        if connection is not None:
            connection.close()


def get_all_eq_stocks() -> pd.DataFrame:
    """Backward-compatible wrapper for downloading NSE EQ stocks."""
    return download_nse_equity_list()

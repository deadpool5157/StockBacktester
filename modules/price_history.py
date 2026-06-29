"""Import daily historical price data into SQLite."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from modules.database import DATABASE_PATH, create_database, get_connection
from modules.repository import (
    SaveResult,
    get_last_price_date,
    save_price_history,
)
from services.yahoo_client import YahooClientError, download_price_history


PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "price_history.log"


@dataclass(frozen=True)
class PriceImportResult:
    """Counts from a price history import run."""

    total_stocks: int
    processed: int
    downloaded: int
    inserted: int
    updated: int
    skipped: int
    failed: int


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


def get_stock_symbols(
    *,
    symbols: list[str] | None = None,
    db_path: Path | str = DATABASE_PATH,
) -> list[str]:
    """Return stock symbols from SQLite, optionally filtered."""
    create_database(db_path)
    connection = None
    try:
        connection = get_connection(db_path)
        if symbols is None:
            rows = connection.execute(
                "SELECT symbol FROM stocks ORDER BY symbol"
            ).fetchall()
        else:
            normalized_symbols = sorted({symbol.strip().upper() for symbol in symbols if symbol.strip()})
            if not normalized_symbols:
                return []
            placeholders = ", ".join("?" for _ in normalized_symbols)
            rows = connection.execute(
                f"""
                SELECT symbol
                FROM stocks
                WHERE symbol IN ({placeholders})
                ORDER BY symbol
                """,
                normalized_symbols,
            ).fetchall()

        return [str(row["symbol"]).upper() for row in rows]
    except Exception:
        logger.exception("Failed to read stock symbols from SQLite")
        raise
    finally:
        if connection is not None:
            connection.close()


def _next_download_start(last_price_date: str | None) -> date | None:
    """Return the next missing date after the latest stored price date."""
    if last_price_date is None:
        return None

    parsed_date = datetime.strptime(last_price_date, "%Y-%m-%d").date()
    return parsed_date + timedelta(days=1)


def _to_price_records(symbol: str, history: pd.DataFrame) -> tuple[list[dict[str, Any]], int]:
    """Convert clean OHLCV DataFrame rows to repository records."""
    records: list[dict[str, Any]] = []
    skipped = 0

    for index, row in history.iterrows():
        try:
            price_date = pd.Timestamp(index).date().isoformat()
            open_price = float(row["open"])
            high_price = float(row["high"])
            low_price = float(row["low"])
            close_price = float(row["close"])
            volume_value = row.get("volume")
            volume = int(volume_value) if pd.notna(volume_value) else None
        except (TypeError, ValueError, OverflowError):
            skipped += 1
            continue

        if min(open_price, high_price, low_price, close_price) <= 0:
            skipped += 1
            continue

        records.append(
            {
                "symbol": symbol.upper(),
                "date": price_date,
                "open": open_price,
                "high": high_price,
                "low": low_price,
                "close": close_price,
                "volume": volume,
            }
        )

    return records, skipped


def _print_progress(
    *,
    total_stocks: int,
    current_index: int,
    current_stock: str,
    downloaded: int,
    inserted: int,
    updated: int,
    skipped: int,
) -> None:
    """Print user-visible import progress."""
    print(f"Total stocks : {total_stocks}")
    print(f"Current stock: {current_index}/{total_stocks} {current_stock}")
    print(f"Downloaded   : {downloaded}")
    print(f"Inserted     : {inserted}")
    print(f"Updated      : {updated}")
    print(f"Skipped      : {skipped}")


def import_price_history(
    *,
    symbols: list[str] | None = None,
    db_path: Path | str = DATABASE_PATH,
) -> PriceImportResult:
    """Download and store daily price history for symbols from SQLite."""
    stock_symbols = get_stock_symbols(symbols=symbols, db_path=db_path)
    total_stocks = len(stock_symbols)
    downloaded = 0
    inserted = 0
    updated = 0
    skipped = 0
    failed = 0
    consecutive_failures = 0

    logger.info("Starting price history import; total_stocks=%s", total_stocks)

    for current_index, symbol in enumerate(stock_symbols, start=1):
        start_date = None
        logger.info(
            "Importing price history; symbol=%s current=%s total=%s",
            symbol,
            current_index,
            total_stocks,
        )

        try:
            last_price_date = get_last_price_date(symbol, db_path=db_path)
            start_date = _next_download_start(last_price_date)
            if start_date is not None and start_date >= date.today():
                skipped += 1
                logger.info(
                    "Price history already current; symbol=%s start_date=%s",
                    symbol,
                    start_date,
                )
                _print_progress(
                    total_stocks=total_stocks,
                    current_index=current_index,
                    current_stock=symbol,
                    downloaded=downloaded,
                    inserted=inserted,
                    updated=updated,
                    skipped=skipped,
                )
                continue
            history = download_price_history(symbol, start_date=start_date, retries=1)
            records, skipped_rows = _to_price_records(symbol, history)
            consecutive_failures = 0
            skipped += skipped_rows
            downloaded += len(records)

            save_result = SaveResult(inserted=0, updated=0)
            if records:
                save_result = save_price_history(records, db_path=db_path)
                inserted += save_result.inserted
                updated += save_result.updated
            else:
                skipped += 1
                logger.info("No valid price rows to save; symbol=%s", symbol)

            _print_progress(
                total_stocks=total_stocks,
                current_index=current_index,
                current_stock=symbol,
                downloaded=downloaded,
                inserted=inserted,
                updated=updated,
                skipped=skipped,
            )
        except YahooClientError as exc:
            if (
                start_date is not None
                and start_date < date.today()
                and "returned no" in str(exc).lower()
            ):
                logger.info(
                    "No new Yahoo price rows available; symbol=%s start_date=%s",
                    symbol,
                    start_date,
                )
                _print_progress(
                    total_stocks=total_stocks,
                    current_index=current_index,
                    current_stock=symbol,
                    downloaded=downloaded,
                    inserted=inserted,
                    updated=updated,
                    skipped=skipped,
                )
                continue

            failed += 1
            consecutive_failures += 1
            skipped += 1
            logger.exception("Price history import failed for symbol=%s", symbol)
            _print_progress(
                total_stocks=total_stocks,
                current_index=current_index,
                current_stock=symbol,
                downloaded=downloaded,
                inserted=inserted,
                updated=updated,
                skipped=skipped,
            )
            if consecutive_failures >= 20 and downloaded == 0:
                logger.error(
                    "Stopping price history import after %s consecutive failures; "
                    "Yahoo Finance appears unavailable.",
                    consecutive_failures,
                )
                break
            continue
        except Exception:
            failed += 1
            consecutive_failures += 1
            skipped += 1
            logger.exception("Price history import failed for symbol=%s", symbol)
            _print_progress(
                total_stocks=total_stocks,
                current_index=current_index,
                current_stock=symbol,
                downloaded=downloaded,
                inserted=inserted,
                updated=updated,
                skipped=skipped,
            )
            if consecutive_failures >= 20 and downloaded == 0:
                logger.error(
                    "Stopping price history import after %s consecutive failures; "
                    "Yahoo Finance appears unavailable.",
                    consecutive_failures,
                )
                break
            continue

    result = PriceImportResult(
        total_stocks=total_stocks,
        processed=total_stocks,
        downloaded=downloaded,
        inserted=inserted,
        updated=updated,
        skipped=skipped,
        failed=failed,
    )
    logger.info(
        "Completed price history import; total_stocks=%s downloaded=%s "
        "inserted=%s updated=%s skipped=%s failed=%s",
        result.total_stocks,
        result.downloaded,
        result.inserted,
        result.updated,
        result.skipped,
        result.failed,
    )
    return result

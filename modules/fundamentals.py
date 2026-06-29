"""Map and save Apify fundamentals data."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from modules.database import DATABASE_PATH
from modules.repository import SaveResult, save_fundamental_history, save_fundamentals


PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "fundamentals.log"

FIELD_ALIASES = {
    "symbol": ("symbol", "ticker", "nseCode", "nseSymbol", "NSE Symbol", "NSE Code"),
    "company_name": ("company_name", "companyName", "name", "Name"),
    "sector": ("sector", "Sector"),
    "industry": ("industry", "Industry"),
    "price": ("price", "currentPrice", "Current Price", "CMP"),
    "market_cap": ("market_cap", "marketCap", "marketCapCr", "Market Cap", "Mkt Cap"),
    "sales": ("sales", "Sales", "revenue", "Revenue"),
    "pat": ("pat", "PAT", "netProfit", "Net Profit", "Profit after tax"),
    "roe": ("roe", "ROE", "Return on equity"),
    "roce": ("roce", "ROCE", "Return on capital employed"),
    "debt": ("debt", "Debt", "totalDebt", "Total Debt"),
    "book_value": ("book_value", "bookValue", "Book Value"),
    "face_value": ("face_value", "faceValue", "Face Value"),
    "dividend_yield": ("dividend_yield", "dividendYield", "Dividend Yield"),
}
NUMERIC_FIELDS = {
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
}
KEY_RATIO_ALIASES = {
    "price": "currentPrice",
    "market_cap": "marketCap",
    "roe": "roe",
    "roce": "roce",
    "book_value": "bookValue",
    "face_value": "faceValue",
    "dividend_yield": "dividendYield",
}


@dataclass(frozen=True)
class FundamentalsProcessResult:
    """Counts from processing Apify fundamentals."""

    processed: int
    inserted: int
    updated: int
    skipped: int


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


def _first_value(source: dict[str, Any], aliases: tuple[str, ...]) -> Any:
    """Return the first present, non-empty value for aliases."""
    for alias in aliases:
        value = source.get(alias)
        if value not in (None, ""):
            return value
    return None


def _extract_value(value: Any) -> Any:
    """Extract a Screener value from raw/value dictionaries."""
    if isinstance(value, dict):
        return value.get("value", value.get("raw"))
    return value


def _key_ratio_value(source: dict[str, Any], field: str) -> Any:
    """Return a nested key-ratio value from an Apify company record."""
    key_ratios = source.get("keyRatios")
    if not isinstance(key_ratios, dict):
        return None

    ratio_key = KEY_RATIO_ALIASES.get(field)
    if ratio_key is None:
        return None
    return _extract_value(key_ratios.get(ratio_key))


def _latest_list_value(
    source: dict[str, Any],
    list_key: str,
    field_key: str,
) -> Any:
    """Return a field from the latest row in a list section."""
    rows = source.get(list_key)
    if not isinstance(rows, list) or not rows:
        return None

    latest_row = rows[-1]
    if not isinstance(latest_row, dict):
        return None
    return _extract_value(latest_row.get(field_key))


def _parse_number(value: Any) -> float | None:
    """Convert common screener numeric strings to floats."""
    value = _extract_value(value)
    if value is None or value == "":
        return None
    if isinstance(value, int | float):
        return float(value)

    text = str(value).strip()
    if not text or text in {"-", "NA", "N/A", "None"}:
        return None

    multiplier = 1.0
    lowered = text.lower()
    if "lakh cr" in lowered:
        multiplier = 100000.0
    elif "cr" in lowered or "crore" in lowered:
        multiplier = 1.0

    cleaned = re.sub(r"[^0-9.\-]", "", text)
    if cleaned in {"", "-", ".", "-."}:
        return None

    try:
        return float(cleaned) * multiplier
    except ValueError:
        return None


def _clean_text(value: Any) -> str | None:
    """Return stripped text or None."""
    value = _extract_value(value)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def map_apify_record(record: dict[str, Any]) -> dict[str, Any] | None:
    """Convert one Apify item to the fundamentals database schema."""
    if not isinstance(record, dict):
        return None

    mapped: dict[str, Any] = {}
    for field, aliases in FIELD_ALIASES.items():
        value = _first_value(record, aliases)
        if value in (None, ""):
            value = _key_ratio_value(record, field)
        if value in (None, "") and field == "sales":
            value = _latest_list_value(record, "profitLoss", "sales")
        if value in (None, "") and field == "pat":
            value = _latest_list_value(record, "profitLoss", "netProfit")
        if value in (None, "") and field == "debt":
            value = _latest_list_value(record, "balanceSheet", "borrowings")

        if field in NUMERIC_FIELDS:
            mapped[field] = _parse_number(value)
        else:
            mapped[field] = _clean_text(value)

    symbol = mapped.get("symbol")
    if not symbol:
        return None

    mapped["symbol"] = str(symbol).strip().upper().replace(".NS", "")
    mapped["last_updated"] = datetime.now(UTC).date().isoformat()
    return mapped


def map_profit_loss_row(symbol: str, row: dict[str, Any]) -> dict[str, Any] | None:
    """Convert one yearly profit and loss row to fundamental history schema."""
    if not isinstance(row, dict):
        return None

    financial_year = _clean_text(row.get("period"))
    if not symbol or not financial_year:
        return None

    mapped_row = {
        "symbol": symbol,
        "financial_year": financial_year,
        "sales": _parse_number(row.get("sales")),
        "operating_profit": _parse_number(row.get("operatingProfit")),
        "net_profit": _parse_number(row.get("netProfit")),
        "eps": _parse_number(row.get("epsIn")),
        "dividend_payout": _parse_number(row.get("dividendPayout")),
        "opm": _parse_number(row.get("opm")),
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    numeric_values = (
        mapped_row["sales"],
        mapped_row["operating_profit"],
        mapped_row["net_profit"],
        mapped_row["eps"],
        mapped_row["dividend_payout"],
        mapped_row["opm"],
    )
    if all(value is None for value in numeric_values):
        return None

    return mapped_row


def map_profit_loss_history(record: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    """Map Apify yearly profit and loss history rows for one company."""
    mapped_snapshot = map_apify_record(record)
    if mapped_snapshot is None:
        return [], 1

    profit_loss_rows = record.get("profitLoss", [])
    if not isinstance(profit_loss_rows, list):
        return [], 1

    history_records = []
    skipped = 0
    for row in profit_loss_rows:
        history_record = map_profit_loss_row(mapped_snapshot["symbol"], row)
        if history_record is None:
            skipped += 1
            continue
        history_records.append(history_record)

    return history_records, skipped


def map_all_profit_loss_history(
    records: Iterable[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Map all Apify yearly profit and loss history rows."""
    history_records = []
    skipped = 0

    for record in records:
        if not isinstance(record, dict):
            skipped += 1
            continue

        if map_apify_record(record) is None:
            continue

        mapped_rows, skipped_rows = map_profit_loss_history(record)
        history_records.extend(mapped_rows)
        skipped += skipped_rows

    return history_records, skipped


def _normalize_apify_records(
    apify_json: Iterable[dict[str, Any]] | dict[str, Any],
) -> list[dict[str, Any]]:
    """Return Apify input as a list of company records."""
    if isinstance(apify_json, dict):
        if apify_json.get("recordType") in {"company", "screenResult"}:
            return [apify_json]
        if "data" in apify_json and isinstance(apify_json.get("data"), list):
            return [record for record in apify_json["data"] if isinstance(record, dict)]
        return [apify_json]

    normalized_records: list[dict[str, Any]] = []
    for record in apify_json:
        if isinstance(record, dict):
            if record.get("recordType") in {"company", "screenResult"}:
                normalized_records.append(record)
            elif "data" in record and isinstance(record.get("data"), list):
                normalized_records.extend(
                    item for item in record["data"] if isinstance(item, dict)
                )
            else:
                normalized_records.append(record)
    return normalized_records


def map_apify_records(records: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Map Apify records and return valid rows plus skipped count."""
    mapped_records = []
    skipped = 0

    for record in records:
        mapped = map_apify_record(record)
        if mapped is None:
            skipped += 1
            continue
        mapped_records.append(mapped)

    return mapped_records, skipped


def _chunks(records: list[dict[str, Any]], batch_size: int) -> Iterable[list[dict[str, Any]]]:
    """Yield records in batches."""
    for index in range(0, len(records), batch_size):
        yield records[index : index + batch_size]


def _save_records_with_isolation(
    records: list[dict[str, Any]],
    *,
    batch_size: int,
    db_path: Path | str,
    save_function: Callable[..., SaveResult],
    label: str,
) -> tuple[int, int, int]:
    """Save records in transactions while isolating company-level failures."""
    inserted = 0
    updated = 0
    skipped = 0

    for batch in _chunks(records, batch_size):
        try:
            result = save_function(batch, db_path=db_path)
            inserted += result.inserted
            updated += result.updated
            logger.info(
                "Processed %s batch; size=%s inserted=%s updated=%s",
                label,
                len(batch),
                result.inserted,
                result.updated,
            )
            continue
        except Exception:
            logger.exception(
                "%s batch failed; retrying records individually", label.capitalize()
            )

        for record in batch:
            symbol = record.get("symbol")
            try:
                result = save_function([record], db_path=db_path)
                inserted += result.inserted
                updated += result.updated
            except Exception:
                skipped += 1
                logger.exception(
                    "Skipped %s record after save failure; symbol=%s",
                    label,
                    symbol,
                )

    return inserted, updated, skipped


def process_fundamentals(
    apify_json: Iterable[dict[str, Any]] | dict[str, Any],
    *,
    batch_size: int = 100,
    db_path: Path | str = DATABASE_PATH,
) -> FundamentalsProcessResult:
    """Map Apify JSON and save fundamentals in interrupt-safe batches."""
    if batch_size <= 0:
        raise ValueError("batch_size must be greater than zero.")

    source_records = _normalize_apify_records(apify_json)
    mapped_records, skipped = map_apify_records(source_records)
    history_records, history_skipped = map_all_profit_loss_history(source_records)
    skipped += history_skipped
    fundamental_inserted, fundamental_updated, fundamental_skipped = (
        _save_records_with_isolation(
            mapped_records,
            batch_size=batch_size,
            db_path=db_path,
            save_function=save_fundamentals,
            label="fundamentals",
        )
    )
    history_inserted, history_updated, history_save_skipped = (
        _save_records_with_isolation(
            history_records,
            batch_size=batch_size,
            db_path=db_path,
            save_function=save_fundamental_history,
            label="fundamental history",
        )
    )

    inserted = fundamental_inserted + history_inserted
    updated = fundamental_updated + history_updated
    skipped += fundamental_skipped + history_save_skipped

    processed = len(mapped_records) + len(history_records)
    logger.info(
        "Processed fundamentals; processed=%s inserted=%s updated=%s skipped=%s",
        processed,
        inserted,
        updated,
        skipped,
    )
    return FundamentalsProcessResult(
        processed=processed,
        inserted=inserted,
        updated=updated,
        skipped=skipped,
    )

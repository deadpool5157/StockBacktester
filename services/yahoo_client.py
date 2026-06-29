"""Client for downloading Yahoo Finance daily price history."""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import yfinance as yf


PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "yahoo_client.log"
DEFAULT_RETRIES = 3
DEFAULT_PERIOD = "10y"
DEFAULT_INTERVAL = "1d"


class YahooClientError(RuntimeError):
    """Raised when Yahoo Finance download fails."""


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


def yahoo_ticker(symbol: str) -> str:
    """Return the Yahoo Finance ticker for an NSE symbol."""
    clean_symbol = symbol.strip().upper()
    if clean_symbol.endswith(".NS"):
        return clean_symbol
    return f"{clean_symbol}.NS"


def _flatten_columns(data: pd.DataFrame) -> pd.DataFrame:
    """Return a DataFrame with single-level OHLCV columns."""
    if isinstance(data.columns, pd.MultiIndex):
        data = data.copy()
        data.columns = [
            str(column[0]).strip() if isinstance(column, tuple) else str(column).strip()
            for column in data.columns
        ]
    return data


def _clean_price_history(data: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """Return normalized OHLCV data from a yfinance DataFrame."""
    if data.empty:
        raise YahooClientError(f"Yahoo Finance returned no price data for {symbol}.")

    cleaned = _flatten_columns(data).copy()
    cleaned.columns = [str(column).strip().lower().replace(" ", "_") for column in cleaned.columns]

    required_columns = {"open", "high", "low", "close", "volume"}
    missing_columns = required_columns - set(cleaned.columns)
    if missing_columns:
        missing = ", ".join(sorted(missing_columns))
        raise YahooClientError(
            f"Yahoo Finance data for {symbol} is missing required column(s): {missing}."
        )

    cleaned = cleaned[["open", "high", "low", "close", "volume"]].copy()
    cleaned.index = pd.to_datetime(cleaned.index, errors="coerce")
    cleaned = cleaned[cleaned.index.notna()]
    cleaned.index = pd.DatetimeIndex(cleaned.index)
    cleaned.index = cleaned.index.tz_localize(None).normalize()
    cleaned = cleaned[~cleaned.index.duplicated(keep="last")]

    for column in ["open", "high", "low", "close"]:
        cleaned[column] = pd.to_numeric(cleaned[column], errors="coerce")
    cleaned["volume"] = pd.to_numeric(cleaned["volume"], errors="coerce").fillna(0)

    cleaned = cleaned.dropna(subset=["open", "high", "low", "close"])
    cleaned = cleaned[
        (cleaned["open"] > 0)
        & (cleaned["high"] > 0)
        & (cleaned["low"] > 0)
        & (cleaned["close"] > 0)
    ]
    cleaned["volume"] = cleaned["volume"].astype("int64")

    if cleaned.empty:
        raise YahooClientError(f"Yahoo Finance returned no valid price rows for {symbol}.")

    return cleaned.sort_index()


def download_price_history(
    symbol: str,
    *,
    start_date: str | date | None = None,
    end_date: str | date | None = None,
    retries: int = DEFAULT_RETRIES,
) -> pd.DataFrame:
    """Download adjusted daily OHLCV history for an NSE symbol."""
    if retries <= 0:
        raise ValueError("retries must be greater than zero.")

    ticker = yahoo_ticker(symbol)
    last_error: Exception | None = None

    if isinstance(start_date, datetime):
        normalized_start_date = start_date.date()
    elif isinstance(start_date, date):
        normalized_start_date = start_date
    elif start_date is None:
        normalized_start_date = None
    else:
        normalized_start_date = date.fromisoformat(str(start_date))

    if isinstance(end_date, datetime):
        normalized_end_date = end_date.date()
    elif isinstance(end_date, date):
        normalized_end_date = end_date
    elif end_date is None:
        normalized_end_date = date.today() + timedelta(days=1)
    else:
        normalized_end_date = date.fromisoformat(str(end_date))

    if normalized_start_date is not None and normalized_end_date is not None:
        if normalized_start_date >= normalized_end_date:
            raise YahooClientError(
                f"Invalid Yahoo Finance date range for {symbol}: "
                f"start_date={normalized_start_date.isoformat()} must be earlier than "
                f"end_date={normalized_end_date.isoformat()}."
            )

    for attempt in range(1, retries + 1):
        try:
            logger.info(
                "Downloading Yahoo history; symbol=%s ticker=%s start=%s end=%s attempt=%s",
                symbol,
                ticker,
                normalized_start_date,
                normalized_end_date,
                attempt,
            )
            if normalized_start_date is None:
                data = yf.download(
                    ticker,
                    period=DEFAULT_PERIOD,
                    interval=DEFAULT_INTERVAL,
                    auto_adjust=True,
                    progress=False,
                    threads=False,
                )
            else:
                data = yf.download(
                    ticker,
                    start=normalized_start_date,
                    end=normalized_end_date,
                    interval=DEFAULT_INTERVAL,
                    auto_adjust=True,
                    progress=False,
                    threads=False,
                )

            cleaned = _clean_price_history(data, symbol)
            logger.info(
                "Downloaded Yahoo history; symbol=%s rows=%s",
                symbol,
                len(cleaned),
            )
            return cleaned
        except Exception as exc:
            last_error = exc
            if attempt >= retries:
                break

            delay_seconds = 2 ** (attempt - 1)
            logger.warning(
                "Yahoo download failed; symbol=%s attempt=%s/%s retry_seconds=%s",
                symbol,
                attempt,
                retries,
                delay_seconds,
            )
            time.sleep(delay_seconds)

    raise YahooClientError(
        f"Yahoo Finance download failed for {symbol} after {retries} attempt(s): "
        f"{last_error}"
    )

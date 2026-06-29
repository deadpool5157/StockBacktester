"""Pipeline validation helpers for StockBacktester."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any

from modules.database import DATABASE_PATH, get_connection
from modules.screener import (
    _has_no_yearly_losses,
    _positive_pat_stable_or_increasing,
    _top_industry_stocks,
    screen_stocks,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "pipeline_validator.log"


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


def _load_symbol_list(db_path: Path | str = DATABASE_PATH) -> list[str]:
    """Return all stock symbols from the database."""
    if not Path(db_path).exists():
        return []

    connection = None
    try:
        connection = get_connection(db_path)
        rows = connection.execute(
            "SELECT symbol FROM stocks WHERE series = 'EQ' ORDER BY symbol"
        ).fetchall()
    finally:
        if connection is not None:
            connection.close()

    return [str(row["symbol"]).upper() for row in rows]


def _percent(count: int, total: int) -> float:
    """Return a percentage for a count against a total."""
    if total == 0:
        return 0.0
    return (count / total) * 100.0


def _load_fundamentals_rows(db_path: Path | str = DATABASE_PATH) -> list[dict[str, Any]]:
    """Return EQ stock fundamentals rows from the database."""
    if not Path(db_path).exists():
        return []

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
    finally:
        if connection is not None:
            connection.close()

    return [dict(row) for row in rows]


def _compute_funnel_counts(db_path: Path | str = DATABASE_PATH) -> dict[str, int]:
    """Return funnel counts computed progressively from the raw EQ/fundamentals data."""
    rows = _load_fundamentals_rows(db_path)
    if not rows:
        return {
            "passed_price_filter": 0,
            "passed_market_cap_filter": 0,
            "passed_pat_filter": 0,
            "passed_pat_stability_filter": 0,
            "passed_no_loss_filter": 0,
        }

    top_industry_rows = _top_industry_stocks(rows)

    null_guard_rows = [
        row for row in top_industry_rows
        if row.get("price") is not None and row.get("market_cap") is not None and row.get("pat") is not None
    ]

    price_guard_rows = [row for row in null_guard_rows if float(row.get("price", 0) or 0) > 40]
    market_cap_guard_rows = [
        row for row in price_guard_rows if float(row.get("market_cap", 0) or 0) >= 10000
    ]
    pat_guard_rows = [row for row in market_cap_guard_rows if float(row.get("pat", 0) or 0) > 0]

    pat_stability_guard_rows = [
        row
        for row in pat_guard_rows
        if _positive_pat_stable_or_increasing(str(row["symbol"]), db_path)
    ]
    no_loss_guard_rows = [
        row
        for row in pat_stability_guard_rows
        if _has_no_yearly_losses(str(row["symbol"]), db_path)
    ]

    return {
        "passed_price_filter": len(price_guard_rows),
        "passed_market_cap_filter": len(market_cap_guard_rows),
        "passed_pat_filter": len(pat_guard_rows),
        "passed_pat_stability_filter": len(pat_stability_guard_rows),
        "passed_no_loss_filter": len(no_loss_guard_rows),
    }


def validate_pipeline(
    *,
    db_path: Path | str = DATABASE_PATH,
) -> dict[str, Any]:
    """Validate the stock screening and strategy pipeline without modifying data."""
    db_path_obj = Path(db_path)
    if not db_path_obj.exists():
        return {
            "total_nse_stocks": 0,
            "passed_price_filter": 0,
            "passed_market_cap_filter": 0,
            "passed_pat_filter": 0,
            "passed_pat_stability_filter": 0,
            "passed_no_loss_filter": 0,
            "screened_stocks": 0,
            "strategy_signals": 0,
            "buy_signals": 0,
            "percentages": {
                "passed_price_filter": 0.0,
                "passed_market_cap_filter": 0.0,
                "passed_pat_filter": 0.0,
                "passed_pat_stability_filter": 0.0,
                "passed_no_loss_filter": 0.0,
                "screened_stocks": 0.0,
                "strategy_signals": 0.0,
                "buy_signals": 0.0,
            },
            "duplicates": [],
            "missing_fundamentals": [],
            "missing_price_history": [],
            "missing_range_analysis": [],
            "missing_acceptance_analysis": [],
            "missing_strategy_scores": [],
            "range_analysis_rows": 0,
            "acceptance_analysis_rows": 0,
            "strategy_signal_rows": 0,
        }

    total_nse_stocks = len(_load_symbol_list(db_path))
    screened_stocks = screen_stocks(db_path=db_path)
    screened_symbols = [stock["symbol"] for stock in screened_stocks]

    funnel_counts = _compute_funnel_counts(db_path)
    price_filter_pass = funnel_counts["passed_price_filter"]
    market_cap_filter_pass = funnel_counts["passed_market_cap_filter"]
    pat_filter_pass = funnel_counts["passed_pat_filter"]
    pat_stability_filter_pass = funnel_counts["passed_pat_stability_filter"]
    no_loss_filter_pass = funnel_counts["passed_no_loss_filter"]

    range_rows = _read_range_rows(screened_symbols, db_path)
    acceptance_rows = _read_acceptance_rows(db_path)
    strategy_rows = _read_strategy_rows(db_path)

    duplicates = []
    seen: set[str] = set()
    for symbol in screened_symbols:
        if symbol in seen:
            duplicates.append(symbol)
        else:
            seen.add(symbol)

    missing_fundamentals = [
        symbol for symbol in screened_symbols if not _has_fundamentals(symbol, db_path)
    ]
    missing_price_history = [
        symbol for symbol in screened_symbols if not _has_price_history(symbol, db_path)
    ]
    missing_range_analysis = [
        symbol for symbol in screened_symbols if not _has_range_analysis(symbol, db_path)
    ]
    missing_acceptance_analysis = [
        symbol for symbol in screened_symbols if not _has_acceptance_analysis(symbol, db_path)
    ]
    missing_strategy_scores = [
        symbol for symbol in screened_symbols if not _has_strategy_score(symbol, db_path)
    ]

    buy_signals = [row for row in strategy_rows if str(row.get("buy_signal", "")).upper() == "BUY"]

    report = {
        "total_nse_stocks": total_nse_stocks,
        "passed_price_filter": price_filter_pass,
        "passed_market_cap_filter": market_cap_filter_pass,
        "passed_pat_filter": pat_filter_pass,
        "passed_pat_stability_filter": pat_stability_filter_pass,
        "passed_no_loss_filter": no_loss_filter_pass,
        "screened_stocks": len(screened_symbols),
        "strategy_signals": len(strategy_rows),
        "buy_signals": len(buy_signals),
        "percentages": {
            "passed_price_filter": _percent(price_filter_pass, total_nse_stocks),
            "passed_market_cap_filter": _percent(market_cap_filter_pass, total_nse_stocks),
            "passed_pat_filter": _percent(pat_filter_pass, total_nse_stocks),
            "passed_pat_stability_filter": _percent(pat_stability_filter_pass, total_nse_stocks),
            "passed_no_loss_filter": _percent(no_loss_filter_pass, total_nse_stocks),
            "screened_stocks": _percent(len(screened_symbols), total_nse_stocks),
            "strategy_signals": _percent(len(strategy_rows), total_nse_stocks),
            "buy_signals": _percent(len(buy_signals), total_nse_stocks),
        },
        "duplicates": duplicates,
        "missing_fundamentals": missing_fundamentals,
        "missing_price_history": missing_price_history,
        "missing_range_analysis": missing_range_analysis,
        "missing_acceptance_analysis": missing_acceptance_analysis,
        "missing_strategy_scores": missing_strategy_scores,
        "range_analysis_rows": len(range_rows),
        "acceptance_analysis_rows": len(acceptance_rows),
        "strategy_signal_rows": len(strategy_rows),
    }

    logger.info("Pipeline validation complete; screened=%s buy_signals=%s", len(screened_symbols), len(buy_signals))
    return report


def _read_range_rows(symbols: list[str], db_path: Path | str) -> list[dict[str, Any]]:
    """Return stored price range rows for the provided symbols if present."""
    if not Path(db_path).exists():
        return []

    if not symbols:
        return []

    connection = None
    try:
        connection = get_connection(db_path)
        rows = connection.execute(
            "SELECT symbol, period, position_percent FROM price_ranges WHERE symbol IN ({}) ORDER BY symbol, period".format(
                ", ".join("?" for _ in symbols)
            ),
            [symbol.upper() for symbol in symbols],
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        if connection is not None:
            connection.close()

    return [dict(row) for row in rows]


def _read_acceptance_rows(db_path: Path | str) -> list[dict[str, Any]]:
    """Return stored price acceptance rows if available."""
    if not Path(db_path).exists():
        return []

    connection = None
    try:
        connection = get_connection(db_path)
        rows = connection.execute(
            "SELECT symbol, lower_acceptance_zone, upper_acceptance_zone, acceptance_strength, most_accepted_price FROM price_acceptance ORDER BY symbol"
        ).fetchall()
    except Exception:
        return []
    finally:
        if connection is not None:
            connection.close()

    return [dict(row) for row in rows]


def _read_strategy_rows(db_path: Path | str) -> list[dict[str, Any]]:
    """Return stored strategy signal rows if available."""
    if not Path(db_path).exists():
        return []

    connection = None
    try:
        connection = get_connection(db_path)
        rows = connection.execute(
            "SELECT symbol, strategy_score, buy_signal, buy_reason, confidence FROM strategy_signals ORDER BY symbol"
        ).fetchall()
    except Exception:
        return []
    finally:
        if connection is not None:
            connection.close()

    return [dict(row) for row in rows]


def _has_fundamentals(symbol: str, db_path: Path | str) -> bool:
    """Return True when fundamentals exist for the symbol."""
    if not Path(db_path).exists():
        return False

    connection = None
    try:
        connection = get_connection(db_path)
        row = connection.execute("SELECT 1 FROM fundamentals WHERE symbol = ?", (symbol.upper(),)).fetchone()
    finally:
        if connection is not None:
            connection.close()
    return row is not None


def _has_price_history(symbol: str, db_path: Path | str) -> bool:
    """Return True when price history exists for the symbol."""
    if not Path(db_path).exists():
        return False

    connection = None
    try:
        connection = get_connection(db_path)
        row = connection.execute("SELECT 1 FROM price_history WHERE symbol = ? LIMIT 1", (symbol.upper(),)).fetchone()
    finally:
        if connection is not None:
            connection.close()
    return row is not None


def _has_range_analysis(symbol: str, db_path: Path | str) -> bool:
    """Return True when range analysis rows exist for the symbol."""
    if not Path(db_path).exists():
        return False

    connection = None
    try:
        connection = get_connection(db_path)
        row = connection.execute("SELECT 1 FROM price_ranges WHERE symbol = ? LIMIT 1", (symbol.upper(),)).fetchone()
    except Exception:
        return False
    finally:
        if connection is not None:
            connection.close()
    return row is not None


def _has_acceptance_analysis(symbol: str, db_path: Path | str) -> bool:
    """Return True when acceptance analysis exists for the symbol."""
    if not Path(db_path).exists():
        return False

    connection = None
    try:
        connection = get_connection(db_path)
        row = connection.execute("SELECT 1 FROM price_acceptance WHERE symbol = ?", (symbol.upper(),)).fetchone()
    except Exception:
        return False
    finally:
        if connection is not None:
            connection.close()
    return row is not None


def _has_strategy_score(symbol: str, db_path: Path | str) -> bool:
    """Return True when strategy signal rows exist for the symbol."""
    if not Path(db_path).exists():
        return False

    connection = None
    try:
        connection = get_connection(db_path)
        row = connection.execute("SELECT 1 FROM strategy_signals WHERE symbol = ?", (symbol.upper(),)).fetchone()
    except Exception:
        return False
    finally:
        if connection is not None:
            connection.close()
    return row is not None


def generate_validation_report(
    *,
    db_path: Path | str = DATABASE_PATH,
) -> str:
    """Return a human-readable validation report for the pipeline."""
    report = validate_pipeline(db_path=db_path)
    lines = [
        "Pipeline Validation Report",
        "==========================",
        f"Total NSE stocks: {report['total_nse_stocks']}",
        f"Passed price filter: {report['passed_price_filter']} ({report['percentages']['passed_price_filter']:.2f}%)",
        f"Passed market cap filter: {report['passed_market_cap_filter']} ({report['percentages']['passed_market_cap_filter']:.2f}%)",
        f"Passed PAT filter: {report['passed_pat_filter']} ({report['percentages']['passed_pat_filter']:.2f}%)",
        f"Passed PAT stability filter: {report['passed_pat_stability_filter']} ({report['percentages']['passed_pat_stability_filter']:.2f}%)",
        f"Passed no-loss filter: {report['passed_no_loss_filter']} ({report['percentages']['passed_no_loss_filter']:.2f}%)",
        f"Screened stocks: {report['screened_stocks']} ({report['percentages']['screened_stocks']:.2f}%)",
        f"Strategy signals: {report['strategy_signals']} ({report['percentages']['strategy_signals']:.2f}%)",
        f"BUY signals: {report['buy_signals']} ({report['percentages']['buy_signals']:.2f}%)",
        f"Duplicate symbols: {', '.join(report['duplicates']) if report['duplicates'] else 'None'}",
        f"Missing fundamentals: {', '.join(report['missing_fundamentals']) if report['missing_fundamentals'] else 'None'}",
        f"Missing price history: {', '.join(report['missing_price_history']) if report['missing_price_history'] else 'None'}",
        f"Missing range analysis: {', '.join(report['missing_range_analysis']) if report['missing_range_analysis'] else 'None'}",
        f"Missing acceptance analysis: {', '.join(report['missing_acceptance_analysis']) if report['missing_acceptance_analysis'] else 'None'}",
        f"Missing strategy scores: {', '.join(report['missing_strategy_scores']) if report['missing_strategy_scores'] else 'None'}",
    ]
    return "\n".join(lines)

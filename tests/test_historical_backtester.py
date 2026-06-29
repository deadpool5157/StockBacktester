import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from modules.database import create_database, get_connection
from modules.historical_backtester import run_historical_backtest, summarize_backtest_results
from modules.repository import get_backtest_results


class HistoricalBacktesterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_stockbacktester.db"
        create_database(self.db_path)
        self._seed_sample_data()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _seed_sample_data(self) -> None:
        connection = get_connection(self.db_path)
        try:
            connection.execute(
                """
                INSERT INTO stocks (symbol, company_name, series, listing_date, face_value)
                VALUES (?, ?, ?, ?, ?)
                """,
                ("RELIANCE", "Reliance Industries", "EQ", "1995-01-01", 10.0),
            )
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
            connection.execute(
                """
                INSERT INTO strategy_signals (
                    symbol, strategy_score, buy_signal, buy_reason, confidence
                ) VALUES (?, ?, ?, ?, ?)
                """,
                ("RELIANCE", 80.0, "BUY", "price > 40", 80),
            )

            today = date.today()
            history_rows = [
                ("RELIANCE", (today - timedelta(days=365)).strftime("%Y-%m-%d"), 100.0, 110.0, 95.0, 105.0, 1000),
                ("RELIANCE", (today - timedelta(days=180)).strftime("%Y-%m-%d"), 105.0, 115.0, 100.0, 110.0, 1000),
                ("RELIANCE", (today - timedelta(days=30)).strftime("%Y-%m-%d"), 110.0, 120.0, 108.0, 118.0, 1000),
                ("RELIANCE", today.strftime("%Y-%m-%d"), 118.0, 125.0, 112.0, 122.0, 1000),
            ]
            connection.executemany(
                """
                INSERT INTO price_history (
                    symbol, date, open, high, low, close, volume
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                history_rows,
            )
            connection.commit()
        finally:
            connection.close()

    def test_run_historical_backtest_saves_trade_results(self) -> None:
        results = run_historical_backtest(db_path=self.db_path)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["symbol"], "RELIANCE")
        self.assertEqual(results[0]["buy_date"], (date.today() - timedelta(days=365)).strftime("%Y-%m-%d"))
        self.assertEqual(results[0]["sell_date"], date.today().strftime("%Y-%m-%d"))
        self.assertEqual(results[0]["buy_price"], 105.0)
        self.assertEqual(results[0]["sell_price"], 122.0)
        self.assertEqual(results[0]["holding_days"], 365)
        self.assertAlmostEqual(results[0]["profit_loss"], 17.0)
        self.assertAlmostEqual(results[0]["return_percent"], 16.19047619, places=5)

        stored = get_backtest_results(db_path=self.db_path)
        self.assertEqual(len(stored), 1)

    def test_summarize_backtest_results(self) -> None:
        results = run_historical_backtest(db_path=self.db_path)
        summary = summarize_backtest_results(results)

        self.assertEqual(summary["total_trades"], 1)
        self.assertEqual(summary["winning_trades"], 1)
        self.assertEqual(summary["losing_trades"], 0)
        self.assertEqual(summary["win_rate"], 100.0)
        self.assertEqual(summary["average_return"], 16.19047619)
        self.assertEqual(summary["total_return"], 16.19047619)
        self.assertEqual(summary["best_trade"]["symbol"], "RELIANCE")
        self.assertEqual(summary["worst_trade"]["symbol"], "RELIANCE")


if __name__ == "__main__":
    unittest.main()

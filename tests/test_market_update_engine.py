import tempfile
import unittest
from pathlib import Path

from modules.database import create_database
from modules.market_update_engine import run_market_update


class MarketUpdateEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_stockbacktester.db"
        create_database(self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_run_market_update_returns_summary(self) -> None:
        summary = run_market_update(db_path=self.db_path)
        self.assertIn("NSE Stocks Updated", summary)
        self.assertIn("Fundamentals Updated", summary)
        self.assertIn("Price Histories Updated", summary)
        self.assertIn("Screened Stocks", summary)
        self.assertIn("BUY Signals", summary)
        self.assertIn("Backtests Completed", summary)
        self.assertIn("Reports Generated", summary)
        self.assertIn("Execution Time", summary)


if __name__ == "__main__":
    unittest.main()

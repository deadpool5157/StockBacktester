import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from modules.database import create_database, get_connection
from modules.price_history import import_price_history
from services.yahoo_client import YahooClientError, download_price_history


class PriceHistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test_stockbacktester.db"
        create_database(self.db_path)
        self._seed_stock()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _seed_stock(self) -> None:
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
                INSERT INTO price_history (symbol, date, open, high, low, close, volume)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                ("RELIANCE", (date.today() - timedelta(days=1)).strftime("%Y-%m-%d"), 100.0, 101.0, 99.0, 100.5, 1000),
            )
            connection.commit()
        finally:
            connection.close()

    def test_import_price_history_skips_future_start_dates(self) -> None:
        with patch("modules.price_history.download_price_history") as mocked_download:
            result = import_price_history(symbols=["RELIANCE"], db_path=self.db_path)

        mocked_download.assert_not_called()
        self.assertEqual(result.skipped, 1)

    def test_download_price_history_rejects_start_after_end(self) -> None:
        with patch("services.yahoo_client.yf.download", side_effect=AssertionError("should not be called")):
            with self.assertRaises(YahooClientError) as context:
                download_price_history(
                    "RELIANCE",
                    start_date=date.today(),
                    end_date=date.today(),
                    retries=1,
                )

        self.assertIn("start_date", str(context.exception).lower())


if __name__ == "__main__":
    unittest.main()

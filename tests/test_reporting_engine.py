import tempfile
import unittest
from pathlib import Path

from modules.database import create_database, get_connection
from modules.reporting_engine import generate_reports


class ReportingEngineTests(unittest.TestCase):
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
                    max_gain REAL NOT NULL
                )
                """
            )
            connection.execute(
                """
                INSERT INTO backtest_results (
                    symbol, buy_date, buy_price, sell_date, sell_price,
                    holding_days, profit_loss, return_percent, max_drawdown, max_gain
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("RELIANCE", "2024-01-01", 100.0, "2024-02-01", 120.0, 31, 20.0, 20.0, 5.0, 25.0),
            )
            connection.commit()
        finally:
            connection.close()

    def test_generate_reports_writes_expected_files(self) -> None:
        output_dir = Path(self.temp_dir.name) / "reports"
        outputs = generate_reports(db_path=self.db_path, reports_dir=output_dir)

        self.assertTrue(outputs["csv"].exists())
        self.assertTrue(outputs["excel"].exists())
        self.assertTrue(outputs["summary"].exists())


if __name__ == "__main__":
    unittest.main()

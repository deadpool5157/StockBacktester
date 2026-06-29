import tempfile
import unittest
from pathlib import Path

from modules.database import create_database, get_connection
from modules.price_range_analyzer import analyze_price_ranges
from modules.screener import screen_stocks


class PriceRangeAnalyzerTests(unittest.TestCase):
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
                INSERT INTO fundamentals (
                    symbol, company_name, sector, industry, price, market_cap,
                    sales, pat, roe, roce, debt, book_value, face_value,
                    dividend_yield, last_updated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ("RELIANCE", "Reliance Industries", "Energy", "Refining", 60.0, 15000.0, 100000.0, 5000.0, 18.2, 19.4, 2500.0, 1200.0, 10.0, 1.2, "2026-06-27"),
            )
            connection.executemany(
                """
                INSERT INTO fundamental_history (
                    symbol, financial_year, sales, operating_profit, net_profit,
                    eps, dividend_payout, opm, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    ("RELIANCE", "2024", 90000.0, 14000.0, 5000.0, 12.0, 40.0, 15.0, "2026-06-27T00:00:00"),
                    ("RELIANCE", "2023", 86000.0, 13000.0, 4600.0, 11.0, 38.0, 14.0, "2026-06-27T00:00:00"),
                    ("RELIANCE", "2022", 82000.0, 12500.0, 4300.0, 10.0, 36.0, 13.0, "2026-06-27T00:00:00"),
                ],
            )
            connection.executemany(
                """
                INSERT INTO price_history (
                    symbol, date, open, high, low, close, volume
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    ("RELIANCE", "2026-06-25", 58.0, 62.0, 56.0, 60.0, 1000),
                    ("RELIANCE", "2026-05-25", 55.0, 58.0, 52.0, 56.0, 1000),
                    ("RELIANCE", "2026-03-25", 50.0, 54.0, 48.0, 52.0, 1000),
                    ("RELIANCE", "2025-06-25", 48.0, 64.0, 45.0, 63.0, 1000),
                    ("RELIANCE", "2024-06-25", 40.0, 70.0, 38.0, 68.0, 1000),
                    ("RELIANCE", "2023-06-25", 35.0, 72.0, 33.0, 70.0, 1000),
                ],
            )
            connection.commit()
        finally:
            connection.close()

    def test_analyze_price_ranges_for_reliance(self) -> None:
        result = analyze_price_ranges(symbols=["RELIANCE"], db_path=self.db_path)
        self.assertEqual(len(result), 4)
        self.assertEqual(result[0]["symbol"], "RELIANCE")
        self.assertEqual(result[0]["period"], "10y")
        self.assertEqual(result[0]["high"], 72.0)
        self.assertEqual(result[0]["low"], 33.0)
        self.assertEqual(result[0]["midpoint"], 52.5)
        self.assertEqual(result[0]["current_price"], 60.0)
        self.assertEqual(result[0]["position_percent"], 14.285714285714285)

    def test_analyze_price_ranges_for_screened_stocks(self) -> None:
        screened = screen_stocks(db_path=self.db_path)
        result = analyze_price_ranges(symbols=[stock["symbol"] for stock in screened], db_path=self.db_path)
        self.assertEqual(len(result), 4)
        self.assertEqual(result[0]["symbol"], "RELIANCE")


if __name__ == "__main__":
    unittest.main()

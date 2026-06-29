import tempfile
import unittest
from pathlib import Path

from modules.database import create_database, get_connection
from modules.pipeline_validator import generate_validation_report, validate_pipeline


class PipelineValidatorTests(unittest.TestCase):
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
            connection.executemany(
                """
                INSERT INTO stocks (symbol, company_name, series, listing_date, face_value)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    ("RELIANCE", "Reliance Industries", "EQ", "1995-01-01", 10.0),
                    ("TCS", "Tata Consultancy Services", "EQ", "2004-01-01", 1.0),
                    ("INFY", "Infosys", "BE", "1993-01-01", 5.0),
                    ("HDFCBANK", "HDFC Bank", "EQ", "1995-01-01", 2.0),
                    ("ITC", "ITC Ltd", "EQ", "1994-01-01", 1.0),
                    ("YESBANK", "Yes Bank", "EQ", "2004-01-01", 2.0),
                ],
            )
            connection.executemany(
                """
                INSERT INTO fundamentals (
                    symbol, company_name, sector, industry, price, market_cap,
                    sales, pat, roe, roce, debt, book_value, face_value,
                    dividend_yield, last_updated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    ("RELIANCE", "Reliance Industries", "Energy", "Refining", 60.0, 15000.0, 100000.0, 5000.0, 18.2, 19.4, 2500.0, 1200.0, 10.0, 1.2, "2026-06-27"),
                    ("TCS", "Tata Consultancy Services", "IT", "Software", 35.0, 14000.0, 90000.0, 4000.0, 16.0, 17.0, 300.0, 800.0, 1.0, 1.5, "2026-06-27"),
                    ("INFY", "Infosys", "IT", "Software", 55.0, 11000.0, 85000.0, 4200.0, 15.0, 16.0, 500.0, 700.0, 5.0, 1.4, "2026-06-27"),
                    ("HDFCBANK", "HDFC Bank", "Finance", "Banking", 50.0, 9000.0, 95000.0, 3500.0, 14.5, 15.2, 1800.0, 1000.0, 2.0, 1.0, "2026-06-27"),
                    ("ITC", "ITC Ltd", "FMCG", "Consumer", 50.0, 20000.0, 110000.0, -100.0, 10.0, 11.0, 500.0, 400.0, 1.0, 3.0, "2026-06-27"),
                    ("YESBANK", "Yes Bank", "Finance", "Banking", 55.0, 18000.0, 120000.0, 2000.0, 12.0, 12.5, 1600.0, 600.0, 2.0, 0.8, "2026-06-27"),
                ],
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
                    ("TCS", "2024", 88000.0, 12000.0, 4000.0, 10.0, 35.0, 14.0, "2026-06-27T00:00:00"),
                    ("TCS", "2023", 86000.0, 11800.0, 3900.0, 9.5, 34.0, 13.5, "2026-06-27T00:00:00"),
                    ("ITC", "2024", 100000.0, 13000.0, -100.0, 0.2, 5.0, 12.0, "2026-06-27T00:00:00"),
                    ("ITC", "2023", 95000.0, 12500.0, 120.0, 0.3, 6.0, 12.5, "2026-06-27T00:00:00"),
                    ("YESBANK", "2024", 110000.0, 15000.0, 2000.0, 3.0, 20.0, 13.0, "2026-06-27T00:00:00"),
                    ("YESBANK", "2023", 105000.0, 16000.0, 2400.0, 3.5, 22.0, 14.0, "2026-06-27T00:00:00"),
                    ("YESBANK", "2022", 100000.0, 17000.0, 3000.0, 4.0, 24.0, 15.0, "2026-06-27T00:00:00"),
                ],
            )
            connection.commit()
        finally:
            connection.close()

    def test_validate_pipeline_uses_raw_funnel_stages(self) -> None:
        report = validate_pipeline(db_path=self.db_path)

        self.assertEqual(report["passed_price_filter"], 4)
        self.assertEqual(report["passed_market_cap_filter"], 3)
        self.assertEqual(report["passed_pat_filter"], 2)
        self.assertEqual(report["passed_pat_stability_filter"], 1)
        self.assertEqual(report["passed_no_loss_filter"], 1)
        self.assertEqual(report["screened_stocks"], 1)

        rendered = generate_validation_report(db_path=self.db_path)
        self.assertIn("Passed price filter: 4", rendered)
        self.assertIn("Passed market cap filter: 3", rendered)
        self.assertIn("Passed PAT filter: 2", rendered)
        self.assertIn("Passed PAT stability filter: 1", rendered)
        self.assertIn("Passed no-loss filter: 1", rendered)


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from pathlib import Path

from modules.database import create_database, get_connection
from modules.screener import _positive_pat_stable_or_increasing_values, screen_stocks


class StockScreenerTests(unittest.TestCase):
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

    def test_screen_stocks_returns_only_eligible_eq_stocks(self) -> None:
        screened = screen_stocks(db_path=self.db_path)
        symbols = [stock["symbol"] for stock in screened]

        self.assertEqual(symbols, ["RELIANCE"])
        self.assertEqual(screened[0]["price"], 60.0)
        self.assertEqual(screened[0]["market_cap"], 15000.0)

    def test_screen_stocks_keeps_top_15_by_market_cap_per_industry(self) -> None:
        connection = get_connection(self.db_path)
        try:
            stock_rows = []
            fundamental_rows = []
            history_rows = []
            for index in range(1, 17):
                symbol = f"AUTO{index:02d}"
                market_cap = 30000.0 - index
                stock_rows.append((symbol, f"Auto Company {index}", "EQ", "2020-01-01", 10.0))
                fundamental_rows.append(
                    (
                        symbol,
                        f"Auto Company {index}",
                        "Auto",
                        "Automobiles",
                        100.0,
                        market_cap,
                        1000.0,
                        500.0,
                        12.0,
                        13.0,
                        100.0,
                        50.0,
                        10.0,
                        1.0,
                        "2026-06-27",
                    )
                )
                history_rows.extend(
                    [
                        (symbol, "2024", 1000.0, 600.0, 500.0, 10.0, 20.0, 60.0, "2026-06-27T00:00:00"),
                        (symbol, "2023", 900.0, 500.0, 450.0, 9.0, 20.0, 55.0, "2026-06-27T00:00:00"),
                    ]
                )

            connection.executemany(
                """
                INSERT INTO stocks (symbol, company_name, series, listing_date, face_value)
                VALUES (?, ?, ?, ?, ?)
                """,
                stock_rows,
            )
            connection.executemany(
                """
                INSERT INTO fundamentals (
                    symbol, company_name, sector, industry, price, market_cap,
                    sales, pat, roe, roce, debt, book_value, face_value,
                    dividend_yield, last_updated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                fundamental_rows,
            )
            connection.executemany(
                """
                INSERT INTO fundamental_history (
                    symbol, financial_year, sales, operating_profit, net_profit,
                    eps, dividend_payout, opm, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                history_rows,
            )
            connection.commit()
        finally:
            connection.close()

        screened = screen_stocks(db_path=self.db_path)
        auto_symbols = [stock["symbol"] for stock in screened if stock["symbol"].startswith("AUTO")]

        self.assertEqual(len(auto_symbols), 15)
        self.assertNotIn("AUTO16", auto_symbols)

    def test_screen_stocks_buckets_missing_industry_as_unknown(self) -> None:
        connection = get_connection(self.db_path)
        try:
            stock_rows = []
            fundamental_rows = []
            history_rows = []
            for index in range(1, 17):
                symbol = f"UNK{index:02d}"
                market_cap = 25000.0 - index
                stock_rows.append((symbol, f"Unknown Industry {index}", "EQ", "2020-01-01", 10.0))
                fundamental_rows.append(
                    (
                        symbol,
                        f"Unknown Industry {index}",
                        None,
                        None,
                        100.0,
                        market_cap,
                        1000.0,
                        500.0,
                        12.0,
                        13.0,
                        100.0,
                        50.0,
                        10.0,
                        1.0,
                        "2026-06-27",
                    )
                )
                history_rows.extend(
                    [
                        (symbol, "2024", 1000.0, 600.0, 500.0, 10.0, 20.0, 60.0, "2026-06-27T00:00:00"),
                        (symbol, "2023", 900.0, 500.0, 450.0, 9.0, 20.0, 55.0, "2026-06-27T00:00:00"),
                    ]
                )

            connection.executemany(
                """
                INSERT INTO stocks (symbol, company_name, series, listing_date, face_value)
                VALUES (?, ?, ?, ?, ?)
                """,
                stock_rows,
            )
            connection.executemany(
                """
                INSERT INTO fundamentals (
                    symbol, company_name, sector, industry, price, market_cap,
                    sales, pat, roe, roce, debt, book_value, face_value,
                    dividend_yield, last_updated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                fundamental_rows,
            )
            connection.executemany(
                """
                INSERT INTO fundamental_history (
                    symbol, financial_year, sales, operating_profit, net_profit,
                    eps, dividend_payout, opm, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                history_rows,
            )
            connection.commit()
        finally:
            connection.close()

        screened = screen_stocks(db_path=self.db_path)
        unknown_symbols = [stock["symbol"] for stock in screened if stock["symbol"].startswith("UNK")]

        self.assertEqual(len(unknown_symbols), 15)
        self.assertNotIn("UNK16", unknown_symbols)

    def test_positive_pat_stable_or_increasing_values_allows_recent_dip(self) -> None:
        self.assertTrue(_positive_pat_stable_or_increasing_values([12971.0, 12750.0, 20829.0]))


if __name__ == "__main__":
    unittest.main()

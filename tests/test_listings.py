import unittest
from datetime import date

from multibagger.engine import _watch_sort
from multibagger.listings import listing_price_context, parse_listing_csv, recent_listings
from multibagger.rules import evaluate, known_on


CSV = """SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE
SWIGGY,Swiggy Limited,EQ,13-NOV-2024,1,1,INE00H001014,1
TITAN,Titan Company Limited,EQ,24-SEP-2004,1,1,INE280A01028,1
SMEONE,SME One Limited,SM,01-JAN-2025,10,1,INE000000001,10
BADROW,Bad Row Limited,EQ,not-a-date,10,1,INE000000002,10
"""


def company(**overrides):
    base = {
        "symbol": "NEWCO",
        "name": "New Ltd",
        "ok": True,
        "source": "fixture",
        "basis": "consolidated",
        "net_profit": {
            "2021-03-31": 80,
            "2022-03-31": 100,
            "2023-03-31": 120,
            "2024-03-31": 145,
        },
        "sales": {
            "2021-03-31": 400,
            "2022-03-31": 480,
            "2023-03-31": 560,
            "2024-03-31": 650,
        },
        "eps": {"2024-03-31": 10},
        "equity_capital": {
            "2021-03-31": 10,
            "2022-03-31": 10,
            "2023-03-31": 10,
            "2024-03-31": 10,
        },
        "reserves": {
            "2021-03-31": 490,
            "2022-03-31": 590,
            "2023-03-31": 700,
            "2024-03-31": 840,
        },
        "roe": {},
        "roce": {
            "2022-03-31": 18,
            "2023-03-31": 19,
            "2024-03-31": 20,
        },
        "gross_npa": {},
        "net_npa": {},
        "has_npa_row": False,
        "has_financing_row": False,
        "promoters_annual": {"2024-03-31": 55},
        "promoters_quarterly": {},
        "top": {"pe": 22},
        "crar_latest": None,
    }
    base.update(overrides)
    return base


class ListingTests(unittest.TestCase):
    def test_listing_csv_keeps_eq_rows_with_dates(self):
        rows = parse_listing_csv(CSV)
        symbols = [row["symbol"] for row in rows]
        self.assertEqual(symbols, ["SWIGGY", "TITAN"])
        self.assertEqual(rows[0]["nse_listing_date"], "2024-11-13")

    def test_recent_window_uses_nse_listing_date(self):
        rows = parse_listing_csv(CSV)
        recent = recent_listings(rows, date(2026, 12, 25), 5)
        self.assertEqual([row["symbol"] for row in recent], ["SWIGGY"])

    def test_pre_listing_year_is_not_public_before_listing(self):
        listing = date(2024, 11, 13)
        # March 2024 plus 75 days is June 2024, before the November listing.
        self.assertFalse(known_on("2024-03-31", date(2024, 8, 1), 75, listing))
        self.assertTrue(known_on("2024-03-31", date(2024, 11, 13), 75, listing))

    def test_short_history_stays_missing_and_does_not_pass(self):
        row = evaluate(
            company(net_profit={"2024-03-31": 145, "2025-03-31": 180}),
            "",
            date(2026, 7, 1),
            None,
            False,
            listing_date=date(2024, 11, 13),
            listing_context={"ok": False, "error": "Price missing", "issue_price": None},
        )
        growth = next(c for c in row["checks"] if c["name"] == "Earnings growth")
        self.assertEqual(growth["status"], "missing")
        self.assertFalse(row["passed"])
        issue = next(c for c in row["clues"] if c["name"] == "Issue price clue")
        self.assertIn("missing", issue["detail"])

    def test_listing_price_path_does_not_change_pass(self):
        context = {
            "ok": True,
            "first_close": 100,
            "first_close_date": "2024-11-13",
            "latest_close": 400,
            "latest_close_date": "2026-07-01",
            "stock_return": 3.0,
            "nifty_return": 0.2,
            "drawdown": -0.1,
            "issue_price": None,
        }
        plain = evaluate(company(), "", date(2026, 7, 1), None, False)
        watched = evaluate(
            company(),
            "",
            date(2026, 7, 1),
            None,
            False,
            listing_date=date(2024, 11, 13),
            listing_context=context,
        )
        self.assertTrue(plain["passed"])
        self.assertEqual(plain["passed"], watched["passed"])
        price = next(c for c in watched["clues"] if c["name"] == "Price since NSE listing")
        self.assertEqual(price["status"], "clue")
        self.assertIn("does not pass or fail", price["detail"])

    def test_price_context_uses_first_close_on_or_after_listing(self):
        stock = [["2024-11-12", 90.0], ["2024-11-13", 100.0], ["2024-12-02", 80.0], ["2025-01-02", 110.0]]
        nifty = [["2024-11-13", 200.0], ["2025-01-02", 220.0]]
        context = listing_price_context(stock, nifty, date(2024, 11, 13), date(2025, 1, 2))
        self.assertTrue(context["ok"])
        self.assertEqual(context["first_close_date"], "2024-11-13")
        self.assertEqual(context["first_close"], 100.0)
        self.assertAlmostEqual(context["stock_return"], 0.10)
        self.assertIsNone(context["issue_price"])
        self.assertLess(context["drawdown"], 0)

    def test_watch_sort_ignores_price_rise(self):
        rows = [
            {
                "symbol": "OLD",
                "nse_listing_date": "2024-01-01",
                "passed": False,
                "checks": [{"name": "Earnings growth", "status": "fail"}],
                "listing_context": {"stock_return": 5.0},
            },
            {
                "symbol": "NEW",
                "nse_listing_date": "2026-01-01",
                "passed": False,
                "checks": [{"name": "Earnings growth", "status": "missing"}],
                "listing_context": {"stock_return": 0.1},
            },
        ]
        _watch_sort(rows)
        self.assertEqual([row["symbol"] for row in rows], ["NEW", "OLD"])


if __name__ == "__main__":
    unittest.main()

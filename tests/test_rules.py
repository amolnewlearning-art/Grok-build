import unittest
from datetime import date

from multibagger.rules import computed_roe_series, evaluate


def company(**overrides):
    base = {
        "symbol": "DEMO",
        "name": "Demo Ltd",
        "ok": True,
        "source": "fixture",
        "basis": "consolidated",
        "net_profit": {
            "2017-03-31": 80,
            "2018-03-31": 100,
            "2019-03-31": 120,
            "2020-03-31": 145,
            "2021-03-31": 180,
        },
        "eps": {"2021-03-31": 10},
        "equity_capital": {
            "2018-03-31": 10,
            "2019-03-31": 10,
            "2020-03-31": 10,
            "2021-03-31": 10,
        },
        "reserves": {
            "2018-03-31": 490,
            "2019-03-31": 590,
            "2020-03-31": 700,
            "2021-03-31": 840,
        },
        "roe": {},
        "roce": {
            "2019-03-31": 18,
            "2020-03-31": 19,
            "2021-03-31": 20,
        },
        "gross_npa": {},
        "net_npa": {},
        "has_npa_row": False,
        "has_financing_row": False,
        "promoters_annual": {"2021-03-31": 55},
        "promoters_quarterly": {},
        "top": {"pe": 22},
        "crar_latest": None,
    }
    base.update(overrides)
    return base


class RuleTests(unittest.TestCase):
    def test_pass_requires_multi_year_growth_and_return(self):
        row = evaluate(company(), "Capital Goods", date(2021, 7, 1), None, False)
        self.assertTrue(row["passed"])
        growth = next(c for c in row["checks"] if c["name"] == "Earnings growth")
        self.assertEqual(growth["status"], "pass")
        self.assertIn("100", growth["detail"])

    def test_one_year_jump_is_not_enough(self):
        row = evaluate(
            company(
                net_profit={
                    "2018-03-31": 100,
                    "2019-03-31": 90,
                    "2020-03-31": 80,
                    "2021-03-31": 200,
                }
            ),
            "Capital Goods",
            date(2021, 7, 1),
            None,
            False,
        )
        growth = next(c for c in row["checks"] if c["name"] == "Earnings growth")
        self.assertEqual(growth["status"], "fail")
        self.assertFalse(row["passed"])

    def test_missing_profit_is_not_guessed(self):
        row = evaluate(
            company(net_profit={"2021-03-31": 180}),
            "Capital Goods",
            date(2021, 7, 1),
            None,
            False,
        )
        growth = next(c for c in row["checks"] if c["name"] == "Earnings growth")
        self.assertEqual(growth["status"], "missing")
        self.assertIn("Not guessed", growth["detail"])
        self.assertFalse(row["passed"])

    def test_future_year_is_ignored_on_past_date(self):
        # As of 1 July 2020, March 2021 profit is not yet treated as public.
        row = evaluate(company(), "Capital Goods", date(2020, 7, 1), None, False)
        growth = next(c for c in row["checks"] if c["name"] == "Earnings growth")
        window = growth["numbers"]["window"]
        self.assertEqual(growth["status"], "pass")
        self.assertEqual(window[-1]["date"], "2020-03-31")
        self.assertNotIn("2021-03-31", [item["date"] for item in window])

    def test_lender_missing_npa_fails_without_guessing(self):
        row = evaluate(
            company(
                has_npa_row=True,
                has_financing_row=True,
                roe={"2019-03-31": 16, "2020-03-31": 17, "2021-03-31": 18},
                net_npa={},
                gross_npa={},
            ),
            "Financial Services",
            date(2021, 7, 1),
            None,
            False,
        )
        npa = next(c for c in row["checks"] if c["name"] == "Lender asset quality")
        self.assertEqual(npa["status"], "missing")
        self.assertFalse(row["passed"])

    def test_optional_price_does_not_fail_stock(self):
        price = {
            "stock_return": 0.10,
            "nifty_return": 0.20,
            "start_date": "2018-07-01",
            "end_date": "2021-07-01",
            "drawdown": -0.4,
        }
        row = evaluate(company(), "Capital Goods", date(2021, 7, 1), price, False)
        self.assertTrue(row["passed"])
        price_check = next(c for c in row["checks"] if c["name"] == "Price vs Nifty")
        self.assertEqual(price_check["status"], "fail")

    def test_missing_years_are_not_a_three_year_cagr(self):
        row = evaluate(
            company(
                net_profit={
                    "2021-03-31": 29,
                    "2024-03-31": 40,
                    "2025-03-31": 41,
                    "2026-03-31": 108,
                },
                roce={
                    "2024-03-31": 18,
                    "2025-03-31": 19,
                    "2026-03-31": 20,
                },
            ),
            "Capital Goods",
            date(2026, 7, 1),
            None,
            False,
        )
        growth = next(c for c in row["checks"] if c["name"] == "Earnings growth")
        self.assertEqual(growth["status"], "missing")
        self.assertIn("Not guessed", growth["detail"])
        self.assertNotIn("55.0%", growth["detail"])
        self.assertFalse(row["passed"])

    def test_short_stub_is_not_an_annual_year(self):
        row = evaluate(
            company(
                net_profit={
                    "2022-09-30": 100,
                    "2023-09-30": 120,
                    "2024-09-30": 145,
                    "2025-09-30": 180,
                    "2026-03-31": 200,
                },
                roce={
                    "2023-09-30": 18,
                    "2024-09-30": 19,
                    "2025-09-30": 20,
                },
            ),
            "Capital Goods",
            date(2026, 7, 1),
            None,
            False,
        )
        growth = next(c for c in row["checks"] if c["name"] == "Earnings growth")
        window = [item["date"] for item in growth["numbers"]["window"]]
        self.assertEqual(growth["status"], "pass")
        self.assertEqual(window[-1], "2025-09-30")
        self.assertNotIn("2026-03-31", window)
        self.assertIn("not treated as a full annual year", growth["detail"])

    def test_computed_roe_does_not_average_across_a_missing_year(self):
        series = computed_roe_series(
            {
                "net_profit": {"2021-03-31": 50, "2024-03-31": 80},
                "equity_capital": {"2021-03-31": 10, "2024-03-31": 10},
                "reserves": {"2021-03-31": 90, "2024-03-31": 190},
            }
        )
        # Ending equity is 200, so ROE is 40%. Averaging across the gap would give about 53.3%.
        self.assertAlmostEqual(series["2024-03-31"], 40.0)

    def test_required_price_can_fail_stock(self):
        price = {
            "stock_return": 0.10,
            "nifty_return": 0.20,
            "start_date": "2018-07-01",
            "end_date": "2021-07-01",
        }
        row = evaluate(company(), "Capital Goods", date(2021, 7, 1), price, True)
        self.assertFalse(row["passed"])


if __name__ == "__main__":
    unittest.main()

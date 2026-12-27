import unittest
from datetime import date

from multibagger.prices import close_on_or_before, forward_return, relative_strength, window_return


def series(start: date, days: int, start_price: float, step: float) -> list[list]:
    points = []
    price = start_price
    day = start
    for _ in range(days):
        points.append([day.isoformat(), price])
        price += step
        day = date.fromordinal(day.toordinal() + 1)
    return points


class PriceWindowTests(unittest.TestCase):
    def test_close_on_or_before_uses_the_prior_session(self):
        points = [["2024-12-01", 100.0], ["2024-12-03", 110.0]]
        self.assertEqual(close_on_or_before(points, date(2024, 12, 2)), ("2024-12-01", 100.0))

    def test_window_return_uses_closes_on_or_before_the_dates(self):
        points = [
            ["2023-12-01", 100.0],
            ["2024-12-02", 150.0],
        ]
        result = window_return(points, date(2023, 12, 1), date(2024, 12, 2))
        self.assertTrue(result["ok"])
        self.assertAlmostEqual(result["return"], 0.5)

    def test_window_return_rejects_a_close_far_from_the_end_date(self):
        points = [["2023-12-01", 100.0], ["2024-11-01", 150.0]]
        result = window_return(points, date(2023, 12, 1), date(2024, 12, 2))
        self.assertFalse(result["ok"])
        self.assertIn("too far", result["error"])

    def test_relative_strength_compares_the_stock_with_the_nifty(self):
        stock = series(date(2021, 12, 25), 1100, 100.0, 0.1)
        nifty = series(date(2021, 12, 25), 1100, 100.0, 0.02)
        result = relative_strength(stock, nifty, date(2024, 12, 25), years=3)
        self.assertGreater(result["stock_return"], result["nifty_return"])
        self.assertEqual(result["end_date"], "2024-12-25")

    def test_forward_return_stays_missing_until_the_holding_period_ends(self):
        points = series(date(2024, 12, 2), 40, 100.0, 1.0)
        result = forward_return(points, date(2024, 12, 2), 1)
        self.assertFalse(result["ok"])
        self.assertTrue(result.get("error"))

    def test_forward_return_measures_a_finished_holding_period(self):
        points = [
            ["2024-12-02", 100.0],
            ["2025-12-02", 120.0],
        ]
        result = forward_return(points, date(2024, 12, 2), 1)
        self.assertTrue(result["ok"])
        self.assertAlmostEqual(result["return"], 0.2)


if __name__ == "__main__":
    unittest.main()

import unittest

from multibagger.fetch import _use_newer_npa


class NpaSourceTests(unittest.TestCase):
    def test_newer_standalone_npa_replaces_a_stale_consolidated_series(self):
        parsed = {
            "gross_npa": {"2024-09-30": 2.13},
            "net_npa": {"2024-09-30": 0.52},
            "npa_basis": "consolidated",
            "has_npa_row": True,
        }
        standalone = {
            "gross_npa": {"2026-06-30": 1.50, "2026-09-30": 1.40},
            "net_npa": {"2026-06-30": 0.40, "2026-09-30": 0.36},
        }
        _use_newer_npa(parsed, standalone)
        self.assertEqual(parsed["net_npa"]["2026-09-30"], 0.36)
        self.assertNotIn("2024-09-30", parsed["net_npa"])
        self.assertEqual(parsed["npa_basis"], "standalone")

    def test_older_standalone_npa_does_not_replace_the_chosen_series(self):
        parsed = {
            "gross_npa": {"2026-09-30": 1.11},
            "net_npa": {"2026-09-30": 0.37},
            "npa_basis": "consolidated",
            "has_npa_row": True,
        }
        standalone = {
            "gross_npa": {"2024-03-31": 2.0},
            "net_npa": {"2024-03-31": 0.8},
        }
        _use_newer_npa(parsed, standalone)
        self.assertEqual(parsed["net_npa"], {"2026-09-30": 0.37})
        self.assertEqual(parsed["npa_basis"], "consolidated")

    def test_blank_chosen_npa_takes_the_standalone_series(self):
        parsed = {
            "gross_npa": {},
            "net_npa": {},
            "npa_basis": "consolidated",
            "has_npa_row": False,
        }
        standalone = {
            "gross_npa": {"2026-09-30": 1.11},
            "net_npa": {"2026-09-30": 0.37},
        }
        _use_newer_npa(parsed, standalone)
        self.assertEqual(parsed["net_npa"]["2026-09-30"], 0.37)
        self.assertTrue(parsed["has_npa_row"])


if __name__ == "__main__":
    unittest.main()

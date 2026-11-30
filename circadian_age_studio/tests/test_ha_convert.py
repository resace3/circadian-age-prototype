"""Cumulative-counter -> interval conversion (HA sensor history)."""
import datetime as dt
import os
import sys
import unittest
from zoneinfo import ZoneInfo

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_here, "..", "app") if os.path.isdir(os.path.join(_here, "..", "app")) else os.path.join(_here, ".."))
import ha  # noqa: E402

TZ = ZoneInfo("America/New_York")


def t(y, m, d, H, M):
    return dt.datetime(y, m, d, H, M, tzinfo=TZ).timestamp()


class TestConvert(unittest.TestCase):
    def test_reset_and_totals(self):
        rows = [(t(2026, 11, 20, 8, 0), "500"), (t(2026, 11, 20, 8, 15), "900"),
                (t(2026, 11, 20, 23, 45), "12000"),
                (t(2026, 11, 21, 0, 3), "0"), (t(2026, 11, 21, 7, 0), "300")]
        iv, daily = ha.convert_cumulative(rows, TZ)
        self.assertEqual(daily["2026-11-20"]["total"], 12000)
        self.assertEqual(daily["2026-11-21"]["total"], 300)
        self.assertEqual(sum(i["steps"] for i in iv if i["date"] == "2026-11-20"), 12000)
        self.assertEqual(sum(i["steps"] for i in iv if i["date"] == "2026-11-21"), 300)
        self.assertIn("since_midnight", iv[0]["flags"])
        self.assertIn("reset", iv[3]["flags"])

    def test_late_row_after_midnight_belongs_to_previous_day(self):
        rows = [(t(2026, 11, 20, 23, 50), "10000"), (t(2026, 11, 21, 0, 4), "10050"),
                (t(2026, 11, 21, 0, 19), "0"), (t(2026, 11, 21, 9, 0), "2000")]
        iv, daily = ha.convert_cumulative(rows, TZ)
        self.assertEqual(daily["2026-11-20"]["total"], 10050)
        self.assertEqual(daily["2026-11-21"]["total"], 2000)
        self.assertIn("late_previous_day", iv[1]["flags"])

    def test_unavailable_is_gap_not_zero(self):
        rows = [(t(2026, 11, 20, 8, 0), "1000"), (t(2026, 11, 20, 9, 0), "unavailable"),
                (t(2026, 11, 20, 10, 0), "1500")]
        iv, daily = ha.convert_cumulative(rows, TZ)
        self.assertEqual(daily["2026-11-20"]["total"], 1500)
        self.assertEqual(iv[1]["steps"], 500)
        self.assertIn("gap", iv[1]["flags"])
        self.assertIn("long", iv[1]["flags"])  # 120 min interval

    def test_same_day_decrease_is_revision_not_negative(self):
        rows = [(t(2026, 11, 20, 8, 0), "1000"), (t(2026, 11, 20, 8, 15), "990"),
                (t(2026, 11, 20, 8, 30), "1200")]
        iv, daily = ha.convert_cumulative(rows, TZ)
        self.assertTrue(all(i["steps"] >= 0 for i in iv))
        self.assertIn("decrease", iv[1]["flags"])
        self.assertEqual(daily["2026-11-20"]["total"], 1200)

    def test_missed_reset_when_ha_was_down_over_midnight(self):
        rows = [(t(2026, 11, 20, 22, 0), "8000"), (t(2026, 11, 21, 11, 0), "9000")]
        iv, daily = ha.convert_cumulative(rows, TZ)
        self.assertEqual(daily["2026-11-20"]["total"], 8000)
        self.assertEqual(daily["2026-11-21"]["total"], 9000)
        self.assertIn("missed_reset", iv[1]["flags"])
        # interval starts at local midnight, not at the previous day's row
        self.assertAlmostEqual(iv[1]["start"], t(2026, 11, 21, 0, 0))

    def test_dst_fall_back_day_is_25_hours(self):
        a = t(2026, 11, 1, 0, 0)
        rows = [(a + 3600 * 24.5, "4000")]   # 23:30 local on the 25-h day
        iv, daily = ha.convert_cumulative(rows, TZ)
        self.assertEqual(list(daily), ["2026-11-01"])
        self.assertAlmostEqual((iv[0]["end"] - iv[0]["start"]) / 3600, 24.5)


if __name__ == "__main__":
    unittest.main()

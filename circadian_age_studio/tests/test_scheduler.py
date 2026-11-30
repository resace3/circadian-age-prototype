"""Daily update scheduling: the update-hour slot must actually fire."""
import datetime as dt
import os
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

_here = os.path.dirname(os.path.abspath(__file__))
_app = os.path.join(_here, "..", "app") if os.path.isdir(os.path.join(_here, "..", "app")) else os.path.join(_here, "..")
sys.path.insert(0, _app)
os.environ.setdefault("CAS_DATA", tempfile.mkdtemp())
import ingest  # noqa: E402

TZ = ZoneInfo("Europe/Berlin")
S = {"update_hour": 4, "update_interval_hours": 24}


def at(d, h, m=0):
    return dt.datetime(2026, 1, d, h, m, tzinfo=TZ)


class TestNextDue(unittest.TestCase):
    def test_slot_fires_when_it_arrives(self):
        last = at(1, 4, 2).timestamp()               # yesterday's run
        now = at(2, 4, 0)                            # today's slot has just arrived
        self.assertLessEqual(ingest.next_due(S, TZ, last, now), now.timestamp())

    def test_before_slot_waits_for_it(self):
        last = at(1, 4, 2).timestamp()
        self.assertEqual(ingest.next_due(S, TZ, last, at(2, 3, 30)), at(2, 4).timestamp())

    def test_after_successful_run_waits_for_tomorrow(self):
        last = at(2, 4, 2).timestamp()
        self.assertEqual(ingest.next_due(S, TZ, last, at(2, 9)), at(3, 4).timestamp())

    def test_missed_slot_runs_on_start(self):
        last = at(1, 4, 2).timestamp()               # add-on was stopped over today's 04:00
        now = at(2, 11)
        self.assertLessEqual(ingest.next_due(S, TZ, last, now), now.timestamp())

    def test_manual_refresh_after_slot_counts(self):
        last = at(2, 10).timestamp()
        self.assertEqual(ingest.next_due(S, TZ, last, at(2, 23)), at(3, 4).timestamp())

    def test_hourly_interval(self):
        s = {"update_hour": 4, "update_interval_hours": 6}
        self.assertEqual(ingest.next_due(s, TZ, 1000.0, at(2, 9)), 1000.0 + 6 * 3600)


if __name__ == "__main__":
    unittest.main()

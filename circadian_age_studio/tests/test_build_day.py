"""Minute rows -> day epochs: non-wear is missing, device local time is used."""
import datetime as dt
import os
import sys
import tempfile
import unittest
from zoneinfo import ZoneInfo

import numpy as np

_here = os.path.dirname(os.path.abspath(__file__))
_app = os.path.join(_here, "..", "app") if os.path.isdir(os.path.join(_here, "..", "app")) else os.path.join(_here, "..")
sys.path.insert(0, _app)
os.environ["CAS_DATA"] = tempfile.mkdtemp()
import store  # noqa: E402
import ingest  # noqa: E402

NY = ZoneInfo("America/New_York")


def load(date):
    r = store.query("SELECT e10, wear_min, steps, valid, reason, tz FROM day_epochs WHERE date=?", (date,))[0]
    return np.frombuffer(r[0], np.float32), r[1], r[2], r[3], r[4], r[5]


class TestBuildDay(unittest.TestCase):
    def setUp(self):
        store.execute("DELETE FROM minutes")
        store.execute("DELETE FROM day_epochs")
        self.s = store.load_settings()

    def _insert(self, start_utc, n, steps, off, hr=1):
        t0 = int(start_utc.timestamp())
        store.executemany("INSERT OR REPLACE INTO minutes(ts, steps, hr, hr_avg, off) VALUES (?,?,?,?,?)",
                          [(t0 + 60 * i, steps, hr, 60.0, off) for i in range(n)])

    def test_nonwear_is_missing_and_valid_rule(self):
        d = dt.date(2026, 10, 7)
        start = dt.datetime(2026, 10, 7, 0, 0, tzinfo=NY)
        self._insert(start, 12 * 60, 5.0, -14400)                 # 00:00-12:00 worn, 5 steps/min
        e10, wear, steps, valid, reason, tz = load_after(d, self.s)
        self.assertEqual(wear, 720)
        self.assertTrue(valid, reason)
        self.assertAlmostEqual(float(e10[0]), 50.0)               # 10 min x 5
        self.assertTrue(np.isnan(e10[100]))                       # 16:40 unobserved -> NaN, not 0

    def test_too_little_wear_is_invalid(self):
        d = dt.date(2026, 10, 8)
        self._insert(dt.datetime(2026, 10, 8, 8, 0, tzinfo=NY), 300, 3.0, -14400)
        *_, valid, reason, _ = load_after(d, self.s)
        self.assertFalse(valid)
        self.assertIn("wear 300", reason)

    def test_device_local_time_while_travelling(self):
        # Steps at 07:00-08:00 Pacific (UTC-7) = 10:00-11:00 New York.
        d = dt.date(2026, 10, 9)
        pac = dt.timezone(dt.timedelta(hours=-7))
        self._insert(dt.datetime(2026, 10, 9, 0, 0, tzinfo=pac), 24 * 60, 0.0, -25200)
        self._insert(dt.datetime(2026, 10, 9, 7, 0, tzinfo=pac), 60, 10.0, -25200)
        e10, wear, *_ , tz = load_after(d, self.s)
        self.assertEqual(wear, 1440)
        self.assertAlmostEqual(float(e10[42]), 100.0)              # 07:00 device time
        self.assertAlmostEqual(float(e10[60]), 0.0)                # 10:00 is quiet in device time
        self.assertIn("UTC-07:00", tz)
        s2 = dict(self.s, clock_time="timezone")
        ingest.build_day(d, NY, s2)
        e10_ny = load(d.isoformat())[0]
        self.assertAlmostEqual(float(e10_ny[60]), 100.0)          # fixed NY zone shifts it to 10:00


def load_after(d, s):
    ingest.build_day(d, NY, s)
    return load(d.isoformat())


if __name__ == "__main__":
    unittest.main()

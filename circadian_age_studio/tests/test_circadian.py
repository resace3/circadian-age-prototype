"""Synthetic-pattern validation of the CRAR and fPCA implementations.

Every expected value below is derived analytically, not from the code.
Run:  python -m unittest discover -s tests   (from the add-on root)
"""
import datetime as dt
import math
import os
import sys
import unittest

import numpy as np

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_here, "..", "app") if os.path.isdir(os.path.join(_here, "..", "app")) else os.path.join(_here, ".."))
import circadian as C  # noqa: E402
import fpca as F  # noqa: E402

E = 10            # epoch minutes
P = 144           # epochs per day


def square_days(n=28, on=8, off=18, level=100.0):
    t = np.arange(P) * E / 60.0
    day = np.where((t >= on) & (t < off), level, 0.0)
    return np.tile(day, (n, 1))


class TestCosinor(unittest.TestCase):
    def test_pure_cosine_recovered_exactly(self):
        t = (np.arange(P) + 0.5) * E / 60
        M, A, phi = 50.0, 30.0, 14.25
        day = M + A * np.cos(2 * np.pi * (t - phi) / 24)
        fit = C.cosinor(np.tile(day, (10, 1)), E)
        self.assertAlmostEqual(fit.mesor, M, places=8)
        self.assertAlmostEqual(fit.amplitude, A, places=8)
        self.assertAlmostEqual(fit.acrophase, phi, places=8)
        self.assertAlmostEqual(fit.r2, 1.0, places=10)

    def test_acrophase_wraps_midnight(self):
        t = (np.arange(P) + 0.5) * E / 60
        day = 20 + 10 * np.cos(2 * np.pi * (t - 23.5) / 24)
        self.assertAlmostEqual(C.cosinor(day[None, :], E).acrophase, 23.5, places=8)

    def test_square_wave(self):
        fit = C.cosinor(square_days(), E)
        self.assertAlmostEqual(fit.mesor, 100 * 10 / 24, places=6)   # balanced design
        self.assertAlmostEqual(fit.acrophase, 13.0, places=6)         # centre of 08-18
        # continuous first-harmonic amplitude (2A/pi) sin(pi*w/24), w = 10 h
        self.assertAlmostEqual(fit.amplitude, 200 / math.pi * math.sin(math.pi * 10 / 24), delta=0.3)

    def test_missing_epochs_are_not_zero(self):
        X = square_days(5)
        X2 = X.copy()
        X2[:, 60:70] = np.nan          # unobserved 10:00-11:40 -> must not lower MESOR like zeros would
        X3 = X.copy()
        X3[:, 60:70] = 0.0
        self.assertGreater(C.cosinor(X2, E).mesor, C.cosinor(X3, E).mesor)


class TestNonParametric(unittest.TestCase):
    def test_square_wave_m10_l5_ra_is_iv(self):
        X = square_days(28)
        dates = [dt.date(2026, 1, 1) + dt.timedelta(days=i) for i in range(28)]
        m = C.compute_metrics(X, E, C.consecutive_flags(dates))
        self.assertAlmostEqual(m["m10"], 100.0)
        self.assertAlmostEqual(m["m10_start"], 8.0)
        self.assertAlmostEqual(m["l5"], 0.0)
        self.assertAlmostEqual(m["ra"], 1.0)
        self.assertAlmostEqual(m["is_"], 1.0)
        # IV: 2 transitions of 100 per day; pairs = 143 per day + 27 midnight pairs
        n_pairs = 143 * 28 + 27
        msd = (2 * 28 * 100 ** 2) / n_pairs
        p = 10 / 24
        var = 100 ** 2 * p * (1 - p)
        self.assertAlmostEqual(m["iv"], msd / var, places=10)
        s5 = m["l5_start"]  # any 5 h window inside the 18:00-08:00 zero stretch is a valid L5
        self.assertTrue(s5 >= 18.0 or s5 <= 3.0, s5)

    def test_l5_window_crossing_midnight(self):
        t = np.arange(P) * E / 60
        day = np.full(P, 50.0)
        day[(t >= 23) | (t < 4)] = 1.0     # quietest 5 h = 23:00-04:00
        prof, _ = C.mean_profile(day[None, :])
        _, _, L5, s5 = C.m10_l5(prof, E)
        self.assertAlmostEqual(L5, 1.0)
        self.assertAlmostEqual(s5, 23.0)

    def test_white_noise_is_near_0_iv_near_2(self):
        rng = np.random.default_rng(1)
        X = rng.normal(100, 10, (200, P))
        self.assertLess(C.interdaily_stability(X), 0.02)
        self.assertAlmostEqual(C.intradaily_variability(X), 2.0, delta=0.05)

    def test_profile_with_unobserved_epoch_gives_nan_not_estimate(self):
        X = square_days(4)
        X[:, 0] = np.nan
        prof, _ = C.mean_profile(X)
        self.assertTrue(math.isnan(C.m10_l5(prof, E)[0]))

    def test_bootstrap_ci_contains_estimate(self):
        rng = np.random.default_rng(7)
        base = square_days(1)[0] * 0.5 + 5
        X = np.clip(base + rng.normal(0, 25, (30, P)), 0, None)
        X[rng.random(X.shape) < 0.3] = 0.0
        m = C.compute_metrics(X, E)
        ci = C.bootstrap_blocks([X], E, B=200, seed=1)
        for k in ("mesor", "amplitude", "m10", "is_", "iv", "ra"):
            self.assertLessEqual(ci[k][0], m[k], k)
            self.assertGreaterEqual(ci[k][1], m[k], k)

    def test_circular_mean(self):
        self.assertAlmostEqual(C.circular_mean_hours([23.0, 1.0]) % 24, 0.0, places=8)
        self.assertAlmostEqual(C.clock_diff_hours(1.0, 23.0), 2.0)


class TestFPCA(unittest.TestCase):
    def test_recovers_two_planted_components(self):
        t = F.grid(5)
        B = F.fourier_basis(t, 9)
        # orthonormality on the sampled grid (dt = 5 min)
        G = B.T @ B * (5 / 60)
        np.testing.assert_allclose(G, np.eye(9), atol=1e-10)
        xi1 = B[:, 2] * 1.0                          # cos(wt) direction
        xi2 = B[:, 3] * 1.0                          # sin(2wt) direction
        rng = np.random.default_rng(3)
        a = rng.normal(0, 2, 400)
        a -= a.mean()
        b = rng.normal(0, 1, 400)
        b -= b.mean()
        b -= a * (a @ b) / (a @ a)        # exactly uncorrelated in-sample
        b *= 1 / np.std(b, ddof=1)
        a *= 2 / np.std(a, ddof=1)
        mean = 30 + 0 * t
        X = mean + np.outer(a, xi1) + np.outer(b, xi2)
        coefs, keep, B2 = F.smooth_days(X, 9)
        res = F.fpca(coefs[keep], B2, 4)
        ev = res["explained"]
        self.assertAlmostEqual(ev[0] / (ev[0] + ev[1]), 0.8, delta=0.04)
        self.assertAlmostEqual(ev[2], 0.0, places=8)
        cos1 = abs(np.dot(res["eigenfunctions"][0], xi1)) / (np.linalg.norm(res["eigenfunctions"][0]) * np.linalg.norm(xi1))
        self.assertGreater(cos1, 0.999)
        self.assertAlmostEqual(np.var(res["scores"][:, 0], ddof=1), np.var(a, ddof=1), delta=1e-6)

    def test_low_coverage_day_skipped(self):
        X = np.ones((3, 288))
        X[1, :100] = np.nan
        _, keep, _ = F.smooth_days(X, 9, 0.9)
        self.assertEqual(keep.tolist(), [True, False, True])


if __name__ == "__main__":
    unittest.main()

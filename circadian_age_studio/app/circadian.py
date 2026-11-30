"""Circadian rest-activity rhythm (CRAR) metrics.

Implements the parametric (cosinor) and non-parametric (M10, L5, RA, IS, IV,
M10/L5 start times) metrics used by Shim & Onnela, Nat Commun 2026
(doi:10.1038/s41467-026-76147-6), Methods "Assessment of circadian
rest-activity rhythms and functional principal components".

All functions take an epoch matrix ``X`` of shape (days, epochs_per_day) in
local clock time.  ``NaN`` means "not observed" (non-wear / no data) and is
never treated as zero activity.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

METRICS = [
    "mesor", "amplitude", "acrophase", "m10", "l5", "ra", "is_", "iv",
    "m10_start", "l5_start",
]
CLOCK_METRICS = {"acrophase", "m10_start", "l5_start"}
NORMAL_CI_METRICS = {"is_"}


# --------------------------------------------------------------------------- helpers
def circular_mean_hours(values) -> float:
    v = np.asarray([x for x in values if x is not None and np.isfinite(x)], float)
    if v.size == 0:
        return float("nan")
    a = v / 24.0 * 2 * np.pi
    m = math.atan2(np.sin(a).mean(), np.cos(a).mean())
    return float((m / (2 * np.pi) * 24.0) % 24.0)


def circular_sd_hours(values) -> float:
    v = np.asarray([x for x in values if x is not None and np.isfinite(x)], float)
    if v.size < 2:
        return float("nan")
    a = v / 24.0 * 2 * np.pi
    r = math.hypot(np.sin(a).mean(), np.cos(a).mean())
    r = min(max(r, 1e-12), 1.0)
    return float(math.sqrt(-2 * math.log(r)) / (2 * np.pi) * 24.0)


def clock_diff_hours(a: float, b: float) -> float:
    """Signed smallest difference a-b on the 24 h circle, in (-12, 12]."""
    d = (a - b) % 24.0
    return d - 24.0 if d > 12.0 else d


# --------------------------------------------------------------------------- cosinor
@dataclass
class CosinorFit:
    mesor: float
    amplitude: float
    acrophase: float  # clock hour of the fitted peak, [0, 24)
    r2: float
    n: int
    beta: float
    gamma: float


def cosinor(X: np.ndarray, epoch_minutes: int, period_h: float = 24.0) -> CosinorFit:
    """Single-component cosinor with a fixed 24 h period, ordinary least squares.

    y(t) = M + b*cos(wt) + g*sin(wt); amplitude = sqrt(b^2+g^2);
    acrophase = atan2(g, b)/w (time of the fitted maximum).
    With a fixed period the model is linear in (M, b, g), so the closed-form
    least-squares solution is exactly the fixed point an iterative
    least-squares procedure converges to (the paper's description).
    t is the epoch midpoint in clock hours; only observed epochs enter.
    """
    X = np.asarray(X, float)
    P = X.shape[1]
    t = (np.arange(P) + 0.5) * epoch_minutes / 60.0
    T = np.broadcast_to(t, X.shape)
    m = np.isfinite(X)
    y = X[m]
    tt = T[m]
    n = int(y.size)
    if n < 6:
        return CosinorFit(*(float("nan"),) * 4, n, float("nan"), float("nan"))
    w = 2 * np.pi / period_h
    A = np.column_stack([np.ones(n), np.cos(w * tt), np.sin(w * tt)])
    coef, *_ = np.linalg.lstsq(A, y, rcond=None)
    M, b, g = coef
    amp = float(math.hypot(b, g))
    acro = float((math.atan2(g, b) / w) % period_h)
    resid = y - A @ coef
    ss_tot = float(((y - y.mean()) ** 2).sum())
    r2 = float(1 - (resid ** 2).sum() / ss_tot) if ss_tot > 0 else float("nan")
    return CosinorFit(float(M), amp, acro, r2, n, float(b), float(g))


def cosinor_curve(fit: CosinorFit, epoch_minutes: int, period_h: float = 24.0):
    P = int(round(period_h * 60 / epoch_minutes))
    t = (np.arange(P) + 0.5) * epoch_minutes / 60.0
    w = 2 * np.pi / period_h
    return t, fit.mesor + fit.beta * np.cos(w * t) + fit.gamma * np.sin(w * t)


# --------------------------------------------------------------------------- non-parametric
def mean_profile(X: np.ndarray, min_day_fraction: float = 0.5):
    """Average 24 h profile.  Returns (profile, n_days_per_epoch).

    An epoch whose clock time was observed on fewer than ``min_day_fraction``
    of the days is set to NaN rather than estimated from too few days.
    """
    X = np.asarray(X, float)
    cnt = np.isfinite(X).sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        prof = np.nansum(X, axis=0) / cnt
    need = max(1, math.ceil(min_day_fraction * X.shape[0]))
    prof = np.where(cnt >= need, prof, np.nan)
    return prof, cnt


def m10_l5(profile: np.ndarray, epoch_minutes: int):
    """M10 / L5 on the average 24 h profile with circular (midnight-wrapping)
    moving windows.  Start times are clock hours in [0, 24).

    Returns NaNs if any epoch of the profile is missing (a window could
    otherwise silently skip unobserved time).
    """
    p = np.asarray(profile, float)
    P = p.size
    if not np.all(np.isfinite(p)):
        return (float("nan"),) * 4
    w10 = int(round(600 / epoch_minutes))
    w5 = int(round(300 / epoch_minutes))
    ext = np.concatenate([p, p])
    cs = np.concatenate([[0.0], np.cumsum(ext)])
    means10 = (cs[w10:w10 + P] - cs[:P]) / w10
    means5 = (cs[w5:w5 + P] - cs[:P]) / w5
    i10 = int(np.argmax(means10))
    i5 = int(np.argmin(means5))
    h = epoch_minutes / 60.0
    return float(means10[i10]), float(i10 * h), float(means5[i5]), float(i5 * h)


def interdaily_stability(X: np.ndarray) -> float:
    """IS = n * sum_h (xbar_h - xbar)^2 / (p * sum_i (x_i - xbar)^2)
    (Witting et al. 1990; van Someren et al. 1999).  Missing epochs excluded."""
    X = np.asarray(X, float)
    m = np.isfinite(X)
    n = int(m.sum())
    if n < 2 or X.shape[0] < 2:
        return float("nan")
    xbar = X[m].mean()
    cnt = m.sum(axis=0)
    with np.errstate(invalid="ignore", divide="ignore"):
        colmean = np.nansum(X, axis=0) / cnt
    ok = cnt > 0
    p = int(ok.sum())
    num = n * ((colmean[ok] - xbar) ** 2).sum()
    den = p * ((X[m] - xbar) ** 2).sum()
    return float(num / den) if den > 0 else float("nan")


def intradaily_variability(X: np.ndarray, consecutive: np.ndarray | None = None) -> float:
    """IV = [n * sum_i (x_i - x_{i-1})^2] / [(n-1) * sum_i (x_i - xbar)^2].

    Implemented as (mean squared successive difference)/(variance) over the
    available pairs.  Successive pairs are taken within each day and across
    midnight only when the next row is the next calendar day
    (``consecutive[i]`` True means row i+1 directly follows row i).
    """
    X = np.asarray(X, float)
    m = np.isfinite(X)
    n = int(m.sum())
    if n < 3:
        return float("nan")
    xbar = X[m].mean()
    var = ((X[m] - xbar) ** 2).sum() / n
    if var <= 0:
        return float("nan")
    d = np.diff(X, axis=1).ravel()
    parts = [d[np.isfinite(d)]]
    if consecutive is not None and X.shape[0] > 1:
        c = np.asarray(consecutive, bool)[: X.shape[0] - 1]
        cross = X[1:, 0] - X[:-1, -1]
        cross = cross[c & np.isfinite(cross)]
        parts.append(cross)
    dd = np.concatenate(parts)
    if dd.size < 2:
        return float("nan")
    return float((dd ** 2).mean() / var)


def consecutive_flags(dates) -> np.ndarray:
    """True where dates[i+1] is the calendar day after dates[i]."""
    import datetime as _dt
    out = []
    for a, b in zip(dates[:-1], dates[1:]):
        out.append((b - a) == _dt.timedelta(days=1))
    return np.asarray(out, bool)


def compute_metrics(X: np.ndarray, epoch_minutes: int = 10, consecutive=None,
                    profile_min_day_fraction: float = 0.5) -> dict:
    """All ten CRAR metrics for one block of valid days."""
    X = np.asarray(X, float)
    out = {k: float("nan") for k in METRICS}
    out["n_days"] = int(X.shape[0])
    if X.shape[0] == 0:
        return out
    fit = cosinor(X, epoch_minutes)
    out.update(mesor=fit.mesor, amplitude=fit.amplitude, acrophase=fit.acrophase,
               cosinor_r2=fit.r2)
    prof, _ = mean_profile(X, profile_min_day_fraction)
    M10, s10, L5, s5 = m10_l5(prof, epoch_minutes)
    out.update(m10=M10, m10_start=s10, l5=L5, l5_start=s5)
    out["ra"] = float((M10 - L5) / (M10 + L5)) if np.isfinite(M10) and (M10 + L5) > 0 else float("nan")
    out["is_"] = interdaily_stability(X)
    out["iv"] = intradaily_variability(X, consecutive)
    return out


def aggregate_blocks(block_metrics: list[dict]) -> dict:
    """Average block (monthly) estimates; circular mean for clock metrics."""
    out = {}
    for k in METRICS:
        vals = [b[k] for b in block_metrics if np.isfinite(b.get(k, np.nan))]
        if not vals:
            out[k] = float("nan")
        elif k in CLOCK_METRICS:
            out[k] = circular_mean_hours(vals)
        else:
            out[k] = float(np.mean(vals))
    return out


def block_spread(block_metrics: list[dict]) -> dict:
    out = {}
    for k in METRICS:
        vals = [b[k] for b in block_metrics if np.isfinite(b.get(k, np.nan))]
        if len(vals) < 2:
            out[k] = float("nan")
        elif k in CLOCK_METRICS:
            out[k] = circular_sd_hours(vals)
        else:
            out[k] = float(np.std(vals, ddof=1))
    return out


def bootstrap_blocks(blocks: list[np.ndarray], epoch_minutes: int, B: int = 200,
                     seed: int = 0, profile_min_day_fraction: float = 0.5) -> dict:
    """Day-level nonparametric bootstrap.  Days are resampled with
    replacement within each block; the aggregate is recomputed per replicate.
    Returns {metric: (lo, hi)} 95 % percentile intervals.

    Resampled days are treated as non-consecutive, so IV replicates use
    within-day successive differences only.
    """
    rng = np.random.default_rng(seed)
    point = aggregate_blocks([compute_metrics(X, epoch_minutes, None, profile_min_day_fraction) for X in blocks])
    reps = {k: [] for k in METRICS}
    for _ in range(B):
        bm = []
        for X in blocks:
            idx = rng.integers(0, X.shape[0], X.shape[0])
            bm.append(compute_metrics(X[idx], epoch_minutes, None, profile_min_day_fraction))
        agg = aggregate_blocks(bm)
        for k in METRICS:
            reps[k].append(agg[k])
    ci = {}
    for k in METRICS:
        v = np.asarray([x for x in reps[k] if np.isfinite(x)])
        if v.size < max(20, B // 4):
            ci[k] = (float("nan"), float("nan"))
        elif k in NORMAL_CI_METRICS:
            # Resampling days with replacement duplicates days, which inflates IS
            # (IS has a finite-sample bias ~ (1-IS)/n_days), so percentile limits can
            # exclude the estimate.  Use estimate +/- 1.96 * bootstrap SE instead.
            se = float(np.std(v, ddof=1))
            ci[k] = (float(point[k] - 1.96 * se), float(point[k] + 1.96 * se))
        elif k in CLOCK_METRICS:
            # centre on the circular mean, take percentiles of signed offsets
            c = circular_mean_hours(v)
            off = np.array([clock_diff_hours(x, c) for x in v])
            lo, hi = np.percentile(off, [2.5, 97.5])
            ci[k] = (float((c + lo) % 24), float((c + hi) % 24))
        else:
            lo, hi = np.percentile(v, [2.5, 97.5])
            ci[k] = (float(lo), float(hi))
    return ci

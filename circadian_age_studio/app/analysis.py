"""Turns stored day-epoch matrices into biomarker estimates, trends, FPCA and
data-quality summaries.  Results are cached in SQLite (results table)."""
from __future__ import annotations

import datetime as dt
import json
import math
import statistics
import threading
import time
from collections import OrderedDict

import numpy as np
from scipy import stats

import circadian as C
import fpca as F
import research
import store
from store import log

E10, E5 = 10, 5
_cache = {"version": None, "days": None}
_lru: "OrderedDict[tuple, dict]" = OrderedDict()
_lock = threading.RLock()


# --------------------------------------------------------------------------- utils
def clean(o):
    """JSON-safe: NaN/inf -> None, numpy -> python."""
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, np.ndarray):
        return clean(o.tolist())
    if isinstance(o, (np.floating, float)):
        f = float(o)
        return f if math.isfinite(f) else None
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, (dt.date, dt.datetime)):
        return o.isoformat()
    return o


def data_version():
    r = store.query("SELECT COUNT(*), COALESCE(MAX(built_at),0) FROM day_epochs")[0]
    return f"{r[0]}:{r[1]:.0f}:{json.dumps(store.load_settings(), sort_keys=True)}"


class Days:
    def __init__(self):
        rows = store.query("SELECT date,e10,e5,wear_min,steps,n_minutes,valid,reason,source FROM day_epochs ORDER BY date")
        self.dates = [dt.date.fromisoformat(r[0]) for r in rows]
        n = len(rows)
        self.e10 = np.full((n, 144), np.nan)
        self.e5 = np.full((n, 288), np.nan)
        for i, r in enumerate(rows):
            self.e10[i] = np.frombuffer(r[1], np.float32)
            self.e5[i] = np.frombuffer(r[2], np.float32)
        self.wear = np.array([r[3] if r[3] is not None else np.nan for r in rows], float)
        self.steps = np.array([r[4] for r in rows], float)
        self.n_minutes = np.array([r[5] for r in rows], int) if n else np.zeros(0, int)
        self.valid = np.array([bool(r[6]) for r in rows], bool)
        self.reason = [r[7] for r in rows]
        self.source = [r[8] for r in rows]
        self.index = {d: i for i, d in enumerate(self.dates)}

    def idx(self, start, end, valid_only=True):
        return [i for i, d in enumerate(self.dates) if start <= d <= end and (self.valid[i] or not valid_only)]


def days() -> Days:
    with _lock:
        v = data_version()
        if _cache["version"] != v:
            _cache["days"] = Days()
            _cache["version"] = v
            _lru.clear()
        return _cache["days"]


def S():
    return store.load_settings()


# --------------------------------------------------------------------------- windows
def window(D: Days, start: dt.date, end: dt.date, s: dict, B: int | None = None) -> dict:
    """Biomarkers for [start, end].

    <= block_days: one block computed directly.  Longer windows follow the
    paper's 'aggregated monthly, then averaged' scheme: consecutive
    block_days blocks ending at ``end`` are estimated separately and averaged
    (circular mean for clock times).  Blocks with too few valid days are
    excluded; the window is reported as insufficient if fewer than
    min_block_fraction of blocks qualify.
    """
    B = s["bootstrap_reps"] if B is None else B
    L = (end - start).days + 1
    bd = int(s["block_days"])
    frac = float(s["min_valid_day_fraction"])
    if L <= bd:
        spans = [(start, end)]
    else:
        spans, b_end = [], end
        while (b_end - start).days + 1 >= bd:
            spans.append((b_end - dt.timedelta(days=bd - 1), b_end))
            b_end -= dt.timedelta(days=bd)
        spans.reverse()
    blocks, mats = [], []
    for a, b in spans:
        idx = D.idx(a, b)
        blen = (b - a).days + 1
        need = max(3, math.ceil(frac * blen))
        rec = {"start": a, "end": b, "n_valid": len(idx), "need": need, "ok": len(idx) >= need}
        if rec["ok"]:
            X = D.e10[idx]
            m = C.compute_metrics(X, E10, C.consecutive_flags([D.dates[i] for i in idx]),
                                  s["profile_min_day_fraction"])
            rec["values"] = m
            mats.append(X)
        blocks.append(rec)
    okb = [b for b in blocks if b["ok"]]
    need_blocks = max(1, math.ceil(float(s["min_block_fraction"]) * len(blocks)))
    out = {"start": start, "end": end, "length": L, "method": "direct" if len(spans) == 1 else f"mean of {bd}-day blocks",
           "n_blocks": len(blocks), "n_valid_blocks": len(okb),
           "n_valid_days": len(D.idx(start, end)), "n_days_with_data": len(D.idx(start, end, False)),
           "dropped_leading_days": (L - len(spans) * bd) if len(spans) > 1 else 0,
           "blocks": [{k: v for k, v in b.items() if k != "values"} for b in blocks]}
    if len(okb) < need_blocks:
        out.update(status="insufficient",
                   reason=f"{len(okb)} of {len(blocks)} block(s) have >= {int(frac * 100)} % valid days (need {need_blocks})",
                   values={k: None for k in C.METRICS}, ci={})
        return out
    vals = C.aggregate_blocks([b["values"] for b in okb])
    vals["cosinor_r2"] = float(np.nanmean([b["values"]["cosinor_r2"] for b in okb]))
    out["values"] = vals
    out["block_values"] = [{"start": b["start"], "end": b["end"], **{k: b["values"][k] for k in C.METRICS}} for b in okb]
    out["spread"] = C.block_spread([b["values"] for b in okb]) if len(okb) > 1 else {}
    out["ci"] = C.bootstrap_blocks(mats, E10, B, seed=start.toordinal() * 1000 + L,
                                   profile_min_day_fraction=s["profile_min_day_fraction"]) if B else {}
    out["status"] = "ok"
    out["metric_status"] = {k: ("ok" if np.isfinite(vals[k]) else "not estimable (incomplete 24 h profile)") for k in C.METRICS}
    return out


def cached_window(start, end, B=None):
    s = S()
    D = days()
    key = (start, end, B, _cache["version"])
    with _lock:
        if key in _lru:
            _lru.move_to_end(key)
            return _lru[key]
    pre = store.result_get("windows") or {}
    if B is None and pre.get("version") == _cache["version"]:
        # precomputed at the last update (analysis windows + baseline)
        for w0 in list((pre.get("windows") or {}).values()) + [pre.get("baseline") or {}]:
            if w0.get("start") == start.isoformat() and w0.get("end") == end.isoformat():
                return w0
    w = window(D, start, end, s, B)
    with _lock:
        _lru[key] = w
        while len(_lru) > 48:
            _lru.popitem(last=False)
    return w


def last_valid_date(D: Days):
    v = [d for d, ok in zip(D.dates, D.valid) if ok]
    return v[-1] if v else None


def baseline_range(D: Days, s: dict):
    v = [d for d, ok in zip(D.dates, D.valid) if ok]
    if not v:
        return None, None
    a = dt.date.fromisoformat(s["baseline_start"]) if s.get("baseline_start") else v[0]
    b = dt.date.fromisoformat(s["baseline_end"]) if s.get("baseline_end") else a + dt.timedelta(days=89)
    return a, min(b, v[-1])


def profile(D: Days, start, end, epoch=E10):
    idx = D.idx(start, end)
    X = (D.e10 if epoch == E10 else D.e5)[idx]
    if not idx:
        return None
    p, cnt = C.mean_profile(X, S()["profile_min_day_fraction"])
    with np.errstate(invalid="ignore"):
        sd = np.nanstd(X, axis=0)
    return {"t": ((np.arange(X.shape[1]) + 0.5) * epoch / 60).tolist(), "mean": p, "sd": sd, "n": cnt,
            "n_days": len(idx)}


# --------------------------------------------------------------------------- series
def monthly(D: Days, s: dict, B: int):
    """Calendar-month estimates (the paper's aggregation unit)."""
    if not D.dates:
        return []
    out = []
    y, m = D.dates[0].year, D.dates[0].month
    last = D.dates[-1]
    while (y, m) <= (last.year, last.month):
        a = dt.date(y, m, 1)
        b = (dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1))
        partial = b > last
        b = min(b, last)
        idx = D.idx(a, b)
        need = max(3, math.ceil(float(s["min_valid_day_fraction"]) * ((b - a).days + 1)))
        rec = {"month": f"{y}-{m:02d}", "start": a, "end": b, "n_valid": len(idx), "need": need,
               "partial": partial, "ok": len(idx) >= need}
        if rec["ok"]:
            X = D.e10[idx]
            rec["values"] = C.compute_metrics(X, E10, C.consecutive_flags([D.dates[i] for i in idx]),
                                              s["profile_min_day_fraction"])
            rec["ci"] = C.bootstrap_blocks([X], E10, B, seed=y * 100 + m,
                                           profile_min_day_fraction=s["profile_min_day_fraction"]) if B else {}
        out.append(rec)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def rolling(D: Days, s: dict, length=30, step=7):
    if not D.dates:
        return []
    out = []
    end = D.dates[-1]
    first = D.dates[0] + dt.timedelta(days=length - 1)
    ends = []
    while end >= first:
        ends.append(end)
        end -= dt.timedelta(days=step)
    for e in reversed(ends):
        a = e - dt.timedelta(days=length - 1)
        idx = D.idx(a, e)
        need = max(3, math.ceil(float(s["min_valid_day_fraction"]) * length))
        rec = {"end": e, "n_valid": len(idx), "ok": len(idx) >= need}
        if rec["ok"]:
            rec["values"] = C.compute_metrics(D.e10[idx], E10, C.consecutive_flags([D.dates[i] for i in idx]),
                                              s["profile_min_day_fraction"])
        out.append(rec)
    return out


def daily_metrics(D: Days, s: dict):
    out = []
    for i, d in enumerate(D.dates):
        rec = {"date": d, "steps": D.steps[i], "wear_h": D.wear[i] / 60 if np.isfinite(D.wear[i]) else None,
               "valid": bool(D.valid[i]), "reason": D.reason[i], "source": D.source[i],
               "coverage10": float(np.isfinite(D.e10[i]).mean())}
        if D.valid[i]:
            x = D.e10[i:i + 1]
            fit = C.cosinor(x, E10)
            M10, s10, L5, s5 = C.m10_l5(x[0], E10)
            rec.update(mesor=fit.mesor, amplitude=fit.amplitude, acrophase=fit.acrophase,
                       m10=M10, m10_start=s10, l5=L5, l5_start=s5)
        out.append(rec)
    return out


def trend_stats(monthly_recs):
    """Theil-Sen slope per year over valid monthly values (robust; CI from scipy)."""
    res = {}
    pts = [(r["start"], r["values"]) for r in monthly_recs if r.get("ok") and not r.get("partial")]
    for k in C.METRICS:
        xs, ys = [], []
        if k in C.CLOCK_METRICS:
            vals = [v[k] for _, v in pts if np.isfinite(v[k])]
            c = C.circular_mean_hours(vals) if vals else 0
        for d0, v in pts:
            if not np.isfinite(v[k]):
                continue
            xs.append(d0.toordinal() / 365.25)
            ys.append(C.clock_diff_hours(v[k], c) if k in C.CLOCK_METRICS else v[k])
        if len(xs) >= 4:
            sl, ic, lo, hi = stats.theilslopes(ys, xs, 0.95)
            res[k] = {"slope_per_year": sl, "lo": lo, "hi": hi, "n_months": len(xs)}
        else:
            res[k] = {"slope_per_year": None, "n_months": len(xs), "reason": "needs >= 4 complete months"}
    return res


# --------------------------------------------------------------------------- FPCA
def fpca_result(D: Days, s: dict):
    idx = [i for i in range(len(D.dates)) if D.valid[i]]
    if not idx:
        return {"status": "insufficient", "reason": "no valid days"}
    coefs, keep, B = F.smooth_days(D.e5[idx], int(s["fpca_n_basis"]), float(s["fpca_min_coverage"]), E5)
    used = [idx[j] for j in range(len(idx)) if keep[j]]
    if len(used) < int(s["fpca_min_days"]):
        return {"status": "insufficient",
                "reason": f"{len(used)} valid day(s) with >= {int(s['fpca_min_coverage'] * 100)} % of 5-min epochs observed; need {s['fpca_min_days']}"}
    K = int(s["fpca_components"])
    r = F.fpca(coefs[keep], B, K)
    t = F.grid(E5)
    dm = {d["date"]: d for d in daily_metrics(D, s)}
    comps = []
    for j in range(K):
        sc = r["scores"][:, j]
        cors = {}
        for key in ("steps", "amplitude", "acrophase", "m10_start", "l5_start", "l5"):
            xs, ys = [], []
            vals = [dm[D.dates[i]].get(key) for i in used]
            if key in C.CLOCK_METRICS:
                c = C.circular_mean_hours([v for v in vals if v is not None])
            for v, y in zip(vals, sc):
                if v is None or not np.isfinite(v):
                    continue
                xs.append(C.clock_diff_hours(v, c) if key in C.CLOCK_METRICS else v)
                ys.append(y)
            if len(xs) > 10 and np.std(xs) > 0:
                cors[key] = float(stats.pearsonr(xs, ys)[0])
        desc = F.describe_component(r["eigenfunctions"][j], t)
        lam = r["eigenvalues"][j]
        top = max(cors.items(), key=lambda kv: abs(kv[1])) if cors else (None, 0)
        names = {"steps": "daily steps", "amplitude": "daily cosinor amplitude", "acrophase": "daily acrophase",
                 "m10_start": "M10 start time", "l5_start": "L5 start time", "l5": "L5"}
        parts = []
        if desc["all_same_sign"]:
            parts.append("Higher score = more activity across the whole day (an overall-level component).")
        else:
            if desc["positive"]:
                parts.append("Higher score = more activity around " + ", ".join(desc["positive"]))
            if desc["negative"]:
                parts.append(("and less around " if desc["positive"] else "Higher score = less activity around ")
                             + ", ".join(desc["negative"]))
            parts[-1] += " than on your average day."
        if top[0]:
            parts.append(f"Strongest daily correlate: {names[top[0]]} (r = {top[1]:+.2f}).")
        comps.append({
            "name": f"Personal PC{j + 1}", "explained": r["explained"][j], "eigenvalue": lam,
            "eigenfunction": r["eigenfunctions"][j], "plus": r["mean_fn"] + 2 * math.sqrt(lam) * r["eigenfunctions"][j],
            "minus": r["mean_fn"] - 2 * math.sqrt(lam) * r["eigenfunctions"][j],
            "correlations": cors, "windows": desc, "interpretation": " ".join(parts),
        })
    scores = [{"date": D.dates[i], **{f"pc{j + 1}": r["scores"][n, j] for j in range(K)}} for n, i in enumerate(used)]
    months = {}
    for sc in scores:
        months.setdefault(sc["date"].strftime("%Y-%m"), []).append(sc)
    monthly_scores = [{"month": m, "n": len(v), **{f"pc{j + 1}": float(np.mean([x[f'pc{j + 1}'] for x in v])) for j in range(K)}}
                      for m, v in sorted(months.items())]
    return {
        "status": "ok", "n_days": len(used), "n_valid_days": len(idx), "n_basis": B.shape[1],
        "grid_hours": t, "mean_fn": r["mean_fn"], "explained_all": r["explained"],
        "cumulative": np.cumsum(r["explained"]), "components": comps, "scores": scores,
        "monthly_scores": monthly_scores, "first": D.dates[used[0]], "last": D.dates[used[-1]],
        "_model": {"mean_coef": r["mean_coef"].tolist(), "eigvecs": r["eigvecs"].tolist()},
        "population_note": ("These components are estimated from your own day-to-day variation. The paper's population "
                            "fPCs come from 2,222 people's participant-year profiles; their eigenfunctions and basis "
                            "coefficients are not published (Source Data Fig. 2 gives only group mean profiles), so "
                            "population fPC scores - and the paper's fPC odds ratios - cannot be applied to you."),
    }


def fpca_day(date: dt.date):
    res = store.result_get("fpca")
    if not res or res.get("status") != "ok":
        return {"status": "unavailable"}
    D = days()
    i = D.index.get(date)
    if i is None:
        return {"status": "no data for this day"}
    s = S()
    y = D.e5[i]
    coefs, keep, B = F.smooth_days(y[None, :], int(s["fpca_n_basis"]), float(s["fpca_min_coverage"]), E5)
    out = {"status": "ok", "date": date, "observed": y, "grid_hours": F.grid(E5), "valid": bool(D.valid[i])}
    if not keep[0]:
        out["status"] = "day not used in FPCA (too many unobserved 5-min epochs)"
        return clean(out)
    m = res["_model"]
    mc, V = np.array(m["mean_coef"]), np.array(m["eigvecs"])
    score = (coefs[0] - mc) @ V
    out["smoothed"] = B @ coefs[0]
    out["scores"] = score
    out["recon"] = [F.reconstruct(mc, V, B, score, k) for k in range(1, V.shape[1] + 1)]
    return clean(out)


# --------------------------------------------------------------------------- quality
def quality(D: Days, s: dict):
    disc = store.meta_get("discovery", {}) or {}
    ha_ents = []
    for ent in [s.get("steps_entity")] + list(s.get("legacy_steps_entities", [])):
        if not ent:
            continue
        r = store.query("SELECT COUNT(*), MIN(ts), MAX(ts), SUM(value IS NULL) FROM ha_obs WHERE entity=?", (ent,))[0]
        ts = [x[0] for x in store.query("SELECT ts FROM ha_obs WHERE entity=? AND value IS NOT NULL ORDER BY ts", (ent,))]
        gaps = np.diff(ts) / 60 if len(ts) > 1 else np.array([])
        daily = store.query("SELECT date, total, n_obs, max_gap_min, flags FROM ha_daily WHERE entity=? ORDER BY date", (ent,))
        flagc = {}
        for row in daily:
            for f in json.loads(row[4]):
                flagc[f] = flagc.get(f, 0) + 1
        ha_ents.append({
            "entity": ent, "rows": r[0], "unavailable_rows": r[3] or 0,
            "first": dt.datetime.fromtimestamp(r[1], dt.timezone.utc) if r[1] else None,
            "last": dt.datetime.fromtimestamp(r[2], dt.timezone.utc) if r[2] else None,
            "days": len(daily),
            "median_interval_min": float(np.median(gaps)) if gaps.size else None,
            "p90_interval_min": float(np.percentile(gaps, 90)) if gaps.size else None,
            "kind": "cumulative daily counter (total_increasing, resets at local midnight)",
            "day_flags": flagc,
        })
    sync = store.query("SELECT ts, sync_ts FROM sync_obs ORDER BY ts")
    sync_info = None
    if sync:
        lags = [(a - b) / 60 for a, b in sync if a >= b]
        sts = sorted(set(b for _, b in sync))
        inter = np.diff(sts) / 60 if len(sts) > 1 else np.array([])
        sync_info = {"entity": s.get("sync_entity"), "n": len(sts),
                     "median_detect_lag_min": statistics.median(lags) if lags else None,
                     "median_between_syncs_min": float(np.median(inter)) if inter.size else None,
                     "p90_between_syncs_min": float(np.percentile(inter, 90)) if inter.size else None,
                     "max_between_syncs_h": float(inter.max() / 60) if inter.size else None,
                     "last_sync": dt.datetime.fromtimestamp(sts[-1], dt.timezone.utc),
                     "last_sync_age_h": (time.time() - sts[-1]) / 3600}
    api = store.query("SELECT date, fetched_at, final, n_step_pts, n_hr_min, steps_total, devices, multi_min_pts, status FROM api_days ORDER BY date")
    ha_tot = {}
    for ent in [s.get("steps_entity")] + list(s.get("legacy_steps_entities", [])):
        if ent:
            for d, tot in store.query("SELECT date, total FROM ha_daily WHERE entity=?", (ent,)):
                ha_tot.setdefault(d, {})[ent] = tot
    table = []
    for i, d in enumerate(D.dates):
        k = d.isoformat()
        table.append({"date": k, "source": D.source[i], "steps": D.steps[i],
                      "wear_h": D.wear[i] / 60 if np.isfinite(D.wear[i]) else None,
                      "coverage10": float(np.isfinite(D.e10[i]).mean()),
                      "valid": bool(D.valid[i]), "reason": D.reason[i], "ha": ha_tot.get(k, {})})
    # agreement of API daily totals with HA counters (complete days only)
    agree = []
    for row in table:
        for ent, tot in row["ha"].items():
            if row["source"] == "google_health_api" and tot and row["steps"]:
                agree.append({"date": row["date"], "entity": ent, "api": row["steps"], "ha": tot,
                              "diff_pct": 100 * (tot - row["steps"]) / row["steps"]})
    devices = {}
    for r in api:
        try:
            for k, v in json.loads(r[6]).get("devices", {}).items():
                devices[k] = devices.get(k, 0) + v
        except Exception:
            pass
    clock = {}
    for (label, n) in store.query("SELECT tz, COUNT(*) FROM day_epochs GROUP BY tz ORDER BY COUNT(*) DESC"):
        clock[label or "?"] = n
    first, last = (D.dates[0], D.dates[-1]) if D.dates else (None, None)
    span = (last - first).days + 1 if first else 0
    missing = []
    if first:
        have = set(D.dates)
        d, run = first, None
        while d <= last:
            if d not in have:
                run = run or [d, d]
                run[1] = d
            elif run:
                missing.append(run)
                run = None
            d += dt.timedelta(days=1)
    from google_health import entry_info
    return {
        "discovery": disc.get("entities", []),
        "settings_entities": {"steps": s.get("steps_entity"), "legacy": s.get("legacy_steps_entities"),
                              "sync": s.get("sync_entity")},
        "google_entry": entry_info(),
        "ha_entities": ha_ents, "sync": sync_info,
        "api": {"days_fetched": len(api), "empty_days": sum(1 for r in api if r[8] == "empty"),
                "not_final_days": sum(1 for r in api if not r[2]),
                "earliest_probe": store.meta_get("api_earliest"),
                "resolution": "1-minute step records; heart-rate rolled up to 1-minute windows (wear)",
                "devices": devices, "multi_minute_records": int(sum(r[7] or 0 for r in api))},
        "days": {"first": first, "last": last, "span": span, "with_data": len(D.dates),
                 "valid": int(D.valid.sum()), "missing_ranges": missing,
                 "mean_wear_h_valid": float(np.nanmean(D.wear[D.valid]) / 60) if D.valid.any() else None},
        "clock_time": {"mode": s.get("clock_time", "device"), "days_by_zone": clock},
        "table": table, "agreement": agree,
        "agreement_summary": {
            "n": len(agree),
            "median_abs_diff_pct": float(np.median([abs(a["diff_pct"]) for a in agree])) if agree else None,
        },
    }


# --------------------------------------------------------------------------- compose
def overview(start: dt.date, end: dt.date):
    s = S()
    D = days()
    w = cached_window(start, end)
    ba, bb = baseline_range(D, s)
    base = cached_window(ba, bb) if ba else None
    deltas = {}
    if base and base.get("status") == "ok" and w.get("status") == "ok":
        for k in C.METRICS:
            a, b = w["values"].get(k), base["values"].get(k)
            if a is None or b is None or not (np.isfinite(a) and np.isfinite(b)):
                continue
            d = C.clock_diff_hours(a, b) if k in C.CLOCK_METRICS else a - b
            sp = base.get("spread", {}).get(k)
            deltas[k] = {"delta": d, "pct": (100 * d / b) if k not in C.CLOCK_METRICS and b else None,
                         "baseline_block_sd": sp,
                         "z": d / sp if sp and np.isfinite(sp) and sp > 0 else None}
    pop = research.FIG2_PROFILE
    return clean({
        "range": {"start": start, "end": end}, "window": w, "baseline": base,
        "baseline_range": {"start": ba, "end": bb}, "deltas": deltas,
        "profile": profile(D, start, end), "baseline_profile": profile(D, ba, bb) if ba else None,
        "population_profile": {"t": [p[0] / 60 for p in pop], "steps_per_10min": [2 * p[1] for p in pop],
                               "source": "Shim & Onnela 2026, Source Data Fig. 2 (mean_all, all participants; "
                                         "5-min epoch means x2 for 10-min scale)"},
        "availability": {"days": (end - start).days + 1, "with_data": len(D.idx(start, end, False)),
                         "valid": len(D.idx(start, end))},
        "fig3_year1": research.FIG3_YEAR1,
    })


def rhythms(window_days: int, end: dt.date | None):
    s = S()
    D = days()
    end = end or last_valid_date(D)
    if not end:
        return {"status": "no data"}
    start = end - dt.timedelta(days=window_days - 1)
    w = cached_window(start, end)
    prof = profile(D, start, end)
    curve = None
    if w.get("status") == "ok":
        idx = D.idx(start, end)
        fit = C.cosinor(D.e10[idx], E10)
        t, c = C.cosinor_curve(fit, E10)
        curve = {"t": t, "y": c, "mesor": fit.mesor, "amplitude": fit.amplitude, "acrophase": fit.acrophase,
                 "r2": fit.r2, "note": "Single cosinor fit to all valid days of the window (for display)."}
    return clean({"start": start, "end": end, "window_days": window_days, "window": w, "profile": prof,
                  "cosinor": curve, "monthly": store.result_get("monthly") or [],
                  "rolling": store.result_get("rolling") or [], "trend": store.result_get("trend") or {},
                  "daily": store.result_get("daily") or []})


def heatmap(start: dt.date, end: dt.date):
    D = days()
    idx = D.idx(start, end, valid_only=False)
    return clean({"dates": [D.dates[i] for i in idx], "valid": [bool(D.valid[i]) for i in idx],
                  "z": D.e10[idx], "t": ((np.arange(144)) * 10 / 60).tolist()})


def recompute(partial: bool = False):
    t0 = time.time()
    s = S()
    D = days()
    if not D.dates:
        store.result_set("summary", {"status": "no data"})
        return
    B = 0 if partial else int(s["bootstrap_reps"])
    mon = monthly(D, s, B)
    store.result_set("monthly", clean(mon))
    store.result_set("rolling", clean(rolling(D, s)))
    store.result_set("daily", clean(daily_metrics(D, s)))
    store.result_set("trend", clean(trend_stats(mon)))
    end = last_valid_date(D)
    wins = {}
    if end:
        for L in s["analysis_windows"]:
            wins[str(L)] = clean(window(D, end - dt.timedelta(days=int(L) - 1), end, s, B))
    ba, bb = baseline_range(D, s)
    base = clean(window(D, ba, bb, s, B)) if ba else None
    store.result_set("windows", {"end": end.isoformat() if end else None, "windows": wins, "baseline": base,
                                 "version": _cache["version"]})
    try:
        f = fpca_result(D, s)
    except Exception as e:  # never let FPCA failure block the rest
        f = {"status": "error", "reason": str(e)}
    store.result_set("fpca", clean(f))
    store.result_set("quality", clean(quality(D, s)))
    store.result_set("summary", {"status": "ok", "partial": partial, "computed_at": time.time(),
                                 "first": D.dates[0].isoformat(), "last": D.dates[-1].isoformat(),
                                 "valid_days": int(D.valid.sum())})
    log("info", f"analysis {'(partial) ' if partial else ''}recomputed in {time.time() - t0:.1f} s "
                f"({len(D.dates)} days, {int(D.valid.sum())} valid)")

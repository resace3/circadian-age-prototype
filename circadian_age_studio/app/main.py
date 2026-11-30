"""Circadian Age Studio - FastAPI backend served through Home Assistant Ingress."""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
import threading

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

import analysis
import ingest
import research
import store

HERE = os.path.dirname(__file__)
INGRESS_PEER = "172.30.32.2"
ALLOW_ALL = os.environ.get("CAS_ALLOW_ALL") == "1"   # local testing only

app = FastAPI(title="Circadian Age Studio", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=2000)


def allowed_users():
    try:
        return [u.lower() for u in json.load(open("/data/options.json")).get("allowed_users", []) if u]
    except Exception:
        return []


@app.middleware("http")
async def guard(request: Request, call_next):
    if request.url.path == "/health":
        return await call_next(request)
    peer = request.client.host if request.client else ""
    if not ALLOW_ALL:
        if peer != INGRESS_PEER:
            return JSONResponse({"detail": "only reachable through Home Assistant Ingress"}, 403)
        users = allowed_users()
        user = (request.headers.get("X-Remote-User-Name") or "").lower()
        if users and user not in users:
            return JSONResponse({"detail": "this Home Assistant user is not allowed"}, 403)
    resp = await call_next(request)
    p = request.url.path
    resp.headers["Cache-Control"] = "max-age=86400" if p.startswith("/static/") else "no-store"
    return resp


def _date(s: str | None, default=None):
    if not s:
        return default
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        raise HTTPException(400, f"bad date {s!r}")


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    html = open(os.path.join(HERE, "static", "index.html")).read()
    base = (request.headers.get("X-Ingress-Path") or "").rstrip("/") + "/"
    for asset in ("static/app.js", "static/style.css"):   # cache-bust after updates
        v = int(os.path.getmtime(os.path.join(HERE, asset)))
        html = html.replace(f'"{asset}"', f'"{asset}?v={v}"')
    return html.replace("<head>", f'<head><base href="{base}">', 1)


app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")


@app.get("/api/status")
def status():
    st = dict(ingest.STATE)
    summ = store.result_get("summary") or {}
    win = store.result_get("windows") or {}
    return analysis.clean({"pipeline": st, "summary": summ, "windows_end": win.get("end"),
                           "settings": store.load_settings(), "version": os.environ.get("CAS_VERSION", "dev")})


@app.get("/api/connection")
def connection():
    """Is Google Health connected, and how far has the import got? (no secrets)"""
    import google_health as gh
    info = gh.entry_info()
    q = store.result_get("quality") or {}
    api = q.get("api") or {}
    n_days = store.query("SELECT COUNT(*), MIN(date), MAX(date) FROM api_days")[0]
    devices = sorted(((k, v) for k, v in (api.get("devices") or {}).items() if k != "unknown"),
                     key=lambda kv: -kv[1])
    summ = store.result_get("summary") or {}
    return analysis.clean({
        "integration": info,
        "connected": bool(info.get("available")),
        "token_ok": bool(info.get("available")) and info.get("token_seconds_left", 0) > 90,
        "add_integration_path": "/config/integrations/dashboard/add?domain=google_health",
        "integration_page_path": "/config/integrations/integration/google_health",
        "fetched_days": n_days[0], "fetched_first": n_days[1], "fetched_last": n_days[2],
        "device": devices[0][0] if devices else None,
        "history_start": api.get("earliest_probe"),
        "data": {"first": summ.get("first"), "last": summ.get("last"), "valid_days": summ.get("valid_days", 0)},
        "has_results": bool((store.result_get("windows") or {}).get("end")),
        "pipeline": dict(ingest.STATE),
    })


@app.get("/api/windows")
def windows():
    return store.result_get("windows") or {}


@app.get("/api/overview")
def overview(start: str | None = None, end: str | None = None):
    D = analysis.days()
    last = analysis.last_valid_date(D)
    if not last:
        return {"status": "no data"}
    e = _date(end, last)
    s = _date(start, e - dt.timedelta(days=int(store.load_settings()["default_window"]) - 1))
    if s > e:
        raise HTTPException(400, "start after end")
    return analysis.overview(s, e)


@app.get("/api/rhythms")
def rhythms(window: int = 30, end: str | None = None):
    if window not in (7, 30, 90, 365) and not (3 <= window <= 1500):
        raise HTTPException(400, "window out of range")
    return analysis.rhythms(window, _date(end))


@app.get("/api/heatmap")
def heatmap(start: str | None = None, end: str | None = None):
    D = analysis.days()
    if not D.dates:
        return {"dates": []}
    return analysis.heatmap(_date(start, D.dates[0]), _date(end, D.dates[-1]))


@app.get("/api/fpca")
def fpca():
    r = store.result_get("fpca") or {"status": "not computed yet"}
    r = {k: v for k, v in r.items() if k != "_model"}
    return r


@app.get("/api/fpca/day")
def fpca_day(date: str):
    return analysis.fpca_day(_date(date))


@app.get("/api/research")
def research_tab():
    win = store.result_get("windows") or {}
    return analysis.clean({"reference": research.tables(), "windows": win,
                           "monthly": store.result_get("monthly") or [],
                           "trend": store.result_get("trend") or {}})


@app.get("/api/quality")
def quality():
    q = store.result_get("quality") or {}
    q["logs"] = [{"ts": r[0], "level": r[1], "msg": r[2]} for r in
                 store.query("SELECT ts, level, msg FROM logs ORDER BY id DESC LIMIT 300")]
    q["decisions"] = DECISIONS
    q["settings"] = store.load_settings()
    return analysis.clean(q)


DECISIONS = [
    "Primary data: minute-level step records from the Google Health API (Fitbit tracker), the same data stream the paper's Fitbit intraday steps come from. Home Assistant sensor history is only 15-30 min snapshots of a daily cumulative counter and is used for cross-checking.",
    "Wear time: a minute counts as worn if Google Health has a heart-rate sample in it (1-min server roll-up) or a step record > 0. Unworn minutes are unknown (missing), never zero.",
    "Valid day (paper): >= 600 worn minutes and >= 100 steps over the local calendar day.",
    "Epochs: 10-min for CRAR metrics, 5-min for fPCA (paper). An epoch needs >= 50 % worn minutes; its value is the mean steps per worn minute x epoch length (the paper did not handle intraday non-wear).",
    "Clock time (default 'device'): the tracker's own local time, from the UTC offset Google Health reports with each step record, so days spent in other time zones are analysed in local time, as in Fitbit's intraday data. Heart-rate-only minutes take the nearest step record's offset. Days are local civil days; when the offset changes (DST, travel) duplicated clock minutes are averaged and skipped ones stay missing. Alternative setting: a fixed time zone.",
    "Aggregation (paper: 'aggregated monthly, then averaged'): windows <= 30 days are estimated directly; longer windows average consecutive 30-day block estimates; calendar months are shown as the longitudinal series. Clock-time metrics use circular means.",
    "Cosinor: fixed 24 h single-component OLS on all observed epochs (the closed-form solution of the paper's iterative least squares).",
    "M10/L5: moving windows on the average 24 h profile, wrapping across midnight; not estimated if any epoch of the profile is unobserved.",
    "IS/IV: standard formulas (Witting 1990) on 10-min epochs; IV uses within-day and consecutive-calendar-day pairs only.",
    "Uncertainty: day-level bootstrap within blocks (percentile 95 % CI; for IS, estimate ± 1.96 bootstrap SE because resampling duplicated days inflates IS).",
    "HA counters: cumulative values are differenced within each local-day segment; resets, late pre-reset rows, missed resets, downward revisions and unavailable gaps are flagged, never filled.",
]


@app.get("/api/settings")
def get_settings():
    return {"settings": store.load_settings(), "defaults": store.DEFAULT_SETTINGS,
            "discovery": store.meta_get("discovery", {}), "ha_timezone": store.meta_get("ha_timezone")}


NUMERIC_LIMITS = {
    "update_hour": (0, 23), "update_interval_hours": (1, 168), "default_window": (3, 1500),
    "min_wear_minutes": (60, 1440), "min_daily_steps": (0, 100000), "epoch_min_wear_fraction": (0.1, 1.0),
    "min_valid_day_fraction": (0.1, 1.0), "profile_min_day_fraction": (0.1, 1.0), "block_days": (7, 90),
    "min_block_fraction": (0.1, 1.0), "bootstrap_reps": (0, 2000), "fpca_n_basis": (3, 31),
    "fpca_components": (1, 8), "fpca_min_coverage": (0.5, 1.0), "fpca_min_days": (10, 5000), "refetch_days": (1, 14),
}
REBUILD_KEYS = {"timezone", "clock_time", "min_wear_minutes", "min_daily_steps", "epoch_min_wear_fraction", "use_ha_history_fallback",
                "device_filter"}


@app.post("/api/settings")
async def post_settings(request: Request):
    body = await request.json()
    cur = store.load_settings()
    new = dict(cur)
    for k, v in body.items():
        if k not in store.DEFAULT_SETTINGS:
            raise HTTPException(400, f"unknown setting {k}")
        if k in NUMERIC_LIMITS:
            lo, hi = NUMERIC_LIMITS[k]
            try:
                v = type(store.DEFAULT_SETTINGS[k])(v)
            except (TypeError, ValueError):
                raise HTTPException(400, f"{k} must be a number")
            if not lo <= v <= hi:
                raise HTTPException(400, f"{k} must be between {lo} and {hi}")
        elif k in ("baseline_start", "baseline_end", "backfill_start") and v:
            _date(v)
        elif k == "timezone" and v:
            from zoneinfo import ZoneInfo
            try:
                ZoneInfo(v)
            except Exception:
                raise HTTPException(400, f"unknown time zone {v}")
        elif k == "clock_time" and v not in ("device", "timezone"):
            raise HTTPException(400, "clock_time must be 'device' or 'timezone'")
        elif k == "analysis_windows":
            v = sorted({int(x) for x in v if 3 <= int(x) <= 1500})
        elif k == "legacy_steps_entities":
            v = [str(x).strip() for x in v if str(x).strip()]
        new[k] = v
    if new.get("baseline_start") and new.get("baseline_end") and new["baseline_end"] < new["baseline_start"]:
        raise HTTPException(400, "baseline end before start")
    store.save_settings(new)
    changed = [k for k in new if new[k] != cur.get(k)]
    if any(k in REBUILD_KEYS for k in changed):
        store.meta_set("needs_rebuild", True)
    store.log("info", f"settings changed: {', '.join(changed) or 'nothing'}")
    if changed and not ingest.STATE["running"]:
        rebuild = any(k in REBUILD_KEYS for k in changed)
        needs_data = rebuild or any(k in ("steps_entity", "legacy_steps_entities", "sync_entity", "backfill_start")
                                    for k in changed)
        target = (lambda: ingest.run_update(rebuild=rebuild)) if needs_data else analysis.recompute
        threading.Thread(target=target, daemon=True).start()
    return {"ok": True, "changed": changed}


@app.post("/api/refresh")
def refresh():
    if ingest.STATE["running"]:
        return {"ok": False, "detail": "an update is already running"}
    threading.Thread(target=ingest.run_update, daemon=True).start()
    return {"ok": True}


# --------------------------------------------------------------------------- CSV
def _csv(rows, header, name):
    def gen():
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(header)
        for i, r in enumerate(rows, 1):
            w.writerow(["" if (x is None or (isinstance(x, float) and not np.isfinite(x))) else x for x in r])
            if i % 2000 == 0:
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate()
        yield buf.getvalue()
    return StreamingResponse(gen(), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/export/{kind}.csv")
def export(kind: str):
    D = analysis.days()
    today = dt.date.today().isoformat()
    if kind == "daily":
        q = {r["date"]: r for r in (store.result_get("quality") or {}).get("table", [])}
        dm = store.result_get("daily") or []
        hdr = ["date", "source", "valid", "reason", "steps", "wear_h", "epoch10_coverage", "mesor", "amplitude",
               "acrophase_h", "m10", "m10_start_h", "l5", "l5_start_h", "ha_counter_totals"]
        rows = [[d["date"], d["source"], int(d["valid"]), d["reason"], d["steps"], d["wear_h"], d["coverage10"],
                 d.get("mesor"), d.get("amplitude"), d.get("acrophase"), d.get("m10"), d.get("m10_start"),
                 d.get("l5"), d.get("l5_start"), json.dumps(q.get(d["date"], {}).get("ha", {}))] for d in dm]
        return _csv(rows, hdr, f"circadian_daily_{today}.csv")
    if kind == "epochs":
        hdr = ["date", "valid"] + [f"{h:02d}:{m:02d}" for h in range(24) for m in range(0, 60, 10)]
        rows = [[d.isoformat(), int(D.valid[i])] + [round(float(x), 2) if np.isfinite(x) else None for x in D.e10[i]]
                for i, d in enumerate(D.dates)]
        return _csv(rows, hdr, f"circadian_epochs10_{today}.csv")
    if kind == "monthly":
        mon = store.result_get("monthly") or []
        keys = ["mesor", "amplitude", "acrophase", "m10", "l5", "ra", "is_", "iv", "m10_start", "l5_start"]
        hdr = ["month", "n_valid_days", "partial", "ok"] + sum([[k, k + "_lo", k + "_hi"] for k in keys], [])
        rows = []
        for m in mon:
            r = [m["month"], m["n_valid"], int(m["partial"]), int(m["ok"])]
            for k in keys:
                ci = (m.get("ci") or {}).get(k) or [None, None]
                r += [(m.get("values") or {}).get(k), ci[0], ci[1]]
            rows.append(r)
        return _csv(rows, hdr, f"circadian_monthly_{today}.csv")
    if kind == "fpca":
        f = store.result_get("fpca") or {}
        sc = f.get("scores", [])
        K = len(f.get("components", []))
        return _csv([[s["date"]] + [s[f"pc{j + 1}"] for j in range(K)] for s in sc],
                    ["date"] + [f"personal_pc{j + 1}" for j in range(K)], f"circadian_fpca_scores_{today}.csv")
    if kind == "minutes":
        def rows():
            import sqlite3
            c = sqlite3.connect(f"file:{store.DB_PATH}?mode=ro", uri=True)
            try:
                cur = c.execute("SELECT ts, steps, hr, hr_avg, off FROM minutes ORDER BY ts")
                for ts, steps, hr, hr_avg, off in cur:
                    yield [dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), steps, hr,
                           round(hr_avg, 1) if hr_avg else None, off]
            finally:
                c.close()
        return _csv(rows(), ["minute_utc", "steps", "hr_present", "hr_avg_bpm", "utc_offset_s"],
                    f"circadian_minutes_{today}.csv")
    raise HTTPException(404, "unknown export")


@app.on_event("startup")
def startup():
    store.conn()
    store.log("info", f"Circadian Age Studio {os.environ.get('CAS_VERSION', 'dev')} starting")
    threading.Thread(target=ingest.scheduler, daemon=True).start()

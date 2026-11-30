"""Data acquisition pipeline: HA history + Google Health minute data -> SQLite
-> per-day epoch matrices.  Runs in a background thread."""
from __future__ import annotations

import datetime as dt
import json
import math
import threading
import time
import traceback
from zoneinfo import ZoneInfo

import numpy as np

import google_health as gh
import ha
import store
from store import log

EPOCH_VERSION = 2   # bump when build_day logic changes -> automatic rebuild of all days
STATE = {"phase": "idle", "message": "", "progress": None, "last_update": None,
         "last_error": None, "running": False, "next_due": None}
_run_lock = threading.Lock()


def tzinfo(settings) -> ZoneInfo:
    name = settings.get("timezone") or store.meta_get("ha_timezone") or "UTC"
    return ZoneInfo(name)


# --------------------------------------------------------------------------- epochs
def build_day(date: dt.date, tz: ZoneInfo, settings: dict, source: str = "google_health_api"):
    """Minute rows of one local day -> 10- and 5-minute epoch vectors.

    * worn minute  = heart-rate sample present OR steps > 0 recorded
    * non-worn minute -> unknown (NaN), never 0
    * epoch value  = mean steps per worn minute * epoch length, only if
      >= epoch_min_wear_fraction of its minutes were worn, else NaN
    * local clock time: on the DST fall-back day the repeated hour's two
      minutes per clock slot are averaged; on spring-forward the skipped hour
      stays NaN.
    """
    a, b = gh.day_bounds(date, tz)
    device_time = settings.get("clock_time", "device") == "device"
    pad = 15 * 3600 if device_time else 0
    allrows = store.query("SELECT ts, steps, hr, off FROM minutes WHERE ts >= ? AND ts < ? ORDER BY ts",
                          (int(a.timestamp()) - pad, int(b.timestamp()) + pad))
    rows, offs = [], {}
    if device_time:
        # Clock time = the tracker's own local time (UTC offset reported with each
        # step record), as in Fitbit's intraday data.  Heart-rate-only minutes carry
        # no offset: they take the nearest preceding offset (else the next one, else
        # the configured time zone).
        last = None
        known = [o for _, _, _, o in allrows if o is not None]
        nxt = iter(known)
        pending = next(nxt, None)
        for ts, steps, hr, off in allrows:
            if off is not None:
                last = off
                pending = next(nxt, None)
            o = off if off is not None else (last if last is not None else pending)
            if o is None:
                o = int(dt.datetime.fromtimestamp(ts, tz).utcoffset().total_seconds())
            civil = dt.datetime.fromtimestamp(ts + o, dt.timezone.utc)
            if civil.date() == date:
                rows.append((ts, steps, hr, civil))
                offs[o] = offs.get(o, 0) + 1
    else:
        for ts, steps, hr, off in allrows:
            rows.append((ts, steps, hr, dt.datetime.fromtimestamp(ts, tz)))
    steps_clock = np.zeros(1440)
    worn_clock = np.zeros(1440)
    total = 0.0
    wear = 0
    for ts, steps, hr, lt in rows:
        worn = bool(hr) or (steps is not None and steps > 0)
        total += steps or 0.0
        if not worn:
            continue
        wear += 1
        k = lt.hour * 60 + lt.minute
        steps_clock[k] += steps or 0.0
        worn_clock[k] += 1
    if device_time and offs:
        main_off = max(offs, key=offs.get)
        b = dt.datetime.combine(date + dt.timedelta(days=1), dt.time(0), dt.timezone.utc) - dt.timedelta(seconds=main_off)
        h, m = divmod(abs(main_off) // 60, 60)
        tz_label = f"device UTC{'+' if main_off >= 0 else '-'}{h:02d}:{m:02d}" + (" (mixed)" if len(offs) > 1 else "")
    else:
        tz_label = str(tz)
    minute_val = np.where(worn_clock > 0, steps_clock / np.maximum(worn_clock, 1), np.nan)
    frac = float(settings["epoch_min_wear_fraction"])

    def epochs(L):
        v = minute_val.reshape(-1, L)
        n = np.isfinite(v).sum(axis=1)
        e = np.nansum(v, axis=1) / np.maximum(n, 1) * L
        return np.where(n >= frac * L, e, np.nan).astype(np.float32)

    e10, e5 = epochs(10), epochs(5)
    reasons = []
    if wear < settings["min_wear_minutes"]:
        reasons.append(f"wear {wear} min < {settings['min_wear_minutes']}")
    if total < settings["min_daily_steps"]:
        reasons.append(f"steps {int(total)} < {settings['min_daily_steps']}")
    if not rows:
        reasons = ["no data"]
    if b.timestamp() > time.time():
        reasons.insert(0, "day in progress")
    valid = int(not reasons)
    store.execute("INSERT OR REPLACE INTO day_epochs(date,e10,e5,wear_min,steps,n_minutes,valid,reason,source,tz,built_at)"
                  " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (date.isoformat(), e10.tobytes(), e5.tobytes(), wear, total, len(rows), valid,
                   "; ".join(reasons), source, tz_label, time.time()))


def build_day_from_ha(date: dt.date, entity: str, tz: ZoneInfo, settings: dict):
    """Low-resolution fallback from HA counter increments (no wear info).

    An increment is spread evenly over its interval only when the interval is
    <= 60 min; a longer interval with steps > 0 leaves its minutes unknown,
    a longer interval with 0 steps is a known zero."""
    rows = store.query("SELECT start_ts, end_ts, steps, flags FROM ha_intervals WHERE entity=? AND date=?",
                       (entity, date.isoformat()))
    a, _ = gh.day_bounds(date, tz)
    minute_val = np.full(1440, np.nan)
    for s, e, steps, flags in rows:
        n = max(1, int(round((e - s) / 60)))
        if "long" in json.loads(flags) and steps > 0:
            continue
        for k in range(n):
            t = s + 60 * k
            lt = dt.datetime.fromtimestamp(t, tz)
            if lt.date() != date:
                continue
            minute_val[lt.hour * 60 + lt.minute] = steps / n
    total = float(sum(r[2] for r in rows))
    frac = float(settings["epoch_min_wear_fraction"])

    def epochs(L):
        v = minute_val.reshape(-1, L)
        n = np.isfinite(v).sum(axis=1)
        e = np.nansum(v, axis=1) / np.maximum(n, 1) * L
        return np.where(n >= frac * L, e, np.nan).astype(np.float32)

    e10, e5 = epochs(10), epochs(5)
    covered = int(np.isfinite(minute_val).sum())
    reasons = ["HA-history fallback: no wear-time information"]
    valid = int(settings.get("use_ha_history_fallback") and total >= settings["min_daily_steps"]
                and covered >= settings["min_wear_minutes"])
    store.execute("INSERT OR REPLACE INTO day_epochs(date,e10,e5,wear_min,steps,n_minutes,valid,reason,source,tz,built_at)"
                  " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                  (date.isoformat(), e10.tobytes(), e5.tobytes(), None, total, covered, valid,
                   "; ".join(reasons), "ha_history:" + entity, str(tz), time.time()))


# --------------------------------------------------------------------------- HA history
def update_ha_history(settings, tz):
    ents = [e for e in [settings.get("steps_entity")] + list(settings.get("legacy_steps_entities", [])) if e]
    now = dt.datetime.now(dt.timezone.utc)
    for ent in ents:
        last = store.meta_get(f"ha_hist_last:{ent}")
        start = dt.datetime.fromtimestamp(last - 86400 * 2, dt.timezone.utc) if last else now - dt.timedelta(days=3 * 365)
        STATE["message"] = f"Reading HA history for {ent}"
        rows = ha.history(ent, start, now, chunk_days=30 if last is None else 20)
        store.executemany("INSERT OR REPLACE INTO ha_obs(entity, ts, value) VALUES (?,?,?)",
                          [(ent, t, ha._num(s)) for t, s in rows])
        store.meta_set(f"ha_hist_last:{ent}", now.timestamp())
        all_rows = store.query("SELECT ts, value FROM ha_obs WHERE entity=? ORDER BY ts", (ent,))
        intervals, daily = ha.convert_cumulative([(t, v) for t, v in all_rows], tz)
        store.execute("DELETE FROM ha_intervals WHERE entity=?", (ent,))
        store.execute("DELETE FROM ha_daily WHERE entity=?", (ent,))
        store.executemany("INSERT INTO ha_intervals(entity,date,start_ts,end_ts,steps,flags) VALUES (?,?,?,?,?,?)",
                          [(ent, i["date"], i["start"], i["end"], i["steps"], json.dumps(i["flags"])) for i in intervals])
        store.executemany("INSERT INTO ha_daily(entity,date,total,n_obs,max_gap_min,first_obs,last_obs,flags) VALUES (?,?,?,?,?,?,?,?)",
                          [(ent, d, r["total"], r["n_obs"], r["max_gap_min"], r["first_obs"], r["last_obs"], json.dumps(r["flags"]))
                           for d, r in daily.items()])
        log("info", f"HA history {ent}: {len(all_rows)} rows, {len(daily)} days, {len(intervals)} intervals")
    sync = settings.get("sync_entity")
    if sync:
        last = store.meta_get(f"ha_hist_last:{sync}")
        start = dt.datetime.fromtimestamp(last - 86400, dt.timezone.utc) if last else now - dt.timedelta(days=3 * 365)
        rows = ha.history(sync, start, now)
        store.executemany("INSERT OR REPLACE INTO sync_obs(ts, sync_ts) VALUES (?,?)", ha.parse_sync(rows))
        store.meta_set(f"ha_hist_last:{sync}", now.timestamp())


# --------------------------------------------------------------------------- Google Health API
def find_earliest(tz) -> dt.date | None:
    """Walk back month by month (probing the 1st, 10th and 20th) until three
    consecutive months have no step data.  Cached in meta."""
    cached = store.meta_get("api_earliest")
    if cached:
        return dt.date.fromisoformat(cached)
    today = dt.datetime.now(tz).date()
    y, m = today.year, today.month
    empty_run, earliest = 0, None
    for _ in range(12 * 8):
        probes = [dt.date(y, m, d) for d in (1, 10, 20) if dt.date(y, m, d) <= today]
        hit = any(gh.has_steps(p, tz) for p in probes)
        STATE["message"] = f"Locating start of Google Health history: {y}-{m:02d} {'has data' if hit else 'empty'}"
        if hit:
            earliest, empty_run = dt.date(y, m, 1), 0
        else:
            empty_run += 1
            if empty_run >= 3 and earliest:
                break
            if empty_run >= 6 and not earliest:
                break
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    if earliest:
        store.meta_set("api_earliest", earliest.isoformat())
    return earliest


def wait_for_token(max_wait_s=1500) -> bool:
    t0 = time.time()
    while time.time() - t0 < max_wait_s:
        try:
            gh._token()
            return True
        except gh.TokenUnavailable as e:
            STATE["message"] = f"Waiting for Home Assistant to refresh the Google token ({e})"
            time.sleep(60)
    return False


def update_api(settings, tz, on_progress=None):
    today = dt.datetime.now(tz).date()
    start = (dt.date.fromisoformat(settings["backfill_start"]) if settings.get("backfill_start")
             else find_earliest(tz))
    if not start:
        log("warning", "Google Health API returned no step data at all")
        return 0
    have = {r[0]: (r[1], r[2]) for r in store.query("SELECT date, fetched_at, final FROM api_days")}
    todo = []
    d = today
    while d >= start:
        rec = have.get(d.isoformat())
        recent = (today - d).days < int(settings["refetch_days"])
        if rec is None or not rec[1] or recent:
            todo.append(d)
        d -= dt.timedelta(days=1)
    log("info", f"Google Health API: {len(todo)} day(s) to fetch (history from {start})")
    done = 0
    for i, day in enumerate(todo):
        STATE["progress"] = {"done": i, "total": len(todo), "day": day.isoformat()}
        STATE["message"] = f"Fetching minute data {day} ({i + 1}/{len(todo)})"
        for attempt in range(2):
            try:
                mins, info = gh.fetch_day(day, tz, settings.get("device_filter", ""))
                break
            except gh.TokenUnavailable:
                if attempt == 1 or not wait_for_token():
                    raise
        a, b = gh.day_bounds(day, tz)
        store.execute("DELETE FROM minutes WHERE ts >= ? AND ts < ?", (int(a.timestamp()), int(b.timestamp())))
        store.executemany("INSERT INTO minutes(ts, steps, hr, hr_avg, off) VALUES (?,?,?,?,?)",
                          [(k, v["steps"], v["hr"], v["hr_avg"], v["off"]) for k, v in mins.items()])
        final = int(time.time() > b.timestamp() + 48 * 3600)
        store.execute("INSERT OR REPLACE INTO api_days(date,fetched_at,final,n_step_pts,n_hr_min,steps_total,devices,multi_min_pts,status)"
                      " VALUES (?,?,?,?,?,?,?,?,?)",
                      (day.isoformat(), time.time(), final, info["n_step_pts"], info["n_hr_min"],
                       info["steps_total"], json.dumps({"devices": info["devices"], "chosen": info["chosen_device"],
                                                        "dropped": info["dropped_other_device"]}),
                       info["multi_min_pts"], "ok" if mins else "empty"))
        build_day(day, tz, settings)
        done += 1
        if on_progress and done % 45 == 0:
            on_progress()
        time.sleep(0.3)
    STATE["progress"] = None
    # civil (device-time) days can straddle two fetch windows: rebuild neighbours too
    touched = sorted({d + dt.timedelta(days=k) for d in todo for k in (-1, 0, 1)})
    have_days = {r[0] for r in store.query("SELECT date FROM api_days")}
    for d in touched:
        if d.isoformat() in have_days:
            build_day(d, tz, settings)
    return done


# --------------------------------------------------------------------------- orchestration
def ensure_discovery(settings):
    try:
        cfg = ha.ha_config()
        store.meta_set("ha_timezone", cfg.get("time_zone"))
    except Exception as e:
        log("warning", f"HA config unavailable: {e}")
    try:
        disc = ha.discover()
        store.meta_set("discovery", disc)
    except Exception as e:
        log("warning", f"entity discovery failed: {e}")
        disc = store.meta_get("discovery", {}) or {}
    changed = False
    if not settings.get("steps_entity") and disc.get("google_steps"):
        settings["steps_entity"] = disc["google_steps"][0]
        changed = True
    if not settings.get("legacy_steps_entities") and disc.get("legacy_steps"):
        settings["legacy_steps_entities"] = disc["legacy_steps"]
        changed = True
    if not settings.get("sync_entity") and disc.get("sync"):
        settings["sync_entity"] = disc["sync"][0]
        changed = True
    if changed:
        store.save_settings(settings)
        log("info", f"discovered entities: steps={settings['steps_entity']} legacy={settings['legacy_steps_entities']} sync={settings['sync_entity']}")
    return settings


def rebuild_all_days(settings, tz):
    """Re-derive epochs for every fetched day (after a threshold/timezone change)."""
    days = [r[0] for r in store.query("SELECT date FROM api_days")]
    for i, d in enumerate(days):
        STATE["message"] = f"Rebuilding epochs {i + 1}/{len(days)}"
        build_day(dt.date.fromisoformat(d), tz, settings)
    if settings.get("use_ha_history_fallback"):
        # days the API returned nothing for are "without API data" too
        have = {r[0] for r in store.query("SELECT date FROM api_days WHERE status = 'ok'")}
        for ent in [settings.get("steps_entity")] + list(settings.get("legacy_steps_entities", [])):
            if not ent:
                continue
            for (d,) in store.query("SELECT date FROM ha_daily WHERE entity=?", (ent,)):
                if d not in have:
                    build_day_from_ha(dt.date.fromisoformat(d), ent, tz, settings)
                    have.add(d)
    else:
        store.execute("DELETE FROM day_epochs WHERE source LIKE 'ha_history:%'")


def run_update(rebuild=False):
    import analysis
    if not _run_lock.acquire(blocking=False):
        return False
    STATE.update(running=True, phase="update", last_error=None)
    t0 = time.time()
    try:
        settings = ensure_discovery(store.load_settings())
        tz = tzinfo(settings)
        STATE["phase"] = "ha_history"
        try:
            update_ha_history(settings, tz)
        except Exception as e:
            log("error", f"HA history update failed: {e}")
        STATE["phase"] = "google_api"
        try:
            n = update_api(settings, tz, on_progress=lambda: analysis.recompute(partial=True))
            log("info", f"Google Health API: fetched {n} day(s)")
        except gh.TokenUnavailable as e:
            log("warning", f"Google Health API skipped: {e}")
            STATE["last_error"] = str(e)
        except gh.ApiError as e:
            log("error", f"Google Health API error: {e}")
            STATE["last_error"] = str(e)
        if (rebuild or settings.get("use_ha_history_fallback") or store.meta_get("needs_rebuild")
                or store.meta_get("epoch_version") != EPOCH_VERSION):
            STATE["phase"] = "rebuild"
            rebuild_all_days(settings, tz)
            store.meta_set("needs_rebuild", False)
            store.meta_set("epoch_version", EPOCH_VERSION)
        STATE["phase"] = "analysis"
        STATE["message"] = "Computing biomarkers"
        analysis.recompute()
        STATE["last_update"] = time.time()
        store.meta_set("last_update", STATE["last_update"])
        log("info", f"update finished in {time.time() - t0:.0f} s")
    except Exception as e:
        STATE["last_error"] = f"{type(e).__name__}: {e}"
        log("error", "update failed: " + traceback.format_exc(limit=4))
    finally:
        STATE.update(running=False, phase="idle", message="", progress=None)
        _run_lock.release()
    return True


RETRY_AFTER_S = 3600   # a scheduled update that did not finish is retried after 1 h, not every minute


def next_due(settings, tz, last: float | None, now: dt.datetime | None = None) -> float:
    """Unix time of the next scheduled update.

    Daily mode: the most recent update_hour slot at or before ``now`` is due
    if no update has finished since it (so a slot missed while the add-on was
    stopped runs on start-up); otherwise the next day's slot."""
    now = now or dt.datetime.now(tz)
    interval = max(1, int(settings.get("update_interval_hours", 24)))
    if interval >= 24:
        slot = now.replace(hour=int(settings.get("update_hour", 4)) % 24, minute=0, second=0, microsecond=0)
        if slot > now:
            slot -= dt.timedelta(days=1)
        if last and last >= slot.timestamp():
            slot += dt.timedelta(days=1)
        return slot.timestamp()
    return (last or 0) + interval * 3600


def scheduler():
    last = store.meta_get("last_update")
    last_try = 0.0
    if not last:
        last_try = time.time()
        threading.Thread(target=run_update, daemon=True).start()
        time.sleep(5)
    while True:
        try:
            settings = store.load_settings()
            tz = tzinfo(settings)
            due = next_due(settings, tz, store.meta_get("last_update"))
            now = time.time()
            STATE["next_due"] = max(due, last_try + RETRY_AFTER_S) if due <= now else due
            if now >= due and now - last_try >= RETRY_AFTER_S and not STATE["running"]:
                last_try = now
                run_update()
        except Exception as e:
            log("error", f"scheduler: {e}")
        time.sleep(60)

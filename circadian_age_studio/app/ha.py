"""Home Assistant access: entity discovery, recorder history, and conversion
of cumulative daily step counters into interval-level increments."""
from __future__ import annotations

import datetime as dt
import json
import os
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

HA_API = os.environ.get("CAS_HA_API", "http://supervisor/core/api")
HA_CONFIG = os.environ.get("CAS_HA_CONFIG", "/homeassistant")
HEALTH_PLATFORMS = ("google_health", "fitbit", "google_fit")


def _token() -> str:
    t = os.environ.get("SUPERVISOR_TOKEN")
    if not t:
        p = "/run/s6/container_environment/SUPERVISOR_TOKEN"
        if os.path.exists(p):
            t = open(p).read().strip()
    if not t:
        raise RuntimeError("no Supervisor token (homeassistant_api not enabled?)")
    return t


def _get(path: str, params: dict | None = None, timeout: int = 120):
    url = HA_API + path + ("?" + urllib.parse.urlencode(params, safe=":,") if params else "")
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + _token()})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def ha_config() -> dict:
    return _get("/config")


def registry_entities() -> list[dict]:
    """Entities of health integrations from the (read-only mounted) registry."""
    path = os.path.join(HA_CONFIG, ".storage", "core.entity_registry")
    try:
        d = json.load(open(path))["data"]
    except Exception:
        return []
    out = []
    for e in d.get("entities", []):
        if e.get("platform") in HEALTH_PLATFORMS:
            out.append({"entity_id": e["entity_id"], "platform": e["platform"],
                        "name": e.get("original_name") or e.get("name"),
                        "unit": e.get("unit_of_measurement"),
                        "disabled": bool(e.get("disabled_by"))})
    return out


def discover() -> dict:
    """Find steps / sync sensors.  Current states come from the REST API;
    registry gives the platform (also for integrations that are now dead)."""
    states = {s["entity_id"]: s for s in _get("/states")}
    reg = registry_entities()
    ents = []
    for e in reg:
        s = states.get(e["entity_id"])
        attrs = (s or {}).get("attributes", {})
        ents.append({**e,
                     "state": (s or {}).get("state", "not in state machine"),
                     "unit": attrs.get("unit_of_measurement", e.get("unit")),
                     "state_class": attrs.get("state_class"),
                     "device_class": attrs.get("device_class"),
                     "last_updated": (s or {}).get("last_updated")})
    # sync sensors of the paired tracker come from google_health devices
    for eid, s in states.items():
        if eid.endswith("last_sync_time") and not any(x["entity_id"] == eid for x in ents):
            ents.append({"entity_id": eid, "platform": "device", "name": s["attributes"].get("friendly_name"),
                         "state": s["state"], "unit": None, "state_class": None,
                         "device_class": s["attributes"].get("device_class"), "last_updated": s.get("last_updated")})

    def is_steps(e):
        return (e.get("unit") == "steps" or e["entity_id"].endswith("_steps")) and "tracker" not in e["entity_id"]

    google_steps = [e["entity_id"] for e in ents if e["platform"] == "google_health" and is_steps(e)]
    legacy_steps = [e["entity_id"] for e in ents if e["platform"] in ("fitbit", "google_fit") and is_steps(e)]
    sync = [e["entity_id"] for e in ents if e["entity_id"].endswith("last_sync_time")]
    return {"entities": ents, "google_steps": google_steps, "legacy_steps": legacy_steps, "sync": sync}


def _z(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def history(entity: str, start: dt.datetime, end: dt.datetime, chunk_days: int = 20):
    """[(unix_ts, state_string)] using the recorder history API.

    Traps handled: timestamps end in 'Z'; end_time is always given (without it
    HA returns only one day).
    """
    out = []
    a = start
    while a < end:
        b = min(end, a + dt.timedelta(days=chunk_days))
        j = _get(f"/history/period/{_z(a)}", {
            "filter_entity_id": entity, "end_time": _z(b),
            "minimal_response": "", "no_attributes": "", "significant_changes_only": "0"})
        for series in j:
            for row in series:
                ts = row.get("last_changed") or row.get("last_updated")
                t = dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
                if a.timestamp() <= t < b.timestamp():
                    out.append((t, row.get("state")))
        a = b
    out.sort()
    # duplicate timestamps (chunk edges / restarts): keep the last one
    dedup = {}
    for t, s in out:
        dedup[t] = s
    return sorted(dedup.items())


def _num(s):
    try:
        v = float(s)
    except (TypeError, ValueError):
        return None
    return v if v == v and v >= 0 else None


def convert_cumulative(rows, tz: ZoneInfo, grace_min: float = 60.0, long_gap_min: float = 60.0):
    """Daily-resetting cumulative counter -> interval increments.

    rows: [(unix_ts, state)] sorted.  Non-numeric states (unknown /
    unavailable) mark a gap; they are never read as 0.

    Rules
    * A new local date starts a new counter segment when the value drops
      (the midnight reset) or, if no drop is seen, once more than
      ``grace_min`` minutes have passed since midnight (missed reset).
    * Rows shortly after midnight whose value is >= the previous value still
      belong to the previous day (the integration had not rolled over yet).
    * A drop within the same day is a data revision: no negative increment is
      emitted and the row is flagged.
    * The first row of a segment covers local midnight -> row time.
    * Daily total = last value of the segment.
    Returns (intervals, daily) where intervals are dicts
    {date, start, end, steps, flags} and daily maps date -> dict.
    """
    intervals, daily = [], {}
    seg_date = prev_v = prev_t = None
    gap = False

    def local(t):
        return dt.datetime.fromtimestamp(t, tz)

    def midnight(d):
        return dt.datetime.combine(d, dt.time(0), tz).timestamp()

    def add(date, start, end, steps, flags):
        if long_gap_min and (end - start) / 60 > long_gap_min:
            flags = flags + ["long"]
        intervals.append({"date": date.isoformat(), "start": start, "end": end,
                          "steps": steps, "flags": flags})
        rec = daily.setdefault(date.isoformat(), {"total": 0.0, "n_obs": 0, "max_gap_min": 0.0,
                                                  "first_obs": None, "last_obs": None, "flags": set()})
        rec["n_obs"] += 1
        rec["max_gap_min"] = max(rec["max_gap_min"], (end - start) / 60)
        rec["first_obs"] = rec["first_obs"] or end
        rec["last_obs"] = end
        rec["flags"].update(flags)

    for t, s in rows:
        v = _num(s)
        if v is None:
            gap = True
            continue
        d = local(t).date()
        flags = ["gap"] if gap else []
        gap = False
        if seg_date is None:
            seg_date = d
            add(d, midnight(d), t, v, flags + ["since_midnight"])
        elif d > seg_date:
            mins_after_midnight = (t - midnight(d)) / 60
            if v < prev_v or mins_after_midnight > grace_min:
                fl = flags + (["reset"] if v < prev_v else ["missed_reset"])
                seg_date = d
                add(d, max(midnight(d), prev_t), t, v, fl)
            else:
                add(seg_date, prev_t, t, v - prev_v, flags + ["late_previous_day"])
        else:
            if v < prev_v:
                add(seg_date, prev_t, t, 0.0, flags + ["decrease"])
            else:
                add(seg_date, prev_t, t, v - prev_v, flags)
        daily[seg_date.isoformat()]["total"] = v
        prev_v, prev_t = v, t
    for rec in daily.values():
        rec["flags"] = sorted(rec["flags"])
    return intervals, daily


def parse_sync(rows):
    """Tracker last-sync sensor -> [(ha_row_ts, sync_ts)]."""
    out = []
    for t, s in rows:
        try:
            st = dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        out.append((t, st))
    return out

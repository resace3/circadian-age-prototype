"""Read-only client for the Google Health API (health.googleapis.com, v4).

Authentication reuses the OAuth grant the user already gave Home Assistant's
``google_health`` integration (read-only scopes).  The add-on only *reads*
the current access token from Home Assistant's config-entry store (mounted
read-only) and never refreshes, stores, logs or transmits it anywhere except
in the Authorization header to health.googleapis.com.  When the stored token
is about to expire the add-on waits for Home Assistant to refresh it (it does
so on its 15-minute poll).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from zoneinfo import ZoneInfo

HA_CONFIG = os.environ.get("CAS_HA_CONFIG", "/homeassistant")
API = "https://health.googleapis.com/v4/users/me/dataTypes"


class TokenUnavailable(Exception):
    pass


class ApiError(Exception):
    pass


def _entry():
    path = os.path.join(HA_CONFIG, ".storage", "core.config_entries")
    try:
        with open(path) as f:
            d = json.load(f)
    except FileNotFoundError as e:
        raise TokenUnavailable("Home Assistant config store not mounted") from e
    entries = [e for e in d["data"]["entries"] if e.get("domain") == "google_health"
               and not e.get("disabled_by")]
    if not entries:
        raise TokenUnavailable("no enabled google_health config entry")
    return entries[0]


def entry_info() -> dict:
    """Non-secret, non-identifying facts about the integration entry (no token,
    no account name or entry id)."""
    try:
        e = _entry()
    except TokenUnavailable as x:
        return {"available": False, "reason": str(x)}
    tok = e.get("data", {}).get("token", {})
    scopes = tok.get("scope", "").split()
    return {
        "available": True,
        "scopes": [s.rsplit("/", 1)[-1] for s in scopes],
        "token_seconds_left": int(tok.get("expires_at", 0) - time.time()),
        "read_only": all(s.endswith(".readonly") or "userinfo" in s for s in scopes),
    }


def _token(min_valid_s: int = 90) -> str:
    tok = _entry().get("data", {}).get("token", {})
    if tok.get("expires_at", 0) - time.time() < min_valid_s:
        raise TokenUnavailable("access token expired; waiting for Home Assistant to refresh it")
    return tok["access_token"]


def _request(url: str, body: dict | None = None, retries: int = 4):
    for attempt in range(retries):
        token = _token()
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "User-Agent": "circadian-age-studio",
        })
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode(errors="replace")
            if e.code == 401:
                raise TokenUnavailable("token rejected (401)") from e
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(5 * 2 ** attempt)
                continue
            raise ApiError(f"HTTP {e.code}: {detail}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt < retries - 1:
                time.sleep(5 * 2 ** attempt)
                continue
            raise ApiError(str(e)) from e


def _z(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def day_bounds(day: dt.date, tz: ZoneInfo):
    """UTC instants of local midnight .. next local midnight (DST-safe)."""
    a = dt.datetime.combine(day, dt.time(0), tz)
    b = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0), tz)
    return a.astimezone(dt.timezone.utc), b.astimezone(dt.timezone.utc)


def list_steps(start: dt.datetime, end: dt.datetime, page_size: int = 10000):
    out, token = [], None
    f = f'steps.interval.start_time >= "{_z(start)}" AND steps.interval.start_time < "{_z(end)}"'
    while True:
        params = {"pageSize": page_size, "filter": f}
        if token:
            params["pageToken"] = token
        j = _request(f"{API}/steps/dataPoints?" + urllib.parse.urlencode(params))
        out.extend(j.get("dataPoints", []))
        token = j.get("nextPageToken")
        if not token:
            return out


def rollup_hr(start: dt.datetime, end: dt.datetime):
    out, token = [], None
    while True:
        body = {"range": {"startTime": _z(start), "endTime": _z(end)}, "windowSize": "60s",
                "pageSize": 2000}
        if token:
            body["pageToken"] = token
        j = _request(f"{API}/heart-rate/dataPoints:rollUp", body)
        out.extend(j.get("rollupDataPoints", []))
        token = j.get("nextPageToken")
        if not token:
            return out


def _parse(ts: str) -> dt.datetime:
    return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))


def has_steps(day: dt.date, tz: ZoneInfo) -> bool:
    a, b = day_bounds(day, tz)
    f = f'steps.interval.start_time >= "{_z(a)}" AND steps.interval.start_time < "{_z(b)}"'
    j = _request(f"{API}/steps/dataPoints?" + urllib.parse.urlencode({"pageSize": 1, "filter": f}))
    return bool(j.get("dataPoints"))


def fetch_day(day: dt.date, tz: ZoneInfo, device_filter: str = ""):
    """Minute-level steps + per-minute heart-rate presence for one local day.

    Returns (minutes, info).  ``minutes`` maps minute-start unix seconds ->
    dict(steps, hr, hr_avg, off).  Minutes absent from both streams are
    simply absent (unknown), never zero.
    """
    a, b = day_bounds(day, tz)
    steps = list_steps(a, b)
    hr = rollup_hr(a, b)
    devs = Counter((p.get("dataSource", {}).get("device", {}) or {}).get("displayName", "unknown")
                   for p in steps)
    chosen = device_filter or (devs.most_common(1)[0][0] if devs else "")
    mins: dict[int, dict] = defaultdict(lambda: {"steps": None, "hr": 0, "hr_avg": None, "off": None})
    multi = dropped = 0
    a_s, b_s = int(a.timestamp()), int(b.timestamp())
    for p in steps:
        dev = (p.get("dataSource", {}).get("device", {}) or {}).get("displayName", "unknown")
        if dev != chosen:
            dropped += 1
            continue
        iv = p["steps"]["interval"]
        s = int(_parse(iv["startTime"]).timestamp())
        e = int(_parse(iv["endTime"]).timestamp())
        cnt = float(p["steps"].get("count", 0) or 0)
        off = int(str(iv.get("startUtcOffset", "0s")).rstrip("s") or 0)
        s0 = s - s % 60
        n = max(1, -(-(e - s0) // 60))
        if n > 1:
            multi += 1
        for k in range(n):  # a multi-minute record is spread evenly over its minutes
            m = s0 + 60 * k
            if not (a_s <= m < b_s):
                continue
            rec = mins[m]
            rec["steps"] = (rec["steps"] or 0.0) + cnt / n
            rec["off"] = off
    for p in hr:
        if "heartRate" not in p:
            continue
        m = int(_parse(p["startTime"]).timestamp())
        m -= m % 60
        if a_s <= m < b_s:
            rec = mins[m]
            rec["hr"] = 1
            rec["hr_avg"] = p["heartRate"].get("beatsPerMinuteAvg")
    info = {
        "n_step_pts": len(steps) - dropped,
        "n_hr_min": sum(1 for v in mins.values() if v["hr"]),
        "steps_total": sum(v["steps"] or 0 for v in mins.values()),
        "devices": dict(devs),
        "chosen_device": chosen,
        "dropped_other_device": dropped,
        "multi_min_pts": multi,
    }
    return dict(mins), info

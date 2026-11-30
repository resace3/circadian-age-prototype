"""SQLite persistence (all health data stays in the add-on's /data volume)."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time

DATA_DIR = os.environ.get("CAS_DATA", "/data")
DB_PATH = os.path.join(DATA_DIR, "circadian.db")
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")

SCHEMA = """
CREATE TABLE IF NOT EXISTS minutes (
    ts INTEGER PRIMARY KEY,        -- minute start, unix seconds UTC
    steps REAL,                    -- NULL = no step record for that minute
    hr INTEGER NOT NULL DEFAULT 0, -- 1 = at least one heart-rate sample (wear)
    hr_avg REAL,
    off INTEGER                    -- UTC offset reported by the API (s)
);
CREATE TABLE IF NOT EXISTS api_days (
    date TEXT PRIMARY KEY,
    fetched_at REAL,
    final INTEGER,
    n_step_pts INTEGER,
    n_hr_min INTEGER,
    steps_total REAL,
    devices TEXT,
    multi_min_pts INTEGER,
    status TEXT
);
CREATE TABLE IF NOT EXISTS ha_obs (
    entity TEXT, ts REAL, value REAL, PRIMARY KEY (entity, ts)
);
CREATE TABLE IF NOT EXISTS ha_daily (
    entity TEXT, date TEXT, total REAL, n_obs INTEGER, max_gap_min REAL,
    first_obs TEXT, last_obs TEXT, flags TEXT, PRIMARY KEY (entity, date)
);
CREATE TABLE IF NOT EXISTS ha_intervals (
    entity TEXT, date TEXT, start_ts REAL, end_ts REAL, steps REAL, flags TEXT
);
CREATE INDEX IF NOT EXISTS ha_int_idx ON ha_intervals(entity, date);
CREATE TABLE IF NOT EXISTS sync_obs (ts REAL PRIMARY KEY, sync_ts REAL);
CREATE TABLE IF NOT EXISTS day_epochs (
    date TEXT PRIMARY KEY, e10 BLOB, e5 BLOB, wear_min INTEGER, steps REAL,
    n_minutes INTEGER, valid INTEGER, reason TEXT, source TEXT, tz TEXT,
    built_at REAL
);
CREATE TABLE IF NOT EXISTS results (key TEXT PRIMARY KEY, json TEXT, created REAL);
CREATE TABLE IF NOT EXISTS logs (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, level TEXT, msg TEXT);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""

DEFAULT_SETTINGS = {
    "steps_entity": "",                 # auto-discovered google_health steps sensor
    "legacy_steps_entities": [],        # e.g. old Fitbit integration sensors (history only)
    "sync_entity": "",                  # tracker last-sync sensor
    "timezone": "",                     # "" = Home Assistant's time zone
    "clock_time": "device",             # "device" = tracker's own local time (travel-aware); "timezone" = fixed zone
    "update_hour": 4,                   # local hour of the daily update
    "update_interval_hours": 24,
    "analysis_windows": [7, 30, 90, 365],
    "default_window": 30,
    "baseline_start": "",               # "" = first valid day
    "baseline_end": "",                 # "" = baseline_start + 89 days
    "min_wear_minutes": 600,            # paper: >= 10 h wear time
    "min_daily_steps": 100,             # paper: >= 100 steps
    "epoch_min_wear_fraction": 0.5,     # epoch needs >= 50 % worn minutes
    "min_valid_day_fraction": 0.7,      # block/window needs >= 70 % valid days
    "profile_min_day_fraction": 0.5,
    "block_days": 30,                   # paper: aggregated monthly
    "min_block_fraction": 0.5,
    "bootstrap_reps": 200,
    "fpca_n_basis": 9,
    "fpca_components": 4,
    "fpca_min_coverage": 0.9,
    "fpca_min_days": 30,
    "backfill_start": "",               # "" = earliest date the API has
    "refetch_days": 3,
    "use_ha_history_fallback": False,
    "device_filter": "",                # "" = auto (dominant device per day)
}

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


def conn() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            os.makedirs(DATA_DIR, exist_ok=True)
            _conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
            _conn.execute("PRAGMA journal_mode=WAL")
            _conn.execute("PRAGMA synchronous=NORMAL")
            _conn.executescript(SCHEMA)
        return _conn


def execute(sql, params=()):
    with _lock:
        c = conn()
        cur = c.execute(sql, params)
        c.commit()
        return cur


def executemany(sql, rows):
    with _lock:
        c = conn()
        c.executemany(sql, rows)
        c.commit()


def query(sql, params=()):
    with _lock:
        return conn().execute(sql, params).fetchall()


def log(level: str, msg: str):
    print(f"[{level}] {msg}", flush=True)
    try:
        execute("INSERT INTO logs(ts, level, msg) VALUES (?,?,?)", (time.time(), level, msg))
        execute("DELETE FROM logs WHERE id < (SELECT MAX(id) - 2000 FROM logs)")
    except Exception:  # pragma: no cover
        pass


def meta_get(key, default=None):
    r = query("SELECT value FROM meta WHERE key=?", (key,))
    return json.loads(r[0][0]) if r else default


def meta_set(key, value):
    execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?,?)", (key, json.dumps(value)))


def result_get(key):
    r = query("SELECT json FROM results WHERE key=?", (key,))
    return json.loads(r[0][0]) if r else None


def result_set(key, obj):
    execute("INSERT OR REPLACE INTO results(key, json, created) VALUES (?,?,?)",
            (key, json.dumps(obj, allow_nan=False, default=str), time.time()))


def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_PATH) as f:
            s.update(json.load(f))
    except FileNotFoundError:
        pass
    except Exception as e:  # corrupt file: keep defaults, say so
        log("error", f"settings.json unreadable ({e}); using defaults")
    return s


def save_settings(s: dict):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = SETTINGS_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, indent=2)
    os.replace(tmp, SETTINGS_PATH)

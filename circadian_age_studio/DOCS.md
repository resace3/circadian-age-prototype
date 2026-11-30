# Circadian Age Studio

A Home Assistant add-on that computes the circadian rest-activity rhythm (CRAR) biomarkers studied by
**Shim & Onnela, "Longitudinal digital phenotyping of activity rhythms and biological aging using commercial
wearables", Nature Communications 17:10155 (2026), doi:10.1038/s41467-026-76147-6**, from your own Fitbit
data, and shows them in a simple dashboard (light or dark, following your system) through Ingress.

It is an independent, unofficial implementation written from the paper's published Methods, tables and Source
Data. It is not the authors' code and is not affiliated with or endorsed by the authors.

## Getting started
1. Open **Circadian Age** in the sidebar. If Google Health isn't connected yet, the Connect screen links to Home
   Assistant's *Add integration → Google Health* flow. Sign in with the Google account your Fitbit uses (read-only).
2. Press **Start import**. Minute-level history is downloaded once (about 30–60 min for two years), then the
   add-on updates daily.
3. The **Dashboard** then shows the paper's ten biomarkers grouped as *Activity strength* (MESOR, amplitude, M10,
   relative amplitude), *Timing* (acrophase, M10 start, L5 start) and *Regularity & rest* (IS, IV, L5). Each has
   a 95 % CI, a 12-month sparkline and a trend. Click a card for its definition, values across 7/30/90/365 days,
   the monthly chart and what the study found (population associations only).

Deeper pages are in the sidebar: **Trends**, **Compare periods** (against a personal baseline), **Daily patterns**
(personal functional PCA), **The study**, **Data & sync** and **Settings**.

Access: the panel is admin-only. The `allowed_users` option (empty by default) can further restrict it to named
Home Assistant users.

> **Scientific integrity.** This is a digital-phenotyping research tool, **not** a biological-age calculator.
> It never computes a biological age, never converts the paper's population odds ratios into a personal risk,
> never fills in missing data, and reports "insufficient data" instead of an estimate when the quality
> thresholds are not met.

---

## 1. Architecture

```
Home Assistant                       Add-on container (local_circadian_age_studio)
──────────────                       ─────────────────────────────────────────────
google_health integration ──token──▶ google_health.py  ── HTTPS ─▶ health.googleapis.com (read-only)
 (.storage, mounted read-only)          minute steps + 1-min heart-rate roll-ups
recorder history API ───────────────▶ ha.py             (steps counters, tracker last-sync sensor)
entity registry (read-only) ────────▶ discovery
                                      ingest.py  ─▶ SQLite /data/circadian.db
                                                      minutes, api_days, ha_obs, ha_daily,
                                                      ha_intervals, sync_obs, day_epochs, results, logs
                                      circadian.py / fpca.py / analysis.py  (NumPy + SciPy)
                                      main.py  FastAPI ─▶ Ingress ─▶ React (htm, no build) + Plotly
```

* **Backend:** Python 3.12, FastAPI + uvicorn, NumPy, SciPy, SQLite (WAL). One process, one worker.
* **Frontend:** React 18 + htm + Plotly (cartesian bundle), vendored into `app/static/vendor` – the browser loads
  nothing from the internet.
* **Scheduling:** a background thread runs a full update at start-up if none has ever run, then daily at
  `update_hour` (default 04:00 local), or every `update_interval_hours` if < 24. If the add-on was stopped at the
  scheduled time, the missed update runs when it starts again. A failed update is retried after an hour.
  *Settings → Refresh data now* runs one immediately.
* **Access control:** requests are accepted only from the Ingress proxy (172.30.32.2); the panel is admin-only;
  the `allowed_users` option (empty by default) additionally restricts which Home Assistant user names may open it.
* **Storage:** everything lives in the add-on's `/data` (included in HA backups). Nothing is sent anywhere except
  read requests to `health.googleapis.com` and the local HA API.

### Files
| Path | Purpose |
|---|---|
| `app/google_health.py` | Google Health API client (token reuse, steps list, heart-rate roll-up, day bounds) |
| `app/ha.py` | HA REST access, entity discovery, recorder history, cumulative-counter conversion |
| `app/ingest.py` | Pipeline: HA history → API backfill/refresh → per-day epoch matrices; scheduler |
| `app/circadian.py` | Cosinor, M10/L5, RA, IS, IV, block aggregation, bootstrap CIs |
| `app/fpca.py` | Fourier-basis smoothing and functional PCA |
| `app/analysis.py` | Windows, monthly/rolling series, baseline, FPCA results, quality summary |
| `app/research.py`, `app/paper_source_data.json` | Published tables / Source Data of the paper |
| `app/main.py` | FastAPI routes, settings, CSV export |
| `tests/` | Synthetic-pattern and conversion tests (`python -m unittest discover -s tests`, 27 tests) |

---

## 2. Data acquisition

### What Home Assistant has
| Entity (typical) | Integration | Nature |
|---|---|---|
| `sensor.<name>_steps` | google_health | daily cumulative counter (`total_increasing`), polled every 15 min |
| `sensor.<name>_steps` | fitbit (legacy integration, history only) | daily cumulative counter, polled every 30 min |
| `sensor.<tracker>_last_sync_time` | google_health | time of the tracker's last sync |

Entities are discovered automatically and can be changed in Settings.

The recorder writes a row **only when the value changes**, and the counter changes only when the tracker syncs
with the phone (typically about once an hour). A row's timestamp is therefore when HA *noticed* a sync, not when
the steps happened. This is far too coarse and too delayed for 10-min or 5-min epochs.

### Higher-resolution source: the Google Health API
The Google Health integration already holds a read-only OAuth grant (`activity_and_fitness.readonly`,
`health_metrics_and_measurements.readonly`, …). The same API exposes:

* `GET v4/users/me/dataTypes/steps/dataPoints` – **1-minute step records** from the tracker, time-stamped when
  the steps happened, including explicit zero-step minutes. History can reach back years (the add-on probes month
  by month for the true start). It also covers days when Home Assistant recorded nothing, for example while an
  integration was broken.
* `POST v4/users/me/dataTypes/heart-rate/dataPoints:rollUp` with `windowSize: 60s` – per-minute heart-rate
  summaries, used as **wear time** (Fitbit's own wear detection is heart-rate based). Raw heart-rate samples
  (~22/min, ~10 MB/day) are not downloaded.

The add-on **reuses Home Assistant's current access token** by reading it from the read-only mounted config
store. It never refreshes it, never writes it, and never logs or exports it. When it is about to expire, the
add-on waits until Home Assistant's 15-minute poll refreshes it.

### Pipeline
1. Discovery from the entity registry (`google_health`, `fitbit`, `google_fit` platforms) and `/api/states`.
2. Recorder history of the step counters and the sync sensor (incremental, `end_time` always set, `Z` timestamps).
3. Cumulative → interval conversion (`ha.convert_cumulative`), per local day segment:
   * a value **drop on a new local date** = midnight reset; first interval runs from local midnight;
   * rows shortly after midnight (≤ 60 min) whose value has not dropped still belong to the previous day;
   * a new date with no drop after the grace period = missed reset (HA was down over midnight);
   * a drop within the same day = data revision (flagged, no negative increment);
   * `unknown`/`unavailable` = gap (flagged), **never 0**; intervals > 60 min flagged `long`;
   * daily total = last value of the segment.
4. Google Health API backfill (newest day first, ~1.5 s/day), then the last `refetch_days` (3) on every update
   to catch late syncs. A day is *final* once fetched > 48 h after it ended.
5. Per-day epoch matrices (`ingest.build_day`), stored as float32 blobs.
6. Analysis and caching of results.

### Time zones, travel and DST
Each Google Health step record carries the tracker's UTC offset, so days spent in another time zone show up
with a different offset. Forcing those days into one fixed home zone would shift every clock-time metric by the
time difference.

* **Default (`clock_time: device`):** days and clock times use the tracker's own local time, as Fitbit's
  intraday data (and therefore the paper) does. Heart-rate-only minutes take the nearest step record's offset.
* When the offset changes (DST, travel), a civil day is 23–27 h long. Duplicated clock minutes are averaged, and
  skipped ones stay missing.
* **Option `clock_time: timezone`:** use one fixed IANA zone instead (default Home Assistant's, via `zoneinfo`).
* The Data Quality tab lists how many days were analysed in each offset.
* Fetch windows are local days in the configured zone. Neighbouring days are rebuilt after each fetch, so a
  civil day spanning two fetch windows is complete.

---

## 3. Methodology

### Valid days and epochs
* **Worn minute:** Google Health has a heart-rate value in that minute, or a step record > 0. An unworn minute
  is *unknown*, not zero.
* **Valid day (paper):** ≥ 600 worn minutes (10 h) and ≥ 100 steps over the local day. The current day is never
  valid while it is still in progress.
* **Epochs (paper):** 10-min for CRAR metrics, 5-min (288/day) for fPCA. An epoch with ≥ 50 % worn minutes gets
  *mean steps per worn minute × epoch length*. Otherwise it is missing.

### Biomarkers (`circadian.py`)
| Metric | Implementation |
|---|---|
| MESOR, amplitude, acrophase | Single-component cosinor, fixed 24 h period: `y = M + b·cos(ωt) + g·sin(ωt)` fitted by OLS to every observed 10-min epoch (t = epoch midpoint). Amplitude `√(b²+g²)`, acrophase `atan2(g,b)/ω` (clock time of the peak). With a fixed period this is the exact solution the paper's iterative least squares converges to. |
| M10, L5, start times | Average 24 h profile (each clock slot needs observations on ≥ 50 % of the days); maximum 10-h / minimum 5-h moving mean with windows wrapping across midnight; start = clock time of the window's first epoch. Not estimated if any slot is unobserved. |
| RA | (M10 − L5)/(M10 + L5) |
| IS | n·Σₕ(x̄ₕ − x̄)² / (p·Σᵢ(xᵢ − x̄)²), p = 144 |
| IV | mean squared successive difference / variance; pairs within a day and across midnight only for consecutive calendar days |

**Aggregation (paper: "computed from 10 min epoch data, aggregated monthly, and then averaged across each calendar
year").**
* Windows ≤ 30 days are estimated directly.
* Longer windows (90, 365 days) are split into consecutive 30-day blocks ending at the window end. Each block is
  estimated separately, and the block estimates are averaged, using circular means for clock times. A block needs
  ≥ 70 % valid days, and a window needs ≥ 50 % usable blocks.
* The longitudinal series are calendar-month estimates, plus a rolling 30-day estimate stepped weekly.
* Trends are Theil–Sen slopes over complete months.

**Uncertainty.** A day-level bootstrap (200 replicates, days resampled within each block) gives 95 % percentile
intervals, circular for clock times. IS is the exception: resampling duplicates days and IS is biased upward by
duplicates, so its interval is the estimate ± 1.96 × bootstrap SE. The CIs reflect sampling of days only.

**Baseline.** Configurable. The default is the first 90 days of valid data, clamped to the available data.
Changes are shown as absolute and % differences. "SD of baseline months" is the change divided by the SD of the
baseline's 30-day block estimates.

### Functional PCA (`fpca.py`)
* Each valid day's 288 five-minute epochs are least-squares projected (observed epochs only; days need ≥ 90 %
  coverage) onto an **orthonormal Fourier basis with 9 terms** (constant + 4 harmonics). This follows the paper's
  "nine-term Fourier basis", read as scikit-fda's `FourierBasis(n_basis=9)`.
* Because the basis is orthonormal, FPCA of the smoothed curves equals PCA of the coefficient vectors. This is the
  same computation scikit-fda's `FPCA` performs on an `FDataBasis` without a roughness penalty, implemented in
  NumPy to avoid a heavy dependency.
* Four components are kept, as in the paper. Sign convention: PC1 has a positive integral, and the other PCs are
  positive at their largest-magnitude point.
* The dashboard shows the mean function, eigenfunctions, mean ± 2√λ·ξ curves, explained variance, daily and
  monthly scores, reconstructions with 1–4 components, and an automatic plain-language description (where each
  eigenfunction is positive or negative and its strongest correlate among daily metrics).

---

## 4. Differences from the original study (deliberate and documented)

| Topic | Paper | This add-on | Why |
|---|---|---|---|
| Data | Fitbit intraday steps via All of Us BYOD | Fitbit 1-min steps via Google Health API | Same device family and stream, a different access path |
| Clock time | Fitbit local time (implicit) | tracker-reported local time (default) or a fixed zone | Same convention; handles travel |
| Wear time | Device-reported, day level only (paper notes intraday non-wear is not captured) | Minute-level from heart-rate presence; unworn epochs are missing | More conservative; avoids reading non-wear as rest |
| Epoch with partial wear | not described | ≥ 50 % worn → rate-scaled, else missing | Avoid zero-filling |
| Units of MESOR/amplitude/M10/L5 | **not stated**; Fig. 3 values (M10 ≈ 3,000) imply 10-min counts summed over a month | per-day steps per 10-min epoch | Interpretable per-day unit. Intensity values are **not on the paper's scale** and are never compared numerically |
| Aggregation | monthly → calendar-year mean, per participant-year | ≤ 30-day windows direct; longer windows = mean of 30-day blocks; calendar months as the series | Rolling personal windows instead of participant-years |
| Window-length dependence | — | IS shrinks and IV changes with window length (finite-sample) | Compare IS/IV only across equal windows |
| M10/L5 window wrapping, start-time units | not stated | circular windows, clock hours 0–24, circular means | Standard practice |
| Cosinor | CosinorPy, iterative LS | closed-form OLS (identical optimum for fixed period) | No extra dependency |
| fPCA unit | participant-year profiles, population of 2,222 | **days of one person** | Population eigenfunctions not published |
| fPCA software | scikit-fda 0.10.1 | NumPy (mathematically equivalent, see above) | Lightweight on small Home Assistant hosts |
| Outcome | PhenoAge acceleration, logistic/GLMM | **none** | No blood biomarkers; biological age is never computed |
| pandas | used by the authors | not used | Not needed; keeps the image small |

**Population FPCA scores are not computed.** The paper's Source Data (Fig. 2) contains only the mean profile and
high/low-score group means, not the eigenfunctions or basis coefficients. Your days therefore cannot be projected
onto the published components, and the paper's fPC odds ratios do not apply to the personal components.

---

## 5. The study page – how to read it
* Odds ratios come from Table 2 (baseline / 5-year follow-up logistic models) and Table 3 (GLMMs with participant
  random intercepts). β is from Supplementary Table 4 (within-person Δ–Δ regression). Year-1 group means come from
  the Fig. 3 Source Data.
* All ORs are **per one-quartile-category increase in the population distribution**, adjusted for demographic,
  socioeconomic and clinical covariates. They are observational between-person associations in a mostly older,
  female, white cohort. They do not say how *your* aging would change if *your* metric changed. They are shown
  next to your values only as context.
* The table reproduces published numbers verbatim, including one internally inconsistent interval (Supplementary
  Table 4, M10: β −0.374, CI −0.940 to −0.207).

---

## 6. Data & sync page
It shows:
* the discovered entities;
* recorder history per counter (rows, unavailable rows, sampling interval, reset/gap/revision flags);
* API coverage (days, devices, multi-minute records);
* tracker synchronisation (gap between syncs, HA detection lag, last sync);
* API vs HA daily-total agreement;
* every day's validity and its reason;
* whether each biomarker is estimable in each window;
* the preprocessing decisions and the analysis log.

---

## 7. Settings and export
Every threshold in the tables above is configurable (Settings page). Changing wear/step thresholds, the time zone,
the device filter or the fallback rebuilds all epochs. You can also set the steps/sync entities, the baseline
period, the analysis windows, the update schedule and the backfill start, and trigger a manual refresh.

CSV exports:
* daily summary;
* 10-min epoch matrix;
* monthly biomarkers with CIs;
* personal FPCA scores;
* raw minute data.

**Optional HA-history fallback** (off by default): days without API data can be filled from counter increments.
An increment is spread evenly only over intervals ≤ 60 min. Longer non-zero intervals stay unknown, and these
days carry no wear information. Use it only if the API becomes unavailable.

---

## 8. Limitations
* Step counts miss non-stepping activity (for example cycling, swimming or strength training).
* Heart-rate wear detection can misclassify a tracker lying still on a charger as worn, or vice versa during
  optical dropouts.
* One person's day-to-day variation is not the between-person variation the paper studied; individual trends are
  descriptive.
* The token-reuse approach depends on the Google Health integration staying configured. If it is removed or
  re-authenticated with fewer scopes, the API stage logs a warning and the analysis keeps using stored data.
* The nine-term Fourier smoother can dip slightly below zero at night (ringing). This is inherent to the
  paper's basis choice and only affects display/FPCA, not the CRAR metrics.

## 9. Build notes
* No `build.yaml`: the Dockerfile's `ARG BUILD_FROM=python:3.12-slim-bookworm` default is used (a bare image name
  in `build.yaml` fails Supervisor's validation and silently falls back to an image without Python).
* Wheels only (`--only-binary=:all:`), so nothing is compiled on the Home Assistant host.
* Tests run inside the image: `docker exec app_local_circadian_age_studio python -m unittest discover -s /app/tests`.

## 1.1.1 (2026-11-30)
- Fix: the daily update never ran. The scheduler moved the due time to the next day at the very moment it was
  reached. A slot missed while the add-on was stopped now runs at start-up, and a failed update is retried after
  an hour instead of every minute.
- Fix: Supplementary Table 5 (IPTW) values for IS and IV were missing from the reference tables.
- Fix: with the HA-history fallback on, days the API returned empty are now filled too.
- Privacy: the Google account name and config-entry id are no longer shown or returned by the API. The
  documentation no longer contains anyone's entity names, results or travel history.

## 1.1.0 (2026-11-26)
- New SaaS-style interface: Connect Google Health → import → dashboard onboarding; sidebar navigation;
  light/dark themes (follows the system, with a toggle); dashboard of the ten biomarkers in plain language with
  CIs, sparklines and trends; per-metric detail drawer; mobile layout.
- New `/api/connection` endpoint (integration status, import progress; no secrets).
- `allowed_users` now defaults to empty (admin-only panel). Check it after updating: an update can reset it.

## 1.0.0 (2026-11-26)
- Clock time follows the tracker's reported UTC offset (travel-aware); fixed-zone option; automatic epoch rebuild on logic changes.
- First release: Google Health API minute-level backfill + HA recorder cross-checks, paper-aligned CRAR metrics with
  bootstrap CIs, monthly/rolling trends, personal FPCA, research findings, data quality, settings, CSV export.

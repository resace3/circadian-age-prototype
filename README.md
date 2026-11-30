# Circadian Age Prototype

**An unofficial prototype implementation of the rest-activity rhythm analysis from:**

> **Jinjoo Shim & Jukka-Pekka Onnela**, "Longitudinal digital phenotyping of activity rhythms and biological aging
> using commercial wearables", ***Nature Communications*** 17:10155 (2026).
> [doi:10.1038/s41467-026-76147-6](https://doi.org/10.1038/s41467-026-76147-6)

All of the science here comes from Shim and Onnela's paper: the ten circadian rest-activity rhythm (CRAR)
biomarkers, the valid-day rule, the 10-minute and 5-minute epochs, the nine-term Fourier functional PCA, and
every published odds ratio shown in the app. This repository only re-implements their published Methods so that
one person can compute the same measures from their own Fitbit data in Home Assistant.

**This is not the authors' code** and it is **not affiliated with or endorsed by the authors** or their
institutions. The paper's own analysis code runs inside the All of Us Researcher Workbench and is available to
approved users from the corresponding author. Please cite the paper, not this repository (see
[CITATION.cff](CITATION.cff)).

> **Not a biological-age calculator and not a medical device.** The app never computes a biological age or
> PhenoAge, and never turns the paper's population odds ratios into a personal risk. It reports "insufficient
> data" instead of guessing.

---

## What it does

A Home Assistant add-on (shown in Home Assistant as **Circadian Age Studio**) that:

1. Downloads your **minute-level Fitbit step records** and per-minute heart-rate presence (used as wear time) from
   the Google Health API. It reuses the read-only sign-in of Home Assistant's built-in **Google Health**
   integration.
2. Applies the paper's rules: a valid day has ≥ 10 h wear and ≥ 100 steps; 10-min epochs for CRAR metrics; 5-min
   epochs for functional PCA.
3. Computes the paper's ten biomarkers with bootstrap 95 % confidence intervals for 7, 30, 90 and 365 days and for
   every calendar month:

   | Group | Biomarkers |
   |---|---|
   | Intensity | MESOR, amplitude (cosinor), M10, relative amplitude |
   | Timing | acrophase, M10 start time, L5 start time |
   | Regularity and rest | interdaily stability (IS), intradaily variability (IV), L5 |

4. Fits a **personal** functional PCA of your own days (nine-term Fourier basis, four components, as in the
   paper).
5. Shows the paper's population findings (Tables 2 and 3; Supplementary Tables 4, 5 and 7; Source Data) next to
   your own values, clearly labelled as population associations.

Everything runs locally. Your data stays in the add-on's storage, and the only outside requests are read-only
calls to `health.googleapis.com`.

## Where it differs from the paper

The paper analysed 2,222 All of Us participants by participant-year. This prototype analyses one person's rolling
windows, so some choices had to be made where the paper is silent. All of them are documented in
[DOCS.md §4](circadian_age_studio/DOCS.md#4-differences-from-the-original-study-deliberate-and-documented).
The main ones:

- **Units.** The paper does not state the units of MESOR, amplitude, M10 and L5. This app reports per-day steps per
  10-minute epoch, so intensity values are **not on the paper's scale** and are never compared with it.
- **Wear time.** It is measured per minute from heart-rate presence, so unworn minutes are missing, not zero.
- **Functional PCA.** It is personal, not population-level. The paper's eigenfunctions were not published, so your
  days cannot be scored on the paper's fPC1–fPC4.
- **Biological age.** There is no blood-biomarker outcome, so none is computed.

## Install

Requirements: Home Assistant OS or Supervised (add-ons/apps support), the **Google Health** integration set up
with the Google account your Fitbit uses, and an `aarch64` or `amd64` host.

1. **Settings → Add-ons → Add-on Store → ⋮ → Repositories** (called *Apps* in newer Home Assistant versions), add
   `https://github.com/resace3/circadian-age-prototype`.
2. Install **Circadian Age Studio** and start it. The panel **Circadian Age** appears in the sidebar for admins.
3. Press **Start import**. The first import of about two years of minute data takes 30–60 minutes. After that it
   updates daily at 04:00.

Full documentation, methodology and limitations: [circadian_age_studio/DOCS.md](circadian_age_studio/DOCS.md).

## Repository layout

```
repository.yaml              Home Assistant add-on repository
circadian_age_studio/        the add-on (Dockerfile, config.yaml, DOCS.md)
  app/circadian.py           cosinor, M10/L5, RA, IS, IV, bootstrap
  app/fpca.py                Fourier-basis functional PCA
  app/research.py            the paper's published tables (CC BY 4.0)
  app/paper_source_data.json subset of the paper's Source Data (CC BY 4.0)
  tests/                     27 unit tests on synthetic data
```

Run the tests: `python -m unittest discover -s circadian_age_studio/tests` (needs NumPy and SciPy).

## Credits and licences

- Science, methods and published results: **Jinjoo Shim and Jukka-Pekka Onnela**, *Nature Communications* (2026),
  published under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The tables and Source Data subsets
  bundled here are attributed and described in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Bundled libraries: React (MIT), htm (Apache 2.0), plotly.js (MIT). See
  [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Status: research prototype. Use at your own risk.

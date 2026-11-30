"""Published population-level findings of Shim & Onnela (Nat Commun 2026).

Numbers are transcribed from the article (Tables 2 and 3) and its
Supplementary Information (Supplementary Tables 4, 5 and 7) and Source Data
(Fig. 2, Fig. 3, Supplementary Figs. 4 and 10).  They describe associations in
2,222 All of Us participants; they are NOT individual risk estimates.
"""
import json
import os

PAPER = {
    "title": "Longitudinal digital phenotyping of activity rhythms and biological aging using commercial wearables",
    "authors": "Jinjoo Shim, Jukka-Pekka Onnela",
    "journal": "Nature Communications 17:10155 (2026)",
    "doi": "10.1038/s41467-026-76147-6",
    "url": "https://doi.org/10.1038/s41467-026-76147-6",
    "pmc": "https://pmc.ncbi.nlm.nih.gov/articles/PMC13601627/",
    "cohort": "All of Us Research Program, Fitbit BYOD; N = 2,222 participants, 8,447 person-years; "
              "mean age 60.6 y; 68.5 % female; 82.8 % white; mean follow-up 6.84 y.",
    "outcome": "Fast aging = PhenoAge acceleration (residual of PhenoAge regressed on chronological age) > 0. "
               "PhenoAge uses 9 clinical blood biomarkers + chronological age (Levine 2018).",
    "effect_scale": "Odds ratios are per one-quartile-category increase of the metric's population distribution "
                    "(all metrics were categorised into quartiles before model fitting), adjusted for age, sex, race, "
                    "education, income, employment, lifetime smoking, current alcohol use and comorbidities "
                    "(cancer, CVD, type 2 diabetes).",
    "preprocessing": [
        "Valid wear day: >= 10 h wear time and >= 100 steps (Methods, Fitbit data acquisition).",
        "Participants needed complete step data for a 12-month period within a calendar year.",
        "CRAR metrics computed from 10-min epoch step data, aggregated monthly, then averaged over each calendar year.",
        "Cosinor: single-component, fixed 24 h period, iterative least squares (CosinorPy 3.1).",
        "fPCA: 5-min epochs (288/day), nine-term Fourier basis, eigen-decomposition of the covariance; "
        "4 components kept (51 %, 18 %, 13 %, 6 % = 88 %); scores standardised and categorised into quartiles; scikit-fda 0.10.1.",
    ],
    "limitations": [
        "Observational; reverse causality cannot be excluded.",
        "Cohort mostly female, white and college-educated; male sample small.",
        "Step counts miss non-stepping activity (cycling, resistance training).",
        "Valid-wear criteria use daily totals and do not capture intraday non-wear.",
        "EHR-derived PhenoAge may miss labs done outside routine care; dPhenoAge is a phenotypic marker, not a definitive aging rate.",
    ],
}

# (baseline OR, lo, hi, p), (follow-up OR, lo, hi, p) -> Table 2 ; longitudinal -> Table 3
METRICS = {
    "mesor": {
        "label": "MESOR", "unit": "steps / 10 min", "domain": "Intensity",
        "definition": "Midline Estimating Statistic Of Rhythm: the rhythm-adjusted mean activity level of the fitted 24 h cosine.",
        "calculation": "OLS fit of y = M + b cos(2πt/24) + g sin(2πt/24) to all observed 10-min epochs of the valid days; MESOR = M.",
        "t2_base": (0.778, 0.717, 0.845, "2.09e-9"), "t2_fu": (0.787, 0.680, 0.910, "0.001"),
        "t3": (0.576, 0.475, 0.699, "2.18e-8"), "s4": (-0.427, -0.793, -0.060, "0.023"),
        "s7_long": (-0.756, -0.947, -0.564, "1.01e-14"), "s5": (0.635, 0.553, 0.728, "9.50e-11"),
        "fig3": "MESOR", "direction": "Higher MESOR was associated with lower odds of fast aging.",
    },
    "amplitude": {
        "label": "Amplitude", "unit": "steps / 10 min", "domain": "Intensity",
        "definition": "Half the peak-to-trough range of the fitted 24 h cosine (strength of the rhythm).",
        "calculation": "sqrt(b² + g²) from the same cosinor fit.",
        "t2_base": (0.781, 0.718, 0.847, "4.51e-9"), "t2_fu": (0.831, 0.721, 0.958, "0.011"),
        "t3": (0.598, 0.494, 0.723, "1.21e-7"), "s4": (-0.627, -0.992, -0.261, "0.001"),
        "s7_long": (-0.786, -0.973, -0.599, "1.75e-16"), "s5": (0.603, 0.525, 0.692, "7.00e-13"),
        "fig3": "Amplitude", "direction": "Higher amplitude was associated with lower odds of fast aging.",
    },
    "acrophase": {
        "label": "Acrophase", "unit": "clock time", "domain": "Timing",
        "definition": "Clock time of the peak of the fitted 24 h cosine.",
        "calculation": "atan2(g, b)·24/2π, wrapped to 0-24 h; window averages use the circular mean.",
        "t2_base": (1.109, 1.024, 1.200, "0.011"), "t2_fu": (1.014, 0.887, 1.161, "0.835"),
        "t3": (1.221, 1.015, 1.468, "0.034"), "s4": (0.185, -0.184, 0.554, "0.326"),
        "s7_long": (0.096, -0.046, 0.238, "0.187"), "s5": (1.213, 1.057, 1.391, "0.006"),
        "fig3": "Acrophase", "direction": "Later acrophase was associated with higher odds of fast aging.",
    },
    "m10": {
        "label": "M10", "unit": "steps / 10 min", "domain": "Intensity",
        "definition": "Mean activity of the most active 10 consecutive hours of the average 24 h profile.",
        "calculation": "Average 24 h profile of 10-min epochs over the valid days; maximum 10 h (60-epoch) circular moving mean.",
        "t2_base": (0.762, 0.703, 0.829, "1.03e-10"), "t2_fu": (0.779, 0.674, 0.901, "0.001"),
        "t3": (0.537, 0.442, 0.652, "3.62e-10"), "s4": (-0.374, -0.940, -0.207, "0.002"),
        "s7_long": (-0.871, -1.063, -0.679, "6.03e-19"), "s5": (0.603, 0.525, 0.692, "6.98e-13"),
        "fig3": "M10", "direction": "Higher M10 was associated with lower odds of fast aging (strongest association).",
    },
    "l5": {
        "label": "L5", "unit": "steps / 10 min", "domain": "Rest",
        "definition": "Mean activity of the least active 5 consecutive hours (usually the night).",
        "calculation": "Minimum 5 h (30-epoch) circular moving mean of the average 24 h profile.",
        "t2_base": (1.047, 0.966, 1.134, "0.266"), "t2_fu": (1.018, 0.891, 1.163, "0.795"),
        "t3": (1.070, 0.974, 1.175, "0.157"), "s4": (-0.173, -0.542, 0.197, "0.360"),
        "s7_long": (-0.063, -0.237, 0.111, "0.478"), "s5": (1.106, 0.964, 1.269, "0.150"),
        "fig3": "L5", "direction": "No statistically significant association.",
    },
    "ra": {
        "label": "Relative amplitude", "unit": "ratio (0-1)", "domain": "Intensity",
        "definition": "Contrast between the active and rest phases.",
        "calculation": "RA = (M10 − L5) / (M10 + L5).",
        "t2_base": (0.829, 0.764, 0.899, "6.26e-6"), "t2_fu": (0.889, 0.776, 1.019, "0.093"),
        "t3": (0.735, 0.610, 0.884, "0.001"), "s4": (-0.101, -0.467, 0.266, "0.591"),
        "s7_long": (-0.401, -0.577, -0.225, "7.98e-6"), "s5": (0.704, 0.613, 0.807, "5.62e-7"),
        "fig3": "RA", "direction": "Higher RA was associated with lower odds of fast aging.",
    },
    "is_": {
        "label": "Interdaily stability", "unit": "0-1", "domain": "Regularity",
        "definition": "How closely each day follows the average daily pattern (day-to-day regularity).",
        "calculation": "IS = n·Σ_h(x̄_h − x̄)² / (p·Σ_i(x_i − x̄)²) over 10-min epochs (p = 144 per day).",
        "t2_base": (0.889, 0.820, 0.964, "0.004"), "t2_fu": (0.879, 0.768, 1.006, "0.061"),
        "t3": (0.910, 0.756, 1.095, "0.319"), "s4": (-0.370, -0.737, -0.002, "0.048"),
        "s7_long": (-0.270, -0.416, -0.123, "3.04e-4"), "s5": (0.799, 0.697, 0.917, "0.001"),
        "fig3": "IS", "direction": "Higher IS was associated with lower odds of fast aging at baseline; not significant longitudinally.",
    },
    "iv": {
        "label": "Intradaily variability", "unit": "0-2", "domain": "Fragmentation",
        "definition": "Fragmentation of activity within the day (frequency of rest/activity transitions).",
        "calculation": "IV = mean squared successive difference / variance over 10-min epochs (Witting 1990).",
        "t2_base": (0.938, 0.866, 1.016, "0.116"), "t2_fu": (0.910, 0.795, 1.042, "0.172"),
        "t3": (0.872, 0.723, 1.053, "0.155"), "s4": (0.272, -0.094, 0.638, "0.145"),
        "s7_long": (-0.020, -0.186, 0.145, "0.809"), "s5": (0.863, 0.731, 1.021, "0.080"),
        "fig3": "IV", "direction": "No statistically significant association.",
    },
    "m10_start": {
        "label": "M10 start time", "unit": "clock time", "domain": "Timing",
        "definition": "Clock time at which the most active 10 h window begins.",
        "calculation": "Start epoch of the maximum 10 h circular window of the average profile.",
        "t2_base": (1.066, 0.983, 1.155, "0.124"), "t2_fu": (1.149, 1.001, 1.318, "0.048"),
        "t3": (1.060, 0.878, 1.279, "0.545"), "s4": (-0.046, -0.416, 0.324, "0.807"),
        "s7_long": (0.192, 0.010, 0.374, "0.039"), "s5": (1.152, 1.004, 1.322, "0.043"),
        "fig3": "M10 Start Time", "direction": "Later M10 onset was associated with higher odds of fast aging at follow-up.",
    },
    "l5_start": {
        "label": "L5 start time", "unit": "clock time", "domain": "Timing",
        "definition": "Clock time at which the least active 5 h window begins (rest onset).",
        "calculation": "Start epoch of the minimum 5 h circular window of the average profile.",
        "t2_base": (1.106, 1.021, 1.198, "0.014"), "t2_fu": (1.122, 0.982, 1.280, "0.09"),
        "t3": (1.082, 0.899, 1.302, "0.405"), "s4": (0.420, 0.053, 0.786, "0.025"),
        "s7_long": (0.117, -0.052, 0.285, "0.175"), "s5": (1.154, 1.006, 1.324, "0.041"),
        "fig3": "L5 Start Time", "direction": "Later L5 onset was associated with higher odds of fast aging at baseline.",
    },
}

FPCS = {
    "fPC1": {"variance": 0.51, "t2_base": (0.810, 0.745, 0.878, "4.94e-7"), "t2_fu": (0.806, 0.697, 0.933, "0.004"),
             "t3": (0.631, 0.526, 0.757, "7.13e-7"), "s5": (0.740, 0.639, 0.858, "6.58e-5"),
             "meaning": "Overall daytime activity amplitude; higher scores = more activity. Fast agers had lower fPC1."},
    "fPC2": {"variance": 0.18, "t2_base": (1.044, 0.965, 1.130, "0.287"), "t2_fu": (0.974, 0.853, 1.169, "0.699"),
             "t3": (0.983, 0.825, 1.172, "0.851"), "s5": (1.129, 0.973, 1.309, "0.109"),
             "meaning": "Timing of activity onset; lower scores = delayed transition from rest to activity."},
    "fPC3": {"variance": 0.13, "t2_base": (0.956, 0.884, 1.035, "0.265"), "t2_fu": (0.909, 0.799, 1.036, "0.152"),
             "t3": (0.955, 0.801, 1.140, "0.611"), "s5": (0.965, 0.833, 1.119, "0.639"),
             "meaning": "Timing of peak activity: morning- versus evening-dominant patterns."},
    "fPC4": {"variance": 0.06, "t2_base": (1.003, 0.927, 1.086, "0.934"), "t2_fu": (0.978, 0.857, 1.108, "0.694"),
             "t3": (1.022, 0.857, 1.219, "0.807"), "s5": (1.163, 1.002, 1.349, "0.047"),
             "meaning": "Biphasic versus monophasic daily structure."},
}

_src = json.load(open(os.path.join(os.path.dirname(__file__), "paper_source_data.json")))
FIG2_PROFILE = _src["fig2_profile"]          # [time_min, mean steps per 5-min epoch], 20-min spacing
FIG3_YEAR1 = _src["fig3_year1"]
SFIG10 = {k.strip(): v for k, v in _src["sfig10"]}
SFIG4 = {"header": _src["sfig4_header"], "rows": _src["sfig4"]}

UNITS_NOTE = ("The paper does not state the units of MESOR, amplitude, M10 and L5. Its Fig. 3 means "
              "(e.g. M10 ≈ 2,700-3,100, MESOR ≈ 1,500-1,800 with ~7,700 steps/day) are ~30× larger than "
              "per-day steps per 10-min epoch, consistent with 10-min counts summed over the days of a month. "
              "This add-on reports per-day steps per 10-min epoch, so intensity values are not on the paper's scale. "
              "Unit-free metrics (RA, IS, IV, clock times) are shown next to the paper's year-1 group means for "
              "context only; their exact aggregation in the paper is not fully specified either.")


def tables():
    return {"paper": PAPER, "metrics": METRICS, "fpcs": FPCS, "fig3_year1": FIG3_YEAR1,
            "sfig10": SFIG10, "sfig4": SFIG4, "units_note": UNITS_NOTE}

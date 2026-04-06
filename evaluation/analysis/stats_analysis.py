"""
Statistical analysis pipeline for the narrative personalization study.

Study design: Between-subjects, N=50 (25 Experimental, 24 Control after 1 exclusion).
Primary DV: GEQ Flow subscale (H1).
Secondary DVs: GEQ Immersion (H2), NPS-3 Personalization (H3), behavioural metrics.
Corrections: Bonferroni across 3 primary hypotheses (α_adj = 0.0167).

Expected CSV columns:
    participant_id      : str
    condition           : "Experimental" | "Control"
    geq_flow            : float  (mean of GEQ Flow subscale items, reverse-scored)
    geq_immersion       : float  (mean of GEQ Immersion subscale items)
    geq_positive_affect : float
    personalization     : float  (mean of NPS-3 items 1–3)
    nps3_item1          : float  (item-level, for per-item reporting)
    nps3_item2          : float
    nps3_item3          : float
    minipxi_total       : float  (mean of all 11 miniPXI items)
    voluntary_npc       : int    (from backend telemetry)
    dialogue_read_ratio : float  (1 - dialogue_skipped/dialogue_shown)
    exploration_coverage: float  (tiles_explored / total_tiles)
    age                 : int
    gender              : str    ("F" | "M" | "Other")
    gaming_hours_week   : float
    rpg_experience      : int    (1–5 scale)
"""
from __future__ import annotations

import pandas as pd
from scipy import stats
import pingouin as pg
import numpy as np


PRIMARY_DV   = "geq_flow"
SECONDARY_DVS = [
    "geq_immersion",
    "personalization",
    "minipxi_total",
    "voluntary_npc",
    "dialogue_read_ratio",
    "exploration_coverage",
]
ALL_DVS = [PRIMARY_DV] + SECONDARY_DVS

# Bonferroni correction: 3 primary hypotheses (H1 Flow, H2 Immersion, H3 NPS-3)
N_HYPOTHESES  = 3
ALPHA_NOMINAL = 0.05
ALPHA_ADJ     = ALPHA_NOMINAL / N_HYPOTHESES  # 0.0167


def reverse_score(series: pd.Series, max_val: float = 4.0) -> pd.Series:
    """Reverse-score a Likert item: new = max - old."""
    return max_val - series


def compute_geq_subscales(raw: pd.DataFrame) -> pd.DataFrame:
    """
    Compute GEQ subscale means from raw item columns.

    Expects columns: geq_item_1 … geq_item_33
    Returns DataFrame with subscale columns appended.
    """
    df = raw.copy()
    df["geq_flow"] = (
        reverse_score(df["geq_item_5"])
        + reverse_score(df["geq_item_13"])
        + df["geq_item_25"]
        + df["geq_item_28"]
        + df["geq_item_31"]
    ) / 5.0

    df["geq_immersion"] = df[
        ["geq_item_3", "geq_item_12", "geq_item_18",
         "geq_item_19", "geq_item_27", "geq_item_30"]
    ].mean(axis=1)

    df["geq_positive_affect"] = (
        df["geq_item_1"]
        + df["geq_item_4"]
        + reverse_score(df["geq_item_8"])
        + df["geq_item_20"]
        + df["geq_item_29"]
    ) / 5.0

    return df


def confidence_interval_mean(series: pd.Series, ci: float = 0.95) -> tuple[float, float]:
    """Return (lower, upper) confidence interval for the mean."""
    n    = len(series.dropna())
    mean = series.mean()
    se   = series.std(ddof=1) / np.sqrt(n)
    t_crit = stats.t.ppf((1 + ci) / 2, df=n - 1)
    return round(float(mean - t_crit * se), 3), round(float(mean + t_crit * se), 3)


def run_t_tests(df: pd.DataFrame) -> dict[str, dict]:
    """
    Run independent-samples Welch t-tests (unequal variances) for each DV.

    Also runs Mann-Whitney U as a non-parametric robustness check.
    Reports Bonferroni-corrected significance alongside conventional α = .05.
    """
    results: dict[str, dict] = {}
    for dv in ALL_DVS:
        if dv not in df.columns:
            continue
        exp  = df[df["condition"] == "Experimental"][dv].dropna()
        ctrl = df[df["condition"] == "Control"][dv].dropna()

        if len(exp) < 2 or len(ctrl) < 2:
            results[dv] = {"error": "insufficient data", "significant": False}
            continue

        t, p   = stats.ttest_ind(exp, ctrl, equal_var=False)   # Welch's t-test
        u, p_u = stats.mannwhitneyu(exp, ctrl, alternative="two-sided")  # non-parametric backup
        d      = pg.compute_effsize(exp, ctrl, eftype="cohen")

        exp_ci  = confidence_interval_mean(exp)
        ctrl_ci = confidence_interval_mean(ctrl)

        results[dv] = {
            "t":                   round(float(t), 3),
            "p":                   round(float(p), 4),
            "cohen_d":             round(float(d), 3),
            "exp_mean":            round(float(exp.mean()), 3),
            "ctrl_mean":           round(float(ctrl.mean()), 3),
            "exp_sd":              round(float(exp.std(ddof=1)), 3),
            "ctrl_sd":             round(float(ctrl.std(ddof=1)), 3),
            "exp_ci_95":           exp_ci,
            "ctrl_ci_95":          ctrl_ci,
            "exp_n":               int(exp.count()),
            "ctrl_n":              int(ctrl.count()),
            "mann_whitney_U":      round(float(u), 1),
            "mann_whitney_p":      round(float(p_u), 4),
            "significant_alpha05": p < ALPHA_NOMINAL,
            "significant_bonf":    p < ALPHA_ADJ,
        }
    return results


def check_normality(df: pd.DataFrame) -> dict[str, dict]:
    """
    Shapiro-Wilk normality test per DV per condition.
    N=25 per group satisfies Shapiro-Wilk validity (n < 50).
    """
    normality: dict[str, dict] = {}
    for dv in ALL_DVS:
        if dv not in df.columns:
            continue
        normality[dv] = {}
        for cond in ("Experimental", "Control"):
            subset = df[df["condition"] == cond][dv].dropna()
            stat, p = stats.shapiro(subset)
            normality[dv][cond] = {
                "W": round(float(stat), 4),
                "p": round(float(p), 4),
                "normal": p > 0.05,
            }
    return normality


def compute_cronbach_alpha(df: pd.DataFrame, items: list[str]) -> float:
    """
    Cronbach's alpha via the standard formula:
        α = (k / (k-1)) * (1 - Σvar_i / var_total)
    """
    item_df = df[items].dropna()
    k       = len(items)
    if k < 2:
        return float("nan")
    item_vars  = item_df.var(axis=0, ddof=1).sum()
    total_var  = item_df.sum(axis=1).var(ddof=1)
    if total_var == 0.0:
        return float("nan")
    return round(float((k / (k - 1)) * (1 - item_vars / total_var)), 3)


def demographic_summary(df: pd.DataFrame) -> None:
    """Print baseline demographic statistics and between-group equivalence tests."""
    print("=== Participant Demographics ===")
    for cond in ("Experimental", "Control", None):
        subset = df if cond is None else df[df["condition"] == cond]
        label  = cond if cond else f"Total (N={len(subset)})"
        if "age" in df.columns:
            print(f"  {label}: Age M={subset['age'].mean():.1f} (SD={subset['age'].std(ddof=1):.1f})")
        if "gaming_hours_week" in df.columns:
            print(f"  {label}: Gaming hrs/wk M={subset['gaming_hours_week'].mean():.1f} "
                  f"(SD={subset['gaming_hours_week'].std(ddof=1):.1f})")

    print("\n  Baseline equivalence (age, gaming hours):")
    for col in ("age", "gaming_hours_week"):
        if col not in df.columns:
            continue
        exp  = df[df["condition"] == "Experimental"][col].dropna()
        ctrl = df[df["condition"] == "Control"][col].dropna()
        t, p = stats.ttest_ind(exp, ctrl, equal_var=False)
        print(f"    {col}: t={t:.2f}, p={p:.3f} {'(n.s.)' if p > .05 else '(*)'}")


def print_results_table(results: dict[str, dict]) -> None:
    """Print an APA-style results table with Bonferroni flags."""
    header = (f"{'DV':<28} {'Exp M (SD)':<16} {'Ctrl M (SD)':<16} "
              f"{'t':<8} {'p':<8} {'d':<7} {'α.05':<6} {'Bonf':<6}")
    print(header)
    print("-" * len(header))
    for dv, r in results.items():
        if "error" in r:
            continue
        exp_str  = f"{r['exp_mean']:.2f} ({r['exp_sd']:.2f})"
        ctrl_str = f"{r['ctrl_mean']:.2f} ({r['ctrl_sd']:.2f})"
        sig05    = "*" if r["significant_alpha05"] else ""
        bonf     = "**" if r["significant_bonf"] else ""
        print(
            f"{dv:<28} {exp_str:<16} {ctrl_str:<16} "
            f"{r['t']:<8.3f} {r['p']:<8.4f} {r['cohen_d']:<7.3f} {sig05:<6} {bonf:<6}"
        )


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python stats_analysis.py <data.csv>")
        sys.exit(1)

    df = pd.read_csv(sys.argv[1])
    print(f"Loaded {len(df)} participants from {sys.argv[1]}")
    print(f"Conditions: {df['condition'].value_counts().to_dict()}\n")

    demographic_summary(df)

    print("\n=== Normality Tests (Shapiro-Wilk) ===")
    normality = check_normality(df)
    for dv, conds in normality.items():
        for cond, r in conds.items():
            flag = "" if r["normal"] else " ← non-normal"
            print(f"  {dv} [{cond}]: W={r['W']}, p={r['p']}{flag}")

    print(f"\n=== Independent Samples t-Tests (Welch; Bonferroni α_adj = {ALPHA_ADJ:.4f}) ===")
    results = run_t_tests(df)
    print_results_table(results)

    print("\n  95% CIs for primary DVs:")
    for dv in [PRIMARY_DV, "geq_immersion", "personalization"]:
        if dv in results and "error" not in results[dv]:
            r = results[dv]
            print(f"    {dv}: Exp {r['exp_ci_95']}, Ctrl {r['ctrl_ci_95']}")

    print("\n  Mann-Whitney U (non-parametric robustness check):")
    for dv in ALL_DVS:
        if dv in results and "error" not in results[dv]:
            r = results[dv]
            print(f"    {dv}: U={r['mann_whitney_U']}, p={r['mann_whitney_p']:.4f}")

    print("\n=== Cronbach's Alpha ===")
    geq_flow_items = ["geq_item_5", "geq_item_13", "geq_item_25", "geq_item_28", "geq_item_31"]
    geq_imm_items  = ["geq_item_3", "geq_item_12", "geq_item_18", "geq_item_19", "geq_item_27", "geq_item_30"]
    nps3_items     = ["nps3_item1", "nps3_item2", "nps3_item3"]

    if all(c in df.columns for c in geq_flow_items):
        df_scored = df.copy()
        df_scored["geq_item_5_r"]  = 4.0 - df_scored["geq_item_5"]
        df_scored["geq_item_13_r"] = 4.0 - df_scored["geq_item_13"]
        geq_flow_scored = ["geq_item_5_r", "geq_item_13_r",
                           "geq_item_25", "geq_item_28", "geq_item_31"]
        print(f"  GEQ Flow (items 5r,13r,25,28,31):   α = {compute_cronbach_alpha(df_scored, geq_flow_scored)}")
        print(f"  GEQ Immersion (items 3,12,18,19,27,30): α = {compute_cronbach_alpha(df, geq_imm_items)}")
    else:
        print("  (GEQ raw item columns not found — skipping)")

    if all(c in df.columns for c in nps3_items):
        print(f"  NPS-3 (items 1–3):                  α = {compute_cronbach_alpha(df, nps3_items)}")
        print("  NPS-3 item means (Experimental):")
        exp_df = df[df["condition"] == "Experimental"]
        for item in nps3_items:
            print(f"    {item}: M = {exp_df[item].mean():.2f}")
    else:
        print("  (NPS-3 item columns not found — skipping)")

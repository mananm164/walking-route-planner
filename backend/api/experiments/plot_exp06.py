"""
Plotting script for Experiment 06 — Natural Language Query Parsing
Generates three figures saved to results/.

Figures produced:
  fig_06_1_f1_by_class.pdf            — F1 scores by class and pipeline variant
  fig_06_2_stage_trigger_rates.pdf    — Pipeline stage trigger rates by query class
  fig_06_3_threshold_sweep.pdf        — Semantic threshold precision/recall/F1

Usage:
  python api/experiments/plot_exp06.py
"""

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np

# ── Paths ──────────────────────────────────────────────────────────────────────
SCRIPT_DIR  = Path(__file__).parent
RESULTS_DIR = SCRIPT_DIR / "results"
DATA_PATH   = RESULTS_DIR / "exp_06_parser_accuracy.json"

RESULTS_DIR.mkdir(exist_ok=True)

# ── Style ──────────────────────────────────────────────────────────────────────
plt.rcParams.update({
    "font.family":       "serif",
    "font.size":         10,
    "axes.titlesize":    11,
    "axes.labelsize":    10,
    "xtick.labelsize":   8.5,
    "ytick.labelsize":   9,
    "legend.fontsize":   8.5,
    "figure.dpi":        150,
    "axes.spines.top":   False,
    "axes.spines.right": False,
    "axes.grid":         True,
    "grid.alpha":        0.3,
    "grid.linestyle":    "--",
})

C_FULL   = "#2c7bb6"   # blue  — full pipeline
C_KW_LEV = "#1a9641"   # green — keyword + levenshtein
C_EXACT  = "#d7191c"   # red   — exact match only

CLASS_ORDER = [
    "standard_vocabulary",
    "colloquial_uk_terms",
    "misspellings",
    "negation",
    "compound_phrases",
    "ambiguous_oov",
]
CLASS_LABELS = [
    "Standard\nvocabulary",
    "Colloquial\nUK terms",
    "Misspellings",
    "Negation",
    "Compound\nphrases",
    "Ambiguous\n/ OOV",
]

# ── Load data ──────────────────────────────────────────────────────────────────
with open(DATA_PATH) as f:
    data = json.load(f)

s6a  = data["experiment_6a_category_extraction_accuracy"]
s6b  = data["experiment_6b_pipeline_stage_ablation"]
s6c  = data["experiment_6c_semantic_threshold_sensitivity"]
full = data["variants"]["full"]


# ══════════════════════════════════════════════════════════════════════════════
# Figure 1 — F1 by class and pipeline variant
# ══════════════════════════════════════════════════════════════════════════════

def plot_f1_by_class():
    f1_table = s6b["f1_table_by_class"]

    full_f1   = [f1_table[c]["full"]                     for c in CLASS_ORDER]
    kw_lev_f1 = [f1_table[c]["keyword_levenshtein_only"] for c in CLASS_ORDER]
    exact_f1  = [f1_table[c]["exact_match_only"]         for c in CLASS_ORDER]

    # Replace None with 0 for plotting
    def safe(lst):
        return [v if v is not None else 0.0 for v in lst]

    full_f1   = safe(full_f1)
    kw_lev_f1 = safe(kw_lev_f1)
    exact_f1  = safe(exact_f1)

    x     = np.arange(len(CLASS_ORDER))
    width = 0.26

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.5),
                             gridspec_kw={"width_ratios": [3, 1]})

    # ── Left: per-class grouped bars ──────────────────────────────────────────
    ax = axes[0]
    b1 = ax.bar(x - width, full_f1,   width, label="Full pipeline",
                color=C_FULL,   alpha=0.85, zorder=3)
    b2 = ax.bar(x,          kw_lev_f1, width, label="Keyword + Levenshtein",
                color=C_KW_LEV, alpha=0.85, zorder=3)
    b3 = ax.bar(x + width,  exact_f1,  width, label="Exact match only",
                color=C_EXACT,  alpha=0.85, zorder=3)

    # Annotate full pipeline F1 above its bar
    for bar, v in zip(b1, full_f1):
        if v > 0:
            ax.text(bar.get_x() + bar.get_width() / 2,
                    bar.get_height() + 0.01,
                    f"{v:.2f}", ha="center", va="bottom", fontsize=7.5,
                    color=C_FULL, fontweight="bold")

    ax.set_xticks(x)
    ax.set_xticklabels(CLASS_LABELS, ha="center")
    ax.set_ylabel("F1 score")
    ax.set_title("Category Extraction F1 by Query Class and Pipeline Variant")
    ax.set_ylim(0, 1.15)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.14), fontsize=8, ncol=3)

    # Shade ambiguous/OOV column to distinguish it as boundary class
    ax.axvspan(4.5, 5.5, color="#f5f5f5", alpha=0.6, zorder=0)
    ax.text(5, 1.10, "boundary\nclass", ha="center", va="top",
            fontsize=7, color="#999", style="italic")

    # ── Right: overall F1 by variant ─────────────────────────────────────────
    ax2 = axes[1]
    overall_f1  = s6b["overall_f1_by_variant"]
    ov_labels   = ["Full\npipeline", "Kw+Lev", "Exact\nonly"]
    ov_vals     = [
        overall_f1["full"],
        overall_f1["keyword_levenshtein_only"],
        overall_f1["exact_match_only"],
    ]
    ov_colours  = [C_FULL, C_KW_LEV, C_EXACT]
    bars_ov = ax2.bar(ov_labels, ov_vals, color=ov_colours, alpha=0.85,
                      zorder=3, width=0.5)
    for bar, v in zip(bars_ov, ov_vals):
        ax2.text(bar.get_x() + bar.get_width() / 2,
                 bar.get_height() + 0.005,
                 f"{v:.3f}", ha="center", va="bottom", fontsize=9,
                 fontweight="bold")
    ax2.set_ylabel("Overall F1")
    ax2.set_title("Overall F1\nby Variant")
    ax2.set_ylim(0.80, 1.0)
    ax2.set_yticks([0.80, 0.85, 0.90, 0.95, 1.00])

    fig.tight_layout(rect=[0, 0.13, 1, 1])
    out = RESULTS_DIR / "fig_06_1_f1_by_class.pdf"
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved: {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Figure 2 — Pipeline stage trigger rates (stacked bar per class)
# ══════════════════════════════════════════════════════════════════════════════

def plot_stage_triggers():
    by_class = full["by_class"]

    exact_rates    = []
    fuzzy_rates    = []
    compound_rates = []
    semantic_rates = []

    for cls in CLASS_ORDER:
        v     = by_class[cls]
        total = v["cases"]
        fuzz  = v["fuzzy_correction_cases"] / total
        comp  = v["compound_match_cases"]   / total
        sem   = v["semantic_fallback_trigger_rate"] or 0.0
        # Exact = whatever is left after other stages
        exact = max(0.0, 1.0 - fuzz - comp - sem)
        exact_rates.append(exact)
        fuzzy_rates.append(fuzz)
        compound_rates.append(comp)
        semantic_rates.append(sem)

    x      = np.arange(len(CLASS_ORDER))
    width  = 0.55

    C_EXACT_STAG = "#2c7bb6"
    C_FUZZY      = "#f4a460"
    C_COMPOUND   = "#4d9de0"
    C_SEMANTIC   = "#d7191c"

    fig, ax = plt.subplots(figsize=(8, 4.5))

    b1 = ax.bar(x, exact_rates,    width, label="Exact / keyword match",
                color=C_EXACT_STAG, alpha=0.85, zorder=3)
    b2 = ax.bar(x, fuzzy_rates,    width, bottom=exact_rates,
                label="Fuzzy (Levenshtein)",
                color=C_FUZZY, alpha=0.85, zorder=3)

    bottom2 = [a + b for a, b in zip(exact_rates, fuzzy_rates)]
    b3 = ax.bar(x, compound_rates, width, bottom=bottom2,
                label="Compound phrase match",
                color=C_COMPOUND, alpha=0.85, zorder=3)

    bottom3 = [a + b for a, b in zip(bottom2, compound_rates)]
    b4 = ax.bar(x, semantic_rates, width, bottom=bottom3,
                label="Semantic fallback",
                color=C_SEMANTIC, alpha=0.85, zorder=3)

    ax.set_xticks(x)
    ax.set_xticklabels(CLASS_LABELS, ha="center")
    ax.set_ylabel("Proportion of queries (per class)")
    ax.set_title("Pipeline Stage Trigger Rates by Query Class")
    ax.set_ylim(0, 1.15)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.21), fontsize=8, ncol=2)

    # Annotate non-trivial segments with their percentage
    for i, (fv, cv, sv) in enumerate(
        zip(fuzzy_rates, compound_rates, semantic_rates)
    ):
        if fv > 0.05:
            ax.text(i, exact_rates[i] + fv / 2,
                    f"{fv*100:.0f}%", ha="center", va="center",
                    fontsize=8, color="white", fontweight="bold")
        if cv > 0.05:
            ax.text(i, bottom2[i] + cv / 2,
                    f"{cv*100:.0f}%", ha="center", va="center",
                    fontsize=8, color="white", fontweight="bold")
        if sv > 0.05:
            ax.text(i, bottom3[i] + sv / 2,
                    f"{sv*100:.0f}%", ha="center", va="center",
                    fontsize=8, color="white", fontweight="bold")

    fig.tight_layout(rect=[0, 0.13, 1, 1])
    out = RESULTS_DIR / "fig_06_2_stage_trigger_rates.pdf"
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved: {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Figure 3 — Semantic threshold sweep: precision / recall / F1
# ══════════════════════════════════════════════════════════════════════════════

def plot_threshold_sweep():
    sweep      = s6c["threshold_sweep"]
    thresholds = [row["threshold"]  for row in sweep]
    precision  = [row["precision"]  for row in sweep]
    recall     = [row["recall"]     for row in sweep]
    f1         = [row["f1"]         for row in sweep]
    fp_rate    = [row["no_category_false_positive_rate"] for row in sweep]

    fig, axes = plt.subplots(1, 2, figsize=(10.8, 5.0))

    # ── Left: P / R / F1 curves ───────────────────────────────────────────────
    ax = axes[0]
    ax.plot(thresholds, precision, "o-", color=C_FULL,   label="Precision",
            linewidth=1.8, markersize=5)
    ax.plot(thresholds, recall,    "s-", color=C_KW_LEV, label="Recall",
            linewidth=1.8, markersize=5)
    ax.plot(thresholds, f1,        "^-", color=C_EXACT,  label="F1",
            linewidth=1.8, markersize=5)

    best_thresh = s6c["best_threshold_by_f1"]["threshold"]
    best_f1     = s6c["best_threshold_by_f1"]["f1"]
    ax.axvline(best_thresh, color="#888", linestyle="--", linewidth=1.1,
               label=f"Best F1 threshold ({best_thresh})")
    ax.annotate(f"F1={best_f1:.3f}", xy=(best_thresh, best_f1),
                xytext=(best_thresh + 0.02, best_f1 - 0.08),
                fontsize=8, color=C_EXACT,
                arrowprops=dict(arrowstyle="->", color="#888", lw=0.8))

    ax.set_xlabel("Similarity threshold")
    ax.set_ylabel("Score")
    ax.set_title("Semantic Fallback: Precision / Recall / F1\nvs Similarity Threshold")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.26), fontsize=8, ncol=2)
    ax.set_ylim(0.2, 1.05)
    ax.set_xlim(0.13, 0.52)

    # ── Right: false positive rate on no-category queries ────────────────────
    ax2 = axes[1]
    colours_fp = [
        "#d7191c" if fp > 0.3 else
        "#f4a460" if fp > 0.1 else
        "#1a9641"
        for fp in fp_rate
    ]
    bars = ax2.bar(thresholds, fp_rate, width=0.035,
                   color=colours_fp, alpha=0.85, zorder=3)
    for bar, v in zip(bars, fp_rate):
        ax2.text(bar.get_x() + bar.get_width() / 2,
                 bar.get_height() + 0.015,
                 f"{v:.2f}", ha="center", va="bottom", fontsize=8)

    threshold_line = ax2.axvline(best_thresh, color="#888", linestyle="--", linewidth=1.1,
                                 label=f"Best F1 threshold ({best_thresh})")
    ax2.axhline(0.0, color="#ccc", linewidth=0.8)
    ax2.set_xlabel("Similarity threshold")
    ax2.set_ylabel("False positive rate\n(no-category queries)")
    ax2.set_title("False Positive Rate on\nAmbiguous Queries")
    ax2.set_ylim(0, 1.25)
    ax2.legend(fontsize=8)

    # Colour legend
    red_p   = mpatches.Patch(color="#d7191c", alpha=0.85, label="FP rate > 30%")
    amber_p = mpatches.Patch(color="#f4a460", alpha=0.85, label="FP rate 11–30%")
    green_p = mpatches.Patch(color="#1a9641", alpha=0.85, label="FP rate 0–10%")
    ax2.legend(
        handles=[threshold_line, red_p, amber_p, green_p],
        labels=[f"Best F1 threshold ({best_thresh})", "FP rate > 30%", "FP rate 11–30%", "FP rate 0–10%"],
        fontsize=7.5,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.26),
        ncol=2,
    )

    fig.tight_layout(rect=[0, 0.30, 1, 1])
    out = RESULTS_DIR / "fig_06_3_threshold_sweep.pdf"
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved: {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Run all
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("Generating Experiment 06 figures...")
    plot_f1_by_class()
    plot_stage_triggers()
    plot_threshold_sweep()
    print("Done.")

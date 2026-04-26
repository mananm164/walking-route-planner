"""
Experiment 01 — Figure Generation
===================================
Reads the five Experiment 01 results files and produces report-ready PDF
figures for the Aim 1 route diversity evaluation.

Figures:
  fig_01_1_ablation_by_region.pdf
      Grouped bars — mean pairwise Fréchet distance by condition and region
      (Exp 01a ablation study).  Illustrates Jaccard as the dominant filter
      and how diversity varies across network densities.

  fig_01_2_filter_isolation.pdf
      Grouped bars — mean Fréchet distance for each filter applied in
      isolation vs no-filter baseline (Exp 01b).  Shows the independent
      contribution of each filter stage.

  fig_01_3_corridor_constrained.pdf
      Grouped bars — minimum pairwise Fréchet distance under JACCARD_ONLY
      vs BOTH filters for each corridor-constrained test case (Exp 01d).
      Highlights the specific cases where Fréchet catches parallel routes
      that Jaccard misses.

  fig_01_4_threshold_calibration.pdf
      Line chart — precision, recall and F1 of the Fréchet filter across
      threshold values, split into overall evaluation and low-Jaccard
      (Jaccard-miss) subset (Exp 01e).  Justifies the 150 m production
      threshold and shows where further recall gains could be made.

Usage:
  python api/experiments/plot_exp01.py [results_dir]

  Defaults to api/experiments/results/
  Outputs PDFs to api/experiments/results/figures/
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

PLOT_CACHE_DIR = Path(os.environ.get("TMPDIR", "/tmp")) / "plot_exp01_cache"
PLOT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("MPLCONFIGDIR", str(PLOT_CACHE_DIR / "matplotlib"))
os.environ.setdefault("XDG_CACHE_HOME", str(PLOT_CACHE_DIR / "xdg"))

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
import numpy as np


# -- Paths ---------------------------------------------------------------------

DEFAULT_RESULTS_DIR = Path(__file__).parent / "results"
FIGURE_DIR = Path(__file__).parent / "results" / "figures"
FIGURE_DIR.mkdir(parents=True, exist_ok=True)


# -- Style ---------------------------------------------------------------------

plt.rcParams.update(
    {
        "font.family": "serif",
        "font.size": 9,
        "axes.titlesize": 10,
        "axes.labelsize": 9,
        "xtick.labelsize": 8,
        "ytick.labelsize": 8,
        "legend.fontsize": 8,
        "figure.dpi": 300,
        "savefig.dpi": 300,
        "savefig.bbox": "tight",
        "savefig.pad_inches": 0.08,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "grid.alpha": 0.28,
        "grid.linestyle": "--",
    }
)

# Colour palette — consistent across all figures
C_FULL      = "#2166ac"   # FULL pipeline — strong blue
C_NO_JAC    = "#d6604d"   # NO_JACCARD — warm red (biggest drop)
C_NO_FREC   = "#74add1"   # NO_FRECHET — light blue (minimal drop)
C_NO_ANG    = "#4dac26"   # NO_ANGULAR — green (minimal drop)
C_JAC_ONLY  = "#2166ac"
C_FREC_ONLY = "#d6604d"
C_ANG_ONLY  = "#4dac26"
C_NO_FILTER = "#aaaaaa"
C_JAC_MISS  = "#b2182b"   # low-Jaccard subset line
C_OVERALL   = "#2166ac"   # overall metrics line
C_PROD_LINE = "#555555"   # production threshold marker
C_CONTRIB   = "#b2182b"   # Fréchet-contributed bars
C_NO_CONTRIB = "#aaaaaa"  # non-contributing bars


# -- Helpers -------------------------------------------------------------------

def _mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _annotate_bars(ax, bars, fmt="{:.0f}", dy=3, fontsize=7):
    for bar in bars:
        height = bar.get_height()
        if height is None or np.isnan(height):
            continue
        ax.annotate(
            fmt.format(height),
            xy=(bar.get_x() + bar.get_width() / 2, height),
            xytext=(0, dy),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=fontsize,
        )


# -- Figure 01.1: Ablation by Region -------------------------------------------

def plot_01_1_ablation_by_region(ablation_data):
    """
    Grouped bars: mean pairwise Fréchet (m) for each condition, grouped by
    region.  A secondary line shows mean route-slot yield (n_routes / K).
    """
    trials = ablation_data["trials"]
    conditions = ["FULL", "NO_JACCARD", "NO_FRECHET", "NO_ANGULAR"]
    cond_labels = ["Full pipeline", "No Jaccard", "No Fréchet", "No angular"]
    colours = [C_FULL, C_NO_JAC, C_NO_FREC, C_NO_ANG]

    regions = ["greater_manchester", "merseyside", "cheshire"]
    region_labels = ["Greater Manchester", "Merseyside", "Cheshire"]

    # grand mean per condition (for reference annotation)
    grand = {}
    for cond in conditions:
        vals = [
            t["conditions"][cond]["mean_frechet_m"]
            for t in trials
            if t["conditions"][cond].get("mean_frechet_m") is not None
        ]
        grand[cond] = _mean(vals)

    # per-region mean per condition
    region_means = {}
    for region in regions:
        rt = [t for t in trials if t["region"] == region]
        region_means[region] = {}
        for cond in conditions:
            vals = [
                t["conditions"][cond]["mean_frechet_m"]
                for t in rt
                if t["conditions"][cond].get("mean_frechet_m") is not None
            ]
            region_means[region][cond] = _mean(vals)

    # per-region yield for FULL condition
    k = ablation_data.get("k", 5)
    region_yields = {}
    for region in regions:
        rt = [t for t in trials if t["region"] == region]
        route_counts = [t["conditions"]["FULL"]["n_routes"] for t in rt]
        region_yields[region] = _mean(route_counts) / k * 100 if route_counts else None

    x = np.arange(len(regions))
    n_conds = len(conditions)
    total_width = 0.72
    width = total_width / n_conds

    fig, ax1 = plt.subplots(figsize=(6.2, 3.6))

    for i, (cond, label, colour) in enumerate(zip(conditions, cond_labels, colours)):
        offset = (i - (n_conds - 1) / 2) * width
        vals = [region_means[region][cond] for region in regions]
        bars = ax1.bar(
            x + offset, vals, width, label=label,
            color=colour, alpha=0.85, zorder=3,
        )
        # only annotate FULL and NO_JACCARD to avoid clutter
        if cond in ("FULL", "NO_JACCARD"):
            _annotate_bars(ax1, bars, fmt="{:.0f}", dy=2, fontsize=6)

    ax1.set_ylabel("Mean pairwise Fréchet distance (m)")
    ax1.set_xticks(x)
    ax1.set_xticklabels(region_labels)
    ax1.set_title("Route diversity by ablation condition and region (Exp 01a)")
    ax1.set_ylim(0, max(
        region_means[r][c]
        for r in regions for c in conditions
        if region_means[r][c] is not None
    ) * 1.28)

    # secondary axis: full-pipeline yield per region
    ax2 = ax1.twinx()
    ax2.plot(
        x, [region_yields[r] for r in regions],
        marker="o", color=C_FULL, linewidth=1.5,
        linestyle=":", label="Full pipeline yield",
    )
    ax2.set_ylabel("Full pipeline route yield (%)")
    ax2.set_ylim(0, 110)
    ax2.yaxis.set_major_formatter(ticker.PercentFormatter())

    h1, l1 = ax1.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax1.legend(
        h1 + h2,
        l1 + l2,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.14),
        framealpha=0.92,
        ncol=3,
    )

    out = FIGURE_DIR / "fig_01_1_ablation_by_region.pdf"
    fig.tight_layout(rect=[0, 0.13, 1, 1])
    fig.savefig(out)
    plt.close(fig)
    print(f"  Saved {out}")


# -- Figure 01.2: Filter Isolation ---------------------------------------------

def plot_01_2_filter_isolation(isolation_data):
    """
    Two-panel figure.
    Left panel: grand-mean Fréchet distance for each standalone filter vs
                no-filter baseline, with diversity gain annotated.
    Right panel: mean acceptance rate (n_routes / pool_size) per filter,
                 showing the availability cost of each filter.
    """
    trials = isolation_data["trials"]
    filters = ["NO_FILTER", "ANGULAR_ONLY", "FRECHET_ONLY", "JACCARD_ONLY"]
    filter_labels = ["No filter", "Angular only", "Fréchet only", "Jaccard only"]
    colours = [C_NO_FILTER, C_ANG_ONLY, C_FREC_ONLY, C_JAC_ONLY]

    frechet_means = []
    accept_means = []
    for filt in filters:
        vals_f = [
            t["filters"][filt]["mean_frechet_m"]
            for t in trials
            if t["filters"][filt].get("mean_frechet_m") is not None
        ]
        vals_a = [
            t["filters"][filt]["n_routes"] / t["pool_size"]
            for t in trials
            if t["pool_size"] and t["filters"][filt].get("n_routes") is not None
        ]
        frechet_means.append(_mean(vals_f))
        accept_means.append(_mean(vals_a) * 100 if _mean(vals_a) is not None else None)

    baseline = frechet_means[0]  # NO_FILTER

    x = np.arange(len(filters))
    fig, (ax_left, ax_right) = plt.subplots(1, 2, figsize=(8.0, 4.2))

    # Left: Fréchet diversity
    bars = ax_left.bar(x, frechet_means, 0.55, color=colours, alpha=0.86, zorder=3)
    _annotate_bars(ax_left, bars, fmt="{:.0f} m", dy=3, fontsize=7)
    # Annotate gain over baseline
    for i, (val, bar) in enumerate(zip(frechet_means, bars)):
        if i == 0 or val is None:
            continue
        gain = val - baseline
        ax_left.annotate(
            f"+{gain:.0f} m",
            xy=(bar.get_x() + bar.get_width() / 2, baseline),
            xytext=(0, -12),
            textcoords="offset points",
            ha="center", va="top", fontsize=6.5,
            color="black",
            arrowprops=dict(arrowstyle="-", color="#999", lw=0.6),
        )
    ax_left.axhline(baseline, color=C_NO_FILTER, linestyle="--", linewidth=1.0,
                    label=f"No-filter baseline ({baseline:.0f} m)")
    ax_left.set_xticks(x)
    ax_left.set_xticklabels(filter_labels, rotation=8, ha="right")
    ax_left.set_ylabel("Mean pairwise Fréchet distance (m)")
    ax_left.set_title("Diversity contribution\nper standalone filter")
    ax_left.set_ylim(0, max(frechet_means) * 1.3)
    ax_left.legend(fontsize=7, framealpha=0.9, loc="upper left")

    # Right: acceptance rate
    bars2 = ax_right.bar(x, accept_means, 0.55, color=colours, alpha=0.86, zorder=3)
    _annotate_bars(ax_right, bars2, fmt="{:.0f}%", dy=3, fontsize=7)
    ax_right.set_xticks(x)
    ax_right.set_xticklabels(filter_labels, rotation=8, ha="right")
    ax_right.set_ylabel("Mean candidate acceptance rate (%)")
    ax_right.set_title("Acceptance rate\nper standalone filter")
    ax_right.set_ylim(0, 110)
    ax_right.yaxis.set_major_formatter(ticker.PercentFormatter())

    fig.suptitle("Filter isolation study — independent filter contributions (Exp 01b)", fontsize=9)
    fig.tight_layout(rect=[0, 0.08, 1, 0.94])

    out = FIGURE_DIR / "fig_01_2_filter_isolation.pdf"
    fig.savefig(out)
    plt.close(fig)
    print(f"  Saved {out}")


# -- Figure 01.3: Corridor-Constrained Fréchet Contribution --------------------

def plot_01_3_corridor_constrained(corridor_data):
    """
    Horizontal grouped bars showing min pairwise Fréchet distance under
    JACCARD_ONLY vs BOTH filters for each corridor test case.  Cases where
    Fréchet contributed are highlighted; the 150 m production threshold is
    marked as a vertical reference line.
    """
    results = corridor_data["results"]

    labels = []
    jac_vals = []
    both_vals = []
    contributed = []

    for r in results:
        jac = r.get("JACCARD_ONLY", {})
        both = r.get("BOTH", {})
        jv = jac.get("min_frechet") if jac.get("n", 0) > 1 else None
        bv = both.get("min_frechet") if both.get("n", 0) > 1 else None
        labels.append(r["label"].replace("_", " "))
        jac_vals.append(jv)
        both_vals.append(bv)
        contributed.append(r.get("frechet_contributed", False))

    # Build arrays — replace None with 0 for bar height, mask with hatch
    jac_arr  = np.array([v if v is not None else 0.0 for v in jac_vals])
    both_arr = np.array([v if v is not None else 0.0 for v in both_vals])
    n = len(labels)
    y = np.arange(n)
    height = 0.36

    fig, ax = plt.subplots(figsize=(6.8, 0.55 * n + 1.0))

    bar_jac = ax.barh(
        y + height / 2, jac_arr, height,
        label="Jaccard only (min Fréchet)",
        color=[C_CONTRIB if c else C_NO_CONTRIB for c in contributed],
        alpha=0.70, zorder=3,
    )
    bar_both = ax.barh(
        y - height / 2, both_arr, height,
        label="Both filters (min Fréchet)",
        color=[C_CONTRIB if c else C_NO_CONTRIB for c in contributed],
        alpha=1.0, zorder=3,
    )

    # annotate bar ends
    for bar, val in zip(bar_jac, jac_vals):
        if val is not None:
            ax.text(bar.get_width() + 4, bar.get_y() + bar.get_height() / 2,
                    f"{val:.0f} m", va="center", fontsize=6.5)
    for bar, val in zip(bar_both, both_vals):
        if val is not None:
            ax.text(bar.get_width() + 4, bar.get_y() + bar.get_height() / 2,
                    f"{val:.0f} m", va="center", fontsize=6.5)

    # production threshold reference line
    ax.axvline(150, color=C_PROD_LINE, linestyle="--", linewidth=1.1,
               label="150 m production threshold")

    ax.set_yticks(y)
    ax.set_yticklabels(labels, fontsize=7.5)
    ax.set_xlabel("Minimum pairwise Fréchet distance (m)")
    ax.set_title(
        "Corridor-constrained test: min Fréchet under Jaccard-only vs combined filter (Exp 01d)\n"
        "Red = Fréchet contributed beyond Jaccard",
        fontsize=9,
    )
    ax.legend(
        loc="upper center",
        bbox_to_anchor=(0.5, -0.14),
        framealpha=0.92,
        fontsize=7.5,
        ncol=2,
    )
    ax.set_xlim(0, max(max(v for v in both_arr), 200) * 1.25)

    fig.tight_layout(rect=[0, 0.13, 1, 1])
    out = FIGURE_DIR / "fig_01_3_corridor_constrained.pdf"
    fig.savefig(out)
    plt.close(fig)
    print(f"  Saved {out}")


# -- Figure 01.4: Threshold Calibration ----------------------------------------

def plot_01_4_threshold_calibration(validation_data):
    """
    Dual line chart: precision, recall and F1 of the Fréchet filter plotted
    against threshold value (metres), shown for both the overall route-pair
    population and the low-Jaccard (Jaccard-miss) subset.
    A vertical line marks the 150 m production threshold.
    """
    rows = validation_data["threshold_calibration"]["threshold_rows"]
    thresholds = [r["threshold_m"] for r in rows]

    overall_prec   = [r["overall_metrics"]["precision"] for r in rows]
    overall_recall = [r["overall_metrics"]["recall"] for r in rows]
    overall_f1     = [r["overall_metrics"]["f1"] for r in rows]

    lowjac_prec    = [r["low_jaccard_metrics"]["precision"] for r in rows]
    lowjac_recall  = [r["low_jaccard_metrics"]["recall"] for r in rows]
    lowjac_f1      = [r["low_jaccard_metrics"]["f1"] for r in rows]

    fig, (ax_l, ax_r) = plt.subplots(1, 2, figsize=(7.2, 3.4), sharey=True)

    for ax, prec, rec, f1, title in (
        (ax_l, overall_prec,  overall_recall,  overall_f1,
         "Overall population\n(3,250 pairs)"),
        (ax_r, lowjac_prec,   lowjac_recall,   lowjac_f1,
         "Low-Jaccard subset\n(Jaccard-miss pairs only)"),
    ):
        ax.plot(thresholds, prec, marker="o", color=C_FULL,   linewidth=1.5,
                label="Precision")
        ax.plot(thresholds, rec,  marker="s", color=C_NO_JAC, linewidth=1.5,
                label="Recall")
        ax.plot(thresholds, f1,   marker="^", color=C_NO_ANG, linewidth=1.5,
                linestyle="--", label="F1")
        ax.axvline(150, color=C_PROD_LINE, linestyle=":", linewidth=1.2,
                   label="150 m (production)")
        ax.set_xlim(50, 520)
        ax.set_ylim(-0.02, 1.08)
        ax.yaxis.set_major_formatter(ticker.PercentFormatter(xmax=1))
        ax.set_xlabel("Fréchet threshold (m)")
        ax.set_title(title, fontsize=9)

    ax_l.set_ylabel("Score")
    handles, labels = ax_l.get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        loc="lower center",
        bbox_to_anchor=(0.5, -0.01),
        ncol=4,
        fontsize=7.5,
        framealpha=0.92,
    )
    fig.suptitle(
        "Fréchet filter threshold calibration — precision / recall / F1 (Exp 01e)",
        fontsize=9,
    )
    fig.tight_layout(rect=[0, 0.18, 1, 0.93])

    out = FIGURE_DIR / "fig_01_4_threshold_calibration.pdf"
    fig.savefig(out)
    plt.close(fig)
    print(f"  Saved {out}")


# -- Main ----------------------------------------------------------------------

def main():
    import traceback

    results_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_RESULTS_DIR

    print(f"DEBUG: script started", flush=True)
    print(f"DEBUG: results_dir = {results_dir}", flush=True)
    print(f"DEBUG: results_dir exists = {results_dir.exists()}", flush=True)
    print(f"DEBUG: FIGURE_DIR = {FIGURE_DIR}", flush=True)

    def _load(name):
        path = results_dir / name
        print(f"DEBUG: loading {path}  (exists={path.exists()})", flush=True)
        with path.open() as f:
            return json.load(f)

    print(f"Reading results from {results_dir}")
    print(f"Writing figures to   {FIGURE_DIR}\n")

    try:
        print("DEBUG: loading ablation...", flush=True)
        ablation = _load("exp_01_diversity_ablation.json")
        print("DEBUG: loading isolation...", flush=True)
        isolation = _load("exp_01b_filter_isolation.json")
        print("DEBUG: loading corridor...", flush=True)
        corridor = _load("exp_01d_corridor_constrained.json")
        print("DEBUG: loading validation...", flush=True)
        validation = _load("exp_01e_geometric_validation.json")

        print("DEBUG: plotting fig 1...", flush=True)
        plot_01_1_ablation_by_region(ablation)
        print("DEBUG: plotting fig 2...", flush=True)
        plot_01_2_filter_isolation(isolation)
        print("DEBUG: plotting fig 3...", flush=True)
        plot_01_3_corridor_constrained(corridor)
        print("DEBUG: plotting fig 4...", flush=True)
        plot_01_4_threshold_calibration(validation)

        print("\nDone.")
    except Exception as e:
        print(f"\nERROR: {e}", flush=True)
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()

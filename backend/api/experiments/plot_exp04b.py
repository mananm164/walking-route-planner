"""
Plotting script for Experiment 04b — Detour Factor Validation
Generates the two key figures.

Figures produced:
  fig_04b_1_detour_vs_expansions_2x2.pdf  — 2x2 scatter: detour vs expansions by distance bin
  fig_04b_2_detour_by_class_boxplot.pdf   — box plots: detour factor distribution by morphology

Usage:
  python api/experiments/plot_exp04b.py
"""

import json
from pathlib import Path
from collections import defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np

# ── Paths ──────────────────────────────────────────────────────────────────────
SCRIPT_DIR  = Path(__file__).parent
RESULTS_DIR = SCRIPT_DIR / "results"
DATA_PATH   = RESULTS_DIR / "exp_04b_detour_factor_validation.json"

RESULTS_DIR.mkdir(exist_ok=True)

# ── Style ──────────────────────────────────────────────────────────────────────
plt.rcParams.update({
    "font.family":      "serif",
    "font.size":        10,
    "axes.titlesize":   10,
    "axes.labelsize":   9,
    "xtick.labelsize":  8,
    "ytick.labelsize":  8,
    "legend.fontsize":  8,
    "figure.dpi":       150,
    "axes.spines.top":  False,
    "axes.spines.right":False,
    "axes.grid":        True,
    "grid.alpha":       0.3,
    "grid.linestyle":   "--",
})

CLASS_COLOURS = {
    "dense_city_centre":  "#2c7bb6",
    "suburban":           "#f4a460",
    "sparse_semi_rural":  "#d7191c",
}
CLASS_LABELS = {
    "dense_city_centre":  "Dense city centre",
    "suburban":           "Suburban",
    "sparse_semi_rural":  "Sparse semi-rural",
}

# ── Load data ──────────────────────────────────────────────────────────────────
with open(DATA_PATH) as f:
    data = json.load(f)

pairs = data["detour_factor_validation"]["pairs"]


# ══════════════════════════════════════════════════════════════════════════════
# Figure 1 — 2×2 scatter: detour factor vs node expansions by distance bin
# ══════════════════════════════════════════════════════════════════════════════

def plot_detour_scatter_2x2():
    bins = [
        ([500,  1000], "500 m – 1 km"),
        ([1000, 2000], "1 – 2 km"),
        ([2000, 4000], "2 – 4 km"),
        ([4000, 8000], "4 – 8 km"),
    ]

    # Spearman correlations from the JSON (pre-computed)
    spearman_by_bin = {
        str([500,  1000]): 0.385,
        str([1000, 2000]): 0.510,
        str([2000, 4000]): 0.017,
        str([4000, 8000]): 0.340,
    }

    fig, axes = plt.subplots(2, 2, figsize=(9, 7))
    axes = axes.flatten()

    # Build a simple linear fit per class per bin for trend lines
    for ax, (bin_range, bin_label) in zip(axes, bins):
        bin_pairs = [p for p in pairs if p.get("distance_bin_m") == bin_range]

        for cls, colour in CLASS_COLOURS.items():
            cls_pairs = [p for p in bin_pairs if p["origin_class"] == cls]
            if not cls_pairs:
                continue
            x = [p["detour_factor"]          for p in cls_pairs]
            y = [p["unidirectional_expansions"] for p in cls_pairs]
            ax.scatter(x, y, color=colour, alpha=0.65, s=28, zorder=3,
                       label=CLASS_LABELS[cls])
            # Trend line
            if len(x) >= 2:
                m, b = np.polyfit(x, y, 1)
                xs = np.linspace(min(x), max(x), 50)
                ax.plot(xs, m * xs + b, color=colour, linewidth=1.2,
                        linestyle="--", alpha=0.7)

        sp = spearman_by_bin.get(str(bin_range), None)
        sp_str = f"ρ = {sp:+.3f}" if sp is not None else ""
        ax.set_title(f"{bin_label}  ({sp_str})", fontsize=9)
        ax.set_xlabel("Network detour factor")
        ax.set_ylabel("Node expansions\n(unidirectional A*)")

    # Shared legend
    legend_patches = [
        mpatches.Patch(color=c, label=CLASS_LABELS[cls])
        for cls, c in CLASS_COLOURS.items()
    ]
    fig.legend(handles=legend_patches, loc="lower center", ncol=3,
               bbox_to_anchor=(0.5, -0.02), fontsize=9,
               frameon=True, edgecolor="#ccc")

    fig.suptitle(
        "Detour Factor vs Node Expansions by Distance Bin\n"
        "(Spearman ρ shown per panel; dashed lines = per-class linear fit)",
        fontsize=10
    )
    fig.tight_layout(rect=[0, 0.05, 1, 1])
    out = RESULTS_DIR / "fig_04b_1_detour_vs_expansions_2x2.pdf"
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved: {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Figure 2 — Box plots: detour factor and node expansions by morphology class
# ══════════════════════════════════════════════════════════════════════════════

def plot_class_boxplots():
    class_order = ["dense_city_centre", "suburban", "sparse_semi_rural"]

    detour_by_class = defaultdict(list)
    exp_by_class    = defaultdict(list)

    for p in pairs:
        cls = p["origin_class"]
        detour_by_class[cls].append(p["detour_factor"])
        exp_by_class[cls].append(p["unidirectional_expansions"])

    fig, axes = plt.subplots(1, 2, figsize=(9, 4.5))

    # ── Left: detour factor box plots ────────────────────────────────────────
    ax = axes[0]
    data_d  = [detour_by_class[c] for c in class_order]
    labels  = [CLASS_LABELS[c] for c in class_order]
    colours = [CLASS_COLOURS[c] for c in class_order]

    bp = ax.boxplot(data_d, patch_artist=True, widths=0.5,
                    medianprops=dict(color="black", linewidth=1.5))
    for patch, colour in zip(bp["boxes"], colours):
        patch.set_facecolor(colour)
        patch.set_alpha(0.7)
    for whisker in bp["whiskers"]:
        whisker.set_linewidth(0.8)
    for cap in bp["caps"]:
        cap.set_linewidth(0.8)
    for flier in bp["fliers"]:
        flier.set(marker="o", markersize=3, alpha=0.4)

    ax.set_xticks([1, 2, 3])
    ax.set_xticklabels(labels, ha="center")
    ax.set_ylabel("Network detour factor")
    ax.set_title("Detour Factor Distribution by Morphology Class")

    # Annotate mean above each box
    for i, (cls, vals) in enumerate(zip(class_order, data_d), start=1):
        ax.text(i, max(vals) + 0.03, f"μ={np.mean(vals):.3f}",
                ha="center", va="bottom", fontsize=7.5)

    # ── Right: node expansions box plots (log scale) ──────────────────────────
    ax2 = axes[1]
    data_e = [exp_by_class[c] for c in class_order]

    bp2 = ax2.boxplot(data_e, patch_artist=True, widths=0.5,
                      medianprops=dict(color="black", linewidth=1.5))
    for patch, colour in zip(bp2["boxes"], colours):
        patch.set_facecolor(colour)
        patch.set_alpha(0.7)
    for whisker in bp2["whiskers"]:
        whisker.set_linewidth(0.8)
    for cap in bp2["caps"]:
        cap.set_linewidth(0.8)
    for flier in bp2["fliers"]:
        flier.set(marker="o", markersize=3, alpha=0.4)

    ax2.set_xticks([1, 2, 3])
    ax2.set_xticklabels(labels, ha="center")
    ax2.set_ylabel("Node expansions (unidirectional A*)")
    ax2.set_title("Search Cost Distribution by Morphology Class")
    ax2.set_yscale("log")

    # Annotate median
    for i, vals in enumerate(data_e, start=1):
        ax2.text(i, np.median(vals) * 1.15, f"med={int(np.median(vals))}",
                 ha="center", va="bottom", fontsize=7.5)

    # Key observation annotation
    ax2.annotate(
        "Dense has lowest detour\nbut highest expansions",
        xy=(1, np.median(data_e[0])),
        xytext=(1.6, np.percentile(data_e[0], 75) * 3),
        fontsize=7.5,
        color="#444",
        arrowprops=dict(arrowstyle="->", color="#888", lw=0.8),
    )

    fig.tight_layout()
    out = RESULTS_DIR / "fig_04b_2_detour_by_class_boxplot.pdf"
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved: {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Run all
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("Generating Experiment 04b figures...")
    plot_detour_scatter_2x2()
    plot_class_boxplots()
    print("Done.")

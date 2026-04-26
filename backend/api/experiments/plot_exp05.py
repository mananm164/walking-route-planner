"""
Experiment 05 — Figure Generation
==================================
Reads exp_05_multimodal_transit.json and produces three PDF figures
suitable for inclusion in a LaTeX report.

Figures:
  fig_05b_spatial_scoping.pdf
      Grouped bar chart — scoped vs unscoped connection counts by distance band

  fig_05c_mode_diversity.pdf
      Stacked bar chart — type distribution (bus/tram/train) for diverse vs
      naive per origin

  fig_05d_reachability.pdf
      Scatter plot — walk-only max distance vs multimodal max distance,
      coloured by density class, with the 45° (no improvement) line

Usage:
  python plot_exp_05.py [path/to/exp_05_multimodal_transit.json]

  Defaults to api/experiments/results/exp_05_multimodal_transit.json
  Outputs PDFs to api/experiments/results/figures/
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
import numpy as np
from matplotlib.lines import Line2D

# ── Paths ─────────────────────────────────────────────────────────────────────

DEFAULT_JSON = Path(__file__).parent / "results" / "exp_05_multimodal_transit.json"
FIGURE_DIR = Path(__file__).parent / "results" / "figures"
FIGURE_DIR.mkdir(parents=True, exist_ok=True)

# ── Style ─────────────────────────────────────────────────────────────────────

plt.rcParams.update({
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
})

# Colour palette — muted, print-friendly
C_SCOPED = "#2166ac"
C_UNSCOPED = "#b2182b"
C_BUS = "#4393c3"
C_TRAM = "#d6604d"
C_TRAIN = "#5aae61"
C_DENSE = "#2166ac"
C_SUBURBAN = "#f4a582"
C_SPARSE = "#92c5de"
C_LINE_45 = "#999999"


# ══════════════════════════════════════════════════════════════════════════════
# Figure 5b — Spatial Scoping Efficiency
# ══════════════════════════════════════════════════════════════════════════════

def plot_5b(data):
    by_band = data["experiment_5b_spatial_scoping"]["by_band"]

    band_order = ["short_1_2km", "medium_5_8km", "long_12_18km", "cross_region_20km"]
    band_labels = ["Short\n(1–2 km)", "Medium\n(5–8 km)", "Long\n(12–18 km)", "Cross-region\n(20+ km)"]

    # Filter to bands that exist in results
    present = [(b, l) for b, l in zip(band_order, band_labels) if b in by_band]
    if not present:
        print("  [5b] No band data — skipping")
        return
    bands, labels = zip(*present)

    scoped_vals = [by_band[b]["mean_scoped_connections"] or 0 for b in bands]
    unscoped_vals = [by_band[b]["mean_unscoped_connections"] or 0 for b in bands]
    reductions = [by_band[b].get("mean_connection_reduction") for b in bands]

    x = np.arange(len(bands))
    width = 0.35

    fig, ax1 = plt.subplots(figsize=(5.8, 3.7))

    bars_scoped = ax1.bar(x - width / 2, scoped_vals, width,
                          label="Spatially scoped", color=C_SCOPED, zorder=3)
    bars_unscoped = ax1.bar(x + width / 2, unscoped_vals, width,
                            label="Full network", color=C_UNSCOPED, alpha=0.75, zorder=3)

    ax1.set_ylabel("Transit connections loaded")
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels)
    ax1.set_ylim(0, max(unscoped_vals) * 1.14)
    ax1.yaxis.set_major_formatter(ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax1.grid(axis="y", alpha=0.3, zorder=0)
    ax1.legend(
        loc="upper center",
        bbox_to_anchor=(0.5, -0.18),
        framealpha=0.9,
        ncol=2,
    )

    # Annotate reduction percentages
    for i, red in enumerate(reductions):
        if red is not None:
            y_pos = max(scoped_vals[i], unscoped_vals[i])
            ax1.annotate(
                f"−{red*100:.0f}%",
                xy=(x[i], y_pos),
                xytext=(0, 4),
                textcoords="offset points",
                ha="center", va="bottom",
                fontsize=7.5, fontweight="bold", color=C_SCOPED,
            )

    ax1.set_title("Spatial scoping reduces connection loading by distance band", pad=10)

    out = FIGURE_DIR / "fig_05b_spatial_scoping.pdf"
    fig.tight_layout(rect=[0, 0.18, 1, 0.97])
    fig.savefig(out)
    plt.close(fig)
    print(f"  Saved {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Figure 5c — Mode-Diverse Stop Selection
# ══════════════════════════════════════════════════════════════════════════════

def plot_5c(data):
    cases = data["experiment_5c_mode_diverse_selection"]["cases"]
    valid = [c for c in cases if "error" not in c]

    if not valid:
        print("  [5c] No valid cases — skipping")
        return

    labels = [c["origin"]["label"].replace("_", "\n") for c in valid]
    n = len(labels)

    types = ["bus", "tram", "train"]
    type_colors = {"bus": C_BUS, "tram": C_TRAM, "train": C_TRAIN}

    fig, (ax_div, ax_naive) = plt.subplots(1, 2, figsize=(7, 3.5), sharey=True)

    x = np.arange(n)
    width = 0.6

    for ax, key, title in [
        (ax_div, "diverse", "Mode-diverse (production)"),
        (ax_naive, "naive", "Nearest-N (baseline)"),
    ]:
        bottoms = np.zeros(n)
        for stype in types:
            vals = [c[key]["type_distribution"].get(stype, 0) for c in valid]
            ax.bar(x, vals, width, bottom=bottoms,
                   label=stype.capitalize(), color=type_colors[stype], zorder=3)
            bottoms += np.array(vals)

        ax.set_xticks(x)
        ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=6.5)
        ax.set_title(title, fontsize=9)
        ax.grid(axis="y", alpha=0.3, zorder=0)
        ax.set_ylim(0, max(bottoms) + 1)

    ax_div.set_ylabel("Stops selected")
    handles, labels_leg = ax_div.get_legend_handles_labels()
    fig.legend(
        handles,
        labels_leg,
        loc="lower center",
        bbox_to_anchor=(0.5, -0.04),
        ncol=3,
        framealpha=0.9,
    )

    fig.suptitle("Stop type distribution: mode-diverse vs nearest-N selection",
                 fontsize=10, y=1.02)
    fig.tight_layout(rect=[0, 0.14, 1, 0.90])

    out = FIGURE_DIR / "fig_05c_mode_diversity.pdf"
    fig.savefig(out)
    plt.close(fig)
    print(f"  Saved {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Figure 5d — Reachability Extension
# ══════════════════════════════════════════════════════════════════════════════

def plot_5d(data):
    cases = data["experiment_5d_reachability"]["cases"]
    valid = [
        c for c in cases
        if "error" not in c.get("walk_only", {})
        and "error" not in c.get("multimodal", {})
        and c.get("walk_only", {}).get("max_geodesic_m") is not None
        and c.get("multimodal", {}).get("max_geodesic_m") is not None
    ]

    if not valid:
        print("  [5d] No valid cases — skipping")
        return

    class_colors = {
        "dense_city_centre": C_DENSE,
        "small_centre": C_DENSE,
        "suburban": C_SUBURBAN,
        "sparse": C_SPARSE,
    }
    class_labels = {
        "dense_city_centre": "Dense city centre",
        "small_centre": "Small centre",
        "suburban": "Suburban",
        "sparse": "Sparse / semi-rural",
    }

    # Marker shapes per time budget
    budget_markers = {30: "o", 45: "s", 60: "D"}

    fig, ax = plt.subplots(figsize=(7.4, 6.2))

    # 45° line
    all_walk = [c["walk_only"]["max_geodesic_m"] for c in valid]
    all_mm = [c["multimodal"]["max_geodesic_m"] for c in valid]
    max_val = max(max(all_walk), max(all_mm)) * 1.1
    ax.plot([0, max_val], [0, max_val], "--", color=C_LINE_45, linewidth=0.8,
            label="No improvement", zorder=1)

    # Track which legend entries we've added
    class_legend_added = set()

    for c in valid:
        walk_d = c["walk_only"]["max_geodesic_m"]
        mm_d = c["multimodal"]["max_geodesic_m"]
        cls = c["origin"]["class"]
        budget = c["time_budget_min"]

        color = class_colors.get(cls, "#666666")
        marker = budget_markers.get(budget, "o")

        # Only add to legend once per class
        label = None
        if cls not in class_legend_added:
            label = class_labels.get(cls, cls)
            class_legend_added.add(cls)

        ax.scatter(walk_d, mm_d, c=color, marker=marker, s=40,
                   edgecolors="white", linewidth=0.4, zorder=3, label=label)

    ax.set_xlabel("Walk-only max geodesic distance (m)")
    ax.set_ylabel("Multimodal max geodesic distance (m)")
    ax.set_title("Reachability: walking-only vs multimodal")

    ax.set_xlim(0, max_val)
    ax.set_ylim(0, max_val)
    ax.set_aspect("equal")
    ax.grid(alpha=0.2, zorder=0)

    class_handles = [
        Line2D([0], [0], linestyle="--", color=C_LINE_45, linewidth=0.8, label="No improvement"),
        Line2D([0], [0], marker="o", color="w", markerfacecolor=C_DENSE, markeredgecolor="white",
               markersize=7, label="Dense city centre"),
        Line2D([0], [0], marker="o", color="w", markerfacecolor=C_DENSE, markeredgecolor="white",
               markersize=7, label="Small centre"),
        Line2D([0], [0], marker="o", color="w", markerfacecolor=C_SUBURBAN, markeredgecolor="white",
               markersize=7, label="Suburban"),
        Line2D([0], [0], marker="o", color="w", markerfacecolor=C_SPARSE, markeredgecolor="white",
               markersize=7, label="Sparse / semi-rural"),
    ]
    budget_handles = [
        Line2D([0], [0], marker=marker, color="#777777", linestyle="None",
               markersize=6, label=f"{budget} min")
        for budget, marker in budget_markers.items()
    ]
    leg1 = fig.legend(
        handles=class_handles,
        loc="lower center",
        bbox_to_anchor=(0.5, 0.06),
        fontsize=7,
        framealpha=0.9,
        ncol=3,
    )
    fig.legend(
        handles=budget_handles,
        loc="lower center",
        bbox_to_anchor=(0.5, 0.015),
        fontsize=7,
        framealpha=0.9,
        ncol=3,
    )

    out = FIGURE_DIR / "fig_05d_reachability.pdf"
    fig.subplots_adjust(bottom=0.24)
    fig.savefig(out)
    plt.close(fig)
    print(f"  Saved {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Main
# ══════════════════════════════════════════════════════════════════════════════

def main():
    json_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_JSON

    if not json_path.exists():
        print(f"Results file not found: {json_path}")
        print("Run exp_05_multimodal_transit.py first.")
        sys.exit(1)

    with open(json_path) as f:
        data = json.load(f)

    print(f"Generating figures from {json_path}")
    print(f"Output directory: {FIGURE_DIR}")

    plot_5b(data)
    plot_5c(data)
    plot_5d(data)

    print("\nDone.")


if __name__ == "__main__":
    main()

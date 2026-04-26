"""
Plotting script for Experiment 04 — Pathfinding and Spatial Efficiency
Generates the four most important figures and saves them to results/.

Figures produced:
  fig_04_1_expansions_by_scenario.pdf   — bidirectional vs unidirectional node expansions
  fig_04_2_kdtree_speedup.pdf           — KD-tree vs linear scan speedup
  fig_04_3_latency_by_density.pdf       — end-to-end latency + local node count
  fig_04_4_cache_speedup.pdf            — cold vs warm POI endpoint response times

Usage:
  python api/experiments/plot_exp04.py
"""

import json
import os
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import numpy as np

# ── Paths ──────────────────────────────────────────────────────────────────────
SCRIPT_DIR   = Path(__file__).parent
RESULTS_DIR  = SCRIPT_DIR / "results"
DATA_PATH    = RESULTS_DIR / "exp_04_pathfinding_spatial_efficiency.json"

RESULTS_DIR.mkdir(exist_ok=True)

# ── Style ──────────────────────────────────────────────────────────────────────
plt.rcParams.update({
    "font.family":      "serif",
    "font.size":        10,
    "axes.titlesize":   11,
    "axes.labelsize":   10,
    "xtick.labelsize":  9,
    "ytick.labelsize":  9,
    "legend.fontsize":  9,
    "figure.dpi":       150,
    "axes.spines.top":  False,
    "axes.spines.right":False,
    "axes.grid":        True,
    "grid.alpha":       0.3,
    "grid.linestyle":   "--",
})

# Colour palette — two-colour, accessible
C_UNI  = "#2c7bb6"   # blue  — unidirectional / cold / linear
C_BI   = "#d7191c"   # red   — bidirectional  / warm / KD-tree
C_WARM = "#1a9641"   # green — warm/cached

# ── Load data ──────────────────────────────────────────────────────────────────
with open(DATA_PATH) as f:
    data = json.load(f)

pb  = data["pathfinding_benchmark"]
nn  = data["nearest_node_benchmark"]
ol  = data["origin_latency_benchmark"]
cb  = data["cache_benchmark"]
sq  = data["spatial_query_benchmark"]


# ══════════════════════════════════════════════════════════════════════════════
# Figure 1 — Node expansions: bidirectional vs unidirectional by scenario
# ══════════════════════════════════════════════════════════════════════════════

def plot_expansions():
    scenarios = pb["by_scenario"]
    labels    = [s["label"].replace("_", "\n") for s in scenarios]
    uni_vals  = [s["median_unidirectional_expansions"] for s in scenarios]
    bi_vals   = [s["median_bidirectional_expansions"]  for s in scenarios]

    x     = np.arange(len(labels))
    width = 0.35

    fig, ax = plt.subplots(figsize=(7, 4))

    bars_uni = ax.bar(x - width/2, uni_vals, width, label="Unidirectional A*",
                      color=C_UNI, alpha=0.85, zorder=3)
    bars_bi  = ax.bar(x + width/2, bi_vals,  width, label="Bidirectional A*",
                      color=C_BI,  alpha=0.85, zorder=3)

    # Annotate reduction % above each pair
    for i, (u, b) in enumerate(zip(uni_vals, bi_vals)):
        pct = (u - b) / u * 100
        ax.text(x[i], max(u, b) + 60, f"−{pct:.0f}%",
                ha="center", va="bottom", fontsize=8, color="#444")

    ax.set_xticks(x)
    ax.set_xticklabels(labels, ha="center")
    ax.set_ylabel("Median node expansions")
    ax.set_title("Bidirectional vs Unidirectional A* — Node Expansions by Scenario")
    ax.set_ylim(0, max(uni_vals) * 1.25)

    # Shade by density class
    class_colours = {
        "dense_city_centre": "#e8f4fd",
        "suburban":          "#fef9e7",
        "small_centre":      "#eafaf1",
    }
    for i, s in enumerate(scenarios):
        ax.axvspan(i - 0.5, i + 0.5,
                   color=class_colours.get(s["class"], "#f5f5f5"),
                   alpha=0.35, zorder=0)

    # Legend patches for density classes
    patches = [
        mpatches.Patch(color="#e8f4fd", alpha=0.6, label="Dense city centre"),
        mpatches.Patch(color="#fef9e7", alpha=0.6, label="Suburban"),
        mpatches.Patch(color="#eafaf1", alpha=0.6, label="Small centre"),
    ]
    fig.legend(
        handles=patches,
        loc="lower center",
        bbox_to_anchor=(0.32, -0.04),
        fontsize=8,
        title="Graph density class",
        title_fontsize=8,
        frameon=True,
    )
    fig.legend(
        handles=[bars_uni, bars_bi],
        labels=["Unidirectional A*", "Bidirectional A*"],
        loc="lower center",
        bbox_to_anchor=(0.73, -0.04),
        fontsize=8,
        frameon=True,
    )

    fig.tight_layout(rect=[0, 0.14, 1, 1])
    out = RESULTS_DIR / "fig_04_1_expansions_by_scenario.pdf"
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved: {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Figure 2 — KD-tree vs linear scan: speedup ratio by scenario
# ══════════════════════════════════════════════════════════════════════════════

def plot_kdtree():
    rows    = nn["by_scenario"]
    labels  = [r["scenario"].replace("_", "\n") for r in rows]
    speedup = [r["median_speedup_ratio"] for r in rows]
    linear  = [r["median_linear_ms"]     for r in rows]
    kd      = [r["median_kd_tree_ms"]    for r in rows]

    fig, axes = plt.subplots(1, 2, figsize=(9, 4))

    # Left — speedup ratio (horizontal bars)
    ax = axes[0]
    y = np.arange(len(labels))
    bars = ax.barh(y, speedup, color=C_UNI, alpha=0.85, zorder=3)
    overall_median = nn["overall"]["median_speedup_ratio"]
    median_line = ax.axvline(
        overall_median,
        color="#888",
        linestyle="--",
        linewidth=1.2,
        label=f"Median: {overall_median:,.0f}×",
    )
    for i, (bar, val) in enumerate(zip(bars, speedup)):
        ax.text(val + 20, i, f"{val:,.0f}×",
                va="center", fontsize=8)
    ax.set_yticks(y)
    ax.set_yticklabels(labels)
    ax.set_xlabel("Speedup ratio (×)")
    ax.set_title("KD-tree Speedup vs Linear Scan")
    ax.set_xlim(0, max(speedup) * 1.25)

    # Right — absolute times grouped bar
    ax2 = axes[1]
    x = np.arange(len(labels))
    w = 0.35
    b1 = ax2.bar(x - w/2, linear, w, label="Linear scan", color=C_UNI, alpha=0.85)
    b2 = ax2.bar(x + w/2, kd,     w, label="KD-tree",     color=C_BI,  alpha=0.85)
    ax2.set_xticks(x)
    ax2.set_xticklabels(labels, ha="center")
    ax2.set_ylabel("Median lookup time (ms)")
    ax2.set_title("Absolute Lookup Times")
    # Log scale because KD-tree values are ~0.05ms vs ~100ms
    ax2.set_yscale("log")
    ax2.set_ylim(0.01, max(linear) * 3)

    fig.legend(
        handles=[median_line, b1, b2],
        labels=[median_line.get_label(), "Linear scan", "KD-tree"],
        loc="lower center",
        bbox_to_anchor=(0.5, -0.04),
        ncol=3,
        fontsize=8,
        frameon=True,
    )
    fig.tight_layout(rect=[0, 0.14, 1, 1])
    out = RESULTS_DIR / "fig_04_2_kdtree_speedup.pdf"
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved: {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Figure 3 — End-to-end route generation latency by graph density class
# ══════════════════════════════════════════════════════════════════════════════

def plot_latency():
    rows = ol["by_class"]
    # Order: dense → suburban → sparse
    order = {"dense_city_centre": 0, "suburban": 1, "sparse_semi_rural": 2}
    rows  = sorted(rows, key=lambda r: order.get(r["class"], 99))

    labels  = [r["class"].replace("_", "\n") for r in rows]
    latency = [r["median_route_generation_ms"] for r in rows]
    nodes   = [r["median_local_nodes_500m"]    for r in rows]

    colours = [C_UNI, "#f4a460", C_BI]

    fig, ax = plt.subplots(figsize=(5.5, 4.5))

    bars = ax.bar(labels, latency, color=colours, alpha=0.85, zorder=3,
                  edgecolor="white", linewidth=0.5)

    # Annotate latency value + local node count above each bar
    for bar, lat, n in zip(bars, latency, nodes):
        ax.text(bar.get_x() + bar.get_width() / 2,
                bar.get_height() + 5,
                f"{lat:.0f} ms\n({n} nodes/500 m)",
                ha="center", va="bottom", fontsize=8.5)

    ax.set_ylabel("Median route generation time (ms)")
    ax.set_title("Route Generation Latency by Graph Density Class")
    ax.set_ylim(0, max(latency) * 1.4)

    fig.tight_layout()
    out = RESULTS_DIR / "fig_04_3_latency_by_density.pdf"
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved: {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Figure 4 — Cold vs Redis-cached POI endpoint response times
# ══════════════════════════════════════════════════════════════════════════════

def plot_cache():
    runs = cb["by_run"]

    # Group by endpoint
    near_runs    = [r for r in runs if r["endpoint"] == "pois.near"]
    route_runs   = [r for r in runs if r["endpoint"] == "pois.along_route"]

    # Build side-by-side grouped bars
    # pois.near: 3 scenarios; pois.along_route: 1 scenario
    near_labels  = [r["scenario"].replace("_", "\n") for r in near_runs]
    near_cold    = [r["cold_ms"] for r in near_runs]
    near_warm    = [r["warm_ms"] for r in near_runs]

    route_label  = ["mcr_corridor"]
    route_cold   = [route_runs[0]["cold_ms"]]
    route_warm   = [route_runs[0]["warm_ms"]]

    fig, axes = plt.subplots(1, 2, figsize=(9, 4),
                             gridspec_kw={"width_ratios": [3, 1]})

    def _draw(ax, labels, cold, warm, title):
        x = np.arange(len(labels))
        w = 0.35
        b1 = ax.bar(x - w/2, cold, w, label="Cold (DB query)", color=C_UNI, alpha=0.85)
        b2 = ax.bar(x + w/2, warm, w, label="Warm (Redis hit)", color=C_WARM, alpha=0.85)
        ax.set_xticks(x)
        ax.set_xticklabels(labels, ha="center")
        ax.set_ylabel("Response time (ms)")
        ax.set_title(title)
        # Annotate speedup
        for i, (c, w_val) in enumerate(zip(cold, warm)):
            ratio = c / w_val if w_val else 0
            ax.text(x[i], max(c, w_val) + 0.3,
                    f"{ratio:.0f}×", ha="center", va="bottom", fontsize=8)
        return b1, b2

    b1, b2 = _draw(axes[0], near_labels,  near_cold,  near_warm,
                   "pois.near — Viewport POI Query")
    _draw(axes[1], route_label,  route_cold, route_warm,
          "pois.along_route\nCorridor Query")

    fig.suptitle("Cold vs Redis-Cached POI Endpoint Response Times", fontsize=11)
    fig.legend(
        handles=[b1, b2],
        labels=["Cold (DB query)", "Warm (Redis hit)"],
        loc="lower center",
        bbox_to_anchor=(0.5, -0.04),
        ncol=2,
        fontsize=8,
        frameon=True,
    )
    fig.tight_layout(rect=[0, 0.14, 1, 1])
    out = RESULTS_DIR / "fig_04_4_cache_speedup.pdf"
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved: {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Run all
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("Generating Experiment 04 figures...")
    plot_expansions()
    plot_kdtree()
    plot_latency()
    plot_cache()
    print("Done.")

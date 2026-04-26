"""
Plotting script for Experiment 03 — Pareto Filtering Evaluation
Generates three key figures and saves them to results/.

Figures produced:
  fig_03_1_elimination_rate.pdf      — Pareto elimination rate per scenario
  fig_03_2_strategy_comparison.pdf   — Balance + bottleneck index by strategy
  fig_03_3_liverpool_casestudy.pdf   — Liverpool food: min pairwise Fréchet
                                       comparison (the key case study)

Usage:
  python api/experiments/plot_exp03.py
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
DATA_PATH   = RESULTS_DIR / "exp_03_pareto_filtering.json"

RESULTS_DIR.mkdir(exist_ok=True)

# ── Style ──────────────────────────────────────────────────────────────────────
plt.rcParams.update({
    "font.family":       "serif",
    "font.size":         10,
    "axes.titlesize":    11,
    "axes.labelsize":    10,
    "xtick.labelsize":   9,
    "ytick.labelsize":   9,
    "legend.fontsize":   9,
    "figure.dpi":        150,
    "axes.spines.top":   False,
    "axes.spines.right": False,
    "axes.grid":         True,
    "grid.alpha":        0.3,
    "grid.linestyle":    "--",
})

C_PARETO   = "#2c7bb6"   # blue
C_POI      = "#d7191c"   # red
C_DIV      = "#f4a460"   # orange
C_ELIM     = "#4d9de0"   # light blue for elimination bars
C_NEUTRAL  = "#888888"   # grey for reference lines

# ── Load data ──────────────────────────────────────────────────────────────────
with open(DATA_PATH) as f:
    data = json.load(f)

overall   = data["overall"]
scenarios = [s for s in data["by_scenario"] if not s.get("error")]


# ══════════════════════════════════════════════════════════════════════════════
# Figure 1 — Pareto elimination rate per scenario
# ══════════════════════════════════════════════════════════════════════════════

def plot_elimination_rate():
    labels = [
        s["scenario"].replace("_", "\n")
        for s in scenarios
    ]
    elim_rates = [s["pareto_elimination_rate"] * 100 for s in scenarios]
    candidates = [s["candidate_count"] for s in scenarios]
    front_sizes = [s["pareto_front_size"] for s in scenarios]

    x = np.arange(len(labels))

    fig, ax = plt.subplots(figsize=(8, 4.5))

    bars = ax.bar(x, elim_rates, color=C_ELIM, alpha=0.85, zorder=3,
                  edgecolor="white", linewidth=0.5)

    # Annotate each bar with "front_size / candidates"
    for i, (bar, c, f) in enumerate(zip(bars, candidates, front_sizes)):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height() + 1.5,
            f"{f}/{c} routes",
            ha="center", va="bottom", fontsize=8
        )

    # Mean line
    mean_rate = overall["mean_pareto_elimination_rate"] * 100
    ax.axhline(mean_rate, color=C_NEUTRAL, linestyle="--", linewidth=1.2,
               label=f"Mean: {mean_rate:.1f}%")

    ax.set_xticks(x)
    ax.set_xticklabels(labels, ha="center")
    ax.set_ylabel("Pareto elimination rate (%)")
    ax.set_title("Pareto Elimination Rate per Scenario\n"
                 "(annotation shows routes on Pareto front / total candidates)")
    ax.set_ylim(0, 95)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.14), fontsize=9)

    fig.tight_layout(rect=[0, 0.13, 1, 1])
    out = RESULTS_DIR / "fig_03_1_elimination_rate.pdf"
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved: {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Figure 2 — Strategy comparison: balance index and bottleneck index
# ══════════════════════════════════════════════════════════════════════════════

def plot_strategy_comparison():
    strat_names  = ["pareto", "poi_only", "diversity_only"]
    strat_labels = ["Pareto", "POI-only", "Diversity-only"]
    colours      = [C_PARETO, C_POI, C_DIV]

    ss = overall["strategy_summary"]

    fig, axes = plt.subplots(1, 2, figsize=(10, 4.5))

    # ── Left: per-scenario balance index grouped bars ─────────────────────────
    ax = axes[0]
    n_scenarios = len(scenarios)
    x = np.arange(n_scenarios)
    width = 0.26

    for i, (strat, label, colour) in enumerate(
        zip(strat_names, strat_labels, colours)
    ):
        vals = [s["strategies"][strat]["balance_index"] for s in scenarios]
        offset = (i - 1) * width
        bars = ax.bar(x + offset, vals, width, label=label,
                      color=colour, alpha=0.85, zorder=3)

    scen_labels = [s["scenario"].replace("_", "\n") for s in scenarios]
    ax.set_xticks(x)
    ax.set_xticklabels(scen_labels, ha="center", fontsize=7.5)
    ax.set_ylabel("Balance index")
    ax.set_title("Balance Index by Strategy and Scenario")
    ax.set_ylim(0, 1.0)
    # Highlight the one diversity_only win
    for i, s in enumerate(scenarios):
        if s["winner_by_balance_index"] == "diversity_only":
            ax.annotate("*", xy=(i, 0.72), ha="center", fontsize=13,
                        color=C_DIV, fontweight="bold")

    # ── Right: overall mean balance + bottleneck side-by-side ─────────────────
    ax2 = axes[1]
    metrics = ["mean_balance_index", "mean_bottleneck_index"]
    metric_labels = ["Balance index", "Bottleneck index"]
    x2 = np.arange(len(metrics))
    width2 = 0.22

    for i, (strat, label, colour) in enumerate(
        zip(strat_names, strat_labels, colours)
    ):
        vals2 = [ss[strat][m] for m in metrics]
        offset2 = (i - 1) * width2
        bars2 = ax2.bar(x2 + offset2, vals2, width2, label=label,
                        color=colour, alpha=0.85, zorder=3)
        # Annotate value on top of each bar
        for bar, v in zip(bars2, vals2):
            ax2.text(bar.get_x() + bar.get_width() / 2,
                     bar.get_height() + 0.008,
                     f"{v:.3f}", ha="center", va="bottom", fontsize=7.5)

    ax2.set_xticks(x2)
    ax2.set_xticklabels(metric_labels)
    ax2.set_ylabel("Score (0–1)")
    ax2.set_title("Mean Balance and Bottleneck Index\nAcross All 7 Scenarios")
    ax2.set_ylim(0, 0.85)
    handles, labels = ax.get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", bbox_to_anchor=(0.5, -0.04), ncol=3, fontsize=8)

    fig.tight_layout(rect=[0, 0.14, 1, 1])
    out = RESULTS_DIR / "fig_03_2_strategy_comparison.pdf"
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved: {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Figure 3 — Liverpool food 30m case study: Pareto vs POI-only
#            Shows pairwise Fréchet distances as a clustered dot plot
#            to illustrate the geometric diversity difference
# ══════════════════════════════════════════════════════════════════════════════

def plot_liverpool_casestudy():
    # Extract Liverpool food 30m scenario
    liv = next(s for s in scenarios if s["scenario"] == "liverpool_food_30m")

    strats = ["pareto", "poi_only", "diversity_only"]
    labels = ["Pareto", "POI-only", "Diversity-only"]
    colours = [C_PARETO, C_POI, C_DIV]

    fig, axes = plt.subplots(1, 3, figsize=(10, 4.5))

    # ── Panel 1: Mean pairwise Fréchet distance ───────────────────────────────
    ax = axes[0]
    mean_fd = [liv["strategies"][s]["pairwise_frechet_m"]["mean"] for s in strats]
    min_fd  = [liv["strategies"][s]["pairwise_frechet_m"]["min"]  for s in strats]

    x = np.arange(len(strats))
    w = 0.35
    b1 = ax.bar(x - w/2, mean_fd, w, label="Mean pairwise",
                color=colours, alpha=0.85, zorder=3)
    b2 = ax.bar(x + w/2, min_fd,  w, label="Min pairwise",
                color=colours, alpha=0.45, zorder=3, hatch="//",
                edgecolor="white")

    for bar, v in zip(b1, mean_fd):
        ax.text(bar.get_x() + bar.get_width() / 2,
                bar.get_height() + 8,
                f"{v:.0f}m", ha="center", va="bottom", fontsize=8)
    for bar, v in zip(b2, min_fd):
        ax.text(bar.get_x() + bar.get_width() / 2,
                bar.get_height() + 8,
                f"{v:.0f}m", ha="center", va="bottom", fontsize=8)

    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_ylabel("Fréchet distance (m)")
    ax.set_title("Pairwise Fréchet Distance\n(higher = more diverse)")

    solid_patch  = mpatches.Patch(color="grey", alpha=0.85, label="Mean pairwise")
    hatch_patch  = mpatches.Patch(color="grey", alpha=0.45, hatch="//",
                                  label="Min pairwise")
    ax.legend(
        handles=[solid_patch, hatch_patch],
        fontsize=8,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.15),
        ncol=2,
    )

    # ── Panel 2: Diversity score ──────────────────────────────────────────────
    ax2 = axes[1]
    div_scores = [liv["strategies"][s]["diversity_score"]["mean"] for s in strats]
    bars2 = ax2.bar(labels, div_scores, color=colours, alpha=0.85, zorder=3)
    for bar, v in zip(bars2, div_scores):
        ax2.text(bar.get_x() + bar.get_width() / 2,
                 bar.get_height() + 0.005,
                 f"{v:.3f}", ha="center", va="bottom", fontsize=9)
    ax2.set_ylabel("Mean diversity score (0–1)")
    ax2.set_title("Route Diversity Score\n(higher = more diverse)")
    ax2.set_ylim(0, 0.55)

    # ── Panel 3: Balance vs bottleneck ────────────────────────────────────────
    ax3 = axes[2]
    bal  = [liv["strategies"][s]["balance_index"]    for s in strats]
    bot  = [liv["strategies"][s]["bottleneck_index"] for s in strats]
    poi  = [liv["strategies"][s]["poi_score"]["mean"] for s in strats]

    x3 = np.arange(len(strats))
    w3 = 0.25
    bars_bal = ax3.bar(x3 - w3, bal, w3, label="Balance index",
                       color=colours, alpha=0.85, zorder=3)
    bars_bot = ax3.bar(x3,       bot, w3, label="Bottleneck index",
                       color=colours, alpha=0.45, zorder=3, hatch="//",
                       edgecolor="white")

    for bar, v in zip(bars_bal, bal):
        ax3.text(bar.get_x() + bar.get_width() / 2,
                 bar.get_height() + 0.005,
                 f"{v:.3f}", ha="center", va="bottom", fontsize=8)
    for bar, v in zip(bars_bot, bot):
        ax3.text(bar.get_x() + bar.get_width() / 2,
                 bar.get_height() + 0.005,
                 f"{v:.3f}", ha="center", va="bottom", fontsize=8)

    ax3.set_xticks(x3 - w3/2)
    ax3.set_xticklabels(labels)
    ax3.set_ylabel("Score (0–1)")
    ax3.set_title("Balance and Bottleneck Index")
    ax3.set_ylim(0, 0.85)

    solid_patch2 = mpatches.Patch(color="grey", alpha=0.85, label="Balance")
    hatch_patch2 = mpatches.Patch(color="grey", alpha=0.45, hatch="//",
                                  label="Bottleneck")
    ax3.legend(
        handles=[solid_patch2, hatch_patch2],
        fontsize=8,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.15),
        ncol=2,
    )

    fig.suptitle(
        "Liverpool Food Routes (30 min) — Strategy Comparison Case Study",
        fontsize=11
    )
    fig.tight_layout(rect=[0, 0.13, 1, 0.92])
    out = RESULTS_DIR / "fig_03_3_liverpool_casestudy.pdf"
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved: {out}")


# ══════════════════════════════════════════════════════════════════════════════
# Run all
# ══════════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print("Generating Experiment 03 figures...")
    plot_elimination_rate()
    plot_strategy_comparison()
    plot_liverpool_casestudy()
    print("Done.")

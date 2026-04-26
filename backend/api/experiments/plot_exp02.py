"""
Experiment 02 — Figure Generation
==================================
Reads exp_02_constraint_satisfaction.json and produces report-ready PDF
figures for the Aim 2 constraint satisfaction evaluation.

Figures:
  fig_02_1_distance_fidelity_by_density.pdf
      Grouped bars — mean distance deviation and yield by route type/density

  fig_02_2_distance_fidelity_by_budget.pdf
      Grouped bars — mean distance deviation by time budget for one-way vs
      loop discovery routes

  fig_02_3_poi_availability.pdf
      Grouped bars — POI hit rate, preferred-window hit rate, and widened
      fallback rate by category density group

  fig_02_4_loop_closure_by_density.pdf
      Grouped bars — loop closure gap and share under 50 m by density class

Usage:
  python api/experiments/plot_exp02.py [path/to/exp_02_constraint_satisfaction.json]

  Defaults to api/experiments/results/exp_02_constraint_satisfaction.json
  Outputs PDFs to api/experiments/results/figures/
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

PLOT_CACHE_DIR = Path(os.environ.get("TMPDIR", "/tmp")) / "plot_exp02_cache"
PLOT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("MPLCONFIGDIR", str(PLOT_CACHE_DIR / "matplotlib"))
os.environ.setdefault("XDG_CACHE_HOME", str(PLOT_CACHE_DIR / "xdg"))

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
import numpy as np


# -- Paths ---------------------------------------------------------------------

DEFAULT_JSON = Path(__file__).parent / "results" / "exp_02_constraint_satisfaction.json"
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

C_ONE_WAY = "#2166ac"
C_LOOP = "#b2182b"
C_COMMON = "#1b9e77"
C_MEDIUM = "#d95f02"
C_RARE = "#7570b3"
C_FALLBACK = "#c51b7d"
C_NEUTRAL = "#777777"
C_UNDER50 = "#5aae61"


# -- Helpers -------------------------------------------------------------------


def _mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _pct(value):
    return value * 100.0 if value is not None else None


def _route_deviation_values(cases, route_type=None, density=None, budget=None):
    values = []
    for case in cases:
        if "error" in case:
            continue
        if route_type and case.get("route_type") != route_type:
            continue
        if density and case.get("origin", {}).get("density_class") != density:
            continue
        if budget and case.get("time_budget_min") != budget:
            continue
        for route in case.get("routes", []):
            if route.get("deviation_pct") is not None:
                values.append(route["deviation_pct"])
    return values


def _yield_rate(cases, route_type=None, density=None, budget=None):
    rows = []
    for case in cases:
        if "error" in case:
            continue
        if route_type and case.get("route_type") != route_type:
            continue
        if density and case.get("origin", {}).get("density_class") != density:
            continue
        if budget and case.get("time_budget_min") != budget:
            continue
        rows.append(case)

    requested = sum(row.get("requested_k", 0) for row in rows)
    returned = sum(row.get("returned", 0) for row in rows)
    return returned / requested if requested else None


def _annotate_bars(ax, bars, fmt="{:.1f}", dy=2, fontsize=7):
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


# -- Figure 2.1: Distance Fidelity by Density ----------------------------------


def plot_2a_density(data):
    exp = data["experiment_2a_distance_fidelity_surface"]
    cases = exp["cases"]
    densities = ["dense", "suburban", "sparse"]
    labels = ["Dense", "Suburban", "Sparse"]

    one_way_dev = [
        _mean(_route_deviation_values(cases, route_type="one_way", density=d))
        for d in densities
    ]
    loop_dev = [
        _mean(_route_deviation_values(cases, route_type="loop", density=d))
        for d in densities
    ]
    one_way_yield = [
        _pct(_yield_rate(cases, route_type="one_way", density=d))
        for d in densities
    ]
    loop_yield = [_pct(_yield_rate(cases, route_type="loop", density=d)) for d in densities]

    x = np.arange(len(densities))
    width = 0.34

    fig, ax1 = plt.subplots(figsize=(5.6, 3.4))
    bars_non = ax1.bar(
        x - width / 2,
        one_way_dev,
        width,
        label="One-way discovery deviation",
        color=C_ONE_WAY,
        alpha=0.88,
        zorder=3,
    )
    bars_loop = ax1.bar(
        x + width / 2,
        loop_dev,
        width,
        label="Loop discovery deviation",
        color=C_LOOP,
        alpha=0.78,
        zorder=3,
    )
    _annotate_bars(ax1, bars_non, fmt="{:.1f}%")
    _annotate_bars(ax1, bars_loop, fmt="{:.1f}%")

    ax1.set_ylabel("Mean distance deviation (%)")
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels)
    ax1.set_ylim(0, max(loop_dev + one_way_dev) * 1.35)
    ax1.set_title("Discovery-route fidelity vs availability by density class")

    ax2 = ax1.twinx()
    ax2.plot(
        x,
        one_way_yield,
        marker="o",
        color=C_ONE_WAY,
        linewidth=1.4,
        label="One-way yield",
    )
    ax2.plot(
        x,
        loop_yield,
        marker="s",
        color=C_LOOP,
        linewidth=1.4,
        linestyle="--",
        label="Loop yield",
    )
    ax2.set_ylabel("Route yield (%)")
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
        ncol=2,
    )

    out = FIGURE_DIR / "fig_02_1_distance_fidelity_by_density.pdf"
    fig.tight_layout(rect=[0, 0.13, 1, 1])
    fig.savefig(out)
    plt.close(fig)
    print(f"  Saved {out}")


# -- Figure 2.2: Distance Fidelity by Budget -----------------------------------


def plot_2a_budget(data):
    exp = data["experiment_2a_distance_fidelity_surface"]
    cases = exp["cases"]
    budgets = exp["time_budgets_min"]

    one_way = [
        _mean(_route_deviation_values(cases, route_type="one_way", budget=b))
        for b in budgets
    ]
    loop = [
        _mean(_route_deviation_values(cases, route_type="loop", budget=b))
        for b in budgets
    ]
    loop_yield = [_pct(_yield_rate(cases, route_type="loop", budget=b)) for b in budgets]

    x = np.arange(len(budgets))
    width = 0.34

    fig, ax = plt.subplots(figsize=(5.8, 3.3))
    bars_one = ax.bar(
        x - width / 2,
        one_way,
        width,
        label="One-way discovery",
        color=C_ONE_WAY,
        alpha=0.88,
        zorder=3,
    )
    bars_loop = ax.bar(
        x + width / 2,
        loop,
        width,
        label="Loop discovery",
        color=C_LOOP,
        alpha=0.78,
        zorder=3,
    )
    _annotate_bars(ax, bars_one, fmt="{:.1f}%")
    _annotate_bars(ax, bars_loop, fmt="{:.1f}%")

    for i, y in enumerate(loop_yield):
        if y is not None:
            ax.annotate(
                f"loop yield\n{y:.0f}%",
                xy=(x[i] + width / 2, loop[i]),
                xytext=(0, 18),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=7,
                color=C_LOOP,
            )

    ax.set_xticks(x)
    ax.set_xticklabels([f"{b} min" for b in budgets])
    ax.set_ylabel("Mean distance deviation (%)")
    ax.set_title("Discovery-route distance fidelity by time budget")
    ax.set_ylim(0, max(loop + one_way) * 1.55)
    ax.legend(
        loc="upper center",
        bbox_to_anchor=(0.5, -0.14),
        framealpha=0.92,
        ncol=2,
    )

    out = FIGURE_DIR / "fig_02_2_distance_fidelity_by_budget.pdf"
    fig.tight_layout(rect=[0, 0.13, 1, 1])
    fig.savefig(out)
    plt.close(fig)
    print(f"  Saved {out}")


# -- Figure 2.3: POI Availability ----------------------------------------------


def plot_2b_poi_availability(data):
    exp = data["experiment_2b_poi_availability_by_category_density"]
    valid = [case for case in exp["cases"] if "error" not in case]
    groups = ["common", "medium", "rare"]
    labels = ["Common", "Medium", "Rare"]

    hit_rates = []
    budget_rates = []
    fallback_rates = []
    deviations = []
    for group in groups:
        rows = [row for row in valid if row["category_density_group"] == group]
        hit_rates.append(_pct(sum(row["matching_poi_found"] for row in rows) / len(rows)))
        budget_rates.append(_pct(sum(row["poi_found_in_budget_window"] for row in rows) / len(rows)))
        fallback_rates.append(_pct(sum(row["widened_search_triggered"] for row in rows) / len(rows)))
        deviations.append(_mean([row["mean_route_deviation_pct"] for row in rows]))

    x = np.arange(len(groups))
    width = 0.24

    fig, ax1 = plt.subplots(figsize=(5.8, 3.5))
    bars_hit = ax1.bar(
        x - width,
        hit_rates,
        width,
        label="Matching POI found",
        color=C_COMMON,
        alpha=0.85,
        zorder=3,
    )
    bars_budget = ax1.bar(
        x,
        budget_rates,
        width,
        label="Preferred window hit",
        color=C_MEDIUM,
        alpha=0.85,
        zorder=3,
    )
    bars_fallback = ax1.bar(
        x + width,
        fallback_rates,
        width,
        label="Widened fallback",
        color=C_FALLBACK,
        alpha=0.78,
        zorder=3,
    )

    ax1.set_xticks(x)
    ax1.set_xticklabels(labels)
    ax1.set_ylabel("Case rate (%)")
    ax1.set_ylim(0, 110)
    ax1.yaxis.set_major_formatter(ticker.PercentFormatter())
    ax1.set_title("POI availability and fallback by category density")
    ax1.legend(
        loc="upper center",
        bbox_to_anchor=(0.5, -0.14),
        ncol=3,
        framealpha=0.92,
    )

    ax2 = ax1.twinx()
    ax2.plot(
        x,
        deviations,
        marker="D",
        color=C_NEUTRAL,
        linewidth=1.4,
        label="Mean route deviation",
    )
    ax2.set_ylabel("Mean route deviation (%)")
    ax2.set_ylim(0, max(deviations) * 1.55)
    for i, value in enumerate(deviations):
        ax2.annotate(
            f"{value:.1f}%",
            xy=(x[i], value),
            xytext=(0, 8),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=7,
            color=C_NEUTRAL,
        )

    out = FIGURE_DIR / "fig_02_3_poi_availability.pdf"
    fig.tight_layout(rect=[0, 0.13, 1, 1])
    fig.savefig(out)
    plt.close(fig)
    print(f"  Saved {out}")


# -- Figure 2.4: Loop Closure by Density ---------------------------------------


def plot_2c_loop_closure(data):
    exp = data["experiment_2c_loop_closure_accuracy"]
    by_density = exp["by_density"]
    closure_rows = [row for row in exp["cases"] if row.get("closure_gap_m") is not None]
    densities = ["dense", "suburban", "sparse"]
    labels = ["Dense", "Suburban", "Sparse"]

    mean_gaps = [
        by_density.get(d, {}).get("mean_closure_gap_m")
        for d in densities
    ]
    under_50 = []
    for density in densities:
        rows = [
            row
            for row in closure_rows
            if row.get("origin", {}).get("density_class") == density
        ]
        under_50.append(_pct(sum(row["closure_gap_m"] <= 50 for row in rows) / len(rows)) if rows else None)

    x = np.arange(len(densities))

    fig, ax1 = plt.subplots(figsize=(5.3, 3.4))
    bars = ax1.bar(
        x,
        mean_gaps,
        width=0.55,
        color=[C_ONE_WAY, C_MEDIUM, C_LOOP],
        alpha=0.82,
        zorder=3,
        label="Mean closure gap",
    )
    _annotate_bars(ax1, bars, fmt="{:.1f} m")
    ax1.axhline(
        50,
        color=C_NEUTRAL,
        linestyle="--",
        linewidth=1.1,
        label="50 m practical closure threshold",
    )
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels)
    ax1.set_ylabel("Mean closure gap (m)")
    ax1.set_title("Loop discovery closure quality by density")
    ax1.set_ylim(0, max(mean_gaps) * 1.35)

    ax2 = ax1.twinx()
    ax2.plot(
        x,
        under_50,
        color=C_UNDER50,
        marker="o",
        linewidth=1.5,
        label="Share under 50 m",
    )
    ax2.set_ylim(0, 110)
    ax2.set_ylabel("Routes under 50 m (%)")
    ax2.yaxis.set_major_formatter(ticker.PercentFormatter())
    for i, value in enumerate(under_50):
        ax2.annotate(
            f"{value:.0f}%",
            xy=(x[i], value),
            xytext=(0, 7),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=7,
            color=C_UNDER50,
        )

    h1, l1 = ax1.get_legend_handles_labels()
    h2, l2 = ax2.get_legend_handles_labels()
    ax1.legend(
        h1 + h2,
        l1 + l2,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.14),
        framealpha=0.92,
        ncol=2,
    )

    out = FIGURE_DIR / "fig_02_4_loop_closure_by_density.pdf"
    fig.tight_layout(rect=[0, 0.13, 1, 1])
    fig.savefig(out)
    plt.close(fig)
    print(f"  Saved {out}")


# -- Main ----------------------------------------------------------------------


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_JSON
    with path.open() as f:
        data = json.load(f)

    print(f"Reading {path}")
    print(f"Writing figures to {FIGURE_DIR}")
    plot_2a_density(data)
    plot_2a_budget(data)
    plot_2b_poi_availability(data)
    plot_2c_loop_closure(data)


if __name__ == "__main__":
    main()

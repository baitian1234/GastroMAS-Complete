from pathlib import Path

import matplotlib as mpl
import matplotlib.patheffects as pe
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from mpl_toolkits.mplot3d.art3d import Poly3DCollection


ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "figures"


METHOD_COLORS = {
    "LLM-only MiniMax": "#7AA6D8",
    "Naive Medical RAG": "#8FB58A",
    "GastroMAS": "#D98F6F",
    "BM25": "#B7B7B7",
    "KG-expanded BM25": "#C9B79C",
    "Embedding retrieval": "#79AFA9",
    "GraphRAG fusion": "#D98F6F",
    "kg_raw": "#7AA6D8",
    "rag_raw": "#B7B7B7",
    "kg_rag_raw": "#79AFA9",
    "case_dx_only": "#B9A3D5",
    "kg_case_dx": "#A9B77A",
    "kg_rag_case_dx": "#8FB58A",
    "full": "#D98F6F",
    "direct_mention": "#9DA8B5",
    "mechanism_path_only": "#D0B38A",
    "three_layer_kg": "#D98F6F",
}


BAR_COLORS = {
    "LLM-only MiniMax": "#A9C7E8",
    "Naive Medical RAG": "#BFD9B6",
    "GastroMAS": "#F2B185",
    "BM25": "#D0D4D8",
    "KG-expanded BM25": "#D6C2E8",
    "Embedding retrieval": "#9FD3CF",
    "GraphRAG fusion": "#F0A6A0",
}


BAR_HATCHES = {
    "LLM-only MiniMax": "//",
    "Naive Medical RAG": "--",
    "GastroMAS": "xx",
    "BM25": "\\\\",
    "KG-expanded BM25": "..",
    "Embedding retrieval": "++",
    "GraphRAG fusion": "oo",
}


def set_style() -> None:
    mpl.rcParams.update(
        {
            "font.family": "serif",
            "font.serif": ["Times New Roman", "Times", "DejaVu Serif"],
            "axes.titlesize": 12,
            "axes.titleweight": "bold",
            "axes.labelsize": 10.5,
            "xtick.labelsize": 9.5,
            "ytick.labelsize": 9.5,
            "legend.fontsize": 10,
            "figure.facecolor": "white",
            "axes.facecolor": "white",
            "savefig.facecolor": "white",
            "savefig.dpi": 300,
            "axes.edgecolor": "#333333",
            "axes.linewidth": 0.95,
            "grid.color": "#D9D9D9",
            "grid.linewidth": 0.7,
            "grid.alpha": 0.55,
            "hatch.linewidth": 0.65,
        }
    )


def format_axis(ax, ylim=None, ylabel=None):
    ax.grid(axis="y")
    ax.set_axisbelow(True)
    if ylim is not None:
        ax.set_ylim(*ylim)
    if ylabel:
        ax.set_ylabel(ylabel)


def plot_grouped_bars(
    ax,
    metrics,
    method_values,
    method_order,
    title,
    ylim,
    annotate_values=True,
):
    x = np.arange(len(metrics))
    n_methods = len(method_order)
    width = min(0.84 / max(n_methods, 1), 0.23)
    label_offsets = np.linspace(-0.18, 0.18, n_methods) * width

    for idx, method in enumerate(method_order):
        offset = (idx - (n_methods - 1) / 2) * width
        bars = ax.bar(
            x + offset,
            method_values[method],
            width=width,
            label=method,
            color=BAR_COLORS.get(method, METHOD_COLORS[method]),
            edgecolor="#2F2F2F",
            linewidth=0.85,
            hatch=BAR_HATCHES.get(method, ""),
        )
        if annotate_values:
            for metric_idx, bar in enumerate(bars):
                current = method_values[method][metric_idx]
                text = (
                    f"{current:.1f}"
                    if ylim[1] > 1.5
                    else f"{current:.3f}".rstrip("0").rstrip(".")
                )
                ax.text(
                    bar.get_x() + bar.get_width() / 2 + label_offsets[idx],
                    bar.get_height() + (ylim[1] - ylim[0]) * 0.02,
                    text,
                    ha="center",
                    va="bottom",
                    fontsize=6.7 if n_methods > 3 else 7.0,
                    color="#222222",
                )

    ax.set_title(title)
    ax.set_xticks(x)
    ax.set_xticklabels(metrics)
    format_axis(ax, ylim=ylim)
    for spine in ax.spines.values():
        spine.set_color("#333333")
        spine.set_linewidth(0.95)


def plot_compact_lines(ax, metrics, method_values, method_order, title, ylim, ylabel=None):
    x = np.arange(len(metrics))
    for method in method_order:
        values = method_values[method]
        ax.plot(
            x,
            values,
            marker="o",
            markersize=5.5,
            linewidth=2.0,
            color=METHOD_COLORS[method],
            label=method,
        )
        for idx, value in enumerate(values):
            ax.text(
                x[idx],
                value + (ylim[1] - ylim[0]) * 0.03,
                f"{value:.1f}" if ylim[1] > 1.5 else f"{value:.3f}".rstrip("0").rstrip("."),
                ha="center",
                va="bottom",
                fontsize=8,
            )

    ax.set_title(title)
    ax.set_xticks(x)
    ax.set_xticklabels(metrics)
    ax.grid(axis="y")
    ax.set_axisbelow(True)
    ax.set_ylim(*ylim)
    if ylabel:
        ax.set_ylabel(ylabel)


def plot_shaded_lines(ax, xlabels, method_values, method_order, title, ylim, ylabel=None):
    x = np.arange(len(xlabels))
    for method in method_order:
        values = np.array(method_values[method], dtype=float)
        spread = np.full_like(values, 0.65)
        ax.plot(
            x,
            values,
            marker="o",
            markersize=4.2,
            linewidth=1.75,
            color=METHOD_COLORS[method],
            label=method,
        )
        ax.fill_between(
            x,
            values - spread,
            values + spread,
            color=METHOD_COLORS[method],
            alpha=0.12,
            linewidth=0.0,
        )
        for idx, value in enumerate(values):
            ax.text(
                x[idx],
                value + (ylim[1] - ylim[0]) * 0.028,
                f"{value:.1f}",
                ha="center",
                va="bottom",
                fontsize=7.5,
            )

    ax.set_title(title, pad=6, fontsize=11.5, fontweight="bold")
    ax.set_xticks(x)
    ax.set_xticklabels(xlabels)
    ax.grid(axis="y", linestyle="-", linewidth=0.7, alpha=0.35)
    ax.set_axisbelow(True)
    ax.set_ylim(*ylim)
    ax.spines["top"].set_linewidth(0.6)
    ax.spines["right"].set_linewidth(0.6)
    ax.spines["left"].set_linewidth(0.8)
    ax.spines["bottom"].set_linewidth(0.8)
    if ylabel:
        ax.set_ylabel(ylabel)


def plot_broken_panel(ax_top, ax_bottom, xlabels, method_values, method_order, title, top_ylim, bottom_ylim):
    x = np.arange(len(xlabels))

    for method in method_order:
        values = np.array(method_values[method], dtype=float)
        spread = np.full_like(values, 0.55)
        color = METHOD_COLORS[method]

        for ax in (ax_top, ax_bottom):
            ax.plot(
                x,
                values,
                marker="o",
                markersize=4.8,
                linewidth=1.95,
                color=color,
                label=method,
            )
            ax.fill_between(
                x,
                values - spread,
                values + spread,
                color=color,
                alpha=0.12,
                linewidth=0.0,
            )

        for idx, value in enumerate(values):
            target_ax = ax_top if value >= top_ylim[0] else ax_bottom
            offset = (target_ax.get_ylim()[1] - target_ax.get_ylim()[0]) * 0.06
            target_ax.text(
                x[idx],
                value + offset,
                f"{value:.1f}",
                ha="center",
                va="bottom",
                fontsize=8,
            )

    ax_top.set_title(title, pad=6, fontsize=11.5, fontweight="bold")
    ax_top.set_ylim(*top_ylim)
    ax_bottom.set_ylim(*bottom_ylim)

    for ax in (ax_top, ax_bottom):
        ax.grid(axis="y", linestyle="-", linewidth=0.65, alpha=0.32)
        ax.set_axisbelow(True)
        ax.spines["top"].set_linewidth(0.8)
        ax.spines["right"].set_linewidth(0.8)
        ax.spines["left"].set_linewidth(0.8)
        ax.spines["bottom"].set_linewidth(0.8)

    ax_top.spines["bottom"].set_visible(False)
    ax_bottom.spines["top"].set_visible(False)
    ax_top.tick_params(labelbottom=False, bottom=False)
    ax_bottom.set_xticks(x)
    ax_bottom.set_xticklabels(xlabels)

    d = 0.008
    kwargs_top = dict(transform=ax_top.transAxes, color="#333333", clip_on=False, linewidth=1.0)
    kwargs_bottom = dict(transform=ax_bottom.transAxes, color="#333333", clip_on=False, linewidth=1.0)
    ax_top.plot((-d, +d), (-d, +d), **kwargs_top)
    ax_top.plot((1 - d, 1 + d), (-d, +d), **kwargs_top)
    ax_bottom.plot((-d, +d), (1 - d, 1 + d), **kwargs_bottom)
    ax_bottom.plot((1 - d, 1 + d), (1 - d, 1 + d), **kwargs_bottom)


def make_combined_judge_axis(ax):
    x_semantic = np.array([0.0, 1.0, 2.0])
    x_rule = np.array([3.55, 4.55, 5.55])
    x_all = np.concatenate([x_semantic, x_rule])

    semantic_values = {
        "LLM-only MiniMax": [70.65, 76.09, 76.09],
        "Naive Medical RAG": [63.04, 71.74, 76.09],
        "GastroMAS": [84.78, 91.30, 92.39],
    }
    rule_values = {
        "LLM-only MiniMax": [63.04, 67.39, 68.48],
        "Naive Medical RAG": [61.96, 67.39, 68.48],
        "GastroMAS": [90.22, 94.57, 95.65],
    }
    markers = {
        "LLM-only MiniMax": "s",
        "Naive Medical RAG": "^",
        "GastroMAS": "o",
    }
    display_labels = {
        "LLM-only MiniMax": "LLM-only",
        "Naive Medical RAG": "Naive RAG",
        "GastroMAS": "GastroMAS",
    }
    x_offsets = {
        "LLM-only MiniMax": -0.035,
        "Naive Medical RAG": 0.035,
        "GastroMAS": 0.0,
    }

    for method in ["LLM-only MiniMax", "Naive Medical RAG", "GastroMAS"]:
        color = METHOD_COLORS[method]
        offset = x_offsets[method]
        line_kwargs = dict(
            color=color,
            marker=markers[method],
            markersize=5.0,
            markeredgecolor=color,
            markeredgewidth=1.0,
            linewidth=2.0,
            solid_capstyle="round",
        )
        ax.plot(
            x_semantic + offset,
            semantic_values[method],
            label=display_labels[method],
            **line_kwargs,
        )
        ax.plot(x_rule + offset, rule_values[method], **line_kwargs)

        if method == "GastroMAS":
            for x, value in zip(x_all, semantic_values[method] + rule_values[method]):
                ax.text(
                    x,
                    value + 1.05,
                    f"{value:.1f}",
                    ha="center",
                    va="bottom",
                    fontsize=8.5,
                    color="#222222",
                )

    ax.axvline(2.78, color="#A0A0A0", linewidth=0.8, linestyle="--", dashes=(3, 3))
    ax.set_xlim(-0.35, 5.90)
    ax.set_ylim(58, 98.2)
    ax.set_ylabel("Score (%)")
    ax.set_xticks(x_all)
    ax.set_xticklabels(["Top-1", "Top-3", "Top-5", "Top-1", "Top-3", "Top-5"])
    ax.text(
        x_semantic.mean(),
        -0.20,
        "Semantic Judge",
        ha="center",
        va="top",
        transform=ax.get_xaxis_transform(),
        fontsize=9.5,
        fontweight="bold",
    )
    ax.text(
        x_rule.mean(),
        -0.20,
        "Rule Judge",
        ha="center",
        va="top",
        transform=ax.get_xaxis_transform(),
        fontsize=9.5,
        fontweight="bold",
    )
    ax.grid(axis="y", linestyle="-", linewidth=0.75, alpha=0.42)
    ax.grid(axis="x", visible=False)
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_linewidth(1.0)
    ax.spines["bottom"].set_linewidth(1.0)
    ax.tick_params(axis="both", width=0.9, length=3.5)
    ax.legend(
        loc="lower center",
        frameon=False,
        ncol=3,
        bbox_to_anchor=(0.5, 1.03),
        fontsize=9.5,
        handlelength=1.5,
        columnspacing=0.75,
        borderaxespad=0.2,
        labelspacing=0.35,
    )


def plot_judge_3d_panel(ax, judge_values, title, show_zlabel=False):
    x = np.array([1.0, 3.0, 5.0])
    x_smooth = np.linspace(x.min(), x.max(), 96)
    methods = ["LLM-only MiniMax", "Naive Medical RAG", "GastroMAS"]
    y_positions = np.arange(len(methods), dtype=float)
    display_labels = {
        "LLM-only MiniMax": "LLM-only",
        "Naive Medical RAG": "Naive RAG",
        "GastroMAS": "GastroMAS",
    }
    markers = {
        "LLM-only MiniMax": "s",
        "Naive Medical RAG": "^",
        "GastroMAS": "o",
    }
    z_floor = 58.0
    ribbon_half_width = 0.045
    shadow_half_width = 0.095

    def make_ribbon(x_values, y_center, z_values, half_width):
        vertices = []
        for idx in range(len(x_values) - 1):
            vertices.append(
                [
                    (x_values[idx], y_center - half_width, z_values[idx]),
                    (x_values[idx], y_center + half_width, z_values[idx]),
                    (x_values[idx + 1], y_center + half_width, z_values[idx + 1]),
                    (x_values[idx + 1], y_center - half_width, z_values[idx + 1]),
                ]
            )
        return vertices

    for method, y_value in zip(methods, y_positions):
        values = np.array(judge_values[method], dtype=float)
        color = METHOD_COLORS[method]
        # A quadratic curve keeps the three measured markers exact while avoiding
        # the brittle look of long, angular 3D segments.
        z_smooth = np.polyval(np.polyfit(x, values, deg=2), x_smooth)
        z_smooth = np.clip(z_smooth, values.min() - 0.8, values.max() + 0.8)

        floor_vertices = make_ribbon(
            x_smooth,
            y_value - 0.035,
            np.full_like(x_smooth, z_floor + 0.18),
            shadow_half_width,
        )
        ax.add_collection3d(
            Poly3DCollection(
                floor_vertices,
                facecolor=mpl.colors.to_rgba(color, 0.105),
                edgecolor="none",
                zorder=1,
            )
        )
        ax.plot(
            x_smooth,
            np.full_like(x_smooth, y_value - 0.035),
            np.full_like(x_smooth, z_floor + 0.25),
            color="#1F1F1F",
            linewidth=5.0,
            alpha=0.07,
            solid_capstyle="round",
            zorder=1,
        )

        ribbon_vertices = make_ribbon(x_smooth, y_value, z_smooth, ribbon_half_width)
        ax.add_collection3d(
            Poly3DCollection(
                ribbon_vertices,
                facecolor=mpl.colors.to_rgba(color, 0.20),
                edgecolor="none",
                zorder=3,
            )
        )
        ax.plot(
            x_smooth,
            np.full_like(x_smooth, y_value - 0.028),
            z_smooth - 0.55,
            color="#171717",
            linewidth=5.2,
            alpha=0.115,
            solid_capstyle="round",
            zorder=3,
        )
        line = ax.plot(
            x_smooth,
            np.full_like(x_smooth, y_value),
            z_smooth,
            color=color,
            linewidth=3.35,
            solid_capstyle="round",
            zorder=4,
        )[0]
        line.set_path_effects(
            [
                pe.SimpleLineShadow(offset=(1.3, -1.3), alpha=0.22, rho=0.96),
                pe.Normal(),
            ]
        )
        ax.scatter(
            x + 0.035,
            np.full_like(x, y_value - 0.035),
            values - 0.65,
            s=96,
            marker=markers[method],
            color="#111111",
            alpha=0.15,
            linewidth=0.0,
            depthshade=False,
            zorder=4,
        )
        ax.scatter(
            x,
            np.full_like(x, y_value),
            values,
            s=76,
            marker=markers[method],
            color=color,
            edgecolor="white",
            linewidth=1.05,
            depthshade=False,
            zorder=5,
        )

        if method == "GastroMAS":
            for x_value, score in zip(x, values):
                ax.text(
                    x_value,
                    y_value,
                    score + 1.55,
                    f"{score:.1f}",
                    ha="center",
                    va="bottom",
                    fontsize=10.8,
                    color="#222222",
                    zorder=6,
                )

    ax.set_title(title, pad=8, fontsize=16.8, fontweight="bold")
    ax.set_xlim(0.5, 5.5)
    ax.set_ylim(-0.35, 2.35)
    ax.set_zlim(58, 98.5)
    ax.set_xticks(x)
    ax.set_xticklabels(["Top-1", "Top-3", "Top-5"], fontsize=12.6)
    ax.set_yticks(y_positions)
    ax.set_yticklabels([display_labels[method] for method in methods], fontsize=12.2)
    ax.set_zticks([60, 70, 80, 90])
    ax.set_xlabel("Rank", labelpad=4.0, fontsize=15.0, fontweight="bold")
    ax.set_ylabel("")
    if show_zlabel:
        ax.set_zlabel("Score (%)", labelpad=5.5, fontsize=15.0, fontweight="bold")

    ax.view_init(elev=23, azim=-57)
    ax.set_box_aspect((1.42, 0.78, 0.86))
    ax.tick_params(axis="both", which="major", pad=1, labelsize=11.8)
    ax.tick_params(axis="z", which="major", pad=2, labelsize=11.8)

    pane_color = (0.955, 0.955, 0.955, 1.0)
    ax.xaxis.set_pane_color(pane_color)
    ax.yaxis.set_pane_color(pane_color)
    ax.zaxis.set_pane_color((1.0, 1.0, 1.0, 1.0))
    for axis in (ax.xaxis, ax.yaxis, ax.zaxis):
        axis._axinfo["grid"]["color"] = (0.70, 0.70, 0.70, 0.54)
        axis._axinfo["grid"]["linewidth"] = 0.50
        axis._axinfo["axisline"]["color"] = (0.22, 0.22, 0.22, 1.0)
        axis._axinfo["tick"]["inward_factor"] = 0.0
        axis._axinfo["tick"]["outward_factor"] = 0.15


def plot_dumbbell(ax, metrics, baseline_values, ours_values, baseline_label, ours_label, title, xlim):
    y = np.arange(len(metrics))
    for idx, metric in enumerate(metrics):
        ax.plot(
            [baseline_values[idx], ours_values[idx]],
            [y[idx], y[idx]],
            color="#BDBDBD",
            linewidth=2.0,
            zorder=1,
        )
        ax.scatter(
            baseline_values[idx],
            y[idx],
            color=METHOD_COLORS[baseline_label],
            edgecolor="#3A3A3A",
            s=58,
            zorder=3,
            label=baseline_label if idx == 0 else None,
        )
        ax.scatter(
            ours_values[idx],
            y[idx],
            color=METHOD_COLORS[ours_label],
            edgecolor="#3A3A3A",
            s=58,
            zorder=3,
            label=ours_label if idx == 0 else None,
        )
        ax.text(
            baseline_values[idx] - (xlim[1] - xlim[0]) * 0.03,
            y[idx] + 0.08,
            f"{baseline_values[idx]:.1f}",
            ha="right",
            va="bottom",
            fontsize=8,
        )
        ax.text(
            ours_values[idx] + (xlim[1] - xlim[0]) * 0.03,
            y[idx] + 0.08,
            f"{ours_values[idx]:.1f}",
            ha="left",
            va="bottom",
            fontsize=8,
        )

    ax.set_title(title)
    ax.set_yticks(y)
    ax.set_yticklabels(metrics)
    ax.set_xlim(*xlim)
    ax.grid(axis="x")
    ax.set_axisbelow(True)


def save_figure(fig, stem: str):
    fig.savefig(OUT_DIR / f"{stem}.png", dpi=300, bbox_inches="tight")
    fig.savefig(OUT_DIR / f"{stem}.pdf", bbox_inches="tight")
    plt.close(fig)


def make_main_multitask_figure():
    fig, axes = plt.subplots(1, 3, figsize=(14.2, 4.15))

    hospital_metrics = ["Top-1", "Top-3", "Top-5", "Safety"]
    hospital_values = {
        "LLM-only MiniMax": [70.65, 76.09, 76.09, 1.00],
        "Naive Medical RAG": [63.04, 71.74, 76.09, 0.00],
        "GastroMAS": [84.78, 91.30, 92.39, 68.00],
    }
    plot_grouped_bars(
        axes[0],
        hospital_metrics,
        hospital_values,
        ["LLM-only MiniMax", "Naive Medical RAG", "GastroMAS"],
        "(a) Hospital Cases",
        (0, 100),
    )
    axes[0].set_ylabel("Score (%)")

    cure_metrics = ["NDCG@10", "R@100", "MRR@10"]
    cure_values = {
        "BM25": [0.267, 0.477, 0.563],
        "KG-expanded BM25": [0.263, 0.454, 0.549],
        "Embedding retrieval": [0.313, 0.585, 0.625],
        "GraphRAG fusion": [0.359, 0.611, 0.698],
    }
    plot_grouped_bars(
        axes[1],
        cure_metrics,
        cure_values,
        ["BM25", "KG-expanded BM25", "Embedding retrieval", "GraphRAG fusion"],
        "(b) CUREv1 Retrieval",
        (0, 0.8),
    )
    axes[1].set_ylabel("Score")

    health_metrics = ["Acc.", "Valid Acc."]
    health_values = {
        "LLM-only MiniMax": [80.98, 88.00],
        "Naive Medical RAG": [81.60, 85.26],
        "GastroMAS": [88.96, 90.63],
    }
    plot_grouped_bars(
        axes[2],
        health_metrics,
        health_values,
        ["LLM-only MiniMax", "Naive Medical RAG", "GastroMAS"],
        "(c) Health Gastro QA",
        (0, 100),
    )
    axes[2].set_ylabel("Accuracy (%)")

    handles = []
    labels = []
    for ax in axes:
        h, l = ax.get_legend_handles_labels()
        for handle, label in zip(h, l):
            if label not in labels:
                handles.append(handle)
                labels.append(label)
        ax.legend_.remove() if ax.get_legend() else None

    fig.legend(
        handles,
        labels,
        loc="lower center",
        ncol=4,
        frameon=True,
        bbox_to_anchor=(0.5, -0.035),
        edgecolor="#D8D8D8",
        facecolor="white",
        framealpha=1.0,
        fancybox=False,
        borderpad=0.55,
        handlelength=1.8,
        handleheight=0.9,
        columnspacing=1.55,
        labelspacing=0.55,
    )
    fig.subplots_adjust(bottom=0.25, wspace=0.32)
    save_figure(fig, "exp_main_multitask")


def make_judge_figure():
    semantic_values = {
        "LLM-only MiniMax": [70.65, 76.09, 76.09],
        "Naive Medical RAG": [63.04, 71.74, 76.09],
        "GastroMAS": [84.78, 91.30, 92.39],
    }
    rule_values = {
        "LLM-only MiniMax": [63.04, 67.39, 68.48],
        "Naive Medical RAG": [61.96, 67.39, 68.48],
        "GastroMAS": [90.22, 94.57, 95.65],
    }
    methods = ["LLM-only MiniMax", "Naive Medical RAG", "GastroMAS"]
    display_labels = {
        "LLM-only MiniMax": "LLM-only",
        "Naive Medical RAG": "Naive RAG",
        "GastroMAS": "GastroMAS",
    }
    markers = {
        "LLM-only MiniMax": "s",
        "Naive Medical RAG": "^",
        "GastroMAS": "o",
    }

    fig = plt.figure(figsize=(8.45, 4.08))
    ax_semantic = fig.add_axes([0.005, 0.015, 0.505, 0.83], projection="3d")
    ax_rule = fig.add_axes([0.492, 0.015, 0.505, 0.83], projection="3d")
    plot_judge_3d_panel(ax_semantic, semantic_values, "Semantic Judge", show_zlabel=True)
    plot_judge_3d_panel(ax_rule, rule_values, "Rule Judge", show_zlabel=False)

    handles = [
        Line2D(
            [0],
            [0],
            color=METHOD_COLORS[method],
            marker=markers[method],
            markersize=6.3,
            linewidth=3.0,
            label=display_labels[method],
        )
        for method in methods
    ]
    fig.legend(
        handles=handles,
        loc="upper center",
        frameon=False,
        ncol=3,
        bbox_to_anchor=(0.5, 0.995),
        handlelength=1.8,
        columnspacing=1.35,
        borderaxespad=0.0,
        fontsize=14.8,
    )
    save_figure(fig, "exp_hospital_judges")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    set_style()
    make_main_multitask_figure()
    make_judge_figure()


if __name__ == "__main__":
    main()

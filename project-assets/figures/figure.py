import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
import numpy as np
from pathlib import Path
from PIL import Image
import textwrap

# Coefficient-sensitivity figure for the GastroMAS paper.
settings = [
    ".90/.10/.00", ".80/.10/.10", ".80/.20/.00",
    ".70/.10/.20", ".70/.20/.10", ".60/.20/.20",
    ".60/.30/.10", ".50/.30/.20", ".40/.40/.20"
]
tick_labels = [
    "C1", "C2", "C3",
    "C4", "C5", "C6",
    "C7", "C8", "C9"
]
x = np.arange(len(settings))
selected_idx = settings.index(".70/.20/.10")

metrics = [
    {
        "name": "NDCG@10",
        "title": "(a) NDCG@10",
        "values": np.array([0.326, 0.345, 0.341, 0.352, 0.359, 0.355, 0.348, 0.336, 0.309]),
        "emb": 0.313,
        "bm25": 0.267,
        "ylim": (0.25, 0.375),
        "yticks": np.arange(0.25, 0.376, 0.025),
        "line": "#c96c64",
        "bar": "#efd3ce",
        "bar_sel": "#dfaaa1",
    },
    {
        "name": "Recall@100",
        "title": "(b) Recall@100",
        "values": np.array([0.592, 0.603, 0.597, 0.608, 0.611, 0.614, 0.607, 0.596, 0.543]),
        "emb": 0.585,
        "bm25": 0.477,
        "ylim": (0.45, 0.625),
        "yticks": np.arange(0.45, 0.626, 0.025),
        "line": "#2f7f7b",
        "bar": "#d5e7e4",
        "bar_sel": "#9fcac5",
    },
    {
        "name": "MRR@10",
        "title": "(c) MRR@10",
        "values": np.array([0.637, 0.671, 0.661, 0.693, 0.698, 0.695, 0.681, 0.661, 0.613]),
        "emb": 0.625,
        "bm25": 0.563,
        "ylim": (0.55, 0.715),
        "yticks": np.arange(0.55, 0.716, 0.025),
        "line": "#355c8a",
        "bar": "#d8e1ee",
        "bar_sel": "#aebfd8",
    },
]

plt.rcParams.update({
    "font.family": "DejaVu Serif",
    "font.size": 9,
    "axes.labelsize": 10,
    "xtick.labelsize": 7.4,
    "ytick.labelsize": 8.4,
    "axes.linewidth": 0.8,
})

out_dir = Path(__file__).resolve().parent

fig = plt.figure(figsize=(10.4, 3.8))
gs = fig.add_gridspec(1, 3, left=0.055, right=0.99, top=0.79, bottom=0.36, wspace=0.31)
axes = [fig.add_subplot(gs[0, i]) for i in range(3)]

for ax, m in zip(axes, metrics):
    y = m["values"]
    bar_colors = [m["bar"]] * len(settings)
    bar_colors[selected_idx] = m["bar_sel"]

    ax.bar(x, y, width=0.62, color=bar_colors, edgecolor="#2f2f2f", linewidth=0.65, zorder=2)
    ax.plot(x, y, marker="o", markersize=3.7, linewidth=1.45, color=m["line"], zorder=3)

    ax.axhline(m["emb"], linestyle="--", linewidth=0.9, color="#777777", zorder=1)
    ax.axhline(m["bm25"], linestyle=":", linewidth=1.0, color="#777777", zorder=1)

    yrange = m["ylim"][1] - m["ylim"][0]
    ax.text(-0.58, m["emb"] + yrange * 0.018, f"Emb {m['emb']:.3f}",
            color="#666666", fontsize=7.1, ha="left", va="bottom")
    ax.text(-0.58, m["bm25"] + yrange * 0.018, f"BM25 {m['bm25']:.3f}",
            color="#666666", fontsize=7.1, ha="left", va="bottom")

    ax.bar([selected_idx], [y[selected_idx]], width=0.62, color=m["bar_sel"],
           edgecolor="black", linewidth=1.15, zorder=2.6)

    # Keep the numeric value above the selected bar.
    ax.text(selected_idx, y[selected_idx] + yrange * 0.040, f"{y[selected_idx]:.3f}",
            ha="center", va="bottom", fontsize=8.5, fontweight="bold")

    ax.annotate(
        "selected",
        xy=(selected_idx + 0.12, y[selected_idx] + yrange * 0.010),
        xytext=(selected_idx + 0.95, min(y[selected_idx] + yrange * 0.085, m["ylim"][1] - yrange * 0.020)),
        textcoords="data",
        ha="left",
        va="center",
        fontsize=7.0,
        color="#444444",
        arrowprops=dict(arrowstyle="-", linewidth=0.6, color="#555555", shrinkA=1, shrinkB=2),
        bbox=dict(boxstyle="round,pad=0.12", facecolor="white", edgecolor="none", alpha=0.78),
        zorder=5,
    )

    ax.set_ylim(*m["ylim"])
    ax.set_yticks(m["yticks"])
    ax.set_ylabel(m["name"])
    ax.set_xticks(x)
    ax.set_xticklabels(tick_labels)
    ax.set_xlabel("Coefficient setting ID", labelpad=8)
    ax.tick_params(axis="x", pad=2)
    ax.grid(axis="y", linestyle="--", linewidth=0.45, alpha=0.30, zorder=0)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    ax.text(0.5, -0.48, m["title"], transform=ax.transAxes,
            ha="center", va="top", fontsize=11, fontweight="bold")

legend_handles = [
    Patch(facecolor="#d8e1ee", edgecolor="#2f2f2f", linewidth=0.65, label="Score"),
    Line2D([0], [0], color="#666666", marker="o", linewidth=1.45, markersize=3.7, label="Metric curve"),
    Line2D([0], [0], color="#777777", linestyle="--", linewidth=0.9, label="Emb baseline"),
    Line2D([0], [0], color="#777777", linestyle=":", linewidth=1.0, label="BM25 baseline"),
]
fig.legend(handles=legend_handles, loc="upper center", ncol=4, frameon=False, bbox_to_anchor=(0.5, 0.965), fontsize=8)

png_path = out_dir / "gastro_coeff_sensitivity_selected_offset.png"
pdf_path = out_dir / "gastro_coeff_sensitivity_selected_offset.pdf"
svg_path = out_dir / "gastro_coeff_sensitivity_selected_offset.svg"

fig.savefig(png_path, dpi=600, bbox_inches="tight")
fig.savefig(pdf_path, bbox_inches="tight")
fig.savefig(svg_path, bbox_inches="tight")
plt.close(fig)

caption = ("Fig. 4. Coefficient sensitivity of graph-aware retrieval on CUREv1 gastroenterology. "
           "Coefficient IDs C1-C9 denote $(\\alpha,\\beta,\\gamma)$ settings 90/10/0, 80/10/10, "
           "80/20/0, 70/10/20, 70/20/10, 60/20/20, 60/30/10, 50/30/20, and 40/40/20, respectively, "
           "with values shown as percentages. The selected C5 setting achieves the best NDCG@10 "
           "and MRR@10 while keeping Recall@100 competitive.")

fig_prev = plt.figure(figsize=(10.4, 4.2))
ax_img = fig_prev.add_axes([0, 0.20, 1, 0.80])
ax_img.imshow(Image.open(png_path).convert("RGB"))
ax_img.axis("off")
ax_cap = fig_prev.add_axes([0.055, 0.02, 0.90, 0.15])
ax_cap.axis("off")
wrapped = "\n".join(textwrap.wrap(caption, width=120))
ax_cap.text(0, 1, wrapped, ha="left", va="top", fontsize=10.5, family="DejaVu Serif")
preview_path = out_dir / "gastro_agent.png"
fig_prev.savefig(preview_path, dpi=300, bbox_inches="tight")
plt.close(fig_prev)

print(png_path)
print(pdf_path)
print(svg_path)
print(preview_path)

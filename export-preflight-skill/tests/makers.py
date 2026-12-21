# -*- coding: utf-8 -*-
"""本地合成作图脚本（模拟平台提供的 make_figure 输入，仅供测试）。"""
import numpy as np


def make_figure():
    """典型科研折线图：细线、误差棒、网格、图例、标记点。"""
    import matplotlib.pyplot as plt

    rng = np.random.default_rng(7)
    x = np.linspace(0, 4 * np.pi, 60)
    y1 = np.sin(x)
    y2 = np.cos(x) * 0.8

    fig, ax = plt.subplots(figsize=(6.4, 4.8), dpi=100)
    ax.errorbar(x, y1, yerr=0.12, fmt="-o", ms=3, lw=0.3, mew=0.2,
                elinewidth=0.3, capsize=2, label="channel A")
    ax.plot(x, y2, "-s", ms=3, lw=0.4, mew=0.2, label="channel B")
    ax.grid(True, lw=0.2, alpha=0.7)
    ax.set_xlabel("time (s)")
    ax.set_ylabel("signal (mV)")
    ax.set_title("Synthetic response $\\alpha=0.5$")
    ax.legend(framealpha=0.9, edgecolor="0.4")
    for spine in ax.spines.values():
        spine.set_linewidth(0.3)
    ax.tick_params(width=0.3)
    return fig


def make_figure_transparent():
    """含半透明填充与半透明散点的图，用于透明度拼合测试。"""
    import matplotlib.pyplot as plt

    x = np.linspace(0, 10, 40)
    fig, ax = plt.subplots(figsize=(5.5, 3.6), dpi=100)
    ax.plot(x, np.exp(-x / 4), lw=1.2, color="tab:blue", label="decay")
    ax.fill_between(x, np.exp(-x / 4) - 0.1, np.exp(-x / 4) + 0.1,
                    color="tab:blue", alpha=0.35, label="95% CI")
    ax.scatter(x, np.exp(-x / 4) + 0.03 * np.sin(8 * x), s=14,
               c="tab:red", alpha=0.6, label="samples")
    ax.set_xlabel("dose (µM)")
    ax.set_ylabel("response")
    ax.legend()
    return fig


def make_figure_image():
    """内嵌位图（imshow）图稿，用于 PDF 有效 dpi 检查。"""
    import matplotlib.pyplot as plt

    data = np.outer(np.sin(np.linspace(0, 6, 240)), np.cos(np.linspace(0, 6, 320)))
    fig, ax = plt.subplots(figsize=(6.0, 4.0), dpi=100)
    ax.imshow(data, cmap="viridis", extent=(0, 1, 0, 1), aspect="auto")
    ax.set_xlabel("x")
    ax.set_ylabel("y")
    ax.set_title("field map")
    return fig


def make_figure_multiline():
    """多行文本、旋转文本、数学式与中文缺失字符的鲁棒性测试。"""
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(6.0, 4.2), dpi=100)
    t = np.linspace(0, 2 * np.pi, 50)
    ax.plot(t, np.sin(t), lw=0.6)
    ax.set_xlabel("angle $\\theta$ (rad)")
    ax.set_ylabel("amplitude\n(normalized)")
    ax.set_title("First line\nsecond line $\\sum_i x_i$")
    ax.text(1.5, 0.5, "rotated label 45°", rotation=45, fontsize=11)
    ax.text(4.0, -0.6, "µm ± 0.2 °C", fontsize=10)
    ax.tick_params(axis="x", labelrotation=30)
    return fig


def make_figure_bars():
    """柱状图 + 表格边框，覆盖 Patch/Collection 线宽路径。"""
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(5.0, 3.5), dpi=100)
    heights = [0.8, 1.2, 0.6, 1.5]
    ax.bar(range(4), heights, width=0.6, edgecolor="black", linewidth=0.2,
           color=["#4C72B0", "#DD8452", "#55A868", "#C44E52"])
    ax.errorbar(range(4), heights, yerr=[0.1] * 4, fmt="none",
                ecolor="black", elinewidth=0.3, capsize=3)
    ax.set_xticks(range(4))
    ax.set_xticklabels(["A", "B", "C", "D"])
    ax.set_ylabel("count")
    ax.set_title("grouped assay")
    return fig


def make_figure_polluted():
    """模拟任务书警告的真实污染脚本：import 时改 savefig rcParams。

    savefig.bbox='tight'（保存时自动裁边）+ pdf.fonttype=3（Type 3 字体）
    + savefig.dpi=72 + savefig.transparent=True——导出层必须全部中和，
    否则物理尺寸/字体/透明度必挂。另含长 y 轴标题考验版面内缩。
    """
    import matplotlib.pyplot as plt

    plt.rcParams["savefig.bbox"] = "tight"
    plt.rcParams["savefig.dpi"] = 72
    plt.rcParams["savefig.transparent"] = True
    plt.rcParams["pdf.fonttype"] = 3
    plt.rcParams["ps.fonttype"] = 3

    x = np.linspace(0, 10, 50)
    fig, ax = plt.subplots(figsize=(6.8, 4.4))
    ax.plot(x, np.sinc(x - 5), lw=0.4, label="sinc")
    ax.grid(True, lw=0.25)
    ax.set_xlabel("detuning (Hz)")
    ax.set_ylabel("normalized transmission coefficient through the cavity")
    ax.set_title("polluted rcParams case")
    ax.legend()
    fig.tight_layout()
    return fig


def make_figure_cjk_missing():
    """含 CJK 文字的图稿：DejaVu 无中文字形，触发缺字检测与回退。"""
    import matplotlib.pyplot as plt

    x = np.arange(5)
    fig, ax = plt.subplots(figsize=(6.0, 4.0))
    ax.plot(x, x ** 2, lw=0.6, label="capacity")
    ax.set_xlabel("循环次数")
    ax.set_ylabel("放电比容量 (mAh/g)")
    ax.set_title("锂电池循环性能")
    ax.legend()
    return fig


def make_figure_complex():
    """多子图 + 共享颜色条 + 多列图例 + 等高线 + 总标题（任务书点名的复杂版式）。"""
    import matplotlib.pyplot as plt

    rng = np.random.default_rng(3)
    x = np.linspace(-2, 2, 120)
    y = np.linspace(-2, 2, 100)
    X, Y = np.meshgrid(x, y)
    Z1 = np.exp(-(X ** 2 + Y ** 2))
    Z2 = np.exp(-((X - 0.7) ** 2 + (Y - 0.5) ** 2) * 2)

    fig, axes = plt.subplots(2, 2, figsize=(7.2, 5.6))
    im = axes[0, 0].imshow(Z1, extent=(-2, 2, -2, 2), origin="lower", cmap="viridis")
    axes[0, 0].set_title("heatmap $\\rho(x,y)$")
    cs = axes[0, 1].contour(X, Y, Z2, levels=6, linewidths=0.3, colors="k")
    axes[0, 1].clabel(cs, fontsize=7)
    axes[0, 1].set_title("contour")
    for k in range(3):
        axes[1, 0].plot(x, np.sin(x * (k + 1)), lw=0.4, label=f"mode {k}")
    axes[1, 0].legend(ncol=3, fontsize=8, loc="upper center",
                      bbox_to_anchor=(0.5, 1.25))
    axes[1, 0].set_title("modes")
    axes[1, 1].bar(range(6), rng.uniform(0.5, 1.5, 6), width=0.55,
                   edgecolor="black", linewidth=0.25)
    axes[1, 1].set_title("bars")
    fig.colorbar(im, ax=axes, shrink=0.8, label="density")
    fig.suptitle("multi-panel summary with colorbar and wide legend")
    return fig

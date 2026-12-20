# -*- coding: utf-8 -*-
"""render_mpl.py — 可选 matplotlib 后端：同一 figure spec → PNG(≥300dpi)+PDF。

matplotlib 不存在时整个模块退化为 available()==False，调用方照常只交付 SVG。
PDF 采用 TrueType(fonttype=42) 嵌入，位图 dpi 按期刊预设下限 300。
渲染数值全部来自 spec，不自算统计量。
"""

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _OK = True
except Exception:
    _OK = False

MM2IN = 1.0 / 25.4


def available():
    return _OK


def _has_cjk(spec):
    import json as _json
    s = _json.dumps(spec, ensure_ascii=False)
    return any('一' <= ch <= '鿿' for ch in s)


def _pick_fonts(cjk):
    """返回 (font_list, cjk_ok)。cjk_ok=False 表示系统无 CJK 字体。"""
    from matplotlib import font_manager
    installed = {f.name for f in font_manager.fontManager.ttflist}
    base = ["Helvetica", "Arial", "DejaVu Sans"]
    if not cjk:
        return base, True
    for c in ("Microsoft YaHei", "Noto Sans CJK SC", "SimHei",
              "WenQuanYi Micro Hei", "PingFang SC", "Arial Unicode MS",
              "Source Han Sans SC", "Noto Sans CJK"):
        if c in installed:
            return [c] + base, True
    return base, False


def render(spec, out_prefix, dpi=300):
    """返回 (文件列表, 字体说明)。调用前确保 available()。"""
    cv = spec["canvas"]
    W = cv["width_mm"] * MM2IN
    H = cv["height_mm"] * MM2IN
    base = spec.get("font_pt", 7)
    cjk = _has_cjk(spec)
    fonts, cjk_ok = _pick_fonts(cjk)
    font_note = ("字体=%s" % fonts[0] if cjk_ok else
                 "系统无 CJK 字体，位图/PDF 中文将缺字形；"
                 "SVG 不受影响（文本未转曲，阅读端自动回退）")
    matplotlib.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": fonts,
        "font.size": base,
        "axes.linewidth": 0.7,
        "pdf.fonttype": 42,   # TrueType 嵌入，满足字体嵌入要求
        "ps.fonttype": 42,
        "svg.fonttype": "none",
        "axes.unicode_minus": False,
    })
    panels = spec["panels"]
    ncol = cv.get("ncol", len(panels))
    nrow = (len(panels) + ncol - 1) // ncol
    fig, axes = plt.subplots(nrow, ncol, figsize=(W, H), squeeze=False)
    for i, ps in enumerate(panels):
        ax = axes[i // ncol][i % ncol]
        _draw_panel(ax, ps, base)
    for j in range(len(panels), nrow * ncol):
        axes[j // ncol][j % ncol].axis("off")
    if spec.get("footer"):
        fig.tight_layout(pad=0.4, rect=[0, 0.055, 1, 1])
        fig.text(0.01, 0.006, spec["footer"], fontsize=max(base - 1, 5),
                 ha="left", va="bottom")
    else:
        fig.tight_layout(pad=0.4)
    files = []
    png = out_prefix + ".png"
    fig.savefig(png, dpi=dpi)
    files.append(png)
    pdf = out_prefix + ".pdf"
    fig.savefig(pdf)
    files.append(pdf)
    plt.close(fig)
    return files, font_note


def _axis_title(axd):
    t = axd.get("title", "")
    if axd.get("unit"):
        t += " (%s)" % axd["unit"]
    return t


def _draw_panel(ax, ps, base):
    kind = ps["kind"]
    if kind == "heatmap":
        _draw_heatmap(ax, ps, base)
        return
    if ps["y"].get("scale") == "log":
        ax.set_yscale("log")
    if ps["x"].get("scale") == "log" and ps["x"].get("type") != "categorical":
        ax.set_xscale("log")
    for s in ps["series"]:
        col = s.get("color", "#0072B2")
        name = s.get("name")
        if kind == "bar":
            xs = [b["x"] + s.get("offset", 0.0) for b in s["bars"]]
            vs = [b["value"] for b in s["bars"]]
            ye = [b.get("yerr") for b in s["bars"]]
            ye = ye if any(v is not None for v in ye) else None
            ax.bar(xs, vs, width=ps.get("bar_width", 0.62), color=col,
                   edgecolor="black", linewidth=0.5, yerr=ye,
                   error_kw=dict(elinewidth=0.6, capsize=2), label=name)
        elif kind == "boxplot":
            for bx in s["boxes"]:
                ax.bxp([{"med": bx["median"], "q1": bx["q1"], "q3": bx["q3"],
                         "whislo": bx["whis_lo"], "whishi": bx["whis_hi"],
                         "fliers": bx.get("fliers", [])}],
                       positions=[bx["x"]], widths=0.55,
                       patch_artist=True,
                       boxprops=dict(facecolor=col, alpha=0.55, linewidth=0.5),
                       medianprops=dict(color="black", linewidth=0.9),
                       flierprops=dict(marker="o", markersize=2,
                                       markerfacecolor="none"))
            pts = s.get("points", [])
            if pts:
                ax.scatter([d["x"] for d in pts], [d["y"] for d in pts],
                           s=3, color=col, alpha=0.45, linewidths=0)
        elif kind == "scatter":
            ax.scatter([d["x"] for d in s["points"]],
                       [d["y"] for d in s["points"]],
                       s=max((s.get("size", 0.6) * 3) ** 2, 2),
                       color=col, alpha=s.get("alpha", 0.85),
                       linewidths=0, label=name)
            if s.get("regression"):
                r = s["regression"]
                import numpy as _np  # matplotlib 存在时 numpy 必有
                xs = _np.array(r["x_range"])
                ax.plot(xs, r["slope"] * xs + r["intercept"], "--",
                        color=r.get("color", "#000000"), linewidth=0.8)
        elif kind == "line":
            segs, cur = [], []
            for d in s["points"]:
                if d.get("break"):
                    if cur:
                        segs.append(cur)
                        cur = []
                else:
                    cur.append(d)
            if cur:
                segs.append(cur)
            for seg in segs:
                ax.plot([d["x"] for d in seg], [d["y"] for d in seg],
                        "-o", color=col, markersize=2.5, linewidth=0.8,
                        label=name if seg is segs[0] else None)
        elif kind == "histogram":
            for b in s["bins"]:
                ax.bar((b["x0"] + b["x1"]) / 2, b["count"],
                       width=b["x1"] - b["x0"], color=col, alpha=0.75,
                       edgecolor="black", linewidth=0.5, align="center")
    for tx in ps.get("texts", []):
        ax.text(tx.get("fx", 0.05), tx.get("fy", 0.92), tx["text"],
                transform=ax.transAxes, fontsize=tx.get("size", 6),
                ha={"start": "left", "middle": "center"}.get(
                    tx.get("anchor", "start"), "left"), va="top")
    for br in ps.get("brackets", []):
        ax.plot([br["x1"], br["x1"], br["x2"], br["x2"]],
                [br["y"], br["y"] + 0.01, br["y"] + 0.01, br["y"]],
                color="black", linewidth=0.5, clip_on=False)
        ax.text((br["x1"] + br["x2"]) / 2, br["y"], br["label"],
                ha="center", va="bottom", fontsize=max(base - 1, 5))
    if ps["x"].get("type") == "categorical":
        ax.set_xticks(range(len(ps["x"]["labels"])))
        ax.set_xticklabels(ps["x"]["labels"], fontsize=max(base - 1, 5))
        if max((len(str(x)) for x in ps["x"]["labels"]), default=0) > 8:
            for t in ax.get_xticklabels():
                t.set_rotation(30)
                t.set_ha("right")
        ax.set_xlim(-0.5, len(ps["x"]["labels"]) - 0.5)
    else:
        ax.set_xlim(*ps["x"]["range"])
        ax.set_xticks(ps["x"]["ticks"])
        ax.set_xticklabels([render_fmt(v) for v in ps["x"]["ticks"]],
                           fontsize=max(base - 1, 5))
    ax.set_ylim(*ps["y"]["range"])
    if ps["y"].get("scale") != "log":
        ax.set_yticks(ps["y"]["ticks"])
        ax.set_yticklabels([render_fmt(v) for v in ps["y"]["ticks"]],
                           fontsize=max(base - 1, 5))
    ax.set_xlabel(_axis_title(ps["x"]), fontsize=base)
    ax.set_ylabel(_axis_title(ps["y"]), fontsize=base)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    if ps.get("legend") and len(ps.get("series", [])) > 1:
        ax.legend(fontsize=max(base - 1, 5), frameon=False)
    if ps.get("panel_label"):
        ax.text(-0.16, 1.04, ps["panel_label"], transform=ax.transAxes,
                fontsize=base + 1, fontweight="bold")


def render_fmt(v):
    if v == 0:
        return "0"
    av = abs(v)
    if av >= 1e5:
        return "%.0e" % v
    if av < 1e-3:
        return "%.1e" % v
    return "%g" % round(v, 6)


def _draw_heatmap(ax, ps, base):
    s = ps["series"][0]
    labels = s["labels"]
    mat = s["matrix"]
    cb = ps["colorbar"]
    im = ax.imshow(mat, cmap="RdBu_r", vmin=cb["range"][0],
                   vmax=cb["range"][1], aspect="auto")
    n = len(labels)
    for i in range(n):
        for j in range(n):
            v = mat[i][j]
            ax.text(j, i, "%.2f" % v, ha="center", va="center",
                    fontsize=max(base - 1.5, 4.5),
                    color="white" if abs(v) > 0.55 *
                    max(abs(cb["range"][0]), abs(cb["range"][1]))
                    else "black")
    ax.set_xticks(range(n))
    ax.set_xticklabels(labels, rotation=40, ha="right",
                       fontsize=max(base - 1, 5))
    ax.set_yticks(range(n))
    ax.set_yticklabels(labels, fontsize=max(base - 1, 5))
    bar = ax.figure.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    bar.set_label(cb.get("label", ""), fontsize=max(base - 1, 5))
    bar.ax.tick_params(labelsize=max(base - 1.5, 4.5))
    if ps.get("panel_label"):
        ax.text(-0.16, 1.04, ps["panel_label"], transform=ax.transAxes,
                fontsize=base + 1, fontweight="bold")

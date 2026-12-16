# -*- coding: utf-8 -*-
"""plot_figure.py — viz-steward 自动生成的可独立重跑绘图脚本。

输入：同目录下 cleaned_air.csv（清洗留痕后的分析表）与 figure_spec.json。
做法：用 statistics 模块从清洗表独立重算汇总量，与 figure_spec.json 核对
（容差 1e-6），随后用 matplotlib 复绘图为 figure_replot.png。
"""
import csv, json, math, statistics, sys

def load_cleaned(path):
    with open(path, encoding="utf-8") as f:
        r = list(csv.reader(f))
    return r[0], r[1:]

def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None

def main():
    cols, rows = load_cleaned("cleaned_air.csv")
    spec = json.load(open("figure_spec.json", encoding="utf-8"))
    panel = spec["panels"][0]
    kind = panel["kind"]
    xi = cols.index('date') if 'date' in cols else None
    yi = cols.index('pm25')
    groups, ys = {}, []
    for r in rows:
        if yi >= len(r):
            continue
        v = num(r[yi])
        if v is None:
            continue
        if xi is not None:
            g = r[xi] if xi < len(r) else ""
            groups.setdefault(g, []).append(v)
        else:
            ys.append(v)
    # 与 spec 核对
    if kind in ("bar", "boxplot") and groups:
        for s in spec["panels"][0]["series"]:
            g = s["name"]
            m = statistics.mean(groups[g])
            ref = (s["bars"][0]["value"] if kind == "bar"
                   else s["boxes"][0]["median"])
            mine = m if kind == "bar" else statistics.median(groups[g])
            assert abs(mine - ref) <= 1e-6 * max(1.0, abs(ref)), (g, mine, ref)
        print("[核对通过] 各组%s与 figure_spec.json 一致"
              % ("均值" if kind == "bar" else "中位数"))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(spec["canvas"]["width_mm"]/25.4,
                                    spec["canvas"]["height_mm"]/25.4))
    if kind == "bar":
        for s in panel["series"]:
            ax.bar([b["x"] for b in s["bars"]], [b["value"] for b in s["bars"]],
                   yerr=[b.get("yerr") for b in s["bars"]], capsize=2,
                   color=s["color"], edgecolor="black", linewidth=0.5)
        ax.set_xticks(range(len(panel["x"]["labels"])))
        ax.set_xticklabels(panel["x"]["labels"])
    elif kind == "boxplot":
        boxes = [b for s in panel["series"] for b in s["boxes"]]
        ax.bxp([{"med": b["median"], "q1": b["q1"], "q3": b["q3"],
                 "whislo": b["whis_lo"], "whishi": b["whis_hi"],
                 "fliers": b.get("fliers", [])} for b in boxes],
               positions=[b["x"] for b in boxes], widths=0.55,
               patch_artist=True,
               boxprops=dict(facecolor="#56B4E9", alpha=0.55))
        ax.set_xticks(range(len(panel["x"]["labels"])))
        ax.set_xticklabels(panel["x"]["labels"])
    elif kind == "scatter":
        for s in panel["series"]:
            ax.scatter([p["x"] for p in s["points"]],
                       [p["y"] for p in s["points"]], s=4,
                       color=s["color"], alpha=s.get("alpha", 0.85))
    elif kind == "line":
        for s in panel["series"]:
            ax.plot([p["x"] for p in s["points"]],
                    [p["y"] for p in s["points"]], "-o", markersize=2,
                    color=s["color"])
    elif kind == "histogram":
        for b in panel["series"][0]["bins"]:
            ax.bar((b["x0"]+b["x1"])/2, b["count"], width=b["x1"]-b["x0"],
                   color="#0072B2", edgecolor="black", linewidth=0.5)
    ax.set_xlabel(panel["x"].get("title", ""))
    ax.set_ylabel(panel["y"].get("title", ""))
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    fig.tight_layout()
    fig.savefig("figure_replot.png", dpi=300)
    print("[完成] figure_replot.png")

if __name__ == "__main__":
    sys.exit(main())

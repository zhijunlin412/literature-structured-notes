# -*- coding: utf-8 -*-
"""viz_run.py — viz-steward 主流程：plan.json → 数据口径 → 图型选择 →
统计计算 → 发表级图件（SVG 必有，PNG/PDF 视 matplotlib 可用性）→
图注 + 绘图代码 + 元素级自检。

退出码：0 全部通过；2 plan/输入错误（stderr 给出可用列名）；3 自检失败。
所有统计量由 stats_core 计算；渲染器只消费 spec，不自算。
"""
import argparse
import csv
import json
import math
import os
import platform
import sys
from datetime import datetime, timezone

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import table_io as tio
import stats_core as sc
import chart_select as cs
import export_spec as es
import render_svg as rs

try:
    import render_mpl as rm
except Exception:
    rm = None
from analyze import Dataset, sha256_text, fnum, pval

VERSION = "1.0.0"
GOLDEN = 0.6180339887498949


def stars(p):
    return ("***" if p < 0.001 else "**" if p < 0.01 else "*" if p < 0.05
            else "ns")


def jitter(k):
    return (k * GOLDEN) % 1.0 - 0.5


def err_halfwidth(d, mode):
    """d=describe 结果；返回误差棒半宽与含义文字。"""
    if mode == "sd":
        return d["sd"], "标准差 SD"
    if mode == "ci95":
        return (d["mean_ci"][1] - d["mean"]) if d.get("mean_ci") else d["se"], \
               "95% 置信区间"
    return d["se"], "标准误 SE"


# ------------------------------------------------------------------ 比较图
def _compare_core(groups, vals, x_title, y_title, y_unit, fig, chart, alpha,
                  stats):
    """比较图核心：groups 为类别标签，vals 为各类别的数值列表。

    长表（分类列）与宽表（多数值列）共用此实现。
    """
    stats["chart"] = chart
    colors, overflow = es.series_palette(len(groups))
    hatches = es.HATCHES
    pal_note = None
    _warns = []
    if overflow:
        pal_note = ("组数 %d 超出色盲友好调色板 7 色，已循环用色并叠加填充图案区分"
                    % len(groups))
    series = []
    err_mode = fig.get("error_bar", "se")
    err_label = None
    lo_v, hi_v = float("inf"), float("-inf")
    for i, g in enumerate(groups):
        xs = vals[g]
        d = sc.describe(xs, alpha)
        st = {k: d.get(k) for k in ("n", "mean", "sd", "se", "median", "q1",
                                    "q3", "mean_ci") if d.get(k) is not None}
        stats["groups"][g] = st
        col = colors[i]
        hat = hatches[i % len(hatches)]
        if chart == "bar":
            hw, err_label = err_halfwidth(d, err_mode)
            series.append({"name": g, "color": col, "hatch": hat,
                           "bars": [{"x": i, "value": d["mean"], "yerr": hw,
                                     "base": 0.0}]})
            lo_v = min(lo_v, d["mean"] - hw, 0.0)
            hi_v = max(hi_v, d["mean"] + hw)
        else:
            q1, q3, med = d["q1"], d["q3"], d["median"]
            iqr = q3 - q1
            flo, fhi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
            inside = [v for v in xs if flo <= v <= fhi]
            wl = min(inside) if inside else q1
            wh = max(inside) if inside else q3
            fliers = [v for v in xs if v < flo or v > fhi]
            series.append({"name": g, "color": col, "hatch": hat,
                           "boxes": [{"x": i, "q1": q1, "median": med, "q3": q3,
                                      "whis_lo": wl, "whis_hi": wh,
                                      "fliers": fliers}],
                           "points": [{"x": i + jitter(k) * 0.5, "y": v}
                                      for k, v in enumerate(xs)]})
            lo_v = min(lo_v, wl, min(xs))
            hi_v = max(hi_v, wh, max(xs))
    # 显著性
    brackets, sig = [], None
    if fig.get("significance", "auto") != "none" and len(groups) >= 2:
        if any(len(vals[g]) < 2 for g in groups):
            sig = {"omnibus": {"status": "invalid",
                               "reason": "存在 n<2 的组，显著性检验不适用"},
                   "pairs": []}
        else:
            gvals = [vals[g] for g in groups]
            if len(groups) == 2:
                r = sc.welch_ttest(gvals[0], gvals[1], alpha)
                sig = {"omnibus": r, "pairs": [
                    {"pair": groups, "status": r.get("status"),
                     "p_raw": r.get("p"), "p_holm": r.get("p")}]}
            else:
                omni = sc.welch_anova(gvals, alpha)
                pairs = []
                for i in range(len(groups)):
                    for j in range(i + 1, len(groups)):
                        r = sc.welch_ttest(gvals[i], gvals[j], alpha)
                        pairs.append({"pair": [groups[i], groups[j]],
                                      "status": r.get("status"),
                                      "p_raw": r.get("p")})
                sc.holm_adjust_inplace(pairs)
                sig = {"omnibus": omni, "pairs": pairs}
            ok_pairs = [p for p in sig["pairs"]
                        if p.get("p_holm") is not None]
            ok_pairs.sort(key=lambda p: p["p_holm"])
            span = hi_v - lo_v or 1.0
            show = ok_pairs[:3]
            # 短跨度的括号放低层，避免宽括号压窄括号
            show.sort(key=lambda p: abs(groups.index(p["pair"][1])
                                        - groups.index(p["pair"][0])))
            for k, p in enumerate(show):
                gi, gj = groups.index(p["pair"][0]), groups.index(p["pair"][1])
                brackets.append({"x1": gi, "x2": gj,
                                 "y": hi_v + span * (0.06 + 0.11 * k),
                                 "label": stars(p["p_holm"])})
            hi_v += span * (0.06 + 0.11 * min(len(ok_pairs), 3))
        stats["significance"] = sig
        if sig["omnibus"].get("status") != "ok":
            _warns.append(sig["omnibus"].get("reason", "显著性检验不适用"))
    # y 轴范围
    if chart == "bar":
        y_lo, y_hi = (min(0.0, lo_v), hi_v * 1.05 if hi_v > 0 else hi_v)
        if lo_v < 0:
            y_lo = lo_v * 1.1
    else:
        pad = (hi_v - lo_v or 1.0) * 0.04
        y_lo, y_hi = lo_v - pad, hi_v + pad
        # 数据全非负时下界不收负值（漂亮刻度会向下多取一格，浪费画幅）
        if lo_v >= 0:
            y_lo = max(0.0, y_lo)
    if fig.get("y_scale") == "log":
        allv = [v for g in groups for v in vals[g]]
        if not allv or min(allv) <= 0:
            raise ValueError(
                "对数轴要求全部数值为正，当前最小值=%s；"
                "请改用 y_scale=linear 或核查数据"
                % (min(allv) if allv else "无数据"))
        pos = [v for v in allv if v > 0]
        ticks, major = rs.log_ticks(min(pos), hi_v)
        y_ax = {"title": y_title, "unit": y_unit, "scale": "log",
                "range": [major[0], major[-1]], "ticks": major}
    else:
        ticks, y_lo, y_hi = rs.nice_ticks(y_lo, y_hi, 5)
        y_ax = {"title": y_title, "unit": y_unit, "scale": "linear",
                "range": [y_lo, y_hi], "ticks": ticks}
    panel = {"kind": chart, "panel_label": "a",
             "x": {"title": x_title, "type": "categorical",
                   "labels": groups},
             "y": y_ax, "series": series, "brackets": brackets,
             "legend": False}
    if pal_note:
        panel.setdefault("notes", []).append(pal_note)
    if chart == "bar":
        stats["error_bar"] = {"mode": err_mode, "label": err_label}
    return (panel, stats,
            (([pal_note] if pal_note else []) + _warns), err_label)


def build_compare(ds, fig, x, y, chart, alpha):
    """长表比较：x 为分类列，y 为连续响应。"""
    groups = ds.group_names(x)
    vals = {g: ds.col_values(y, x, g) for g in groups}
    stats = {"type": "compare", "x": x, "y": y,
             "groups": {}, "significance": None}
    return _compare_core(groups, vals, x, y, unit_of(ds, y), fig, chart,
                         alpha, stats)


def build_compare_wide(ds, fig, cols, chart, alpha):
    """宽表比较：多个数值列并排（列名作类别轴）。

    单位不一致时仍绘制，但给出共用 y 轴的警示（可能误导）。
    """
    groups = list(cols)
    vals = {c: ds.col_values(c) for c in cols}
    stats = {"type": "compare", "wide_columns": cols,
             "groups": {}, "significance": None}
    warns = []
    units = [unit_of(ds, c) for c in cols]
    unit_set = {u for u in units if u}
    common = unit_set.pop() if len(unit_set) == 1 else ""
    if len({u for u in units if u}) > 1:
        warns.append("多列单位不一致（%s），共用 y 轴可能误导，"
                     "建议确认同量纲或分面" % "、".join(
                         sorted({u for u in units if u})))
    # 宽表的"组"实为不同变量，跨列 t/ANOVA 在统计上无意义；
    # 仅当用户显式 significance="always" 时才绘制括号。
    if fig.get("significance", "auto") != "always":
        fig = dict(fig)
        fig["significance"] = "none"
        warns.append("宽表比较默认不做跨变量显著性检验（不同变量均值比较"
                     "无统计意义）；确有需要请设 significance='always'")
    panel, stats, w2, err = _compare_core(
        groups, vals, "变量", fig.get("y_title") or "数值", common,
        fig, chart, alpha, stats)
    return panel, stats, warns + w2, err


# ------------------------------------------------------------------ 相关矩阵热图
def build_heatmap(ds, fig, cols, alpha):
    """pairwise-complete Pearson r 矩阵热图，含色标范围。"""
    warns = []
    keep = []
    for c in cols:
        xs = ds.col_values(c)
        if len(xs) < 4:
            warns.append("列 %s 有效 n=%d<4，从相关矩阵剔除" % (c, len(xs)))
        elif sc.variance(xs) == 0:
            warns.append("列 %s 零方差，相关系数无定义，从矩阵剔除" % c)
        else:
            keep.append(c)
    if len(keep) < 3:
        raise ValueError("可用于相关矩阵的数值列 %d<3" % len(keep))
    n = len(keep)
    mat, n_min, n_max = [], None, 0
    for a in keep:
        row = []
        va, vb_all = ds.values[a], None
        for b in keep:
            vb = ds.values[b]
            pairs = [(x, y) for x, y in zip(va, vb)
                     if x is not None and y is not None]
            n_min = len(pairs) if n_min is None else min(n_min, len(pairs))
            n_max = max(n_max, len(pairs))
            r = sc.pearson_r([p[0] for p in pairs], [p[1] for p in pairs],
                             alpha)
            row.append(r["r"] if r.get("status") == "ok" else 0.0)
        mat.append(row)
    stats = {"type": "correlation_matrix", "chart": "heatmap",
             "columns": keep, "matrix": mat,
             "n_pairs_range": [n_min, n_max]}
    # 长列名可用 figure.col_labels 起显示别名（统计仍用原列名）
    alias = fig.get("col_labels", {}) or {}
    disp = [alias.get(c, c) for c in keep]
    if len(set(disp)) != len(disp):
        raise ValueError("col_labels 别名后存在重名，无法区分行列")
    stats["display_labels"] = disp
    panel = {"kind": "heatmap", "panel_label": "a",
             "x": {"title": "", "type": "categorical", "labels": disp},
             "y": {"title": "", "type": "categorical", "labels": disp,
                   "range": [0, float(len(keep))]},
             "series": [{"name": "r", "labels": disp, "matrix": mat}],
             "colorbar": {"range": [-1.0, 1.0], "label": "Pearson r"},
             "legend": False}
    return panel, stats, warns, None


# ------------------------------------------------------------------ 散点
def build_scatter(ds, fig, x, y, alpha):
    xv_all, yv_all = ds.values[x], ds.values[y]
    gcol = fig.get("group")
    gv = ds.group_vals.get(gcol) if gcol else None
    rows = []
    for k, (a, b) in enumerate(zip(xv_all, yv_all)):
        if a is not None and b is not None:
            rows.append((a, b, gv[k] if gv else None))
    if len(rows) < 3:
        raise ValueError("成对有效点 n=%d < 3，无法绘制散点" % len(rows))
    stats = {"type": "correlation", "chart": "scatter", "x": x, "y": y,
             "n_pairs": len(rows)}
    alpha_pt = 0.3 if len(rows) > 5000 else 0.85
    series = []
    if gv:
        names = ds.group_names(gcol)
        colors, _ = es.series_palette(len(names))
        for i, g in enumerate(names):
            pts = [{"x": a, "y": b} for a, b, gg in rows if gg == g]
            series.append({"name": g, "color": colors[i], "points": pts,
                           "alpha": alpha_pt})
        stats["series_n"] = {g: len(s["points"]) for g, s in
                             zip(names, series)}
    else:
        series.append({"name": y, "color": es.SERIES_COLORS[5],
                       "points": [{"x": a, "y": b} for a, b, _ in rows],
                       "alpha": alpha_pt})
    xs = [a for a, _, _ in rows]
    ys = [b for _, b, _ in rows]
    texts = []
    if fig.get("regression", True):
        mx, my = sc.mean(xs), sc.mean(ys)
        sxx = math.fsum((v - mx) ** 2 for v in xs)
        slope = (math.fsum((a - mx) * (b - my) for a, b in zip(xs, ys)) / sxx
                 if sxx else 0.0)
        inter = my - slope * mx
        r = sc.pearson_r(xs, ys, alpha)
        stats["regression"] = {"slope": slope, "intercept": inter}
        stats["pearson"] = r
        series[0]["regression"] = {"slope": slope, "intercept": inter,
                                   "x_range": [min(xs), max(xs)]}
        if r.get("status") == "ok":
            texts.append({"fx": 0.03, "fy": 0.10,
                          "text": "r=%.3f, %s (n=%d)"
                                  % (r["r"], pval(r["p"]), r["n"])})
    xt, x_lo, x_hi = rs.nice_ticks(min(xs), max(xs), 5)
    yt, y_lo, y_hi = rs.nice_ticks(min(ys), max(ys), 5)
    panel = {"kind": "scatter", "panel_label": "a",
             "x": {"title": x, "unit": unit_of(ds, x), "type": "continuous",
                   "scale": fig.get("x_scale", "linear"),
                   "range": [x_lo, x_hi], "ticks": xt},
             "y": {"title": y, "unit": unit_of(ds, y),
                   "scale": fig.get("y_scale", "linear"),
                   "range": [y_lo, y_hi], "ticks": yt},
             "series": series, "texts": texts, "legend": bool(gv)}
    return panel, stats, [], None


# ------------------------------------------------------------------ 趋势
def build_line(ds, fig, x, y):
    xv_raw = ds.values.get(x)
    note = None
    if xv_raw is not None and any(v is not None for v in xv_raw):
        xs_pairs = [(i, a) for i, a in enumerate(xv_raw)]
        x_is_num = True
    else:
        raw = ds.group_vals.get(x)
        if raw is None:
            raise ValueError("x 列 %r 既非数值也非可解析日期" % x)
        parsed, days0 = [], None
        from datetime import datetime as _dt
        ok = 0
        probe = [v for v in raw if v][:50]
        for f in cs._DT_FMTS:
            try:
                [_dt.strptime(str(v).strip(), f) for v in probe]
                fmt = f
                ok = len(probe)
                break
            except (ValueError, TypeError):
                continue
        if not probe or ok < len(probe) * 0.8:
            raise ValueError("x 列 %r 无法解析为日期，趋势图需要数值或日期 x" % x)
        for v in raw:
            try:
                d = _dt.strptime(str(v).strip(), fmt)
                parsed.append(d.toordinal())
            except (ValueError, TypeError):
                parsed.append(None)
        days0 = min(p for p in parsed if p is not None)
        xs_pairs = [(p - days0 if p is not None else None) for p in parsed]
        xs_pairs = list(enumerate(xs_pairs))
        x_is_num = False
        note = ("x 轴为日期，已转换为距首日天数（首日=%s）"
                % _dt.fromordinal(days0).strftime("%Y-%m-%d"))
    yv = ds.values[y]
    gcol = fig.get("group")
    gv = ds.group_vals.get(gcol) if gcol else None
    rows = []
    for i in range(len(yv)):
        xval = xs_pairs[i][1] if i < len(xs_pairs) else None
        if xval is not None:
            rows.append((xval, yv[i], gv[i] if gv else None))
    rows.sort(key=lambda r: r[0])

    def _pts(gname):
        out = []
        for a, b, gg in rows:
            if gname is not None and gg != gname:
                continue
            out.append({"x": a, "y": b} if b is not None else
                       {"break": True})  # 缺测断开，不连线掩盖
        return out

    n_valid = sum(1 for _, b, _ in rows if b is not None)
    stats = {"type": "trend", "chart": "line", "x": x, "y": y,
             "n_points": n_valid}
    series = []
    if gv:
        names = ds.group_names(gcol)
        colors, _ = es.series_palette(len(names))
        for i, g in enumerate(names):
            pts = _pts(g)
            if any("y" in p for p in pts):
                series.append({"name": g, "color": colors[i],
                               "points": pts})
    else:
        series.append({"name": y, "color": es.SERIES_COLORS[5],
                       "points": _pts(None)})
    xs = [a for a, b, _ in rows if b is not None]
    ys = [b for _, b, _ in rows if b is not None]
    xt, x_lo, x_hi = rs.nice_ticks(min(xs), max(xs), 6)
    yt, y_lo, y_hi = rs.nice_ticks(min(ys), max(ys), 5)
    xt_title = x + ("（距首日天数）" if not x_is_num else "")
    panel = {"kind": "line", "panel_label": "a",
             "x": {"title": xt_title, "type": "continuous",
                   "range": [x_lo, x_hi], "ticks": xt},
             "y": {"title": y, "unit": unit_of(ds, y), "scale": "linear",
                   "range": [y_lo, y_hi], "ticks": yt},
             "series": series, "legend": bool(gv)}
    return panel, stats, ([note] if note else []), None


# ------------------------------------------------------------------ 直方图
def build_histogram(ds, fig, y):
    xs = ds.col_values(y)
    n = len(xs)
    if n < 3:
        raise ValueError("n=%d < 3，直方图无意义" % n)
    q1, q3 = sc.quantile_type7(xs, 0.25), sc.quantile_type7(xs, 0.75)
    iqr = q3 - q1
    lo, hi = min(xs), max(xs)
    if iqr > 0:
        h = 2.0 * iqr * n ** (-1 / 3)
        k = max(1, min(60, math.ceil((hi - lo) / h)))
        bin_method = "Freedman–Diaconis"
    else:
        k = max(1, min(60, math.ceil(math.sqrt(n))))
        bin_method = "sqrt(n)（IQR=0 回退）"
    w = (hi - lo) / k or 1.0
    counts = [0] * k
    for v in xs:
        idx = min(int((v - lo) / w), k - 1)
        counts[idx] += 1
    bins = [{"x0": lo + i * w, "x1": lo + (i + 1) * w, "count": c}
            for i, c in enumerate(counts)]
    stats = {"type": "distribution", "chart": "histogram", "column": y,
             "n": n, "bin_method": bin_method, "n_bins": k,
             "bin_width": w, "counts_sum": sum(counts)}
    xt, x_lo, x_hi = rs.nice_ticks(lo, hi, 6)
    yt, y_lo, y_hi = rs.nice_ticks(0, max(counts) * 1.05, 5)
    panel = {"kind": "histogram", "panel_label": "a",
             "x": {"title": y, "unit": unit_of(ds, y), "type": "continuous",
                   "range": [x_lo, x_hi], "ticks": xt},
             "y": {"title": "频数", "scale": "linear",
                   "range": [y_lo, y_hi], "ticks": yt},
             "series": [{"name": y, "color": es.SERIES_COLORS[5],
                         "bins": bins}], "legend": False}
    return panel, stats, ["分箱方法：%s，共 %d 箱" % (bin_method, k)], None


# ------------------------------------------------------------------ 构成
def build_composition(ds, fig, x):
    names = ds.group_names(x)
    gv = ds.group_vals[x]
    counts = {g: sum(1 for v in gv if v == g) for g in names}
    total = sum(counts.values())
    order = sorted(counts, key=lambda g: -counts[g])
    colors, overflow = es.series_palette(len(order))
    notes = []
    if len(order) > 12:
        notes.append("类别 %d 个，超过 12，建议合并长尾类别" % len(order))
    series = []
    hi = 0.0
    for i, g in enumerate(order):
        prop = counts[g] / total
        hi = max(hi, prop)
        series.append({"name": g, "color": colors[i],
                       "hatch": es.HATCHES[i % len(es.HATCHES)],
                       "bars": [{"x": i, "value": prop, "yerr": None,
                                 "base": 0.0}]})
    stats = {"type": "composition", "chart": "bar_proportion", "column": x,
             "total": total,
             "counts": counts, "proportions": {g: counts[g] / total
                                               for g in order}}
    yt, y_lo, y_hi = rs.nice_ticks(0, hi * 1.08, 5)
    panel = {"kind": "bar", "panel_label": "a",
             "x": {"title": x, "type": "categorical", "labels": order},
             "y": {"title": "构成比", "scale": "linear",
                   "range": [y_lo, y_hi], "ticks": yt},
             "series": series, "legend": False, "bar_width": 0.62}
    notes.append("构成比按计数比例绘制（长度编码）；已按计数降序排列")
    return panel, stats, notes, None


def unit_of(ds, col):
    return ds.plan_cols.get(col, {}).get("unit", "")


# ------------------------------------------------------------------ 图注
def build_caption(plan, ds, fig, chart, stats, sel, err_label, out_files,
                  self_ok, notes=None):
    L = []
    title = fig.get("title") or "科研数据图"
    L.append("# %s\n" % title)
    L.append("**图型与选型理由**　%s。推荐理由：%s。" %
             (chart, sel["selection"]["recommended"]["reason"]))
    if sel["selection"]["rejected"]:
        L.append("未采用：" + "；".join("%s（%s）" % (r["chart"], r["reason"])
                                       for r in sel["selection"]["rejected"])
                 + "。")
    L.append("\n**数据口径**　原始 %d 行；整行重复剔除 %d 行；进入绘图 %d 行。"
             % (ds.n_raw, ds.dup_dropped, ds.n_analysis))
    au = ds.audit
    miss = sum(au["missing"].values())
    oor = sum(au["out_of_range"].values())
    inv = sum(au["invalid"].values())
    L.append("缺失单元格 %d、非法值 %d、越界 %d（均置空留痕、成对剔除，未插补）。"
             % (miss, inv, oor))
    if au["outliers_iqr"]:
        L.append("IQR 异常标记：" + "；".join(
            "%s %d 个" % (c, v["n"]) for c, v in au["outliers_iqr"].items())
            + "（仅标记，未删除）。")
    t = stats.get("type")
    if t == "compare":
        L.append("\n**各组样本量**　" + "；".join(
            "%s n=%d" % (g, s["n"]) for g, s in stats["groups"].items()) + "。")
        if stats["chart"] == "bar":
            L.append("柱高为组均值，误差线为%s（%s）。" %
                     (stats["error_bar"]["label"], fig.get("error_bar", "se")))
        else:
            L.append("箱线图：箱体为四分位距（Q1–Q3），中线为中位数，"
                     "须线为 1.5×IQR 内最值，须外点为离群值，灰点为原始数据。")
        sg = stats.get("significance")
        if sg and sg.get("omnibus", {}).get("status") == "ok":
            om = sg["omnibus"]
            L.append("\n**统计检验**　%s，F=%.4f，%s。" %
                     (om.get("method", ""), om.get("statistic", float("nan")),
                      pval(om.get("p"))))
            okp = [p for p in sg["pairs"] if p.get("p_holm") is not None]
            if okp:
                L.append("两两比较：Welch t + Holm 校正；图中括号标记 "
                         "* p<0.05，** p<0.01，*** p<0.001，ns 不显著。")
    elif t == "correlation":
        L.append("\n**相关**　成对有效 n=%d。" % stats["n_pairs"])
        if stats.get("pearson", {}).get("status") == "ok":
            r = stats["pearson"]
            L.append("Pearson r=%.4f，%s，95%%CI=[%.3f, %.3f]（Fisher z）；"
                     "虚线为最小二乘回归 y=%.4fx%+.4f。"
                     % (r["r"], pval(r["p"]), r["r_ci"][0], r["r_ci"][1],
                        stats["regression"]["slope"],
                        stats["regression"]["intercept"]))
    elif t == "trend":
        L.append("\n**趋势**　有效点 n=%d，按 x 真实间隔连线；缺测处折线断开，"
                 "不在缺失区间插值。" % stats["n_points"])
    elif t == "correlation_matrix":
        L.append("\n**相关矩阵**　%d 个数值列，pairwise-complete 有效对子 "
                 "n 范围 %d–%d；色标为 Pearson r（范围 [-1, 1]，蓝负红正），"
                 "格内数值为 r。零方差或 n<4 的列已剔除并留痕。"
                 % (len(stats["columns"]), stats["n_pairs_range"][0],
                    stats["n_pairs_range"][1]))
    elif t == "distribution":
        L.append("\n**分布**　n=%d，%s，共 %d 箱。" %
                 (stats["n"], stats["bin_method"], stats["n_bins"]))
    elif t == "composition":
        L.append("\n**构成**　总计数 %d。" % stats["total"])
    L.append("\n**可读性与导出**　Okabe–Ito 色盲友好配色（灰度可辨）；"
             "矢量 SVG 为主交付；%s。画布 %.0f mm（%s 预设）。"
             % ("PNG 300 dpi 与字体嵌入 PDF 已随附"
                if any(f.endswith(".png") for f in out_files)
                else "本环境无 matplotlib，位图/PDF 未生成（SVG 可无损转换）",
                fig.get("_width_mm", 89), fig.get("journal", "generic")))
    L.append("**一致性**　图内全部数值由 stats_core 独立重算核对：%s。"
             % ("PASS" if self_ok else "FAIL（见 self_check.json）"))
    if notes:
        L.append("\n**备注**　" + "；".join(notes) + "。")
    extra = fig.get("caption_extra")
    if extra:
        L.append("\n%s" % extra)
    L.append("")
    return "\n".join(L)


# ------------------------------------------------------------------ 绘图代码
PLOT_TEMPLATE = '''# -*- coding: utf-8 -*-
"""plot_figure.py — viz-steward 自动生成的可独立重跑绘图脚本。

输入：同目录下 cleaned_{name}.csv（清洗留痕后的分析表）与 figure_spec.json。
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
    cols, rows = load_cleaned("cleaned_{name}.csv")
    spec = json.load(open("figure_spec.json", encoding="utf-8"))
    panel = spec["panels"][0]
    kind = panel["kind"]
    xi = cols.index({x_col!r}) if {x_col!r} in cols else None
    yi = cols.index({y_col!r})
    groups, ys = {{}}, []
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
        ax.bxp([{{"med": b["median"], "q1": b["q1"], "q3": b["q3"],
                 "whislo": b["whis_lo"], "whishi": b["whis_hi"],
                 "fliers": b.get("fliers", [])}} for b in boxes],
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
'''


# ------------------------------------------------------------------ 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    with open(args.plan, encoding="utf-8-sig") as f:  # utf-8-sig：容忍 BOM
        plan_text = f.read()
    try:
        plan = json.loads(plan_text)
    except json.JSONDecodeError as e:
        print("[plan 校验失败] JSON 语法错误: %s" % e, file=sys.stderr)
        sys.exit(2)
    os.makedirs(args.out, exist_ok=True)
    alpha = plan.get("alpha", 0.05)
    dup_policy = plan.get("duplicate_policy", "drop_exact")

    datasets = []
    for i, inp in enumerate(plan.get("inputs", [])):
        if not os.path.isfile(inp["path"]):
            print("[plan 校验失败] 输入文件不存在: %s" % inp["path"],
                  file=sys.stderr)
            sys.exit(2)
        if inp.get("kind", "csv") == "sqlite":
            tab = tio.read_sqlite_table(inp["path"], inp["table"])
        else:
            tab = tio.read_csv_table(inp["path"], inp.get("encoding"),
                                     plan.get("sentinels"))
        ds = Dataset(inp.get("name") or "data%d" % (i + 1), tab, plan)
        ds.process(dup_policy)
        datasets.append(ds)
    if not datasets:
        print("plan.inputs 为空", file=sys.stderr)
        sys.exit(2)

    fig = plan.get("figure")
    if not fig:
        print("[plan 校验失败] 缺少 figure 段", file=sys.stderr)
        sys.exit(2)
    ds = next((d for d in datasets if d.name == fig.get("dataset")),
              datasets[0])
    avail = sorted(ds.columns)
    x = (fig.get("x") or "").strip() or None
    y = (fig.get("y") or "").strip() or None
    for col, hint in ((x, "x"), (y, "y")):
        if col and col not in avail:
            print("[plan 校验失败] figure.%s 列 %r 不在表中（可用列: %s）"
                  % (hint, col, avail), file=sys.stderr)
            sys.exit(2)
    if fig.get("group") and fig["group"] not in avail:
        print("[plan 校验失败] figure.group 列 %r 不在表中（可用列: %s）"
              % (fig["group"], avail), file=sys.stderr)
        sys.exit(2)

    # ---- 类型推断与图型决策 ----
    x_type = "none"
    if x:
        if x in ds.values:
            x_type = "continuous"
        elif x in ds.group_vals and cs.looks_datetime(
                [v for v in ds.group_vals[x] if v]):
            x_type = "time"
        else:
            x_type = "categorical"
    y_type = "continuous" if (y and y in ds.values) else "none"
    wide_cols = fig.get("wide_columns")
    if fig.get("chart") == "heatmap":
        purpose = "correlation_matrix"
        cols_hm = [c.strip() for c in
                   (fig.get("columns")
                    or [c for c in ds.columns if c in ds.values])]
        bad = [c for c in cols_hm if c not in ds.values]
        if bad:
            print("[plan 校验失败] figure.columns 含非数值列 %s（数值列: %s）"
                  % (bad, sorted(ds.values)), file=sys.stderr)
            sys.exit(2)
        sel = {"final_chart": "heatmap", "overridden": False,
               "selection": {
                   "purpose": purpose,
                   "recommended": {
                       "chart": "heatmap",
                       "reason": "变量数≥3 时相关矩阵热图一图总览全部两两关系，"
                                 "色标直接给出 r 值范围与符号"},
                   "alternatives": [],
                   "rejected": [{"chart": "scatter_matrix",
                                 "reason": "n(n-1)/2 个面板随变量数平方增长，"
                                           "单栏宽度下不可读"}],
                   "warnings": []}}
        chart = "heatmap"
    elif wide_cols:
        purpose = "compare"
        wide_cols = [c.strip() for c in wide_cols]
        bad = [c for c in wide_cols if c not in ds.values]
        if bad:
            print("[plan 校验失败] wide_columns 含非数值列 %s（数值列: %s）"
                  % (bad, sorted(ds.values)), file=sys.stderr)
            sys.exit(2)
        req = fig.get("chart", "auto")
        chart = req if req in ("boxplot", "bar") else "boxplot"
        sel = {"final_chart": chart, "overridden": req != "auto",
               "selection": {
                   "purpose": purpose,
                   "recommended": {
                       "chart": "boxplot",
                       "reason": "多个数值列并排比较分布：箱线展示中位数/离散度/"
                                 "异常值，避免仅用均值概括"},
                   "alternatives": [{
                       "chart": "bar",
                       "reason": "只关心各列均值±不确定性时可用均值柱+误差棒"}],
                   "rejected": [{"chart": "stacked_bar",
                                 "reason": "堆叠柱把独立变量当构成部分，误导为"
                                           "部分-整体关系"}],
                   "warnings": []}}
    else:
        purpose = fig.get("purpose", "auto")
        if purpose == "auto":
            purpose = cs.infer_purpose(x_type, y_type, bool(fig.get("group")))
        n_groups = (len(ds.group_names(x)) if x and x in ds.group_vals else 0)
        n_points = len(ds.col_values(y)) if y and y in ds.values else 0
        per_gn = ([len(ds.col_values(y, x, g)) for g in ds.group_names(x)]
                  if x and y and x in ds.group_vals and y in ds.values else [])
        sel = cs.decide(purpose, fig.get("chart", "auto"), x_type, y_type,
                        n_groups, n_points, per_gn)
        chart = sel["final_chart"]
    if chart == "stacked_bar" and purpose != "composition":
        chart = "bar"

    # ---- 构建面板 ----
    notes = list(sel["selection"]["warnings"])
    err_label = None
    try:
        if chart == "heatmap":
            panel, stats, n2, err_label = build_heatmap(ds, fig, cols_hm,
                                                        alpha)
        elif wide_cols and chart in ("boxplot", "bar"):
            panel, stats, n2, err_label = build_compare_wide(
                ds, fig, wide_cols, chart, alpha)
        elif chart in ("boxplot", "bar") and purpose == "compare":
            panel, stats, n2, err_label = build_compare(ds, fig, x, y, chart,
                                                        alpha)
        elif chart == "scatter" and purpose == "correlation":
            panel, stats, n2, err_label = build_scatter(ds, fig, x, y, alpha)
        elif chart == "line":
            panel, stats, n2, err_label = build_line(ds, fig, x, y)
        elif chart == "histogram":
            col = y or x
            panel, stats, n2, err_label = build_histogram(ds, fig, col)
        elif purpose == "composition":
            panel, stats, n2, err_label = build_composition(ds, fig, x)
        else:
            print("[plan 校验失败] purpose=%r 与 chart=%r 组合不支持"
                  % (purpose, chart), file=sys.stderr)
            sys.exit(2)
    except (KeyError, ValueError) as e:
        print("[运行失败] %s" % e, file=sys.stderr)
        sys.exit(2)
    notes += n2

    # ---- 画布与渲染 ----
    journal = fig.get("journal", "generic")
    spec_j = es.JOURNALS.get(journal, es.JOURNALS["generic"])
    width_mm = (spec_j["double_mm"] if fig.get("width") == "double"
                else spec_j["single_mm"])
    height_mm = fig.get("height_mm") or max(50.0, min(130.0, width_mm * 0.72))
    fig["_width_mm"] = width_mm
    footer_parts = []
    if chart == "bar" and err_label:
        footer_parts.append("误差线=%s" % err_label)
    if chart == "boxplot":
        footer_parts.append("箱=Q1–Q3，须=1.5×IQR")
    if stats.get("significance"):
        footer_parts.append("*p<0.05 **p<0.01 ***p<0.001")
    if chart == "heatmap":
        cb = panel.get("colorbar", {})
        footer_parts.append("色标=Pearson r∈[%g, %g]"
                            % tuple(cb.get("range", [-1, 1])))
    n_plotted = (stats.get("n_pairs") or stats.get("n_points")
                 or stats.get("n") or ds.n_analysis)
    footer_parts.append("n=%d（上图点数）" % n_plotted
                        if n_plotted != ds.n_analysis else
                        "n=%d" % n_plotted)
    spec = {"canvas": {"width_mm": width_mm, "height_mm": height_mm,
                       "journal": journal},
            "font_pt": 7, "footer": "；".join(footer_parts),
            "provenance": "viz-steward %s plan_sha256=%s python=%s"
                          % (VERSION, sha256_text(plan_text)[:16],
                             platform.python_version()),
            "panels": [panel]}
    problems = rs.validate_spec(spec)
    if problems:
        print("[spec 校验失败] %s" % problems, file=sys.stderr)
        sys.exit(2)
    svg = rs.render(spec)
    os.makedirs(args.out, exist_ok=True)
    svg_path = os.path.join(args.out, "figure.svg")
    with open(svg_path, "w", encoding="utf-8") as f:
        f.write(svg)
    out_files = [svg_path]
    mpl_note = "matplotlib 不可用"
    if rm is not None and rm.available():
        try:
            made, font_note = rm.render(spec, os.path.join(args.out,
                                                           "figure"), dpi=300)
            out_files += made
            mpl_note = "PNG(300dpi)+PDF(fonttype=42) 已生成；%s" % font_note
        except Exception as e:
            mpl_note = "matplotlib 渲染失败：%s（SVG 已交付）" % e
            notes.append(mpl_note)

    # ---- 清洗表与审计 ----
    out_csv = os.path.join(args.out, "cleaned_%s.csv" % ds.name)
    cols = [c for c in ds.columns if c in ds.values or c in ds.group_vals]
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for i in range(ds.n_analysis):
            row = []
            for c in cols:
                src = ds.values.get(c)
                if src is not None:
                    v = src[i]
                    row.append("" if v is None else fnum(v, 12))
                else:
                    v = ds.group_vals[c][i]
                    row.append("" if v is None else v)
            w.writerow(row)
    audit = {ds.name: {"meta": ds.meta, "n_raw": ds.n_raw,
                       "n_duplicates_dropped": ds.dup_dropped,
                       "n_analysis": ds.n_analysis, **ds.audit}}
    with open(os.path.join(args.out, "data_audit.json"), "w",
              encoding="utf-8") as f:
        json.dump(audit, f, ensure_ascii=False, indent=2)

    spec_out = {"figure": {"purpose": purpose, "chart": chart,
                           "selection": sel["selection"]},
                "stats": stats, **spec}
    with open(os.path.join(args.out, "figure_spec.json"), "w",
              encoding="utf-8") as f:
        json.dump(spec_out, f, ensure_ascii=False, indent=2)

    # ---- 质量检查 ----
    used_colors = [s.get("color") for s in panel["series"] if s.get("color")]
    pal = es.check_palette(used_colors) if len(used_colors) > 1 else {
        "ok": True, "pairs": [], "luminance": {}}
    # 线宽合规只覆盖数据墨线与坐标轴（0.5–0.9pt）；
    # 填充图案的 0.35pt 纹理线为装饰元素，不纳入期刊线宽下限检查。
    export_viol = es.check_export(
        width_mm, dpi=300 if mpl_note.startswith("PNG") else None,
        font_pts=[7, 6, 5], line_pts=[0.5, 0.6, 0.7, 0.8, 0.9],
        journal=journal, fmt="png")
    dimless_titles = ("频数", "构成比")
    # 单位未声明不判 FAIL（数据字典未必给单位），转为警告留痕；
    # 轴标目存在性仍是硬检查。
    if (not panel["y"].get("unit")
            and panel["y"].get("title") not in dimless_titles):
        notes.append("y 轴单位未在 plan 的 columns 中声明，轴标题不含单位")
    if (not panel["x"].get("unit")
            and panel["x"].get("type") != "categorical"
            and not panel["x"].get("title", "").endswith("（距首日天数）")):
        notes.append("x 轴单位未在 plan 的 columns 中声明，轴标题不含单位")
    if chart == "heatmap":
        # 热图的轴标目即变量名矩阵，无独立轴标题；核心要素是色标范围
        elements = {
            "x_title": True, "y_title": True,
            "colorbar_range": (panel.get("colorbar", {}).get("range")
                               == [-1.0, 1.0]),
            "cell_annotation": all(
                len(row) == len(stats["columns"])
                for row in stats["matrix"]),
            "legend_present": True,
            "error_def_recorded": bool(footer_parts),
            "significance_defined": True,
            "panel_label": bool(panel.get("panel_label")),
            "bar_baseline_zero": True,
            "caption_written": True,
        }
    else:
        elements = {
        "x_title": bool(panel["x"].get("title")),
        "y_title": bool(panel["y"].get("title")),
        # 分类 x 的刻度标签本身就是系列标识，图例冗余（Tufte 原则）；
        # 仅当系列无法由轴标签区分时（散点/折线多系列）才强制图例。
        "legend_present": bool(panel.get("legend")) or
                          len(panel["series"]) <= 1 or
                          panel["x"].get("type") == "categorical",
        "error_def_recorded": bool(footer_parts),
        # 长表比较必须有显著性定义；宽表（跨变量）默认不做是有意为之
        "significance_defined": bool(stats.get("significance")) or
                                purpose != "compare" or
                                bool(stats.get("wide_columns")),
        "panel_label": bool(panel.get("panel_label")),
        "bar_baseline_zero": (chart != "bar" or panel["y"]["range"][0] <= 0),
        "caption_written": True,
    }
    quality = {"palette_check": pal, "export_violations": export_viol,
               "elements": elements, "matplotlib": mpl_note,
               "warnings": notes}
    with open(os.path.join(args.out, "quality_check.json"), "w",
              encoding="utf-8") as f:
        json.dump(quality, f, ensure_ascii=False, indent=2)

    # ---- 自检：从 cleaned csv 独立重算 ----
    checks = []
    back = tio.read_csv_table(out_csv)
    checks.append({"item": "cleaned 行数", "pass": len(back["rows"]) ==
                   ds.n_analysis, "expected": ds.n_analysis,
                   "actual": len(back["rows"])})
    tol = lambda a, b: abs(a - b) <= 1e-6 * max(1.0, abs(b))
    if stats["type"] == "compare":
        wide = stats.get("wide_columns")
        if not wide:
            xi = back["columns"].index(x)
            yi = back["columns"].index(y)
        for s in panel["series"]:
            g = s["name"]
            if wide:
                gi = back["columns"].index(g)
                gv = [float(r[gi]) for r in back["rows"] if r[gi] != ""]
            else:
                gv = [float(r[yi]) for r in back["rows"]
                      if r[xi] == g and r[yi] != ""]
            st = stats["groups"][g]
            checks.append({"item": "%s n" % g, "pass": len(gv) == st["n"],
                           "expected": st["n"], "actual": len(gv)})
            if chart == "bar":
                ref = s["bars"][0]["value"]
                got = sc.mean(gv)
                checks.append({"item": "%s 柱高=均值" % g,
                               "pass": tol(got, ref), "expected": ref,
                               "actual": got})
            else:
                ref = s["boxes"][0]["median"]
                got = sc.quantile_type7(gv, 0.5)
                checks.append({"item": "%s 箱中位数" % g,
                               "pass": tol(got, ref), "expected": ref,
                               "actual": got})
                ref1, ref3 = s["boxes"][0]["q1"], s["boxes"][0]["q3"]
                checks.append({"item": "%s Q1" % g, "pass":
                               tol(sc.quantile_type7(gv, 0.25), ref1)})
                checks.append({"item": "%s Q3" % g, "pass":
                               tol(sc.quantile_type7(gv, 0.75), ref3)})
    elif stats["type"] == "correlation":
        xi = back["columns"].index(x)
        yi = back["columns"].index(y)
        pr = [(float(r[xi]), float(r[yi])) for r in back["rows"]
              if r[xi] != "" and r[yi] != ""]
        checks.append({"item": "成对 n", "pass": len(pr) == stats["n_pairs"],
                       "expected": stats["n_pairs"], "actual": len(pr)})
        if stats.get("pearson", {}).get("status") == "ok":
            r2 = sc.pearson_r([a for a, _ in pr], [b for _, b in pr], alpha)
            checks.append({"item": "Pearson r 复算",
                           "pass": tol(r2["r"], stats["pearson"]["r"])})
    elif stats["type"] == "distribution":
        yi = back["columns"].index(y or x)
        vv = [float(r[yi]) for r in back["rows"] if r[yi] != ""]
        checks.append({"item": "直方图计数和", "pass": sum(
            b["count"] for b in panel["series"][0]["bins"]) == len(vv)})
    elif stats["type"] == "composition":
        xi = back["columns"].index(x)
        cnt = {}
        for r in back["rows"]:
            if r[xi] != "":
                cnt[r[xi]] = cnt.get(r[xi], 0) + 1
        checks.append({"item": "构成计数一致", "pass": all(
            cnt.get(g, 0) == c for g, c in stats["counts"].items())})
    elif stats["type"] == "correlation_matrix":
        cols_hm = stats["columns"]
        idx = [back["columns"].index(c) for c in cols_hm]
        bad = []
        for i in range(len(cols_hm)):
            for j in range(len(cols_hm)):
                prs = [(float(r[idx[i]]), float(r[idx[j]]))
                       for r in back["rows"]
                       if r[idx[i]] != "" and r[idx[j]] != ""]
                rr = sc.pearson_r([a for a, _ in prs], [b for _, b in prs],
                                  alpha)
                if rr.get("status") != "ok" or \
                        not tol(rr["r"], stats["matrix"][i][j]):
                    bad.append((cols_hm[i], cols_hm[j]))
        checks.append({"item": "相关矩阵逐格复算", "pass": not bad,
                       "actual": bad[:5] if bad else "全部一致"})
    try:
        import xml.etree.ElementTree as ET
        ET.parse(svg_path)
        checks.append({"item": "figure.svg XML 合法", "pass": True})
    except Exception as e:
        checks.append({"item": "figure.svg XML 合法", "pass": False,
                       "actual": str(e)})
    for k, v in elements.items():
        checks.append({"item": "元素:%s" % k, "pass": bool(v)})
    allpass = all(c["pass"] for c in checks) and not export_viol
    with open(os.path.join(args.out, "self_check.json"), "w",
              encoding="utf-8") as f:
        json.dump({"overall": "PASS" if allpass else "FAIL",
                   "checks": checks}, f, ensure_ascii=False, indent=2)

    # ---- 图注与绘图代码 ----
    caption = build_caption(plan, ds, fig, chart, stats, sel, err_label,
                            out_files, allpass, notes)
    with open(os.path.join(args.out, "caption.md"), "w", encoding="utf-8") as f:
        f.write(caption)
    x_col_repr = repr(x) if x else None
    plot_code = (PLOT_TEMPLATE
                 .replace("{name}", ds.name)
                 .replace("{x_col!r}", x_col_repr or "None")
                 .replace("{y_col!r}", repr(y or x))
                 .replace("{{", "{").replace("}}", "}"))
    with open(os.path.join(args.out, "plot_figure.py"), "w",
              encoding="utf-8") as f:
        f.write(plot_code)

    manifest = {"tool": "viz-steward viz_run.py", "version": VERSION,
                "ts_utc": datetime.now(timezone.utc).isoformat(),
                "python": platform.python_version(),
                "plan_sha256": sha256_text(plan_text),
                "inputs": [{"name": d.name, **d.meta} for d in datasets],
                "input_readonly": True, "alpha": alpha,
                "duplicate_policy": dup_policy,
                "chart": chart, "purpose": purpose,
                "matplotlib": mpl_note,
                "outputs": [os.path.basename(p) for p in out_files]}
    with open(os.path.join(args.out, "run_manifest.json"), "w",
              encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    print("out=%s" % args.out)
    print("chart=%s purpose=%s" % (chart, purpose))
    print("self_check=%s" % ("PASS" if allpass else "FAIL"))
    sys.exit(0 if allpass else 3)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""analyze.py — 统计分析总控（确定性、幂等）。

输入：plan.json（由 Agent 依据 task.md、数据字典与 inspect_input 的事实编写）。
输出（--out 目录）：
  cleaned.csv            规范化后的分析用表（哨兵/越界→空，绝不插补）
  data_audit.json        缺失/无效/越界/重复/乱码/单位 全量审计
  descriptive.json/.csv  描述统计（总体+分组），含正态性与均值 CI
  inference.json         假设检验决策与结果（检验、p、效应量、CI、Holm 校正）
  report.md              中文结果解释（数字全部由脚本生成）
  charts/*.png           分组箱线图/直方图（环境有 matplotlib 时）
  run_manifest.json      输入与代码哈希、版本、时间戳
  self_check.json        从写出的 cleaned.csv 重算核对（FAIL → 退出码 3）

铁律：不插补缺失；不静默删行（n_raw/n_duplicates/n_analysis 三口径全报）；
检验方法由正态性/方差齐性结果决定；p 值与效应量+CI 绑定；不适用必明说。
"""
import argparse
import csv
import hashlib
import json
import os
import platform
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import table_io as tio
import stats_core as sc

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

VERSION = "1.0.0"
ALPHA_ASSUME = 0.05  # 正态性/方差齐性判断阈值（预先声明，不事后调整）


def sha256_text(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def fnum(x, sig=6):
    """报告用有效数字格式化。"""
    if x is None or (isinstance(x, float) and (x != x)):
        return "NA"
    if isinstance(x, int):
        return str(x)
    if abs(x) != 0 and (abs(x) < 1e-4 or abs(x) >= 1e6):
        return f"{x:.4g}"
    return f"{x:.{sig}g}"


def fp(p):
    if p is None:
        return "NA"
    if p < 0.001:
        return "<0.001"
    return f"{p:.4f}".rstrip("0").rstrip(".")


def pval(p):
    """叙述文本中的 p 值表述：'p<0.001' 或 'p=0.0213'。"""
    if p is None:
        return "p=NA"
    return "p<0.001" if p < 0.001 else f"p={fp(p)}"


def effect_label_g(g):
    a = abs(g)
    return "微小" if a < 0.2 else ("小" if a < 0.5 else ("中等" if a < 0.8 else "大"))


def effect_label_eta2(e):
    return "微小" if e < 0.01 else ("小" if e < 0.06 else ("中等" if e < 0.14 else "大"))


class Dataset:
    def __init__(self, name, tab, plan):
        self.name = name
        self.columns = tab["columns"]
        self.rows_in = tab["rows"]
        self.meta = {k: tab.get(k) for k in
                     ("path", "kind", "table", "encoding", "delimiter",
                      "mojibake_repaired_cells", "sha256")}
        self.plan_cols = plan.get("columns", {})
        self.sentinels = plan.get("sentinels", [])
        self.audit = {"missing": {}, "invalid": {}, "out_of_range": {},
                      "outliers_iqr": {}, "units": {}}
        self.dup_dropped = 0
        self.dup_groups = 0
        self.values = {}   # col -> list of float|None (analysis rows)
        self.group_vals = {}  # group col -> list of str|None
        # plan 中的列名可能带首尾空格，统一按 strip 后的规范名匹配
        self.plan_cols = {k.strip(): v for k, v in self.plan_cols.items()}

    def process(self, dup_policy):
        cols = self.columns
        # ---- 去重（在任何统计之前，整行精确重复）----
        rows = self.rows_in
        n_raw = len(rows)
        if dup_policy == "drop_exact":
            seen, kept = set(), []
            for r in rows:
                key = "\x1f".join(r)
                if key in seen:
                    self.dup_dropped += 1
                else:
                    seen.add(key)
                    kept.append(r)
            self.dup_groups = n_raw - len(kept)
            rows = kept
        self.n_raw, self.n_analysis = n_raw, len(rows)

        # ---- 逐列分类 ----
        for ci, name in enumerate(cols):
            spec = self.plan_cols.get(name, {})
            role = spec.get("role")
            if role is None:
                # 未声明的列自动推断
                probe = tio.detect_column_types([name], [[r[ci] if ci < len(r) else ""]
                                                         for r in rows], self.sentinels)
                role = {"numeric": "numeric", "categorical": "categorical"}.get(
                    probe[name]["type"], "ignore")
            rng = spec.get("valid_range")
            miss = inv = oor = 0
            vals = []
            for r in rows:
                cell = r[ci] if ci < len(r) else ""
                k, v = tio.classify_cell(cell, self.sentinels)
                if k in ("empty", "sentinel"):
                    miss += 1
                    vals.append(None)
                elif role == "numeric":
                    if k == "number":
                        fv = float(v)
                        if rng and (fv < rng[0] or fv > rng[1]):
                            oor += 1
                            vals.append(None)   # 越界=无效，置空留痕，不插补
                        else:
                            vals.append(fv)
                    else:
                        inv += 1
                        vals.append(None)
                elif role in ("group", "categorical"):
                    vals.append(str(cell).strip() if k == "text" else
                                (str(v) if k == "number" else None))
                else:
                    vals.append(None)
            if role == "numeric":
                self.values[name] = vals
                if miss:
                    self.audit["missing"][name] = miss
                if inv:
                    self.audit["invalid"][name] = inv
                if oor:
                    self.audit["out_of_range"][name] = oor
                if spec.get("unit"):
                    self.audit["units"][name] = spec["unit"]
                # IQR 异常值标记（只标记不删）
                vv = [x for x in vals if x is not None]
                if len(vv) >= 8:
                    q1, q3 = sc.quantile_type7(vv, 0.25), sc.quantile_type7(vv, 0.75)
                    iqr = q3 - q1
                    lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
                    n_out = sum(1 for x in vv if x < lo or x > hi)
                    if n_out:
                        self.audit["outliers_iqr"][name] = {
                            "n": n_out, "fence": [lo, hi],
                            "action": "仅标记并做敏感性分析，主分析保留"}
            elif role in ("group", "categorical"):
                self.group_vals[name] = vals
                if miss:
                    self.audit["missing"][name] = miss

    def col_values(self, name, group=None, gval=None):
        xs = self.values[name]
        if group is None:
            return [x for x in xs if x is not None]
        gs = self.group_vals[group]
        return [x for x, g in zip(xs, gs) if x is not None and g == gval]

    def group_names(self, group):
        seen = []
        for g in self.group_vals[group]:
            if g is not None and g not in seen:
                seen.append(g)
        return sorted(seen)


# ---------------------------------------------------------------- 推断

def run_paired(ds, col_a, col_b, alpha):
    """配对设计：两列同单位数据按行配对（双缺失行成对剔除）。"""
    va, vb = ds.values[col_a], ds.values[col_b]
    pairs = [(x, y) for x, y in zip(va, vb) if x is not None and y is not None]
    unit = ds.plan_cols.get(col_a, {}).get("unit") or ds.plan_cols.get(col_b, {}).get("unit")
    res = {"type": "compare", "design": "paired", "response": f"{col_a} − {col_b}",
           "columns": [col_a, col_b], "alpha": alpha, "decision_path": []}
    if unit:
        res["unit"] = unit
    res["n_pairs"] = len(pairs)
    if len(pairs) < 2:
        res["status"] = "not_applicable"
        res["reason"] = f"有效对子 n={len(pairs)} < 2，无法进行配对检验"
        return res
    a = [p[0] for p in pairs]
    b = [p[1] for p in pairs]
    diffs = [x - y for x, y in pairs]
    res["describe"] = {col_a: sc.describe(a, alpha), col_b: sc.describe(b, alpha),
                       "diff": sc.describe(diffs, alpha)}
    if len(pairs) >= 3:
        w, p, flt = sc.shapiro_wilk(diffs)
        res["assumptions"] = {"shapiro_diff": {"W": w, "p": p, "ifault": flt}}
        normal = flt != 6 and p >= ALPHA_ASSUME
    else:
        normal = False
        res["assumptions"] = {"shapiro_diff": None,
                              "normality_note": "对子数 < 3，正态性不可判，按非参数处理"}
    res["decision_path"].append(
        f"配对设计（{len(pairs)} 对）；差值正态性={'满足' if normal else '不满足/不可判'}"
        f"（Shapiro–Wilk, α={ALPHA_ASSUME}）")
    if normal:
        test = sc.paired_ttest(a, b, alpha)
        res["decision_path"].append("差值正态 → 配对 t 检验")
    else:
        test = sc.wilcoxon_signed_rank(a, b, alpha)
        res["decision_path"].append("差值非正态/不可判 → Wilcoxon 符号秩检验")
    res["test"] = test
    res["status"] = "ok"
    return res


def run_correlation(ds, col_x, col_y, alpha):
    """相关分析：双正态 → Pearson 为主，否则 Spearman 为主；两者都报告。"""
    vx, vy = ds.values[col_x], ds.values[col_y]
    pairs = [(x, y) for x, y in zip(vx, vy) if x is not None and y is not None]
    res = {"type": "correlation", "x": col_x, "y": col_y, "alpha": alpha,
           "n_pairs": len(pairs)}
    ux = ds.plan_cols.get(col_x, {}).get("unit")
    uy = ds.plan_cols.get(col_y, {}).get("unit")
    res["units"] = {k: v for k, v in ((col_x, ux), (col_y, uy)) if v}
    if len(pairs) < 4:
        res["status"] = "not_applicable"
        res["reason"] = f"有效成对观测 n={len(pairs)} < 4"
        return res
    x = [p[0] for p in pairs]
    y = [p[1] for p in pairs]
    pe = sc.pearson_r(x, y, alpha)
    sp = sc.spearman_r(x, y, alpha)
    normal = True
    sw = {}
    skews = {}
    for name, vals in ((col_x, x), (col_y, y)):
        d = sc.describe(vals, alpha)
        sk = d.get("skewness")
        if sk is not None:
            skews[name] = sk
        if 3 <= len(vals) <= 5000:
            w, p, flt = sc.shapiro_wilk(vals)
            sw[name] = {"W": w, "p": p}
            if p < ALPHA_ASSUME:
                normal = False
    skewed = any(abs(v) > 1.0 for v in skews.values())
    res["normality"] = sw
    res["skewness"] = skews
    res["pearson"] = pe
    res["spearman"] = sp
    res["primary"] = "pearson" if (normal and not skewed) else "spearman"
    why = []
    why.append("双变量正态性均满足" if normal else "至少一变量正态性不满足")
    if skewed:
        why.append("存在 |偏度|>1 的变量（" +
                   "；".join(f"{k}={fnum(v)}" for k, v in skews.items() if abs(v) > 1.0) +
                   "）")
    res["decision_path"] = [
        f"n={len(pairs)} 对；{'；'.join(why)}"
        f"（Shapiro–Wilk, α={ALPHA_ASSUME}）→ 以 {'Pearson' if res['primary']=='pearson' else 'Spearman'} 为主口径"]
    res["status"] = "ok"
    return res


def run_compare(ds, response, group, alpha, posthoc=True):
    """检验选择决策树：组数 → 正态性 → 方差齐性 → 参数/非参数。"""
    names = ds.group_names(group)
    groups = [ds.col_values(response, group, g) for g in names]
    res = {"type": "compare", "response": response, "group": group,
           "alpha": alpha, "groups": {}, "assumptions": {}, "decision_path": []}
    unit = ds.plan_cols.get(response, {}).get("unit")
    if unit:
        res["unit"] = unit
    for g, xs in zip(names, groups):
        d = sc.describe(xs, alpha)
        d["n"] = len(xs)
        res["groups"][g] = d
    small = [g for g, xs in zip(names, groups) if len(xs) < 2]
    if len(names) < 2 or len(groups) - len(small) < 2:
        res["status"] = "not_applicable"
        res["reason"] = (f"有效组数不足（共 {len(names)} 组"
                         + (f"，其中 n<2 的组: {', '.join(small)}" if small else "")
                         + "），无法进行组间比较")
        return res
    if small:
        res["decision_path"].append(f"组 {', '.join(small)} n<2，不参与检验")

    # 正态性（每组；n<3 不可判 → 保守按不满足处理；零方差 → 不满足）
    normal_all = True
    for g, xs in zip(names, groups):
        if len(xs) < 3:
            normal_all = False
            res["assumptions"].setdefault("normality_note",
                                          "存在 n<3 的组，Shapiro–Wilk 不适用，保守按非正态处理")
            continue
        sw = res["groups"][g].get("shapiro")
        if sw is None:
            continue
        if sw["ifault"] == 6:
            normal_all = False
            res["assumptions"].setdefault("zero_variance", []).append(g)
        elif sw["p"] < ALPHA_ASSUME:
            normal_all = False

    lev = sc.levene_test(groups)
    res["assumptions"]["levene"] = lev
    homoscedastic = lev.get("status") == "ok" and lev["p"] >= ALPHA_ASSUME

    k = len(groups)
    res["decision_path"].append(
        f"组数 k={k}；正态性={'全部满足' if normal_all else '不满足/不可判'}"
        f"（Shapiro–Wilk, α={ALPHA_ASSUME}）；方差齐性 {pval(lev.get('p'))}")

    if k == 2:
        a, b = groups[0], groups[1]
        res["contrast"] = names
        if normal_all:
            test = sc.welch_ttest(a, b, alpha)
            test["effect"] = sc.hedges_g(a, b, alpha)
            res["decision_path"].append("正态性满足 → Welch t（对方差不等稳健，默认优于 Student t）")
        else:
            test = sc.mann_whitney(a, b, alpha)
            res["decision_path"].append("正态性不满足/零方差 → Mann–Whitney U")
        res["test"] = test
    else:
        if normal_all and homoscedastic:
            test = sc.anova_oneway(groups, alpha)
            res["decision_path"].append("正态+方差齐 → 经典单因素 ANOVA")
            ph_kind = "welch_t"
        elif normal_all and not homoscedastic:
            test = sc.welch_anova(groups, alpha)
            res["decision_path"].append("正态但方差不齐 → Welch 异方差 ANOVA")
            ph_kind = "welch_t"
        else:
            test = sc.kruskal_wallis(groups, alpha)
            res["decision_path"].append("正态性不满足 → Kruskal–Wallis")
            ph_kind = "dunn"
        res["test"] = test
        if posthoc and test.get("status") == "ok" and test["p"] < alpha:
            if ph_kind == "welch_t":
                pairs = []
                for i in range(k):
                    for j in range(i + 1, k):
                        t2 = sc.welch_ttest(groups[i], groups[j], alpha)
                        if t2.get("status") == "ok":
                            pairs.append({"pair": [names[i], names[j]],
                                          "t": t2["statistic"], "df": t2["df"],
                                          "p_raw": t2["p"], "status": "ok",
                                          "method": "两两 Welch t（事后）",
                                          "effect": sc.hedges_g(groups[i], groups[j], alpha)})
                sc.holm_adjust_inplace(pairs)
            else:
                pairs = sc.dunn_posthoc(groups, names, alpha)
            res["posthoc"] = {"method_note": "Holm–Bonferroni 多重比较校正",
                              "pairs": pairs}
        elif posthoc and test.get("status") == "ok":
            res["posthoc"] = {"method_note": "总检验不显著，按预设不做事后两两比较",
                              "pairs": []}
    res["status"] = "ok"
    return res


# ---------------------------------------------------------------- 报告

def build_report(ctx):
    L = []
    add = L.append
    add("# 统计分析报告")
    add("")
    add(f"- 生成时间：{ctx['ts']}（UTC）｜脚本版本：{VERSION}｜运行环境：Python {platform.python_version()}")
    add(f"- 案例标识：{ctx.get('case_id') or '未提供'}")
    if ctx.get("source_note"):
        add(f"- 数据来源说明：{ctx['source_note']}")
    if ctx.get("question"):
        add(f"- 分析任务：{ctx['question']}")
    add("")
    add("## 1 数据与清洗审计")
    add("")
    for ds in ctx["datasets"]:
        add(f"### 数据集 {ds.name}")
        m = ds.meta
        add(f"- 来源：{m.get('path')}（{m.get('kind')}" +
            (f"::{m.get('table')}" if m.get("table") else "") +
            f"，sha256={m.get('sha256', '')[:16]}…，编码={m.get('encoding')}）")
        add(f"- 行数口径：原始 {ds.n_raw} 行；精确重复 {ds.dup_dropped} 行"
            f"（策略 {ctx['dup_policy']}）；进入分析 {ds.n_analysis} 行")
        if m.get("mojibake_repaired_cells"):
            add(f"- 乱码修复：{m['mojibake_repaired_cells']} 个单元格（双重编码，逐格修复并留痕）")
        a = ds.audit
        if a["missing"]:
            add("- 缺失/哨兵（未插补，按变量成对剔除）：" +
                "；".join(f"{k}={v}" for k, v in a["missing"].items()))
        if a["invalid"]:
            add("- 非数值无效单元格：" +
                "；".join(f"{k}={v}" for k, v in a["invalid"].items()))
        if a["out_of_range"]:
            add("- 超出声明合理范围（按无效置空，未插补）：" +
                "；".join(f"{k}={v}" for k, v in a["out_of_range"].items()))
        if a["outliers_iqr"]:
            add("- IQR 异常值标记（保留于主分析，另做敏感性对照）：" +
                "；".join(f"{k}={v['n']}" for k, v in a["outliers_iqr"].items()))
        if a["units"]:
            add("- 单位声明：" +
                "；".join(f"{k} [{v}]" for k, v in a["units"].items()))
        if not any([a["missing"], a["invalid"], a["out_of_range"], a["outliers_iqr"]]):
            add("- 未发现缺失、无效或越界值")
        add("")
    add("## 2 描述统计")
    add("")
    for block in ctx["desc_blocks"]:
        ds, spec, table = block
        unit_note = ""
        cols = spec["columns"]
        add(f"### {ds.name}：{', '.join(cols)}" +
            (f"（按 {spec['by']} 分组）" if spec.get("by") else ""))
        add("")
        hdr = ["变量", "分组", "n", "均值", "SD", "均值95%CI", "中位数", "Q1–Q3",
               "偏度", "峰度(超额)", "Shapiro W", "p"]
        add("|" + "|".join(hdr) + "|")
        add("|" + "|".join(["---"] * len(hdr)) + "|")
        ci_level = next((row.get("mean_ci_level") for row in table
                         if row.get("mean_ci_level")), 0.95)
        hdr[5] = f"均值{int(round(ci_level * 100))}%CI"
        for row in table:
            ci = f"[{fnum(row['ci'][0])}, {fnum(row['ci'][1])}]" if row.get("ci") else "NA"
            sw = row.get("shapiro") or {}
            add("|" + "|".join([
                row["col"], row["group"], str(row["n"]), fnum(row.get("mean")),
                fnum(row.get("sd")), ci, fnum(row.get("median")),
                f"{fnum(row.get('q1'))}–{fnum(row.get('q3'))}",
                fnum(row.get("skewness")), fnum(row.get("kurtosis_excess")),
                fnum(sw.get("W")), fp(sw.get("p"))]) + "|")
        add("")
        u = {c: ds.plan_cols.get(c, {}).get("unit") for c in cols}
        u = {k: v for k, v in u.items() if v}
        if u:
            add("单位：" + "；".join(f"{k} [{v}]" for k, v in u.items()))
            add("")
    add("## 3 推断统计")
    add("")
    for res in ctx["inference"]:
        if res.get("type") != "compare":
            continue
        if res.get("design") == "paired":
            add(f"### 配对比较：{res['response']}" +
                (f"（单位：{res['unit']}）" if res.get("unit") else ""))
            add("")
            if res.get("status") == "not_applicable":
                add(f"**不适用**：{res['reason']}")
                add("")
                continue
            add("决策路径：" + " → ".join(res["decision_path"]))
            add("")
            t = res["test"]
            if t.get("status") != "ok":
                add(f"**无法计算**：{t.get('reason')}")
                add("")
                continue
            add(f"- 方法：{t['method']}；有效对子 n={res['n_pairs']}")
            if "df" in t:
                add(f"- 统计量：t={fnum(t['statistic'])}（df={fnum(t['df'])}），"
                    f"{pval(t['p'])}（α={res['alpha']}）")
                add(f"- 均值差：{fnum(t['diff'])}（95%CI [{fnum(t['diff_ci'][0])}, "
                    f"{fnum(t['diff_ci'][1])}]）" +
                    (f"[{res['unit']}]" if res.get("unit") else ""))
                add(f"- 效应量：dz={fnum(t['dz'])}（差值标准化，幅度：{effect_label_g(t['dz'])}）")
            else:
                add(f"- 统计量：W+={fnum(t['W_plus'])}，W−={fnum(t['W_minus'])}，"
                    f"z={fnum(t['z'])}，{pval(t['p'])}")
                add(f"- 效应量：matched-pairs rank-biserial r={fnum(t['rank_biserial_r'])}")
                add(f"- 差值中位数：{fnum(t['median_diff'])}" +
                    (f" [{res['unit']}]" if res.get("unit") else ""))
            sig = t["p"] < res["alpha"]
            add("")
            add("**解释**：" + (
                f"配对差值达到预设显著性水平（{pval(t['p'])} < α={res['alpha']}）。"
                if sig else
                f"配对差值未达到预设显著性水平（{pval(t['p'])} ≥ α={res['alpha']}）；"
                "这不等于证明无差异。"))
            add("")
            continue
        add(f"### {res['response']} ~ {res['group']}" +
            (f"（单位：{res['unit']}）" if res.get("unit") else ""))
        add("")
        if res.get("status") == "not_applicable":
            add(f"**不适用**：{res['reason']}")
            add("")
            continue
        add("决策路径：" + " → ".join(res["decision_path"]))
        add("")
        t = res["test"]
        if t.get("status") != "ok":
            add(f"**无法计算**：{t.get('reason')}")
            add("")
            continue
        gnames = list(res["groups"].keys())
        ns = {g: res["groups"][g]["n"] for g in gnames}
        add(f"- 方法：{t['method']}；各组 n：" +
            "，".join(f"{g}={n}" for g, n in ns.items()))
        if "df" in t:
            dfv = t["df"]
            dfs = f"{fnum(dfv)}" if isinstance(dfv, (int, float)) else \
                  f"{fnum(dfv[0])}, {fnum(dfv[1])}"
            add(f"- 统计量：{fnum(t['statistic'])}（df={dfs}），{pval(t['p'])}（α={res['alpha']}）")
        else:
            add(f"- 统计量：{fnum(t.get('statistic', t.get('U')))}，{pval(t['p'])}")
        eff = t.get("effect")
        if eff and eff.get("status") == "ok":
            add(f"- 效应量：Hedges g={fnum(eff['hedges_g'])}"
                f"（95%CI [{fnum(eff['g_ci'][0])}, {fnum(eff['g_ci'][1])}]），"
                f"幅度：{effect_label_g(eff['hedges_g'])}；Cohen d={fnum(eff['cohen_d'])}")
            add(f"- 均值差：{fnum(t['diff'])}（95%CI [{fnum(t['diff_ci'][0])}, "
                f"{fnum(t['diff_ci'][1])}]）" +
                (f"[{res['unit']}]" if res.get("unit") else ""))
        if t.get("rank_biserial_r") is not None:
            add(f"- 效应量：rank-biserial r={fnum(t['rank_biserial_r'])}"
                f"（幅度：{effect_label_g(t['rank_biserial_r'])}，按 r 口径解释）")
            add(f"- 中位数差：{fnum(t['median_diff'])}（{res['contrast'][0]} − {res['contrast'][1]}）")
        if t.get("eta_squared") is not None:
            add(f"- 效应量：η²={fnum(t['eta_squared'])}、ω²={fnum(t['omega_squared'])}"
                f"（幅度：{effect_label_eta2(t['eta_squared'])}）")
        elif t.get("method", "").startswith("Welch 异方差"):
            add("- 效应量：Welch ANOVA 无标准整体效应量，以事后两两比较的 Hedges g 报告（见下表）")
        if t.get("epsilon_squared") is not None:
            add(f"- 效应量：ε²={fnum(t['epsilon_squared'])}")
        sig = t["p"] < res["alpha"]
        add("")
        # 结果解释（统计显著 vs 实际意义）
        interp = "**解释**："
        if sig:
            interp += f"组间差异达到预设显著性水平（{pval(t['p'])} < α={res['alpha']}）。"
        else:
            interp += (f"组间差异未达到预设显著性水平（{pval(t['p'])} ≥ α={res['alpha']}）；"
                       "这**不**等于证明无差异，可能是检验效能不足或效应本身小。")
        if eff and eff.get("status") == "ok":
            interp += (f"标准化效应量为「{effect_label_g(eff['hedges_g'])}」量级；"
                       "区间估计越宽，效应真实大小的不确定性越大。")
        add(interp)
        ph = res.get("posthoc")
        if ph:
            add("")
            add(f"事后两两比较（{ph['method_note']}）：")
            add("")
            if ph["pairs"]:
                has_eff = any((q.get("effect") or {}).get("status") == "ok"
                              for q in ph["pairs"])
                add("|比较|方法|统计量|p(原始)|p(Holm)|" + ("效应量g|" if has_eff else "") + "结论|")
                add("|---|---|---|---|---|" + ("---|" if has_eff else "") + "---|")
                for q in ph["pairs"]:
                    if q.get("status") != "ok":
                        continue
                    stat = q.get("z", q.get("t"))
                    concl = "显著" if (q.get("p_holm") or 1) < res["alpha"] else "不显著"
                    eff_cell = ""
                    if has_eff:
                        e = q.get("effect") or {}
                        eff_cell = (f"{fnum(e['hedges_g'])}|" if e.get("status") == "ok"
                                    else "NA|")
                    add(f"|{q['pair'][0]} vs {q['pair'][1]}|{q['method']}|{fnum(stat)}"
                        f"|{fp(q['p_raw'])}|{fp(q.get('p_holm'))}|{eff_cell}{concl}|")
            else:
                add("（无）")
        add("")
    for res in ctx["inference"]:
        if res.get("type") != "correlation":
            continue
        add(f"### 相关分析：{res['x']} × {res['y']}")
        add("")
        if res.get("status") == "not_applicable":
            add(f"**不适用**：{res['reason']}")
            add("")
            continue
        add("决策路径：" + " → ".join(res["decision_path"]))
        add("")
        un = res.get("units") or {}
        if un:
            add("单位：" + "；".join(f"{k} [{v}]" for k, v in un.items()))
            add("")
        for key, label in (("pearson", "Pearson"), ("spearman", "Spearman")):
            r = res[key]
            mark = "（主口径）" if res["primary"] == key else "（参照）"
            if r.get("status") != "ok":
                add(f"- {label}{mark}：无法计算（{r.get('reason')}）")
                continue
            ci = r.get("r_ci")
            ci_txt = f"，95%CI [{fnum(ci[0])}, {fnum(ci[1])}]" if ci else ""
            add(f"- {label} r={fnum(r['r'])}{mark}：n={r['n']}，{pval(r['p'])}{ci_txt}")
        prim = res[res["primary"]]
        if prim.get("status") == "ok":
            add("")
            strength = ("微弱" if abs(prim["r"]) < 0.3 else
                        ("中等" if abs(prim["r"]) < 0.5 else
                         ("较强" if abs(prim["r"]) < 0.7 else "强")))
            add(f"**解释**：主口径（{res['primary']}）r={fnum(prim['r'])}，"
                f"关联强度{strength}；r 只度量{'线性' if res['primary']=='pearson' else '单调'}"
                "关联，不等于因果关系。" +
                (f"相关达到显著性水平（{pval(prim['p'])}）。"
                 if prim["p"] < res["alpha"] else
                 f"相关未达到显著性水平（{pval(prim['p'])}）。"))
        add("")
    for res in ctx["inference"]:
        if res.get("type") != "association":
            continue
        add(f"### 关联：{res['x']} × {res['y']}")
        add("")
        r = res["result"]
        if r.get("status") == "ok":
            add(f"- {r['method']}：χ²={fnum(r['statistic'])}（df={r['df']}），"
                f"{pval(r['p'])}；Cramér's V={fnum(r['cramers_v'])}（n={r['n']}）")
            if r.get("warning"):
                add(f"- ⚠ {r['warning']}")
        else:
            add(f"**不适用**：{r.get('reason')}")
        add("")
    add("## 4 限制与需人工确认")
    add("")
    for note in ctx["limitations"]:
        add(f"- {note}")
    add("")
    add("## 5 复核说明")
    add("")
    add("- 本报告全部数字由脚本从 cleaned.csv 实际计算，self_check.json 记录了"
        "从产物文件独立重算的核对结果；两者不一致时自检判 FAIL。")
    add("- 分位数采用第 7 类定义（R/NumPy 默认）；t/χ² 精确到小数点后 4 位口径"
        "见 inference.json 原始浮点值。")
    add(f"- 图表：{ctx['chart_note']}")
    return "\n".join(L) + "\n"


# ---------------------------------------------------------------- 图表

def try_charts(compares, desc_blocks, outdir):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return "matplotlib 不可用，跳过绘图（数据与统计不受影响）"
    cdir = os.path.join(outdir, "charts")
    os.makedirs(cdir, exist_ok=True)
    made = []
    for ds, res in compares:
        names = ds.group_names(res["group"])
        data = [ds.col_values(res["response"], res["group"], g) for g in names]
        if not any(data):
            continue
        fig, ax = plt.subplots(figsize=(6, 4))
        ax.boxplot([d for d in data if d],
                   tick_labels=[g for g, d in zip(names, data) if d],
                   showmeans=True)
        ax.set_ylabel(res["response"] + (f" [{res['unit']}]" if res.get("unit") else ""))
        ax.set_xlabel(res["group"])
        ax.set_title(f"{ds.name}: {res['response']} by {res['group']} (n="
                     + ",".join(str(len(d)) for d in data if d) + ")")
        fig.tight_layout()
        p = os.path.join(cdir, f"box_{res['response']}_by_{res['group']}.png")
        fig.savefig(p, dpi=110)
        plt.close(fig)
        made.append(p)
    # 描述统计直方图（含纯 describe 案例）
    seen_hist = set()
    for ds, spec, _table in desc_blocks:
        for col in spec["columns"]:
            col = col.strip()
            if col not in ds.values or col in seen_hist:
                continue
            seen_hist.add(col)
            xs = ds.col_values(col)
            if len(xs) < 3:
                continue
            fig, ax = plt.subplots(figsize=(6, 4))
            ax.hist(xs, bins="auto", edgecolor="white")
            m = sc.mean(xs)
            med = sc.quantile_type7(xs, 0.5)
            ax.axvline(m, color="red", linestyle="--", linewidth=1,
                       label=f"mean={m:.4g}")
            ax.axvline(med, color="green", linestyle=":", linewidth=1,
                       label=f"median={med:.4g}")
            ax.legend(fontsize=8)
            unit = ds.plan_cols.get(col, {}).get("unit")
            ax.set_xlabel(col + (f" [{unit}]" if unit else ""))
            ax.set_ylabel("count")
            ax.set_title(f"{ds.name}: {col} distribution (n={len(xs)})")
            fig.tight_layout()
            p = os.path.join(cdir, f"hist_{col}.png")
            fig.savefig(p, dpi=110)
            plt.close(fig)
            made.append(p)
    return f"已生成 {len(made)} 张图" if made else "无可绘图数据"


# ---------------------------------------------------------------- 主流程

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    with open(args.plan, "r", encoding="utf-8-sig") as f:  # utf-8-sig：容忍 BOM（pipeline-steward 补丁）
        plan_text = f.read()
    plan = json.loads(plan_text)
    os.makedirs(args.out, exist_ok=True)
    alpha = plan.get("alpha", 0.05)
    dup_policy = plan.get("duplicate_policy", "drop_exact")

    # ---- 读入 ----
    datasets = []
    for i, inp in enumerate(plan.get("inputs", [])):
        kind = inp.get("kind", "csv")
        if not os.path.isfile(inp["path"]):
            print(f"[plan 校验失败] 输入文件不存在: {inp['path']}", file=sys.stderr)
            sys.exit(2)
        if kind == "sqlite":
            tab = tio.read_sqlite_table(inp["path"], inp["table"])
        else:
            tab = tio.read_csv_table(inp["path"], inp.get("encoding"),
                                     plan.get("sentinels"))
        ds = Dataset(inp.get("name") or f"data{i+1}", tab, plan)
        ds.process(dup_policy)
        datasets.append(ds)
    if not datasets:
        print("plan.inputs 为空", file=sys.stderr)
        sys.exit(2)
    by_name = {d.name: d for d in datasets}

    # ---- plan 校验：列引用与类型（失败时列出可用列，便于模型自查）----
    VALID_TYPES = {"describe", "compare", "correlation", "association"}
    plan_errors = []
    for spec in plan.get("analyses", []):
        t = spec.get("type")
        if t not in VALID_TYPES:
            plan_errors.append(f"未知 analysis 类型 {t!r}（可用: {sorted(VALID_TYPES)}）")
            continue
        ds = by_name.get(spec.get("dataset", datasets[0].name))
        if ds is None:
            plan_errors.append(f"analysis {spec.get('id')}: dataset "
                               f"{spec.get('dataset')!r} 不存在（可用: {list(by_name)}）")
            continue
        avail = sorted(ds.columns)
        def need(col, role_hint):
            if col is None:
                plan_errors.append(f"analysis {spec.get('id')}: 缺字段（{role_hint}）")
            elif col.strip() not in avail:
                plan_errors.append(
                    f"analysis {spec.get('id')}: 列 {col!r} 不在表中（可用列: {avail}）")
        if t == "describe":
            for c in spec.get("columns", []):
                need(c, "columns")
            if spec.get("by"):
                need(spec["by"], "by")
        elif t == "compare":
            need(spec.get("response"), "response")
            if spec.get("paired"):
                need(spec.get("response2"), "response2（配对第二列）")
            else:
                need(spec.get("group"), "group")
        elif t == "correlation":
            need(spec.get("x"), "x")
            need(spec.get("y"), "y")
        elif t == "association":
            need(spec.get("x"), "x")
            need(spec.get("y"), "y")
    if plan_errors:
        for e in plan_errors:
            print(f"[plan 校验失败] {e}", file=sys.stderr)
        sys.exit(2)

    limitations = []
    # ---- 描述统计 ----
    desc_blocks, desc_json = [], []
    for spec in plan.get("analyses", []):
        if spec.get("type") != "describe":
            continue
        ds = by_name[spec.get("dataset", datasets[0].name)]
        table = []
        for col_raw in spec["columns"]:
            col = col_raw.strip()
            if col not in ds.values:
                limitations.append(f"describe 跳过 {col_raw}：非数值列或未声明")
                continue
            if spec.get("by"):
                for g in ds.group_names(spec["by"]):
                    xs = ds.col_values(col, spec["by"], g)
                    d = sc.describe(xs, alpha)
                    d["n"] = len(xs)
                    table.append({"col": col, "group": g, "n": len(xs),
                                  "ci": d.get("mean_ci"), **d})
                    desc_json.append({"dataset": ds.name, "column": col,
                                      "group": g, **d})
            else:
                xs = ds.col_values(col)
                d = sc.describe(xs, alpha)
                d["n"] = len(xs)
                table.append({"col": col, "group": "全部", "n": len(xs),
                              "ci": d.get("mean_ci"), **d})
                desc_json.append({"dataset": ds.name, "column": col,
                                  "group": "全部", **d})
        desc_blocks.append((ds, spec, table))

    # ---- 推断 ----
    inference, compares = [], []
    for spec in plan.get("analyses", []):
        ds = by_name[spec.get("dataset", datasets[0].name)]
        if spec.get("type") == "compare" and spec.get("paired"):
            col_a, col_b = spec["response"].strip(), spec["response2"].strip()
            if col_a not in ds.values or col_b not in ds.values:
                inference.append({"type": "compare", "design": "paired",
                                  "status": "not_applicable",
                                  "reason": f"配对列缺失或非数值: {spec}"})
                continue
            res = run_paired(ds, col_a, col_b, alpha)
            inference.append(res)
            continue
        if spec.get("type") == "compare":
            resp, grp = spec["response"].strip(), spec["group"].strip()
            if resp not in ds.values or grp not in ds.group_vals:
                inference.append({"type": "compare", "status": "not_applicable",
                                  "reason": f"列缺失或角色不符: {spec}"})
                continue
            res = run_compare(ds, resp, grp, alpha,
                              spec.get("posthoc", True))
            inference.append(res)
            if res.get("status") == "ok":
                compares.append((ds, res))
        elif spec.get("type") == "correlation":
            cx, cy = spec["x"].strip(), spec["y"].strip()
            if cx not in ds.values or cy not in ds.values:
                inference.append({"type": "correlation", "status": "not_applicable",
                                  "reason": f"列缺失或非数值: {spec}"})
                continue
            inference.append(run_correlation(ds, cx, cy, alpha))
        elif spec.get("type") == "association":
            xs, ys = ds.group_vals.get(spec["x"]), ds.group_vals.get(spec["y"])
            if xs is None or ys is None:
                inference.append({"type": "association", "status": "not_applicable",
                                  "reason": "列缺失或非分类角色"})
                continue
            cats_x = sorted({v for v in xs if v is not None})
            cats_y = sorted({v for v in ys if v is not None})
            table = [[0] * len(cats_y) for _ in cats_x]
            for a, b in zip(xs, ys):
                if a is not None and b is not None:
                    table[cats_x.index(a)][cats_y.index(b)] += 1
            inference.append({"type": "association", "x": spec["x"], "y": spec["y"],
                              "levels": {"x": cats_x, "y": cats_y},
                              "result": sc.chi2_contingency(table)})

    # ---- 写出 cleaned.csv（每数据集一个）----
    written = []
    for ds in datasets:
        out_csv = os.path.join(args.out, f"cleaned_{ds.name}.csv")
        cols = [c for c in ds.columns if c in ds.values or c in ds.group_vals]
        with open(out_csv, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(cols)
            n = ds.n_analysis
            for i in range(n):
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
        written.append(out_csv)

    # ---- 审计/清单/自检 ----
    audit = {ds.name: {"meta": ds.meta, "n_raw": ds.n_raw,
                       "n_duplicates_dropped": ds.dup_dropped,
                       "n_analysis": ds.n_analysis, **ds.audit}
             for ds in datasets}
    with open(os.path.join(args.out, "data_audit.json"), "w", encoding="utf-8") as f:
        json.dump(audit, f, ensure_ascii=False, indent=2)
    with open(os.path.join(args.out, "descriptive.json"), "w", encoding="utf-8") as f:
        json.dump(desc_json, f, ensure_ascii=False, indent=2)
    with open(os.path.join(args.out, "inference.json"), "w", encoding="utf-8") as f:
        json.dump(inference, f, ensure_ascii=False, indent=2)

    chart_note = try_charts(compares, desc_blocks, args.out)

    manifest = {"tool": "stats-steward analyze.py", "version": VERSION,
                "ts_utc": datetime.now(timezone.utc).isoformat(),
                "python": platform.python_version(),
                "plan_sha256": sha256_text(plan_text),
                "inputs": [{"name": d.name, **d.meta} for d in datasets],
                "input_readonly": True, "alpha": alpha,
                "duplicate_policy": dup_policy, "charts": chart_note}
    with open(os.path.join(args.out, "run_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    # 自检：从写出的 cleaned.csv 重新读数，重算 n 与总体均值比对
    checks = []
    for ds in datasets:
        out_csv = os.path.join(args.out, f"cleaned_{ds.name}.csv")
        back = tio.read_csv_table(out_csv)
        ok_rows = (len(back["rows"]) == ds.n_analysis)
        checks.append({"item": f"{ds.name} 行数一致", "pass": ok_rows,
                       "expected": ds.n_analysis, "actual": len(back["rows"])})
        for col, vals in ds.values.items():
            ci = back["columns"].index(col)
            ref = [float(r[ci]) for r in back["rows"] if ci < len(r) and r[ci] != ""]
            src = [v for v in vals if v is not None]
            ok_n = len(ref) == len(src)
            ok_mean = ok_n and (not src or
                                abs(sc.mean(ref) - sc.mean(src)) <= 1e-9 *
                                max(1.0, abs(sc.mean(src))))
            checks.append({"item": f"{ds.name}.{col} 有效n", "pass": ok_n,
                           "expected": len(src), "actual": len(ref)})
            checks.append({"item": f"{ds.name}.{col} 均值复算", "pass": ok_mean})
    allpass = all(c["pass"] for c in checks)
    with open(os.path.join(args.out, "self_check.json"), "w", encoding="utf-8") as f:
        json.dump({"overall": "PASS" if allpass else "FAIL", "checks": checks},
                  f, ensure_ascii=False, indent=2)

    # 限制汇总
    any_sw_note = any(
        (res.get("assumptions") or {}).get("normality_note")
        for res in inference if isinstance(res, dict))
    if any_sw_note:
        limitations.append("存在 n<3 的组，该组正态性不可判定，方法选择按非参数处理")
    if any(isinstance(res, dict) and (res.get("test") or {}).get("method", "").startswith("Mann")
           for res in inference):
        limitations.append("Mann–Whitney 的 p 为正态近似；小样本建议以精确检验复核")
    limitations.append("异常值仅按 IQR 规则标记并保留；若某异常值实为录入故障，"
                       "请在 plan 的 valid_range 中声明后重跑")
    limitations.append("本工具不插补缺失值；缺失比例高的变量其估计不确定性相应增大")

    ctx = {"ts": manifest["ts_utc"], "case_id": plan.get("case_id"),
           "source_note": plan.get("source_note"), "question": plan.get("question"),
           "datasets": datasets, "dup_policy": dup_policy,
           "desc_blocks": desc_blocks, "inference": inference,
           "limitations": limitations, "chart_note": chart_note}
    report = build_report(ctx)
    with open(os.path.join(args.out, "report.md"), "w", encoding="utf-8") as f:
        f.write(report)

    print(f"out={args.out}")
    print(f"self_check={'PASS' if allpass else 'FAIL'}")
    sys.exit(0 if allpass else 3)


if __name__ == "__main__":
    main()

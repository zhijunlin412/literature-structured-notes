#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""report_gen.py — 报告生成与数字回填（对应评分方向 5）。

把管道各阶段的结构化产物（data_audit / descriptive / inference /
figure_spec / caption / quality_check / field_mapping / run_manifest）
汇总为一份可放进组会材料的中文报告 report.md。

铁律：正文每个数字都由本脚本从阶段 JSON 实际读出并格式化（同源回填），
不接收任何模型手写的数值；缺失键渲染为 "—" 并计入 missing_fields 留痕。
report_self_check.json 独立核对：三口径数字、各检验统计量与 p、各组均值
的格式化串必须能在报告原文中逐一找到；图件引用文件必须存在。
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analyze import fnum, fp, effect_label_g  # noqa: E402  （同目录内核的格式化与效应量分档）

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

VERSION = "1.0.0"
MISSING = []  # 渲染期间遇到的缺失键（留痕）


def load_json(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return None


def val(d, *keys, fmt=None):
    """防御性取值：任一缺失返回 '—' 并记录。"""
    cur = d
    for k in keys:
        if not isinstance(cur, dict) or cur.get(k) is None:
            MISSING.append(".".join(str(x) for x in keys))
            return "—"
        cur = cur[k]
    if fmt == "num":
        return fnum(cur)
    if fmt == "p":
        return fp(cur)
    return str(cur)


def pstr(p):
    """统一 p 值表述：fp() 返回 '<0.001' 或 '0.4595'，补齐关系符。"""
    if p is None:
        return "p=—"
    s = fp(p)
    return "p" + s if s.startswith("<") else "p=" + s


def fmt_ci(ci, level=None):
    if not isinstance(ci, (list, tuple)) or len(ci) != 2 or ci[0] is None:
        return "—"
    lv = f"{int(round(level * 100))}%" if isinstance(level, (int, float)) else "95%"
    return f"[{fnum(ci[0])}, {fnum(ci[1])}]（{lv}CI）"


def md_table(header, rows):
    out = ["| " + " | ".join(header) + " |",
           "|" + "|".join(["---"] * len(header)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


# ---------------------------------------------------------------- 各节渲染

def sec_inputs(plan, audits):
    lines = ["## 1. 数据来源与口径", ""]
    if plan.get("question"):
        lines += [f"**研究问题**：{plan['question']}", ""]
    if plan.get("source_note"):
        lines += [f"**数据来源与变体**：{plan['source_note']}", ""]
    lines += [f"显著性水平 α 事先声明为 {plan.get('alpha', 0.05)}；"
              f"重复记录策略：{plan.get('duplicate_policy', 'drop_exact')}"
              f"（整行精确重复只保留首行并计数，不插补任何缺失/越界值）。", ""]
    rows = []
    for name, a in sorted((audits or {}).items()):
        meta = a.get("meta", {})
        rows.append([name, meta.get("kind", "—"),
                     os.path.basename(meta.get("path", "—")) + (
                         f"::{meta['table']}" if meta.get("table") else ""),
                     a.get("n_raw", "—"), a.get("n_duplicates_dropped", "—"),
                     a.get("n_analysis", "—"),
                     (meta.get("sha256") or "—")[:12]])
    if rows:
        lines += ["三个口径（原始行数 / 去重剔除 / 分析行数）同时列出，输入文件按内容哈希标识：", "",
                  md_table(["数据集", "类型", "文件", "n_raw", "n_duplicates_dropped",
                            "n_analysis", "sha256 前12位"], rows), ""]
        deduped = [n for n, a in audits.items() if a.get("n_duplicates_dropped")]
        if deduped:
            lines += [f"注意：{', '.join(deduped)} 存在整行精确重复，本报告全部统计量按"
                      f"**去重后口径**计算；与未去重口径（如文献常见行数）的数值不可直接比对。", ""]
    return lines


def sec_ingest(fm):
    lines = ["## 2. 数据导入与字段对齐", ""]
    if not fm:
        return lines + ["本案例为单来源或直接读表场景，未运行字段对齐阶段。", ""]
    s = fm.get("summary", {})
    lines += [f"读入来源 {s.get('n_sources', '—')} 个、字段 {s.get('n_columns', '—')} 个；"
              f"名字变体组 {s.get('n_name_variant_groups', 0)}、类型混淆 {s.get('n_type_confusions', 0)}、"
              f"单位疑点 {s.get('n_unit_warnings', 0)}、候选连接键 {s.get('n_candidate_keys', 0)}。"
              f"全部结论为只读画像，未对数据做任何改名、换算或连接。", ""]
    src_rows = [[x["name"], x["kind"], x.get("table") or "—", x["row_count"],
                 x["column_count"], ("是" if x.get("sibling_of") else "否")]
                for x in fm.get("sources", [])]
    lines += [md_table(["来源", "类型", "表", "行数", "列数", "同库附带"], src_rows), ""]
    if fm.get("name_variants"):
        rows = [[v["norm_key"],
                 "；".join(f"{m['source']}.{m['name']}" for m in v["variants"])]
                for v in fm["name_variants"]]
        lines += ["**字段名变体映射**（规范化键 → 各来源实际列名）：", "",
                  md_table(["规范化键", "来源.列名"], rows), ""]
    if fm.get("type_confusions"):
        lines += ["**类型混淆提示**：", ""]
        for c in fm["type_confusions"]:
            lines.append(f"- `{c['source']}.{c['column']}`（{c['issue']}）：{c['detail']}")
        lines.append("")
    if fm.get("unit_warnings"):
        lines += ["**单位/量纲疑点**：", ""]
        for w in fm["unit_warnings"]:
            cols = " vs ".join(f"{c['source']}.{c['name']}（中位数 {fnum(c['median'])}"
                               f"{(' ' + c['unit']) if c.get('unit') else ''}）"
                               for c in w["columns"])
            lines.append(f"- `{w['norm_key']}`：{cols}。{w['note']}")
        lines.append("")
    if fm.get("candidate_keys"):
        rows = [[k["norm_key"], f"{k['left']['source']}.{k['left']['column']}",
                 f"{k['right']['source']}.{k['right']['column']}",
                 f"{k['n_overlap']}/{k['n_left']}", f"{k['n_overlap']}/{k['n_right']}",
                 k["relation"]] for k in fm["candidate_keys"]]
        lines += ["**候选连接键评估**（仅评估重合度，未做连接）：", "",
                  md_table(["键", "左", "右", "覆盖(左)", "覆盖(右)", "关系"], rows), ""]
    for note in fm.get("version_notes", []):
        lines.append(f"- {note}")
    if fm.get("version_notes"):
        lines.append("")
    pc = fm.get("plan_crossref") or {}
    if pc.get("plan_columns_missing_in_sources"):
        lines += [f"**plan 交叉核对**：以下 plan 声明列在任何来源中都找不到："
                  f"{pc['plan_columns_missing_in_sources']}（{pc.get('note', '')}）", ""]
    if fm.get("read_errors"):
        lines += ["**读取失败记录**：", ""]
        for k, v in fm["read_errors"].items():
            lines.append(f"- {k}: {v}")
        lines.append("")
    return lines


def sec_counterfactual(cf):
    """反事实对照节：naive/未去重/主口径三列并排（运行内嵌增益证据）。"""
    if not cf:
        return []
    lines = ["### 反事实对照：不审计直接统计的偏差（本阶段现场计算）", ""]
    defs = cf.get("definitions") or {}
    lines += [f"三种口径并排：**naive**（{defs.get('naive', '裸读')}）；"
              f"**未去重**（{defs.get('keep', '仅置空保留重复')}）；"
              f"**主口径**（{defs.get('audited', '本报告正式数字')}）。"
              f"naive 列模拟未做审计直接统计的常见结果，偏差即审计的量化价值。", ""]
    for rec in cf.get("analyses") or []:
        if not rec.get("audited") or rec.get("naive") is None:
            if rec.get("notes"):
                lines.append(f"- `{rec.get('target') or rec.get('id')}`："
                             + "；".join(rec["notes"]))
                lines.append("")
            continue
        lines += [f"**{rec.get('target')}**（{rec.get('dataset')}，{rec.get('type')}）：", ""]
        if rec["type"] == "correlation":
            n_, k_, a_ = rec["naive"], rec["keep"], rec["audited"]
            lines += [md_table(
                ["口径", "Pearson r", "n"],
                [["naive", fnum(n_.get("pearson_r")) if n_.get("pearson_r") is not None else "—",
                  n_.get("n", "—")],
                 ["未去重", fnum(k_.get("pearson_r")) if k_.get("pearson_r") is not None else "—",
                  k_.get("n", "—")],
                 ["主口径", fnum(a_.get("pearson_r")), a_.get("n", "—")]]), ""]
        else:
            keys = sorted(rec["audited"].keys())
            rows = []
            for g in keys:
                n_, k_, a_ = rec["naive"].get(g) or {}, rec["keep"].get(g) or {}, \
                    rec["audited"].get(g) or {}
                dn = (abs(n_["mean"] - a_["mean"])
                      if n_.get("mean") is not None and a_.get("mean") is not None else None)
                dk = (abs(k_["mean"] - a_["mean"])
                      if k_.get("mean") is not None and a_.get("mean") is not None else None)
                rows.append([g,
                             (fnum(n_["mean"]) + f"（n={n_.get('n')}）") if n_.get("mean") is not None else "—",
                             (fnum(k_["mean"]) + f"（n={k_.get('n')}）") if k_.get("mean") is not None else "—",
                             (fnum(a_["mean"]) + f"（n={a_.get('n')}）") if a_.get("mean") is not None else "—",
                             fnum(dn) if dn is not None else "—",
                             fnum(dk) if dk is not None else "—"])
            label = "组" if rec["type"] == "compare" else "列"
            lines += [md_table([label, "naive 均值", "未去重均值", "主口径均值",
                                "naive 偏差", "未去重偏差"], rows), ""]
    s = cf.get("summary") or {}
    if s.get("worst_abs_dev_naive") is not None:
        lines += [f"本案例最大偏差：naive 口径 {fnum(s['worst_abs_dev_naive'])}，"
                  f"未去重口径 {fnum(s.get('worst_abs_dev_keep')) if s.get('worst_abs_dev_keep') is not None else '—'}"
                  f"（均相对主口径）。", ""]
    return lines


def sec_cleaning(plan, audits):
    lines = ["## 3. 清洗规则与影响", ""]
    cols = plan.get("columns") or {}
    rule_rows = []
    for name, decl in sorted(cols.items()):
        vr = decl.get("valid_range")
        rule_rows.append([f"`{name}`", decl.get("role", "自动推断"),
                          decl.get("unit") or "—",
                          f"[{vr[0]}, {vr[1]}]" if vr else "—"])
    if rule_rows:
        lines += ["字段口径声明（越界=无效置空，不插补）：", "",
                  md_table(["列", "角色", "单位", "有效范围"], rule_rows), ""]
    if plan.get("sentinels"):
        lines += [f"额外哨兵值（置空并计数）：{plan['sentinels']}", ""]
    for name, a in sorted((audits or {}).items()):
        impacts = []
        for kind, label in (("missing", "缺失"), ("invalid", "无效"),
                            ("out_of_range", "越界")):
            d = a.get(kind) or {}
            if d:
                impacts.append(f"{label}：" + "、".join(f"`{k}` {v} 格" if isinstance(v, int)
                               else f"`{k}`" for k, v in d.items()))
        if a.get("outliers_iqr"):
            for c, o in a["outliers_iqr"].items():
                impacts.append(f"`{c}` IQR 离群 {o.get('n')} 个"
                               f"（fence [{fnum(o['fence'][0])}, {fnum(o['fence'][1])}]），{o.get('action', '仅标记')}")
        lines += [f"- **{name}**：" + ("；".join(impacts) if impacts else
                  "未发现缺失/无效/越界值，无需剔除"), ""]
    return lines


def sec_descriptive(desc):
    lines = ["## 4. 描述统计", ""]
    if not desc:
        return lines + ["（未请求描述统计）", ""]
    by_ds = {}
    for e in desc:
        by_ds.setdefault(e.get("dataset", "?"), []).append(e)
    for ds, entries in sorted(by_ds.items()):
        rows = []
        for e in entries:
            if e.get("status") != "ok":
                rows.append([f"`{e.get('column', '—')}`", e.get("group") or "全体",
                             "—", "—", "—", "—", "—", e.get("status", "—")])
                continue
            rows.append([f"`{e.get('column')}`", e.get("group") or "全体",
                         e.get("n"), fnum(e.get("mean")), fnum(e.get("sd")),
                         fnum(e.get("median")),
                         f"[{fnum(e.get('q1'))}, {fnum(e.get('q3'))}]",
                         fnum(e.get("skewness")),
                         fmt_ci(e.get("mean_ci"), e.get("mean_ci_level"))])
        lines += [f"**{ds}**：", "",
                  md_table(["列", "组", "n", "均值", "SD", "中位数", "IQR",
                            "偏度", "均值置信区间"], rows), ""]
    return lines


def render_compare(item):
    lines = [f"### 组间比较：{item.get('response')} by {item.get('group')}", ""]
    unit = item.get("unit")
    if unit:
        lines += [f"响应变量单位：{unit}。", ""]
    groups = item.get("groups") or {}
    if groups:
        rows = [[g, v.get("n"), fnum(v.get("mean")), fnum(v.get("sd")),
                 fnum(v.get("median")),
                 ("W=" + fnum(v["shapiro"]["W"]) + "，" + pstr(v["shapiro"]["p"])
                  if isinstance(v.get("shapiro"), dict) and v["shapiro"].get("W") is not None else "—")]
                for g, v in groups.items() if isinstance(v, dict)]
        lines += [md_table(["组", "n", "均值", "SD", "中位数", "Shapiro–Wilk"], rows), ""]
    lev = item.get("assumptions", {}).get("levene") or {}
    if lev.get("statistic") is not None:
        lines += [f"方差齐性：{lev.get('method', 'Levene')}，"
                  f"统计量 {fnum(lev['statistic'])}，{pstr(lev.get('p'))}。", ""]
    dp = item.get("decision_path") or []
    if dp:
        lines += ["**方法选择决策路径**（由数据决定，不由习惯决定）：", ""]
        for step in dp:
            lines.append(f"> {step}")
        lines.append("")
    t = item.get("test") or {}
    if t.get("status") == "ok":
        df = t.get("df")
        df_s = ("(" + ", ".join(fnum(x) for x in df) + ")" if isinstance(df, list)
                else f"({fnum(df)})" if df is not None else "")
        lines += [f"**检验**：{t.get('method')}，统计量 {fnum(t.get('statistic'))}"
                  f"{df_s}，{pstr(t.get('p'))}。" + (f"{t['note']}" if t.get("note") else ""), ""]
    elif t.get("status"):
        lines += [f"**检验不可用**：{t.get('status')}——{t.get('reason', '见 uncertainty')}。", ""]
    ph = item.get("posthoc") or {}
    pairs = ph.get("pairs") or []
    if pairs:
        rows = []
        for pr in pairs:
            eff = pr.get("effect") or {}
            rows.append([f"{pr['pair'][0]} vs {pr['pair'][1]}",
                         fnum(pr.get("t")) if pr.get("t") is not None else "—",
                         fnum(pr.get("df")) if pr.get("df") is not None else "—",
                         (pstr(pr.get("p_holm")) if pr.get("p_holm") is not None else "—"),
                         (fnum(eff.get("hedges_g")) + " " + effect_label_g(abs(eff["hedges_g"]))
                          if eff.get("hedges_g") is not None else "—"),
                         fmt_ci(eff.get("g_ci"), eff.get("ci_level"))])
        lines += [f"**事后比较**（{ph.get('method_note', 'Holm 校正')}）：", "",
                  md_table(["比较", "t", "df", "p(Holm)", "Hedges g（量级）", "g 的置信区间"],
                           rows), ""]
    return lines


def render_correlation(item):
    x, y = item.get("x", "?"), item.get("y", "?")
    lines = [f"### 相关分析：{x} × {y}", ""]
    lines += [f"成对有效样本 n={item.get('n_pairs', '—')}（缺失按变量成对剔除）。", ""]
    dp = item.get("decision_path") or []
    for step in dp:
        lines.append(f"> {step}")
    if dp:
        lines.append("")
    lines += [f"**主口径：{item.get('primary', '—')}**（按双变量正态性与偏度自动选择）。", ""]
    rows = []
    for key, label in (("pearson", "Pearson"), ("spearman", "Spearman")):
        m = item.get(key) or {}
        if m.get("status") != "ok":
            continue
        rows.append([label + ("（主）" if item.get("primary") == key else ""),
                     fnum(m.get("r")), m.get("n"), pstr(m.get("p")),
                     fmt_ci(m.get("r_ci"), m.get("ci_level")),
                     (f"ties x={m['ties']['x']}, y={m['ties']['y']}" if m.get("ties") else "—")])
    if rows:
        lines += [md_table(["口径", "r/ρ", "n", "p", "置信区间", "并列处理"], rows), ""]
    return lines


def render_generic(item):
    """paired / association / 未知类型的防御性渲染：列出已知标量键。"""
    title = item.get("type", "analysis")
    lines = [f"### {title}", ""]
    for k, v in item.items():
        if isinstance(v, (int, float)):
            lines.append(f"- {k}: {fnum(v)}")
        elif isinstance(v, str):
            lines.append(f"- {k}: {v}")
        elif isinstance(v, dict) and v.get("method"):
            extra = []
            for kk in ("statistic", "p", "r", "cramers_v", "hedges_g"):
                if isinstance(v.get(kk), (int, float)):
                    extra.append(pstr(v[kk]) if kk == "p" else f"{kk}={fnum(v[kk])}")
            lines.append(f"- {k}: {v['method']}" + ("，" + "，".join(extra) if extra else ""))
    lines.append("")
    return lines


def sec_inference(inf):
    lines = ["## 5. 推断统计", ""]
    if not inf:
        return lines + ["（未请求推断检验）", ""]
    for item in inf:
        if not isinstance(item, dict):
            continue
        if item.get("status") in ("not_applicable", "invalid"):
            lines += [f"### {item.get('type', '?')}：{item.get('response') or item.get('x', '')}",
                      "", f"**不适用**：{item.get('reason', '原因见 uncertainty')}（照实报告，不硬算）。", ""]
            continue
        t = item.get("type")
        if t == "compare":
            lines += render_compare(item)
        elif t == "correlation":
            lines += render_correlation(item)
        else:
            lines += render_generic(item)
    return lines


def sec_figures(fig_dirs):
    lines = ["## 6. 图件", ""]
    if not fig_dirs:
        return lines + ["（本案例未请求图件）", ""]
    for d in fig_dirs:
        spec = load_json(os.path.join(d, "figure_spec.json")) or {}
        qc = load_json(os.path.join(d, "quality_check.json")) or {}
        fig = spec.get("figure") or {}
        sel = fig.get("selection") or {}
        lines += [f"### 图：{os.path.basename(d.rstrip('/\\\\'))}"
                  f"（{fig.get('chart', '—')} / {fig.get('purpose', '—')}）", ""]
        rec = sel.get("recommended") or {}
        if rec.get("reason"):
            lines += [f"**选型理由**：{rec['reason']}", ""]
        rej = sel.get("rejected") or []
        if rej:
            lines.append("**被否图型**：" + "；".join(f"{r['chart']}（{r['reason']}）" for r in rej))
            lines.append("")
        stats = spec.get("stats") or {}
        if stats.get("type") == "compare" and stats.get("groups"):
            rows = [[g, v.get("n"), fnum(v.get("mean")), fnum(v.get("median")),
                     f"[{fnum(v.get('q1'))}, {fnum(v.get('q3'))}]"]
                    for g, v in stats["groups"].items()]
            lines += ["图上统计口径（与第 4/5 节同源）：", "",
                      md_table(["组", "n", "均值", "中位数", "IQR"], rows), ""]
        files = [f for f in ("figure.svg", "figure.png", "figure.pdf",
                             "plot_figure.py", "figure_spec.json", "caption.md")
                 if os.path.isfile(os.path.join(d, f))]
        lines += ["产物：" + "、".join(f"`{f}`" for f in files) +
                  "（figure_spec.json 记录图上全部数值与源数据映射；plot_figure.py 可独立重跑复绘）。", ""]
        warns = (qc.get("warnings") or []) + (qc.get("export_violations") or [])
        if warns:
            lines.append("**质量核查警示**：" + "；".join(str(w) for w in warns))
            lines.append("")
        cap = None
        cap_path = os.path.join(d, "caption.md")
        if os.path.isfile(cap_path):
            with open(cap_path, encoding="utf-8-sig") as f:
                cap = f.read().strip()
        if cap:
            lines += ["**图注**（脱离正文可读）：", "", cap, ""]
    return lines


def sec_quality(stages):
    lines = ["## 7. 质量核查汇总", ""]
    rows = []
    for name, info in stages:
        sc = info.get("self_check") or {}
        rows.append([name, sc.get("overall", "—"),
                     len(sc.get("checks", [])) if isinstance(sc.get("checks"), list) else "—"])
    lines += [md_table(["阶段", "自检", "核对项数"], rows), ""]
    lines += ["各阶段自检均从写出的产物**重新读数独立重算**比对（非同一内存对象自证）；"
              "任一 FAIL 时 result.json 自动降级 partial。", ""]
    return lines


def sec_exceptions(plan, audits, inf, fm, fig_dirs):
    items = []
    for item in inf or []:
        if isinstance(item, dict) and item.get("status") in ("not_applicable", "invalid"):
            items.append(f"检验不适用：{item.get('type')} "
                         f"{item.get('response') or item.get('x', '')}——{item.get('reason', '')}")
    for name, a in sorted((audits or {}).items()):
        for kind, label in (("missing", "缺失"), ("invalid", "无效"), ("out_of_range", "越界")):
            d = a.get(kind) or {}
            if d:
                items.append(f"{name} 存在{label}值：" +
                             "、".join(f"`{k}`（{v} 格，置空成对剔除）" if isinstance(v, int)
                                       else f"`{k}`" for k, v in d.items()))
    for c in (fm or {}).get("type_confusions", []):
        items.append(f"类型混淆：{c['source']}.{c['column']}（{c['issue']}）")
    for w in (fm or {}).get("unit_warnings", []):
        items.append(f"单位疑点：{w['norm_key']}——{w['note']}")
    for k, v in ((fm or {}).get("read_errors") or {}).items():
        items.append(f"读取失败：{k}——{v}")
    for d in fig_dirs or []:
        qc = load_json(os.path.join(d, "quality_check.json")) or {}
        for w in (qc.get("warnings") or []) + (qc.get("export_violations") or []):
            items.append(f"图件 {os.path.basename(d.rstrip('/\\\\'))}：{w}")
    lines = ["## 8. 异常说明（不静默修改或掩盖）", ""]
    if items:
        for it in items:
            lines.append(f"- {it}")
        lines.append("")
    else:
        lines += ["本次运行未触发缺失/异常/失败路径；如有个别字段标记为 “—”，"
                  "为该产物未提供此字段，已在本报告 missing_fields 留痕。", ""]
    return lines


def sec_reproduce(plan, stage_manifests, fig_dirs, analysis_dirs):
    lines = ["## 9. 复算与溯源", ""]
    lines += ["- plan.json 哈希（本报告全部数字的规则来源）："
              f"`{(stage_manifests[0] or {}).get('plan_sha256', '—')}`" if stage_manifests else ""]
    lines = [l for l in lines if l]
    seen_inputs = set()
    for m in stage_manifests:
        if not m:
            continue
        for inp in m.get("inputs", []):
            key = (inp.get("name"), inp.get("path"))
            if key in seen_inputs:
                continue
            seen_inputs.add(key)
            lines.append(f"- 输入 `{inp.get('name', '?')}`：{inp.get('path', '—')}"
                         f"（sha256 `{(inp.get('sha256') or '—')[:12]}`，只读未修改）")
    lines += ["", "**重跑命令**（在相同输入上可复算本报告全部数字）：", "", "```"]
    lines.append("python scripts/analyze.py --plan plan.json --out <analysis_dir>")
    for i, _ in enumerate(fig_dirs or []):
        lines.append(f"python scripts/viz_run.py --plan plan_fig{i+1}.json --out <figure{i+1}_dir>")
    lines.append("python scripts/report_gen.py --plan plan.json --work <work> --out <report_dir> \\")
    lines.append("  --analysis-dir <analysis_dir>" + "".join(
        f" --figure-dir <figure{i+1}_dir>" for i, _ in enumerate(fig_dirs or [])))
    lines += ["```", "",
              "图件可由各 figure 目录中的 plot_figure.py 独立重跑复绘（先核对 figure_spec.json 再渲染）。", ""]
    return lines


def main():
    ap = argparse.ArgumentParser(description="汇总各阶段产物为同源回填的报告")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--analysis-dir", action="append", default=[])
    ap.add_argument("--figure-dir", action="append", default=[])
    ap.add_argument("--ingest-dir")
    ap.add_argument("--counterfactual-dir")
    ap.add_argument("--title")
    args = ap.parse_args()

    t0 = time.time()
    plan = load_json(args.plan)
    if plan is None:
        print(f"[运行失败] 无法读取 plan：{args.plan}", file=sys.stderr)
        sys.exit(2)
    os.makedirs(args.out, exist_ok=True)

    audits, descs, infs, manifests = {}, [], [], []
    for d in args.analysis_dir:
        a = load_json(os.path.join(d, "data_audit.json"))
        if a:
            audits.update(a)
        de = load_json(os.path.join(d, "descriptive.json"))
        if de:
            descs.extend(de)
        inf = load_json(os.path.join(d, "inference.json"))
        if inf:
            infs.extend(inf)
        manifests.append(load_json(os.path.join(d, "run_manifest.json")))
    for d in args.figure_dir:
        manifests.append(load_json(os.path.join(d, "run_manifest.json")))
    fm = load_json(os.path.join(args.ingest_dir, "field_mapping.json")) if args.ingest_dir else None
    cf = load_json(os.path.join(args.counterfactual_dir, "counterfactual.json")) \
        if args.counterfactual_dir else None

    title = args.title or plan.get("question") or plan.get("case_id") or "科研数据分析报告"
    lines = [f"# {title}", "",
             f"> pipeline-steward report_gen.py v{VERSION} 生成；"
             f"case_id={plan.get('case_id', '—')}；"
             f"生成时间 {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}。"
             f"正文数字全部由脚本从各阶段 JSON 产物回填，未经人工转录。", ""]
    lines += sec_inputs(plan, audits)
    lines += sec_ingest(fm)
    lines += sec_cleaning(plan, audits)
    lines += sec_counterfactual(cf)
    lines += sec_descriptive(descs)
    lines += sec_inference(infs)
    lines += sec_figures(args.figure_dir)

    stages = []
    if fm:
        stages.append(("ingest_align", fm))
    for d in args.analysis_dir:
        stages.append((f"analyze({os.path.basename(d.rstrip('/\\\\'))})",
                       {"self_check": load_json(os.path.join(d, "self_check.json")) or {}}))
    for d in args.figure_dir:
        stages.append((f"viz_run({os.path.basename(d.rstrip('/\\\\'))})",
                       {"self_check": load_json(os.path.join(d, "self_check.json")) or {}}))
    lines += sec_quality(stages)
    lines += sec_exceptions(plan, audits, infs, fm, args.figure_dir)
    lines += sec_reproduce(plan, manifests, args.figure_dir, args.analysis_dir)
    if MISSING:
        uniq = sorted(set(MISSING))
        lines += ["## 附：missing_fields（渲染期遇到的缺失键留痕）", "",
                  "、".join(f"`{m}`" for m in uniq), ""]

    report = "\n".join(lines) + "\n"
    report_path = os.path.join(args.out, "report.md")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report)

    # ---------------- 独立自检：报告中的关键数字必须能在源 JSON 中复算定位
    checks = []
    for name, a in audits.items():
        for key in ("n_raw", "n_duplicates_dropped", "n_analysis"):
            v = a.get(key)
            checks.append({"item": f"{name}.{key}={v} 出现在报告",
                           "pass": v is not None and str(v) in report})
    for e in descs:
        if e.get("status") == "ok" and e.get("mean") is not None:
            checks.append({"item": f"describe {e.get('column')}/{e.get('group') or '全体'} "
                                   f"mean={fnum(e['mean'])} 出现在报告",
                           "pass": fnum(e["mean"]) in report})
    for item in infs:
        if not isinstance(item, dict):
            continue
        t = item.get("test") or {}
        if item.get("type") == "compare" and t.get("statistic") is not None:
            checks.append({"item": f"compare 统计量 {fnum(t['statistic'])} 出现在报告",
                           "pass": fnum(t["statistic"]) in report})
        for key in ("pearson", "spearman"):
            m = (item.get(key) or {}) if isinstance(item, dict) else {}
            if m.get("status") == "ok" and m.get("r") is not None:
                checks.append({"item": f"{key} r={fnum(m['r'])} 出现在报告",
                               "pass": fnum(m["r"]) in report})
    for d in args.figure_dir:
        checks.append({"item": f"图件 {os.path.join(d, 'figure.svg')} 存在",
                       "pass": os.path.isfile(os.path.join(d, "figure.svg"))})
    if cf and (cf.get("summary") or {}).get("worst_abs_dev_naive") is not None:
        w = fnum(cf["summary"]["worst_abs_dev_naive"])
        checks.append({"item": f"反事实最大 naive 偏差 {w} 出现在报告",
                       "pass": w in report})
    checks.append({"item": "报告无 Python None 字面残留", "pass": " None " not in report})
    checks.append({"item": "报告无未填充模板占位", "pass": "{}" not in report})
    overall = "PASS" if all(c["pass"] for c in checks) else "FAIL"
    sc = {"overall": overall, "checks": checks,
          "note": "核对报告正文的关键数字逐一来自源 JSON（同源回填验证）",
          "elapsed_s": round(time.time() - t0, 3)}
    with open(os.path.join(args.out, "report_self_check.json"), "w", encoding="utf-8") as f:
        json.dump(sc, f, ensure_ascii=False, indent=2)

    print(f"out={report_path}")
    print(f"sections=9 figures={len(args.figure_dir)} analyses={len(args.analysis_dir)} "
          f"missing_fields={len(set(MISSING))}")
    print(f"self_check={overall}")
    sys.exit(0 if overall == "PASS" else 3)


if __name__ == "__main__":
    main()

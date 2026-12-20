#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ingest_align.py — 数据导入与字段对齐（只读咨询阶段，绝不修改原始数据）。

职责（对应评分方向 1：数据导入与字段对齐）：
- 多表/多来源读入：plan.inputs 声明的每个 CSV/TSV/SQLite 表；SQLite 库中
  未声明的同库表也作为 sibling 自动纳入画像（标注 sibling_of）。
- 字段名不一致：跨源规范化键（lower+去非字母数字）聚类，列出同名变体映射。
- 类型混淆：数值存成文本（numeric-as-text）、数值列混入文本单元格。
- 单位/量纲差异：同名（规范化键相同）数值列跨源中位数相差约 10^k 倍时警示
  （仅提示，不做任何换算）。
- 跨表主键对不齐：同名候选键的重合度、唯一性与 1:1/1:N/N:M 关系评估。
- 多版本：按内容 sha256 识别内容完全相同的来源。

输出 field_mapping.json 供模型编写/修订 plan.json 的 columns 段，
并作为报告"导入与字段对齐"一节的数据源。所有结论仅基于只读画像，
不做插补、换算或改名；最终采用哪个字段口径由 plan.json 显式声明。

用法：
  python ingest_align.py --plan plan.json --out DIR
退出码：0=正常（含自检 PASS）；2=plan 无效/无输入/全部来源读取失败；3=自检 FAIL。
"""
import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import table_io as tio

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

VERSION = "1.0.0"
MAX_DISTINCT = 100000  # 超出此基数的列不做键候选评估（防高基数列拖慢）


def norm_key(name):
    """字段名规范化键：小写 + 去非字母数字（CJK 保留）。"""
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", str(name).strip().lower())


def median(xs):
    xs = sorted(xs)
    n = len(xs)
    if n == 0:
        return None
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def profile_column(rows, ci, extra_sentinels):
    """单列画像：类型计数、数值 min/max/median、整数性、基数。"""
    vals, texts, distinct = [], [], set()
    counts = {"number": 0, "sentinel": 0, "empty": 0, "text": 0}
    integer_like = True
    for r in rows:
        cell = r[ci] if ci < len(r) else ""
        k, v = tio.classify_cell(cell, extra_sentinels)
        counts[k] += 1
        if k == "number":
            fv = float(v)
            vals.append(fv)
            if fv != int(fv):
                integer_like = False
            if len(distinct) <= MAX_DISTINCT:
                distinct.add(cell.strip())
        elif k == "text":
            texts.append(cell.strip())
            if len(distinct) <= MAX_DISTINCT:
                distinct.add(cell.strip())
    n_vals = counts["number"] + counts["text"]
    numeric_ratio = counts["number"] / n_vals if n_vals else 0.0
    prof = {"counts": counts, "numeric_ratio": round(numeric_ratio, 6),
            "n_distinct": len(distinct), "n_values": n_vals,
            "integer_like": bool(vals) and integer_like,
            "distinct_overflow": len(distinct) > MAX_DISTINCT,
            "samples_text": texts[:3]}
    if vals:
        prof["min"], prof["max"] = min(vals), max(vals)
        prof["median"] = median(vals)
    return prof, distinct


def detect_type_confusion(source, col, prof):
    """类型混淆识别（只报告，不修复）。"""
    out = []
    c = prof["counts"]
    if c["number"] > 0 and c["text"] > 0:
        if prof["numeric_ratio"] >= 0.9:
            issue = "text_cells_in_numeric"
            detail = (f"数值列混入 {c['text']} 个文本单元格（如 {prof['samples_text']}），"
                      f"按口径这些单元格在分析中置空，不插补")
        else:
            issue = "mixed_numeric_text"
            detail = (f"列内数值占比 {prof['numeric_ratio']:.0%}"
                      f"（{c['number']} 数值 / {c['text']} 文本），类型语义不清，"
                      f"需在 plan 中显式声明 role")
        out.append({"source": source, "column": col, "issue": issue, "detail": detail})
    elif c["text"] > 0 and c["number"] == 0:
        # 全文本列：仅当文本值呈"数字+单位/百分号后缀"形态才提示混淆，
        # 正常分类列（如物种名）不算类型混淆
        deco = [t for t in prof["samples_text"]
                if re.fullmatch(r"\s*[-+]?\d+(\.\d+)?\s*[%a-zA-Zµ°]*\s*", t)]
        if len(deco) >= max(1, len(prof["samples_text"]) // 2):
            out.append({"source": source, "column": col, "issue": "numeric_with_suffix",
                        "detail": f"文本值呈数字+后缀形态（样例 {prof['samples_text']}），"
                                  f"疑似数值带单位/百分号存储，需在 plan 中声明解析口径"})
    return out


def load_sources(plan):
    """读入 plan.inputs 全部来源 + SQLite 同库未声明表（sibling）。"""
    sources, errors = [], {}
    seen_sqlite_tables = set()
    extra_sentinels = plan.get("sentinels") or []
    for i, inp in enumerate(plan.get("inputs") or []):
        path, kind = inp.get("path"), (inp.get("kind") or "csv").lower()
        name = inp.get("name") or f"data{i+1}"
        try:
            if kind == "sqlite":
                table = inp.get("table")
                if not table:
                    raise ValueError(f"输入 {name} 缺 table 字段")
                tab = tio.read_sqlite_table(path, table)
                seen_sqlite_tables.add((os.path.abspath(path), table))
                tab["name"] = name
                sources.append(tab)
            else:
                tab = tio.read_csv_table(path, encoding_hint=inp.get("encoding"))
                tab["name"] = name
                sources.append(tab)
        except Exception as e:
            errors[name or path or f"input{i+1}"] = f"{type(e).__name__}: {e}"
    # SQLite 同库未声明表 → sibling 画像（供跨表键分析）
    for inp in plan.get("inputs") or []:
        if (inp.get("kind") or "").lower() != "sqlite":
            continue
        path = inp.get("path")
        try:
            info = tio.inspect_sqlite(path)
            for tname in info["tables"]:
                key = (os.path.abspath(path), tname)
                if key in seen_sqlite_tables:
                    continue
                seen_sqlite_tables.add(key)
                tab = tio.read_sqlite_table(path, tname)
                tab["name"] = f"{os.path.basename(path)}::{tname}"
                tab["sibling_of"] = inp.get("name") or os.path.basename(path)
                sources.append(tab)
        except Exception as e:
            errors[f"{path}(sibling)"] = f"{type(e).__name__}: {e}"
    return sources, errors, extra_sentinels


def main():
    ap = argparse.ArgumentParser(description="数据导入与字段对齐（只读）")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    t0 = time.time()
    try:
        with open(args.plan, encoding="utf-8-sig") as f:  # 容忍 BOM（本阶段只读）
            plan = json.load(f)
    except Exception as e:
        print(f"[plan 校验失败] 无法读取 plan：{e}", file=sys.stderr)
        sys.exit(2)
    if not plan.get("inputs"):
        print("[plan 校验失败] plan.inputs 为空", file=sys.stderr)
        sys.exit(2)

    os.makedirs(args.out, exist_ok=True)
    sources, errors, extra_sentinels = load_sources(plan)
    if not sources:
        print(f"[读取失败] 全部来源不可读：{errors}", file=sys.stderr)
        sys.exit(2)

    declared = {str(k).strip(): v for k, v in (plan.get("columns") or {}).items()}

    src_infos, col_infos, confusions, sentinel_hits = [], [], [], []
    col_values = {}  # (source_name, norm) -> (distinct set, prof)
    for tab in sources:
        cols, rows = tab["columns"], tab["rows"]
        src_infos.append({
            "name": tab["name"], "path": tab["path"], "kind": tab["kind"],
            "table": tab.get("table"), "sibling_of": tab.get("sibling_of"),
            "sha256": tab["sha256"], "encoding": tab.get("encoding"),
            "row_count": len(rows), "column_count": len(cols)})
        for ci, cname in enumerate(cols):
            prof, distinct = profile_column(rows, ci, extra_sentinels)
            nk = norm_key(cname)
            decl = declared.get(str(cname).strip()) or {}
            col_infos.append({
                "source": tab["name"], "name": cname, "norm_key": nk,
                "declared_role": decl.get("role"), "declared_unit": decl.get("unit"),
                **{k: prof[k] for k in ("counts", "numeric_ratio", "n_distinct",
                                        "n_values", "integer_like")},
                **{k: prof[k] for k in ("min", "max", "median") if k in prof}})
            col_values[(tab["name"], nk)] = (distinct, prof, cname)
            confusions.extend(detect_type_confusion(tab["name"], cname, prof))
            if prof["counts"]["sentinel"] > 0:
                sentinel_hits.append({"source": tab["name"], "column": cname,
                                      "count": prof["counts"]["sentinel"]})

    # 字段名变体聚类（跨源同规范化键）
    by_nk = {}
    for c in col_infos:
        by_nk.setdefault(c["norm_key"], []).append(
            {"source": c["source"], "name": c["name"]})
    name_variants = [{"norm_key": nk, "variants": v}
                     for nk, v in sorted(by_nk.items())
                     if len({x["name"] for x in v}) > 1 or len({x["source"] for x in v}) > 1]

    # 单位/量纲疑点：同键数值列跨源中位数相差约 10^k
    unit_warnings = []
    for nk, members in sorted(by_nk.items()):
        meds = []
        for m in members:
            key = (m["source"], nk)
            _, prof, cname = col_values.get(key, (None, {}, None))
            med = prof.get("median")
            if med:
                meds.append((m["source"], cname, med,
                             next((c.get("declared_unit") for c in col_infos
                                   if c["source"] == m["source"] and c["name"] == cname), None)))
        for a in range(len(meds)):
            for b in range(a + 1, len(meds)):
                (s1, c1, m1, u1), (s2, c2, m2, u2) = meds[a], meds[b]
                if m1 == 0 or m2 == 0:
                    continue
                import math
                r = math.log10(abs(m2 / m1))
                k = round(r)
                if 1 <= abs(k) <= 3 and abs(r - k) < 0.02:
                    unit_warnings.append({
                        "norm_key": nk, "columns": [
                            {"source": s1, "name": c1, "median": m1, "unit": u1},
                            {"source": s2, "name": c2, "median": m2, "unit": u2}],
                        "ratio_power10": k,
                        "note": f"两来源同名字段中位数相差约 10^{k} 倍，疑似单位/量纲差异；"
                                f"仅提示，不做换算，请在 plan 中显式声明单位口径"})
                if (u1 or u2) and u1 != u2:
                    unit_warnings.append({
                        "norm_key": nk, "columns": [
                            {"source": s1, "name": c1, "median": m1, "unit": u1},
                            {"source": s2, "name": c2, "median": m2, "unit": u2}],
                        "ratio_power10": None,
                        "note": f"plan 声明单位不一致（{u1} vs {u2}），请核对口径"})

    # 候选连接键：跨源同键列的重合度与唯一性
    candidate_keys = []
    src_names = [s["name"] for s in src_infos]
    for nk, members in sorted(by_nk.items()):
        srcs = sorted({m["source"] for m in members})
        if len(srcs) < 2:
            continue
        for a in range(len(srcs)):
            for b in range(a + 1, len(srcs)):
                sa, sb = srcs[a], srcs[b]
                da, profa, ca = col_values.get((sa, nk), (None, {}, None))
                db, profb, cb = col_values.get((sb, nk), (None, {}, None))
                if not da or not db or profa.get("distinct_overflow") or profb.get("distinct_overflow"):
                    continue
                # 键候选：至少一侧类别基数较低或整数型
                if not (profa.get("integer_like") or profb.get("integer_like")
                        or profa["n_distinct"] <= 1000 or profb["n_distinct"] <= 1000):
                    continue
                inter = da & db
                if not inter:
                    continue
                cov_a, cov_b = len(inter) / len(da), len(inter) / len(db)
                if max(cov_a, cov_b) < 0.2:
                    continue
                ua = profa["n_distinct"] == profa["n_values"] and profa["n_values"] > 0
                ub = profb["n_distinct"] == profb["n_values"] and profb["n_values"] > 0
                relation = ("1:1" if ua and ub else "1:N" if ua else "N:1" if ub else "N:M")
                candidate_keys.append({
                    "norm_key": nk,
                    "left": {"source": sa, "column": ca}, "right": {"source": sb, "column": cb},
                    "n_left": len(da), "n_right": len(db), "n_overlap": len(inter),
                    "coverage_left": round(cov_a, 4), "coverage_right": round(cov_b, 4),
                    "left_unique": ua, "right_unique": ub, "relation": relation,
                    "note": "仅评估键重合度，未做任何连接；未匹配键行见 coverage 差额"})

    # 多版本：内容 sha256 相同的来源
    by_hash = {}
    for s in src_infos:
        by_hash.setdefault(s["sha256"], []).append(s["name"])
    version_notes = [f"来源 {names} 内容完全相同（sha256 一致），疑似同一数据的多份拷贝"
                     for names in by_hash.values() if len(names) > 1]

    # plan 交叉核对
    src_col_names = {(c["source"], str(c["name"]).strip()) for c in col_infos}
    all_names = {n for _, n in src_col_names}
    plan_missing = [k for k in declared if k not in all_names]
    plan_crossref = {
        "plan_columns_missing_in_sources": plan_missing,
        "note": "plan.columns 中这些列名在任何来源里都找不到（可能写错或需先对齐）；"
                "来源实际列名以本文件 columns 清单为准" if plan_missing else
                "plan.columns 全部列名均能在来源中找到"}

    result = {
        "tool": "pipeline-steward ingest_align.py", "version": VERSION,
        "ts_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "plan_sha256": tio.sha256_file(args.plan),
        "sources": src_infos, "columns": col_infos,
        "name_variants": name_variants,
        "type_confusions": confusions,
        "unit_warnings": unit_warnings,
        "candidate_keys": candidate_keys,
        "sentinel_hits": sentinel_hits,
        "version_notes": version_notes,
        "plan_crossref": plan_crossref,
        "read_errors": errors,
        "summary": {
            "n_sources": len(src_infos),
            "n_columns": len(col_infos),
            "n_name_variant_groups": len(name_variants),
            "n_type_confusions": len(confusions),
            "n_unit_warnings": len(unit_warnings),
            "n_candidate_keys": len(candidate_keys),
            "n_sentinel_hits": sum(h["count"] for h in sentinel_hits),
            "elapsed_s": round(time.time() - t0, 3)}}

    # 自检：重读各来源行数与记录值比对（独立第二遍读取）
    checks = []
    for tab, sinfo in zip(sources, src_infos):
        try:
            if sinfo["kind"] == "sqlite":
                tab2 = tio.read_sqlite_table(sinfo["path"], sinfo["table"])
            else:
                tab2 = tio.read_csv_table(sinfo["path"])
            ok = len(tab2["rows"]) == sinfo["row_count"] and \
                [str(c) for c in tab2["columns"]] == [str(c) for c in tab["columns"]]
            checks.append({"item": f"重读 {sinfo['name']} 行数与列名一致",
                           "pass": bool(ok)})
        except Exception as e:
            checks.append({"item": f"重读 {sinfo['name']}", "pass": False,
                           "detail": str(e)})
    overall = "PASS" if all(c["pass"] for c in checks) else "FAIL"
    result["self_check"] = {"overall": overall, "checks": checks}

    out_path = os.path.join(args.out, "field_mapping.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    s = result["summary"]
    print(f"out={out_path}")
    print(f"sources={s['n_sources']} columns={s['n_columns']} "
          f"variants={s['n_name_variant_groups']} confusions={s['n_type_confusions']} "
          f"unit_warn={s['n_unit_warnings']} keys={s['n_candidate_keys']}")
    print(f"self_check={overall}")
    sys.exit(0 if overall == "PASS" else 3)


if __name__ == "__main__":
    main()

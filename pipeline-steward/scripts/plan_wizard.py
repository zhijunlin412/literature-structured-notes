#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""plan_wizard.py — 从侦察结果确定性地生成 draft plan.json（模型只审改，不从零写）。

可靠性设计：harness 运行中最大的单点故障源是模型从零手写 plan.json
（列名写错、结构错、漏段）。本脚本把"写"变成"审"：
读取 inspect_input.py 的 inspection.json，按保守启发式生成可运行的草稿，
模型只需按 stdout 的审改清单逐项确认/修改（单位、valid_range、研究问题、
响应变量选择）。草稿保证：列名与侦察到的实际列名逐字一致（已 strip）、
结构合法、至少一组可运行的 analyses 与 figures。

启发式（保守，宁少勿滥）：
- inputs：侦察到的全部文件；SQLite 每表一个输入（多表时 name=文件stem_表名）。
- 主数据集 = 第一个输入；role：numeric→numeric；categorical→categorical；
  text（高基数）→ignore 并提示。
- 分组列：categorical 中优先名字含 group/class/species/label/categor/type/
  kind/品种/类别/分组/产地/批次 者，否则第一个 categorical；无则不分组。
- analyses：describe（全部数值列，有分组则 by）；有分组加 compare（首个数值列）；
  ≥2 个数值列加 correlation（前两列）。
- figures：有分组→compare boxplot；无分组→histogram 首个数值列。

用法：
  python plan_wizard.py --inspection /app/work/inspection.json --out /app/work/plan_draft.json
退出码：0=生成；2=侦察文件不可读或无可用数据列。
"""
import argparse
import json
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

GROUP_HINTS = re.compile(
    r"group|class|species|label|categor|type|kind|batch|品种|类别|分组|产地|批次|等级", re.I)


def pick_columns(col_types):
    """col_types: {name: {type,...}} → (numeric[], categorical[], group, notes)"""
    numeric = [c for c, v in col_types.items() if v.get("type") == "numeric"]
    categor = [c for c, v in col_types.items() if v.get("type") == "categorical"]
    text_cols = [c for c, v in col_types.items() if v.get("type") == "text"]
    group = None
    for c in categor:
        if GROUP_HINTS.search(c):
            group = c
            break
    if group is None and categor:
        group = categor[0]
    return numeric, categor, group, text_cols


def main():
    ap = argparse.ArgumentParser(description="从侦察结果生成 draft plan.json")
    ap.add_argument("--inspection", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--case", help="可选：/input/case.json，用于预填 case_id")
    args = ap.parse_args()

    try:
        with open(args.inspection, encoding="utf-8-sig") as f:
            insp = json.load(f)
    except Exception as e:
        print(f"[读取失败] {args.inspection}: {e}", file=sys.stderr)
        sys.exit(2)
    files = insp.get("files") or {}
    if not files:
        print("[生成失败] inspection.json 中没有数据文件", file=sys.stderr)
        sys.exit(2)

    case_id = "（待填：从 /input/case.json 抄）"
    if args.case and os.path.isfile(args.case):
        try:
            with open(args.case, encoding="utf-8-sig") as f:
                case_id = json.load(f).get("case_id") or case_id
        except Exception:
            pass

    inputs, primary_types, notes = [], None, []
    for fname, info in files.items():
        if info.get("kind") == "sqlite":
            tables = info.get("tables") or {}
            multi = len(tables) > 1
            for tname, tinfo in tables.items():
                stem = os.path.splitext(fname)[0]
                name = f"{stem}_{tname}" if multi else stem
                inputs.append({"path": info["path"], "kind": "sqlite",
                               "table": tname, "name": name})
                if primary_types is None:
                    primary_types = tinfo.get("columns") or {}
                    notes.append(f"主数据集取第一个输入 {name}（SQLite 表 {tname}）")
        else:
            name = os.path.splitext(fname)[0]
            inputs.append({"path": info["path"], "kind": "csv", "name": name})
            if primary_types is None:
                primary_types = info.get("columns") or {}
                notes.append(f"主数据集取第一个输入 {name}")

    numeric, categor, group, text_cols = pick_columns(primary_types or {})
    if not numeric and not group:
        print("[生成失败] 主数据集没有可用的数值或分类列", file=sys.stderr)
        sys.exit(2)
    primary_name = inputs[0]["name"]

    columns = {}
    for c in numeric:
        columns[c] = {"role": "numeric"}
    for c in categor:
        columns[c] = {"role": "group" if c == group else "categorical"}
    for c in text_cols:
        columns[c] = {"role": "ignore"}
        notes.append(f"列 `{c}` 为高基数文本，已标记 ignore；如需使用请改 role")

    analyses = []
    if numeric:
        desc = {"id": "desc1", "type": "describe", "dataset": primary_name,
                "columns": numeric}
        if group:
            desc["by"] = group
        analyses.append(desc)
        if group:
            analyses.append({"id": "cmp1", "type": "compare", "dataset": primary_name,
                             "response": numeric[0], "group": group, "posthoc": True})
        if len(numeric) >= 2:
            analyses.append({"id": "corr1", "type": "correlation",
                             "dataset": primary_name,
                             "x": numeric[0], "y": numeric[1]})
    figures = []
    if group and numeric:
        figures.append({"dataset": primary_name, "title": "（待填：图标题）",
                        "purpose": "compare", "chart": "boxplot",
                        "x": group, "y": numeric[0],
                        "error_bar": "se", "significance": "auto"})
    elif numeric:
        figures.append({"dataset": primary_name, "title": "（待填：图标题）",
                        "purpose": "distribution", "chart": "histogram",
                        "y": numeric[0]})

    notes += [
        "确认/填写：question（题目原文）、source_note（来源与变体，如 bezdek）、图标题",
        "确认/填写：各数值列 unit 与 valid_range（查数据字典；越界=置空不插补）",
        "确认：响应变量选择（草稿取第一个数值列 `{0}`）与分组列（`{1}`）".format(
            numeric[0] if numeric else "—", group or "—"),
        "确认：sentinels（题目/字典声明的额外哨兵值，草稿为空列表）",
        "确认：duplicate_policy（草稿 drop_exact；重复若是合法测量改 keep 并说明）",
        "如题目要求多图/指定图型，在 figures 列表增改；如无需某分析，整段删除即可",
    ]

    plan = {
        "case_id": case_id,
        "source_note": "（待填：数据来源与变体说明）",
        "question": "（待填：题目要求回答的研究问题原文）",
        "inputs": inputs,
        "columns": columns,
        "sentinels": [],
        "duplicate_policy": "drop_exact",
        "alpha": 0.05,
        "analyses": analyses,
        "figures": figures,
        "_review_notes": notes,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)

    print(f"draft={args.out}")
    print(f"inputs={len(inputs)} numeric={len(numeric)} group={group or '无'} "
          f"analyses={len(analyses)} figures={len(figures)}")
    print("审改清单：")
    for i, n in enumerate(notes, 1):
        print(f"  {i}. {n}")
    sys.exit(0)


if __name__ == "__main__":
    main()

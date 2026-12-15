#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""assemble_result.py — 把清洗产物组装为 /app/output/result.json。

- 自动镜像 /input/case.json 声明的 output_contract 全部字段（零模型开销、永不遗漏）；
- 可选 --contract-fill 提供语义层面的覆盖（模型判断的 uncertainty、回答等）；
- 把清洗产物复制进 /app/output 并记录相对路径；
- 汇总 run_manifest / field_issues / change_log 为结构化 change_records 与统计。
"""
import argparse
import collections
import json
import os
import shutil
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ARTIFACTS = ["cleaned.csv", "quality_report.md", "change_log.jsonl",
             "field_issues.json", "duplicates.json", "run_manifest.json", "ERROR.json",
             "cell_flags.csv", "units.json"]


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def mirror_contract(contract, fill):
    """contract 可为 dict（key->默认/说明）或 list（字段名）；填充 fill 后逐字段镜像。"""
    keys = contract.keys() if isinstance(contract, dict) else list(contract)
    out = {}
    for k in keys:
        if k in fill:
            out[k] = fill[k]
        elif isinstance(contract, dict):
            out[k] = contract.get(k)
        else:
            out[k] = None
    return out


def main():
    ap = argparse.ArgumentParser(description="组装 result.json 并整理交付物")
    ap.add_argument("--case", required=True, help="/input/case.json")
    ap.add_argument("--clean-dir", action="append", required=True,
                    help="clean_table.py 产物目录（可多个，多表各一）")
    ap.add_argument("--out", required=True, help="/app/output")
    ap.add_argument("--contract-fill", help="覆盖 output_contract 的 JSON 文件（可选）")
    ap.add_argument("--status", default="complete", choices=["complete", "partial", "failed"])
    ap.add_argument("--uncertainty", help="不确定性说明文本（可选）")
    args = ap.parse_args()

    case = load_json(args.case)
    case_id = case.get("case_id") or case.get("caseId") or "unknown"
    contract = case.get("output_contract") or {}
    fill = load_json(args.contract_fill) if args.contract_fill and os.path.isfile(args.contract_fill) else {}

    os.makedirs(args.out, exist_ok=True)
    artifacts = []
    manifests = []
    issues_all = {}
    change_summary = collections.Counter()
    status = args.status

    for d in args.clean_dir:
        for name in ARTIFACTS:
            src = os.path.join(d, name)
            if os.path.isfile(src):
                dst = os.path.join(args.out, name)
                if os.path.isfile(dst) and os.path.abspath(src) != os.path.abspath(dst):
                    with open(src, "rb") as a, open(dst, "rb") as b:
                        same = a.read() == b.read()
                    if not same:
                        base, ext = os.path.splitext(name)
                        dst = os.path.join(args.out, f"{base}_{os.path.basename(d)}{ext}")
                shutil.copyfile(src, dst)
                artifacts.append(os.path.basename(dst))
        mp = os.path.join(d, "run_manifest.json")
        if os.path.isfile(mp):
            manifests.append(load_json(mp))
        ip = os.path.join(d, "field_issues.json")
        if os.path.isfile(ip):
            issues_all.update(load_json(ip))
        clp = os.path.join(d, "change_log.jsonl")
        if os.path.isfile(clp):
            with open(clp, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        change_summary[json.loads(line)["action"]] += 1

    for m in manifests:
        if m.get("consistency_check") != "pass":
            status = "partial"
    if not manifests:
        status = "partial" if status != "failed" else status

    result = {
        "case_id": case_id,
        "status": status,
        "artifacts": artifacts,
        "cleaning_summary": {
            "tables": [{"file": m.get("input_file"), "rows_in": m.get("rows_in"),
                        "rows_out": m.get("rows_out"), "encoding": m.get("encoding"),
                        "duplicates_dropped": m.get("duplicates_dropped"),
                        "consistency_check": m.get("consistency_check")} for m in manifests],
            "change_records_by_action": dict(change_summary),
            "field_issues": issues_all,
        },
        "sources": fill.get("sources", {
            "case": args.case,
            "tables": [m.get("input_file") for m in manifests]}),
        "uncertainty": fill.get("uncertainty")
                       or fill.get("output_contract", {}).get("uncertainty")
                       or args.uncertainty or "",
        "change_records": {
            "full_log": [a for a in artifacts if a == "change_log.jsonl"],
            "note": "逐单元格修改见 change_log.jsonl：含行号、字段、动作、旧值、新值、规则与理由。"},
    }
    result["output_contract"] = mirror_contract(contract, fill.get("output_contract", {}))
    missing = [k for k, v in result["output_contract"].items() if v is None]
    if missing:
        result["uncertainty"] = (result["uncertainty"] +
                                 (" " if result["uncertainty"] else "") +
                                 f"以下 output_contract 字段无内容：{missing}（按 contract 原值/说明落盘）")

    out_path = os.path.join(args.out, "result.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"[{'OK' if status != 'failed' else 'FAIL'}] {out_path} status={status} "
          f"contract_fields={len(result['output_contract'])} artifacts={len(artifacts)}")
    sys.exit(0)


if __name__ == "__main__":
    main()

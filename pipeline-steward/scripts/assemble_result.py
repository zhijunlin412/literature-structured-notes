#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""assemble_result.py — 把管道各阶段产物组装为 /app/output/result.json。

- 自动镜像 /input/case.json 声明的 output_contract 全部字段（零模型开销、永不遗漏）；
- 可选 --contract-fill 提供语义层面的覆盖（模型判断的回答、不确定性等）；
- 把 ingest/analysis/figure*/report 各阶段产物复制进 /app/output 并记录相对路径；
- 汇总 pipeline_manifest / run_manifest / data_audit / self_check 为结构化摘要；
- 任一阶段自检 FAIL 或退出码非 0 时 status 自动降级为 partial。
"""
import argparse
import json
import os
import shutil
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ARTIFACTS = ["data_audit.json", "descriptive.json", "inference.json",
             "report.md", "figure_spec.json", "caption.md",
             "quality_check.json", "run_manifest.json", "self_check.json",
             "plan.json", "plot_figure.py", "field_mapping.json",
             "counterfactual.json",
             "pipeline_manifest.json", "report_self_check.json"]
ARTIFACT_PREFIX = ["cleaned_", "figure."]


def load_json(path):
    with open(path, encoding="utf-8-sig") as f:  # utf-8-sig：容忍 BOM
        return json.load(f)


def mirror_contract(contract, fill):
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


def copy_tree(src_dir, out_dir, artifacts, prefix):
    for name in sorted(os.listdir(src_dir)):
        src = os.path.join(src_dir, name)
        if os.path.isdir(src):
            if name == "charts":
                dst_dir = os.path.join(out_dir, "charts")
                os.makedirs(dst_dir, exist_ok=True)
                for fn in sorted(os.listdir(src)):
                    shutil.copyfile(os.path.join(src, fn), os.path.join(dst_dir, fn))
                    artifacts.append(os.path.join(prefix, "charts", fn))
            continue
        if name in ARTIFACTS or any(name.startswith(p) for p in ARTIFACT_PREFIX):
            dst = os.path.join(out_dir, name)
            if os.path.isfile(dst) and os.path.abspath(src) != os.path.abspath(dst):
                with open(src, "rb") as a, open(dst, "rb") as b:
                    same = a.read() == b.read()
                if not same:
                    base, ext = os.path.splitext(name)
                    dst = os.path.join(out_dir, f"{base}_{os.path.basename(src_dir)}{ext}")
            if os.path.abspath(src) != os.path.abspath(dst):
                shutil.copyfile(src, dst)
            artifacts.append(os.path.join(prefix, os.path.basename(dst)))


def main():
    ap = argparse.ArgumentParser(description="组装 result.json 并整理交付物")
    ap.add_argument("--case", required=True, help="/input/case.json")
    ap.add_argument("--analysis-dir", action="append", default=[],
                    help="analyze.py / viz_run.py / ingest_align.py 产物目录（可多个）")
    ap.add_argument("--report-dir", help="report_gen.py 产物目录（最终报告）")
    ap.add_argument("--pipeline-manifest", help="pipeline_manifest.json 路径（可选）")
    ap.add_argument("--plan", help="本次运行的 plan.json（复制进交付，可选）")
    ap.add_argument("--out", required=True, help="/app/output")
    ap.add_argument("--contract-fill", help="覆盖 output_contract 的 JSON 文件（可选）")
    ap.add_argument("--status", default="complete",
                    choices=["complete", "partial", "failed"])
    ap.add_argument("--uncertainty", help="不确定性说明文本（可选）")
    args = ap.parse_args()

    case = load_json(args.case)
    case_id = case.get("case_id") or case.get("caseId") or "unknown"
    contract = case.get("output_contract") or {}
    fill = (load_json(args.contract_fill)
            if args.contract_fill and os.path.isfile(args.contract_fill) else {})

    os.makedirs(args.out, exist_ok=True)
    artifacts, manifests, audits, selfchecks = [], [], [], []
    status = args.status

    # 最终报告先复制（占住 report.md 名字；各阶段自带的叙述报告按目录名后缀区分）
    if args.report_dir and os.path.isdir(args.report_dir):
        copy_tree(args.report_dir, args.out, artifacts, os.path.basename(args.report_dir.rstrip("/\\")))

    for d in args.analysis_dir:
        prefix = os.path.basename(d.rstrip("/\\"))
        copy_tree(d, args.out, artifacts, prefix)
        for fn, acc in (("run_manifest.json", manifests),
                        ("data_audit.json", audits),
                        ("self_check.json", selfchecks)):
            p = os.path.join(d, fn)
            if os.path.isfile(p):
                acc.append(load_json(p))

    if args.report_dir:
        p = os.path.join(args.report_dir, "report_self_check.json")
        if os.path.isfile(p):
            selfchecks.append(load_json(p))

    pipe = None
    if args.pipeline_manifest and os.path.isfile(args.pipeline_manifest):
        pipe = load_json(args.pipeline_manifest)
        dst = os.path.join(args.out, "pipeline_manifest.json")
        if not os.path.isfile(dst):
            shutil.copyfile(args.pipeline_manifest, dst)
        if "pipeline_manifest.json" not in artifacts:
            artifacts.append("pipeline_manifest.json")

    if args.plan and os.path.isfile(args.plan):
        shutil.copyfile(args.plan, os.path.join(args.out, "plan.json"))
        artifacts.append("plan.json")

    for chk in selfchecks:
        if chk.get("overall") != "PASS":
            status = "partial"
    if pipe:
        for s in pipe.get("stages", []):
            if s.get("exit_code") not in (None, 0):
                status = "partial"
    if not manifests:
        status = "partial" if status != "failed" else status

    result = {
        "case_id": case_id,
        "status": status,
        "artifacts": artifacts,
        "analysis_summary": {
            "datasets": [{"name": m.get("inputs", [{}])[0].get("name")
                          if m.get("inputs") else None,
                          "tool_version": m.get("version"),
                          "alpha": m.get("alpha"),
                          "duplicate_policy": m.get("duplicate_policy"),
                          "charts": m.get("charts")} for m in manifests],
            "rows": {name: {"n_raw": a.get("n_raw"),
                            "n_duplicates_dropped": a.get("n_duplicates_dropped"),
                            "n_analysis": a.get("n_analysis")}
                     for a in audits for name, a in a.items()} if audits else {},
            "self_check": [c.get("overall") for c in selfchecks],
        },
        "sources": fill.get("sources", {
            "case": args.case,
            "inputs": [i.get("path") for m in manifests for i in m.get("inputs", [])]}),
        "uncertainty": (fill.get("uncertainty")
                        or fill.get("output_contract", {}).get("uncertainty")
                        or args.uncertainty or ""),
        "change_records": {
            "audit_files": [a for a in artifacts if a.endswith("data_audit.json")],
            "note": "缺失/无效/越界/去重/乱码修复的完整留痕见 data_audit.json 与 run_manifest.json。"},
    }
    if pipe:
        result["pipeline"] = {
            "stages": [{"name": s.get("name"), "status": s.get("status"),
                        "exit_code": s.get("exit_code"),
                        "duration_s": s.get("duration_s"),
                        "reason": s.get("reason")} for s in pipe.get("stages", [])],
            "overall_exit": pipe.get("overall_exit"),
            "elapsed_s": pipe.get("elapsed_s"),
            "bom_normalized": pipe.get("bom_normalized"),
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

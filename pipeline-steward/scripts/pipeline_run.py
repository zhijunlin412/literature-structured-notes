#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pipeline_run.py — 多步骤分析编排器（pipeline-steward 的主脚本）。

一次调用按序执行四个阶段，每阶段独立子进程、独立退出码、独立产物目录：
  ingest  ingest_align.py   导入与字段对齐（只读画像，field_mapping.json）
  stats   analyze.py        清洗审计 + 描述/推断统计（data_audit/descriptive/inference）
  viz     viz_run.py        图表选型与渲染（plan.figures 列表自动拆分为 figure1..N）
  report  report_gen.py     报告生成与数字回填（正文数字全部来自阶段 JSON）

编排纪律：
- 某阶段失败不阻断后续阶段（各阶段只依赖 plan 与原始输入，互不依赖产物），
  失败信息完整记入 pipeline_manifest.json 并在 stdout 汇总，便于定位修复。
- plan 带 BOM 时自动生成无 BOM 规范化副本喂给下游并留痕（bom_normalized）。
- 退出码：0=全部执行阶段自检 PASS；2=任一阶段 plan/用法错误（修 plan 后整体重跑，
  幂等）；3=任一阶段自检 FAIL 或子进程崩溃；产物无论成败全部保留。
"""
import argparse
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import table_io as tio  # noqa: E402  （sha256_file）

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

VERSION = "1.0.0"
SCRIPTS = {
    "ingest": "ingest_align.py",
    "stats": "analyze.py",
    "viz": "viz_run.py",
    "counterfactual": "naive_counterfactual.py",
    "report": "report_gen.py",
    "assemble": "assemble_result.py",
}
STATUS_BY_EXIT = {0: "ok", 2: "plan_error", 3: "selfcheck_fail"}


def run_stage(name, script, cmd_args, timeout):
    t0 = time.time()
    cmd = [sys.executable, script] + cmd_args
    rec = {"name": name, "script": os.path.basename(script),
           "cmd": " ".join(cmd), "exit_code": None, "duration_s": None}
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        rec["exit_code"] = p.returncode
        rec["stdout_tail"] = (p.stdout or "")[-2000:]
        rec["stderr_tail"] = (p.stderr or "")[-2000:]
    except subprocess.TimeoutExpired:
        rec["exit_code"] = 1
        rec["stderr_tail"] = f"TimeoutExpired: 超过 {timeout}s 未完成"
    except Exception as e:
        rec["exit_code"] = 1
        rec["stderr_tail"] = f"{type(e).__name__}: {e}"
    rec["duration_s"] = round(time.time() - t0, 3)
    rec["status"] = STATUS_BY_EXIT.get(rec["exit_code"],
                                       "ok" if rec["exit_code"] == 0 else "crash")
    return rec


def main():
    ap = argparse.ArgumentParser(description="pipeline-steward 编排器：ingest→stats→viz→report")
    ap.add_argument("--plan", required=True, help="统一 plan.json（inputs/columns/analyses/figure(s)）")
    ap.add_argument("--work", required=True, help="工作目录（各阶段子目录在此创建）")
    ap.add_argument("--skip-ingest", action="store_true")
    ap.add_argument("--skip-stats", action="store_true")
    ap.add_argument("--skip-viz", action="store_true")
    ap.add_argument("--skip-counterfactual", action="store_true")
    ap.add_argument("--skip-report", action="store_true")
    ap.add_argument("--case", help="可选：/input/case.json；提供时在 stats 完成后"
                                 "立即向 --output-dir 落盘一份保底 result.json")
    ap.add_argument("--output-dir", help="可选：/app/output；与 --case 配合启用保底交付")
    ap.add_argument("--timeout", type=int, default=240, help="单阶段超时秒数（默认 240）")
    args = ap.parse_args()

    t_start = time.time()
    plan_path = os.path.abspath(args.plan)
    work = os.path.abspath(args.work)
    os.makedirs(work, exist_ok=True)
    script_dir = os.path.dirname(os.path.abspath(__file__))

    # ---- plan 读取与 BOM 规范化（analyze 历史要求无 BOM；统一留痕）
    try:
        with open(plan_path, "rb") as f:
            raw = f.read()
        plan = json.loads(raw.decode("utf-8-sig"))
    except Exception as e:
        print(f"[plan 校验失败] 无法解析 {plan_path}：{e}", file=sys.stderr)
        sys.exit(2)
    bom_normalized = raw.startswith(b"\xef\xbb\xbf")
    norm_plan = os.path.join(work, "plan_normalized.json")
    with open(norm_plan, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)

    if not plan.get("inputs"):
        print("[plan 校验失败] plan.inputs 为空", file=sys.stderr)
        sys.exit(2)

    stages = []

    # ---- 阶段 1：ingest（字段对齐，只读）
    if not args.skip_ingest:
        out_dir = os.path.join(work, "ingest")
        rec = run_stage("ingest", os.path.join(script_dir, SCRIPTS["ingest"]),
                        ["--plan", plan_path, "--out", out_dir], args.timeout)
        rec["out_dir"] = out_dir
        stages.append(rec)
        print(f"[ingest] exit={rec['exit_code']} ({rec['duration_s']}s)")

    # ---- 阶段 2：stats（清洗审计 + 统计；无 analyses 段则跳过并留痕）
    analysis_dir = os.path.join(work, "analysis")
    if args.skip_stats:
        stages.append({"name": "stats", "status": "skipped", "reason": "--skip-stats"})
    elif not plan.get("analyses"):
        stages.append({"name": "stats", "status": "skipped",
                       "reason": "plan 无 analyses 段"})
    else:
        rec = run_stage("stats", os.path.join(script_dir, SCRIPTS["stats"]),
                        ["--plan", norm_plan, "--out", analysis_dir], args.timeout)
        rec["out_dir"] = analysis_dir
        stages.append(rec)
        print(f"[stats] exit={rec['exit_code']} ({rec['duration_s']}s)")

    # ---- 保底交付（floor）：stats 完成后立即落盘一份合法 result.json，
    # 后续阶段再覆盖改进；运行中途失败也已有可评分交付物。
    stats_exit = next((s.get("exit_code") for s in stages if s.get("name") == "stats"),
                      None)
    if args.case and args.output_dir and stats_exit in (0, 3):
        floor_cmd = ["--case", args.case, "--out", args.output_dir,
                     "--status", "partial",
                     "--analysis-dir", analysis_dir]
        ingest_dir = os.path.join(work, "ingest")
        if any(s.get("name") == "ingest" and s.get("exit_code") == 0 for s in stages):
            floor_cmd += ["--analysis-dir", ingest_dir]
        if os.path.isfile(plan_path):
            floor_cmd += ["--plan", plan_path]
        rec = run_stage("floor_assemble",
                        os.path.join(script_dir, SCRIPTS["assemble"]),
                        floor_cmd, args.timeout)
        rec["informational"] = True  # 保底网，不影响 overall_exit
        stages.append(rec)
        print(f"[floor_assemble] exit={rec['exit_code']} ({rec['duration_s']}s)")

    # ---- 阶段 3：viz（figure / figures 列表，逐图拆分子 plan）
    figs = plan.get("figures")
    if figs is None:
        figs = [plan["figure"]] if plan.get("figure") else []
    figure_dirs = []
    if args.skip_viz:
        stages.append({"name": "viz", "status": "skipped", "reason": "--skip-viz"})
    elif not figs:
        stages.append({"name": "viz", "status": "skipped",
                       "reason": "plan 无 figure/figures 段"})
    else:
        for i, fig in enumerate(figs, 1):
            sub = {k: v for k, v in plan.items() if k not in ("figure", "figures")}
            sub["figure"] = fig
            sub_plan = os.path.join(work, f"plan_fig{i}.json")
            with open(sub_plan, "w", encoding="utf-8") as f:
                json.dump(sub, f, ensure_ascii=False, indent=2)
            out_dir = os.path.join(work, f"figure{i}")
            rec = run_stage(f"viz{i}", os.path.join(script_dir, SCRIPTS["viz"]),
                            ["--plan", sub_plan, "--out", out_dir], args.timeout)
            rec["out_dir"] = out_dir
            stages.append(rec)
            figure_dirs.append(out_dir)
            print(f"[viz{i}] exit={rec['exit_code']} ({rec['duration_s']}s)")

    # ---- 阶段 3.5：counterfactual（三口径反事实对照，运行内嵌增益证据）
    cf_dir = os.path.join(work, "counterfactual")
    if args.skip_counterfactual:
        stages.append({"name": "counterfactual", "status": "skipped",
                       "reason": "--skip-counterfactual"})
    elif not plan.get("analyses"):
        stages.append({"name": "counterfactual", "status": "skipped",
                       "reason": "plan 无 analyses 段"})
    elif stats_exit not in (0, 3):
        stages.append({"name": "counterfactual", "status": "skipped",
                       "reason": "stats 未产出主口径结果"})
    else:
        rec = run_stage("counterfactual",
                        os.path.join(script_dir, SCRIPTS["counterfactual"]),
                        ["--plan", norm_plan, "--out", cf_dir,
                         "--analysis-dir", analysis_dir], args.timeout)
        rec["out_dir"] = cf_dir
        stages.append(rec)
        print(f"[counterfactual] exit={rec['exit_code']} ({rec['duration_s']}s)")

    # ---- 阶段 4：report（数字回填汇总；任一上游产物存在即可运行）
    report_dir = os.path.join(work, "report")
    ran_analysis = any(s.get("name") == "stats" and s.get("exit_code") in (0, 3)
                       for s in stages)
    ok_fig_dirs = [s["out_dir"] for s in stages
                   if s.get("name", "").startswith("viz") and s.get("exit_code") in (0, 3)]
    ran_ingest = any(s.get("name") == "ingest" and s.get("exit_code") in (0, 3)
                     for s in stages)
    if args.skip_report:
        stages.append({"name": "report", "status": "skipped", "reason": "--skip-report"})
    elif not (ran_analysis or ok_fig_dirs or ran_ingest):
        stages.append({"name": "report", "status": "skipped",
                       "reason": "上游无任何可用产物"})
        print("[report] skipped: 上游无产物")
    else:
        cmd = ["--plan", plan_path, "--out", report_dir]
        if ran_analysis:
            cmd += ["--analysis-dir", analysis_dir]
        for d in ok_fig_dirs:
            cmd += ["--figure-dir", d]
        if ran_ingest:
            cmd += ["--ingest-dir", os.path.join(work, "ingest")]
        if any(s.get("name") == "counterfactual" and s.get("exit_code") == 0
               for s in stages):
            cmd += ["--counterfactual-dir", cf_dir]
        rec = run_stage("report", os.path.join(script_dir, SCRIPTS["report"]),
                        cmd, args.timeout)
        rec["out_dir"] = report_dir
        stages.append(rec)
        print(f"[report] exit={rec['exit_code']} ({rec['duration_s']}s)")

    # ---- 汇总（保底交付等 informational 阶段不影响 overall_exit）
    executed = [s for s in stages
                if s.get("exit_code") is not None and not s.get("informational")]
    has_plan_error = any(s["exit_code"] == 2 for s in executed)
    has_fail = any(s["exit_code"] not in (0, 2) for s in executed)
    overall_exit = 2 if has_plan_error else (3 if has_fail else 0)

    manifest = {
        "tool": "pipeline-steward pipeline_run.py", "version": VERSION,
        "ts_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "plan_path": plan_path, "plan_sha256": tio.sha256_file(plan_path),
        "bom_normalized": bom_normalized,
        "work_dir": work, "timeout_per_stage_s": args.timeout,
        "stages": stages,
        "overall_exit": overall_exit,
        "elapsed_s": round(time.time() - t_start, 3),
        "notes": ["各阶段独立子进程执行，失败不互相阻断；产物目录按阶段固定命名 "
                  "ingest/analysis/figure1..N/report，幂等可重跑"],
    }
    mpath = os.path.join(work, "pipeline_manifest.json")
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    print(f"pipeline_manifest={mpath}")
    for s in stages:
        if s.get("exit_code") not in (None, 0):
            tail = (s.get("stderr_tail") or s.get("stdout_tail") or "").strip().splitlines()
            hint = tail[-1] if tail else ""
            print(f"[{s['name']}] {s.get('status')} exit={s.get('exit_code')}: {hint}",
                  file=sys.stderr)
    print(f"overall_exit={overall_exit} elapsed={manifest['elapsed_s']}s")
    sys.exit(overall_exit)


if __name__ == "__main__":
    main()

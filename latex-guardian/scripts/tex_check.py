#!/usr/bin/env python3
# tex_check.py — 交付门禁与 result.json 写出（确定性脚本，纯标准库）
#
# 门禁项：
#   0) 静态诊断干净（tex_lint 报告无 error；无编译器环境下它是主证据）；
#   1) 编译状态三态：clean（报告无错且有 PDF）/ failed / unavailable
#      （本环境无编译器——不假装验证过，如实标注）；
#   2) 无 "??" 风险：有 PDF 用 pdftotext 真实抽取；无 PDF 用静态引用/文献键
#      闭合结果替代（等价证据）；
#   3) 模板必填项非空：\\title、\\author（可用 --require 追加）；
#   4) 交付物是可继续编辑的 .tex 源码（含完整 document 环境），不接受只交 PDF。
# 状态语义：failed=静态或编译有错；complete=静态干净+编译干净+各门禁过；
# partial=其余（典型：静态全过但编译未验证），限制如实写入 limitations。
# 写 result.json：case_id、status（complete/partial/failed）、deliverables、
# stats、uncertainty、change_records（由 --changes 传入的修改记录）。
# 退出码：0 complete；1 partial/failed；2 输入致命问题。
import argparse, json, os, re, shutil, subprocess, sys


def load_json(path, label):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError) as e:
        print("FATAL: 无法读取 %s: %s" % (label, e))
        sys.exit(2)


def contract_fields(case):
    """从 case.json 提取输出契约字段名；无声明时用任务默认三键。"""
    contract = (case.get("output_contract") or case.get("output_fields")
                or case.get("outputs") or [])
    if isinstance(contract, dict):
        fields = list(contract.keys())
    elif isinstance(contract, list):
        fields = [f.get("name") if isinstance(f, dict) else str(f)
                  for f in contract]
    else:
        fields = []
    return fields or ["目标产物", "事实与来源映射", "版本与边界"]


def pdf_text_has_qq(pdf_path):
    pdftotext = shutil.which("pdftotext")
    if not pdftotext or not os.path.isfile(pdf_path):
        return None  # 无法检查
    try:
        r = subprocess.run([pdftotext, pdf_path, "-"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           timeout=60)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return "??" in (r.stdout or "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--main", required=True)
    ap.add_argument("--lint", default=None,
                    help="tex_lint 的静态诊断 json（强烈建议提供；无编译器"
                         "环境下它是主证据）")
    ap.add_argument("--report", default=None,
                    help="tex_build 的报告 json（无编译器环境可缺省，"
                         "编译门禁按 unavailable 处理）")
    ap.add_argument("--build-dir", default="build")
    ap.add_argument("--case", default=None)
    ap.add_argument("--contract-fill", default=None,
                    help="Agent 填写的契约字段值 json（字段名→内容/路径）")
    ap.add_argument("--changes", default=None,
                    help="修改记录 json（Agent 写：[{file, before, after, reason}]）")
    ap.add_argument("--require", default="title,author",
                    help="模板必填项（逗号分隔的命令名，不含反斜杠）")
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()

    root = os.path.abspath(args.project)
    report = load_json(args.report, "编译报告") if args.report else None
    lint = load_json(args.lint, "静态诊断报告") if args.lint else None
    case_id = "unknown"
    case = {}
    if args.case:
        case = load_json(args.case, "case.json")
        case_id = case.get("case_id") or case.get("id") or "unknown"
    changes = []
    if args.changes:
        changes = load_json(args.changes, "修改记录")

    gates, problems = {}, []

    # 门禁 0：静态诊断干净（提供 lint 报告时；编译未验证环境下它是主证据）
    if lint is not None:
        g0 = not lint.get("errors")
        gates["lint_clean"] = g0
        if not g0:
            problems.append("静态诊断仍有 %d 个错误（缺文件/引用不闭合/宏包"
                            "缺失/环境不配平等），详见 lint 报告"
                            % len(lint.get("errors", [])))
    else:
        gates["lint_clean"] = None
        problems.append("note: 未提供静态诊断报告（tex_lint），引用闭合等"
                        "核验仅依赖编译日志")

    # 门禁 1：编译状态三态——clean / failed / unavailable
    if report is None:
        compile_state = "unavailable"
    elif report.get("pdf") is not None and not report.get("errors"):
        compile_state = "clean"
    else:
        compile_state = "failed"
    gates["compile"] = compile_state
    if compile_state == "failed":
        problems.append("编译报告仍有 %d 个错误、%d 个未解析引用、%d 个未解析文献"
                        % (len(report.get("errors", [])),
                           len(report.get("undefined_refs", [])),
                           len(report.get("undefined_citations", []))))
    elif compile_state == "unavailable":
        problems.append("note: 本环境无可用编译器（本地未找到、远程服务不可达"
                        "或未运行 tex_build），编译未验证——以静态诊断为据，"
                        "交付中如实标注")

    # 门禁 2：无 "??" 风险——有 PDF 用 pdftotext 真实抽取；无 PDF 时用静态
    # 诊断的引用/文献键闭合结果替代（等价证据：未闭合必然产生 ??）
    pdf_path = None
    if report and report.get("pdf"):
        cand = os.path.join(root, args.build_dir,
                            os.path.basename(report["pdf"]["file"]))
        pdf_path = cand if os.path.isfile(cand) else None
    qq = pdf_text_has_qq(pdf_path) if pdf_path else None
    if qq is None and lint is not None:
        qq_static = (not lint.get("undefined_refs")
                     and not lint.get("undefined_citations"))
        gates["no_qq_in_pdf"] = qq_static
        if qq_static:
            problems.append("note: 无 PDF 可抽取，'??' 风险以静态引用/文献键"
                            "闭合核验为准（通过）")
        else:
            problems.append("静态核验发现未解析引用/文献键，PDF 将出现 '??'")
    else:
        gates["no_qq_in_pdf"] = (qq is False)
        if qq is True:
            problems.append("PDF 正文中检出 '??'（未解析的引用/文献标记）")
        elif qq is None:
            problems.append("note: 未检查 '??'（pdftotext、PDF 与静态诊断均"
                            "不可用），以编译日志判定为准")

    # 门禁 3：模板必填项
    main_path = os.path.join(root, args.main)
    try:
        src = open(main_path, encoding="utf-8").read()
    except OSError as e:
        print("FATAL: 主文件不可读: %s" % e)
        sys.exit(2)
    missing_keys = []
    for key in [k.strip() for k in args.require.split(",") if k.strip()]:
        m = re.search(r'\\%s\{(.*?)\}' % re.escape(key), src, re.S)
        if not m or not m.group(1).strip():
            missing_keys.append(key)
    gates["required_fields"] = not missing_keys
    if missing_keys:
        problems.append("模板必填项为空或缺失: %s"
                        % ", ".join("\\" + k for k in missing_keys))

    # 门禁 4：交付物为可编辑源码
    g4 = ("\\begin{document}" in src and "\\end{document}" in src)
    gates["editable_source"] = g4
    if not g4:
        problems.append("主文件缺少完整 document 环境（交付物必须是可编译的 "
                        ".tex 源码，不能只交 PDF/截图）")

    # 状态语义（诚实）：
    #   failed   —— 静态诊断或编译仍有错误；
    #   complete —— 静态干净 + 编译干净 + 无 ?? + 必填项齐 + 可编辑源码；
    #   partial  —— 其余情形（典型：静态全过但本环境编译未验证，问题与限制
    #               在 problems/limitations 中写明）。
    lint_bad = (gates["lint_clean"] is False)
    if lint_bad or compile_state == "failed":
        status = "failed"
    elif compile_state == "clean" and gates["no_qq_in_pdf"] \
            and gates["required_fields"] and gates["editable_source"]:
        status = "complete"
    else:
        status = "partial"
    os.makedirs(args.outdir, exist_ok=True)
    report_abs = os.path.abspath(args.report) if args.report else None
    result = {
        "case_id": case_id,
        "status": status,
        "gates": gates,
        "deliverables": {
            "source": main_path,
            "pdf": pdf_path,
            "lint_report": os.path.abspath(args.lint) if args.lint else None,
            "build_report": report_abs,
            "manifest": (os.path.join(os.path.dirname(report_abs),
                                      "manifest.json")
                         if report_abs else None)},
        "stats": {
            "lint_errors": len((lint or {}).get("errors", [])),
            "lint_warnings": len((lint or {}).get("warnings", [])),
            "passes": len((report or {}).get("passes", [])),
            "converged": (report or {}).get("converged"),
            "compile_state": compile_state,
            "errors": len((report or {}).get("errors", [])),
            "warnings": len((report or {}).get("warnings", [])),
            "undefined_refs": len((report or lint or {}).get(
                "undefined_refs", [])),
            "undefined_citations": len((report or lint or {}).get(
                "undefined_citations", [])),
            "pages": ((report or {}).get("pdf") or {}).get("pages")},
        "sources": [args.main],
        "uncertainty": {"problems": problems,
                        "qq_check": ("pass" if qq is False else
                                     "fail" if qq else "skipped")},
        "change_records": changes,
        "limitations": (
            "本环境编译未验证：结论以静态诊断（引用/文献键闭合、宏包缺失、"
            "环境配平、缺文件、必填项）为据；在有 TeX 的环境重跑 tex_build + "
            "tex_check 即可升级为编译级验证。"
            if compile_state == "unavailable" else
            "仅保证在清单记录的引擎/宏包版本下构建通过；更换发行版或模板"
            "版本需重新验证。")}
    # 输出契约镜像：脚本自动填真实内容（成稿源码/留痕映射/版本边界），
    # Agent 的 --contract-fill 可逐字段覆盖；缺失字段显式标注 contract.missing
    fields = contract_fields(case)
    fill = {}
    if args.contract_fill:
        fill = load_json(args.contract_fill, "contract_fill.json")
        if not isinstance(fill, dict):
            fill = {}
    src_preview = src if len(src) <= 20000 else src[:20000] + "\n% …（截断）"
    target_text = (
        "LaTeX 工程交付（主文件 %s，status=%s）：\n"
        "- 可编辑源码: %s\n" % (os.path.basename(main_path), status, main_path)
        + ("- 编译产物: %s\n" % pdf_path if pdf_path
           else "- 本环境未编译（无 PDF，不假装编译成功）\n")
        + "- 静态/编译诊断见 deliverables 字段\n\n===== 主文件源码 =====\n"
        + src_preview)
    map_text = (
        "## 修改留痕（changes）\n"
        + ("\n".join(("- %s: %s" % (c.get("file", "?"), c.get("reason", "")))
                     if isinstance(c, dict) else ("- %s" % c)
                     for c in changes) if changes else "（无显式修改记录）")
        + "\n\n## 诊断映射\n静态诊断: error %d / warning %d；编译状态: %s"
          % (len((lint or {}).get("errors", [])),
             len((lint or {}).get("warnings", [])), compile_state)
        + (("；问题: " + "；".join(problems)) if problems else ""))
    version_text = (
        "status: %s\n门禁: %s\nlimitations: %s"
        % (status, ", ".join("%s=%s" % (k, v) for k, v in gates.items()),
           result["limitations"]))
    auto = {"目标产物": target_text, "事实与来源映射": map_text,
            "版本与边界": version_text}
    missing = []
    auto_filled = []
    for f in fields:
        if f in fill:
            result[f] = fill[f]
        elif f in auto:
            result[f] = auto[f]
            auto_filled.append(f)
        elif re.search(r"产物|成稿|工程|deliverable|manuscript|project", f, re.I):
            result[f] = target_text
            auto_filled.append(f)
        elif re.search(r"映射|来源|证据|留痕|map|evidence|source", f, re.I):
            result[f] = map_text
            auto_filled.append(f)
        elif re.search(r"边界|版本|说明|boundary|version|note|limit", f, re.I):
            result[f] = version_text
            auto_filled.append(f)
        else:
            missing.append(f)
    result["contract"] = {"fields": fields, "auto_filled": auto_filled,
                          "missing": missing}
    if missing:
        print("WARNING: 契约字段未能自动填写（已标注 contract.missing）: %s"
              % ", ".join(missing))
    out = os.path.join(args.outdir, "result.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print("gates: %s" % json.dumps(gates, ensure_ascii=False))
    print("status=%s -> %s" % (status, out))
    for p in problems:
        print(("PROBLEM: " if not p.startswith("note:") else "NOTE: ") + p)
    sys.exit(0 if status == "complete" else 1)


if __name__ == "__main__":
    main()

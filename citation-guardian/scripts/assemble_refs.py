# -*- coding: utf-8 -*-
"""assemble_refs.py — 组装引用管理交付物（GB/T 7714 列表 + result.json + 报告）。

模型不做格式化算术：条目字段由 Agent 结构化，格式化与校验由脚本完成。

用法:
  python assemble_refs.py --case /input/case.json --case-id demo \
      --synced work/sync/entries_synced.json --change-log work/sync/change_log.json \
      --manuscript work/sync/manuscript_updated.md \
      --check work/check_report.json \
      --claim-map work/claim_map.json       # 可选：论断-引用匹配记录
      --styles assets/citation_styles.json --out /app/output
"""
import argparse, json, os, sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

def load_json_or_fatal(path, label):
    """读取 JSON 文件；任何读取/解析失败都 FATAL exit 2，绝不抛 traceback。"""
    try:
        with open(path, encoding="utf-8-sig") as f:
            raw = f.read()
    except OSError as ex:
        print(f"FATAL: 无法读取{label} {path}: {ex}")
        sys.exit(2)
    if not raw.strip():
        print(f"FATAL: {label}为空文件: {path}")
        sys.exit(2)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as ex:
        print(f"FATAL: {label}不是合法 JSON: {path}: {ex}")
        sys.exit(2)

def contract_fields(contract):
    """契约声明 → 字段名列表；容忍 dict / 字符串列表 / 缺 name 的对象列表 / None 项。"""
    if isinstance(contract, dict):
        return list(contract.keys())
    fields = []
    if isinstance(contract, list):
        for f in contract:
            v = (f.get("name") or f) if isinstance(f, dict) else f
            if v is None:
                continue
            fields.append(str(v))
    return fields

def fmt_authors(authors, lang="en"):
    """GB/T 7714: 姓 + 名缩写（大写字母，空格分隔）；3 名以上取前 3 + ', et al.'。"""
    import re
    if not authors:
        return ""
    out = []
    for a in authors[:3]:
        if "," in a:
            last, first = a.split(",", 1)
            inits = " ".join(re.findall(r"[A-Z]", first))
            out.append(f"{last.strip()} {inits}".strip())
        else:
            out.append(a.strip())
    suffix = ", et al." if len(authors) > 3 else ""
    return ", ".join(out) + suffix

def format_entry(e, styles):
    t = e.get("type", "journal")
    tmpl = styles["styles"]["gbt7714"]["types"].get(t,
            styles["styles"]["gbt7714"]["types"]["journal"])["template"]
    s = tmpl
    s = s.replace("{authors}", fmt_authors(e.get("authors", [])))
    for k in ("title", "journal", "year", "volume", "issue", "pages",
              "proceedings", "place", "publisher", "institution", "url",
              "accessed", "doi"):
        s = s.replace("{%s}" % k, str(e.get(k) or ""))
    # 卷(期)
    if "{, volume(issue)}" in s:
        vi = ""
        if e.get("volume"):
            vi = ", " + str(e["volume"]) + ("(%s)" % e["issue"] if e.get("issue") else "")
        s = s.replace("{, volume(issue)}", vi)
    if "{: pages}" in s:
        s = s.replace("{: pages}", (": " + str(e["pages"])) if e.get("pages") else "")
    if "{. DOI: doi}" in s:
        s = s.replace("{. DOI: doi}", (". DOI: " + str(e["doi"])) if e.get("doi") else "")
    import re
    s = re.sub(r"\{[^}]*\}", "", s)          # 清掉未填的可选占位
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s+([.,;:])", r"\1", s)
    s = re.sub(r"\.{2,}", ".", s)   # et al. + 模板句点的重复
    if not s.endswith("."):
        s += "."
    return s

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case")
    ap.add_argument("--case-id", default="unknown-case")
    ap.add_argument("--synced", required=True)
    ap.add_argument("--change-log", required=True)
    ap.add_argument("--manuscript", required=True)
    ap.add_argument("--check", required=True)
    ap.add_argument("--claim-map")
    ap.add_argument("--styles", required=True)
    ap.add_argument("--contract-fill", default=None,
                    help="Agent 填写的契约字段值 json（字段名→内容/路径）")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    os.makedirs(a.out, exist_ok=True)
    case_id = a.case_id
    case = {}
    if a.case and os.path.exists(a.case):
        case = load_json_or_fatal(a.case, "case.json")
        if not isinstance(case, dict):
            case = {}
        case_id = case.get("case_id", case_id)

    synced = load_json_or_fatal(a.synced, "entries_synced.json")
    if isinstance(synced, list):
        print("FATAL: entries_synced.json 应为 {\"entries\": [...]} 对象，收到的是裸数组；"
              "请使用 sync_refs.py 的输出:", a.synced)
        sys.exit(2)
    if not isinstance(synced, dict):
        print("FATAL: entries_synced.json 应为 JSON 对象（含 entries 数组）:", a.synced)
        sys.exit(2)
    entries, uncited = synced.get("entries") or [], synced.get("uncited_entries") or []
    log = load_json_or_fatal(a.change_log, "change_log.json")
    if not isinstance(log, dict):
        log = {}
    check = load_json_or_fatal(a.check, "校验报告")
    if not isinstance(check, dict):
        check = {}
    styles = load_json_or_fatal(a.styles, "样式定义")
    claim_map = load_json_or_fatal(a.claim_map, "论断-引用匹配记录") \
        if a.claim_map and os.path.exists(a.claim_map) else {"claims": []}
    if not isinstance(claim_map, dict):
        claim_map = {"claims": []}

    lines = []
    for e in entries:
        lines.append(f"[{e.get('key','?')}] {format_entry(e, styles)}")
    if uncited:
        lines.append("")
        lines.append("（以下条目全篇未被引用，未编入正文编号，是否删除请作者确认）")
        for e in uncited:
            lines.append(f"[未引用] {format_entry(e, styles)}")
    with open(os.path.join(a.out, "references_gbt7714.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    import shutil
    try:
        shutil.copy(a.manuscript, os.path.join(a.out, "manuscript_updated.md"))
    except OSError as ex:
        print(f"FATAL: 无法复制更新后稿件 {a.manuscript}: {ex}")
        sys.exit(2)

    status = "success" if check.get("status") == "pass" else (
        "needs_fix" if check.get("status") == "fail" else "success_with_warnings")

    result = {
        "case_id": case_id,
        "status": status,
        "stats": {
            "entries_final": len(entries),
            "entries_uncited": len(uncited),
            "merges": len(log.get("merges_applied", [])),
            "dropped": len(log.get("dropped", [])),
            "renumber_map": log.get("renumber_map", {}),
            "check_errors": len(check.get("errors", [])),
            "check_warnings": len(check.get("warnings", [])),
            "claims_mapped": len(claim_map.get("claims", [])),
        },
        "files": {
            "manuscript_updated": "manuscript_updated.md",
            "references_gbt7714": "references_gbt7714.txt",
            "check_report": "check_report.json",
        },
        "claim_map": claim_map.get("claims", []),
        "merge_records": log.get("merges_applied", []),
        "uncited_entries": [e.get("key") for e in uncited],
        "check_errors": check.get("errors", []),
        "check_warnings": check.get("warnings", []),
        "human_review": claim_map.get("human_review", []),
        "uncertainty": claim_map.get("uncertainty", []),
        "sources": claim_map.get("sources", []),
    }
    # 输出契约镜像：case.json 声明的字段必须出现在 result.json
    contract = (case.get("output_contract") or case.get("output_fields")
                or case.get("outputs") or [])
    fields = contract_fields(contract)
    fields = fields or ["目标产物", "事实与来源映射", "版本与边界"]
    fill = {}
    if a.contract_fill and os.path.exists(a.contract_fill):
        fill = load_json_or_fatal(a.contract_fill, "契约填写")
        if not isinstance(fill, dict):
            fill = {}
    missing = [f for f in fields if f not in fill]
    for f in fields:
        if f in fill:
            result[f] = fill[f]
    result["contract"] = {"fields": fields, "missing": missing}
    if missing:
        print("WARNING: 契约字段未填写（已标注 contract.missing）: %s"
              % ", ".join(missing))
    with open(os.path.join(a.out, "result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    rep = [f"# 引用管理报告\n",
           f"- 案例: {case_id} | 状态: {status}",
           f"- 最终条目 {len(entries)} | 合并 {result['stats']['merges']} 组 | 未引用 {len(uncited)} | "
           f"校验 error {result['stats']['check_errors']} / warning {result['stats']['check_warnings']}\n",
           "## 编号重排（旧 → 新）\n"]
    for k, v in log.get("renumber_map", {}).items():
        rep.append(f"- [{k}] → [{v}]")
    if log.get("merges_applied"):
        rep.append("\n## 合并记录\n")
        for m in log["merges_applied"]:
            rep.append(f"- 保留 [{m.get('survivor','?')}]，吸收 {m.get('absorbed', [])} — {m.get('justification','')}（判据 {m.get('matched_criteria')}）")
    if claim_map.get("claims"):
        rep.append("\n## 论断—引用匹配\n")
        for c in claim_map["claims"]:
            rep.append(f"- {c}")
    if check.get("warnings"):
        rep.append("\n## 校验警告\n")
        for w in check["warnings"]:
            rep.append(f"- ⚠️ {w}")
    with open(os.path.join(a.out, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(rep) + "\n")
    print(f"status={status} | 条目 {len(entries)} | 合并 {result['stats']['merges']} | "
          f"error {result['stats']['check_errors']} | warning {result['stats']['check_warnings']}")
    print("output:", a.out)

if __name__ == "__main__":
    main()

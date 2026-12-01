#!/usr/bin/env python3
"""Deterministic validator/assembler for pdf-document-parser, v2.

Reads parse_spec.json (Agent-produced structured parse) and writes result.json
plus parse_report.md. Structural problems are fatal (exit 1); fidelity and
coverage findings are warnings recorded into result.json and the report.

v2 additions (all optional, fail-soft):
  --layout <dir with layout.json>  fidelity check: every spec paragraph/table/
      figure/formula/reference carrying a block_id must textually match that
      layout block (>=0.8 token overlap) unless change_record cites the block;
      coverage check: non-margin layout blocks not referenced by any spec item
      are listed as uncovered (evidence for 提得全).
  --case <case.json>  output_contract fields are auto-filled with structured
      values (阅读/解析结果, 证据与边界, 运行状态 or regex-matched names);
      unfillable fields are reported as contract.missing.

Only validates structure, anchors and consistency; never invents content.
"""
import argparse
import json
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def log(m):
    print(m, flush=True)


def load_json(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def block_ok(b):
    if not isinstance(b, dict):
        return False
    return isinstance(b.get("page"), int) and isinstance(b.get("text"), str) and b["text"].strip()


def validate(spec):
    problems = []
    if not spec.get("case_id"):
        problems.append("missing case_id")
    meta = spec.get("document_meta", {})
    if not isinstance(meta, dict) or not (meta.get("title")):
        problems.append("document_meta.title missing")
    if not isinstance(spec.get("sections"), list):
        problems.append("sections must be a list")
    else:
        for i, s in enumerate(spec["sections"]):
            if not isinstance(s, dict) or not isinstance(s.get("page"), int) or not s.get("heading"):
                problems.append(f"sections[{i}] needs page and heading")
    if not isinstance(spec.get("paragraphs"), list):
        problems.append("paragraphs must be a list")
    else:
        for i, p in enumerate(spec["paragraphs"]):
            if not block_ok(p):
                problems.append(f"paragraphs[{i}] needs page and text")
    for key in ("tables", "figures", "formulas", "references"):
        if key in spec and not isinstance(spec.get(key), list):
            problems.append(f"{key} must be a list")
    return problems


# ---------- fidelity / coverage ----------

def tokens(text):
    return [t for t in re.split(r"\s+", (text or "").lower()) if t.strip(".,;:!?()[]{}\"'“”‘’")]


def spec_items(spec):
    """Yield (list_name, index, item) for all anchorable spec entries."""
    for key in ("paragraphs", "tables", "figures", "formulas", "references", "sections"):
        for i, it in enumerate(spec.get(key) or []):
            if isinstance(it, dict):
                yield key, i, it


def item_block_id(it):
    return it.get("block_id") or it.get("layout_block") or None


def fidelity_coverage(spec, layout):
    """Returns (warnings, stats). Compares spec items against layout blocks."""
    blocks = {b.get("id"): b for b in layout.get("blocks", []) if isinstance(b, dict)}
    changed = set()
    for c in spec.get("change_record") or []:
        if isinstance(c, dict):
            for k in ("block", "block_id", "id"):
                if c.get(k):
                    changed.add(str(c[k]))
        elif c:
            changed.update(re.findall(r"[HPCTFR]\d+(?:\.\d+)?", str(c)))
    warnings = []
    n_checked = n_ok = 0
    referenced = set()
    for key, i, it in spec_items(spec):
        bid = item_block_id(it) or (it.get("section_id") if key == "sections" else None)
        text = it.get("text") or it.get("caption") or it.get("markdown") or it.get("heading") or ""
        if not bid:
            if key == "paragraphs":
                warnings.append(f"{key}[{i}] 缺 block_id 锚点（每段必须指回 layout 块）")
            continue
        referenced.add(bid)
        blk = blocks.get(bid)
        if blk is None:
            warnings.append(f"{key}[{i}] 的 block_id '{bid}' 在 layout.json 中不存在")
            continue
        n_checked += 1
        st = tokens(text)
        if not st:
            continue
        bt = set(tokens(blk.get("text")))
        fid = sum(1 for t in st if t in bt) / len(st)
        if fid >= 0.8:
            n_ok += 1
        elif bid not in changed:
            warnings.append(
                f"{key}[{i}]（块 {bid}）文本与 layout 块词重合度 {fid:.2f} < 0.8，"
                "且 change_record 无该块修改依据——解析文本必须逐字来自原文或留修改留痕")
        else:
            n_ok += 1
    non_margin = {b["id"] for b in blocks.values()
                  if b.get("id") and not b.get("margin") and (b.get("text") or "").strip()}
    uncovered = sorted(non_margin - referenced,
                       key=lambda x: (int(re.sub(r"\D", "", x) or 0), x))
    if uncovered:
        warnings.append(f"未覆盖块 {len(uncovered)} 个（正文/题注/参考文献块未被任何"
                        f" parse_spec 条目引用）：{uncovered[:12]}{'…' if len(uncovered) > 12 else ''}")
    stats = {"fidelity_checked": n_checked, "fidelity_ok": n_ok,
             "blocks_total": len(blocks), "blocks_non_margin": len(non_margin),
             "blocks_referenced": len(referenced & non_margin),
             "uncovered_blocks": uncovered,
             "coverage_ratio": round(len(referenced & non_margin) / max(len(non_margin), 1), 3)}
    return warnings, stats


# ---------- output_contract ----------

def contract_fields(case):
    c = (case.get("output_contract") or case.get("output_fields")
         or case.get("outputs") or [])
    if isinstance(c, dict):
        return list(c.keys())
    out = []
    if isinstance(c, list):
        for f in c:
            v = (f.get("name") or f) if isinstance(f, dict) else f
            if v is not None:
                out.append(str(v))
    return out


def build_auto_fields(spec, result, fc_stats):
    counts = {"sections": len(result["sections"]), "paragraphs": len(result["paragraphs"]),
              "tables": len(result["tables"]), "figures": len(result["figures"]),
              "formulas": len(result["formulas"]), "references": len(result["references"])}
    main = {"document_meta": result["document_meta"], "sections": result["sections"],
            "counts": counts, "完整内容": "result.json 的 paragraphs/tables/figures/formulas/references 字段与 parsed.md"}
    evidence = {"锚点规范": "每块 page + bbox + block_id（block_id 回链 layout.json）",
                "覆盖率": fc_stats.get("coverage_ratio"),
                "保真校验": {"比对条数": fc_stats.get("fidelity_checked"),
                          "通过条数": fc_stats.get("fidelity_ok")},
                "未覆盖块": fc_stats.get("uncovered_blocks", [])[:20],
                "未报告与不确定": result.get("uncertainty") or "（无）",
                "修改留痕": result.get("change_record") or []}
    status_f = {"status": result.get("status"),
                "降级原因": spec.get("partial_reason") or None,
                "可人工接管位置": "work/parse_spec.json（结构化中间稿）",
                "校验": "validate_parse.py 结构校验通过；保真/覆盖为 warning 级见 parse_report.md"}
    return main, evidence, status_f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--case-id", default=None)
    ap.add_argument("--layout", default=None, help="含 layout.json 的目录（保真/覆盖校验，可选）")
    ap.add_argument("--case", default=None, help="case.json（output_contract 自动填充，可选）")
    args = ap.parse_args()
    try:
        spec = load_json(args.spec)
    except Exception as e:
        log(f"FATAL: cannot read spec: {e}")
        return 2
    if args.case_id:
        spec["case_id"] = args.case_id
    if not spec.get("case_id"):
        log("FATAL: missing case_id")
        return 2
    problems = validate(spec)
    if problems:
        log("VALIDATION FAILED:")
        for p in problems:
            log(f"  - {p}")
        return 1

    result = {
        "case_id": spec["case_id"],
        "status": spec.get("status", "complete"),
        "document_meta": spec.get("document_meta", {}),
        "sections": spec.get("sections", []),
        "paragraphs": spec.get("paragraphs", []),
        "tables": spec.get("tables", []),
        "figures": spec.get("figures", []),
        "formulas": spec.get("formulas", []),
        "references": spec.get("references", []),
        "headers_footers": spec.get("headers_footers", []),
        "sources": spec.get("sources", []),
        "uncertainty": spec.get("uncertainty", ""),
        "change_record": spec.get("change_record", []),
    }

    # 保真/覆盖校验（warning 级；无 layout 时跳过并在报告注明）
    warnings = []
    fc_stats = {}
    layout = None
    if args.layout:
        lp = args.layout
        if os.path.isdir(lp):
            lp = os.path.join(lp, "layout.json")
        try:
            layout = load_json(lp)
        except Exception as e:
            warnings.append(f"layout 读取失败，跳过保真/覆盖校验：{e}")
    if layout:
        warnings, fc_stats = fidelity_coverage(spec, layout)
    result["validation_warnings"] = warnings

    # output_contract：--case 提供时自动填充结构化字段；spec.output_contract 显式值优先
    fields = []
    if args.case:
        try:
            fields = contract_fields(load_json(args.case))
        except Exception as e:
            warnings.append(f"case.json 读取失败，跳过契约自动填充：{e}")
    explicit = {k: v for k, v in (spec.get("output_contract") or {}).items()
                if not str(k).startswith("_")}
    main_f, evid_f, status_f = build_auto_fields(spec, result, fc_stats)
    auto = {"阅读/解析结果": main_f, "证据与边界": evid_f, "运行状态": status_f}
    missing = []
    for f in fields:
        if f in explicit:
            result[f] = explicit[f]
        elif f in auto:
            result[f] = auto[f]
        elif re.search(r"解析|结果|回答|answer|result|翻译|提取|结构", f, re.I):
            result[f] = main_f
        elif re.search(r"证据|边界|依据|evidence|boundar|source", f, re.I):
            result[f] = evid_f
        elif re.search(r"状态|status|运行", f, re.I):
            result[f] = status_f
        else:
            missing.append(f)
    for k, v in explicit.items():
        if k not in fields:
            result[k] = v
    if fields:
        result["contract"] = {"fields": fields,
                              "auto_filled": [f for f in fields if f not in explicit and f not in missing],
                              "missing": missing}
    if missing:
        warnings.append("契约字段未能自动填写：" + ", ".join(missing))
        result["validation_warnings"] = warnings

    write_json(os.path.join(args.out, "result.json"), result)

    # parse_report.md（审计工件：覆盖/保真/留痕/不确定/量化核验）
    rep = ["# PDF 解析审计报告", "",
           f"- case_id: {result['case_id']} | status: {result['status']}",
           f"- 结构：sections {len(result['sections'])} | paragraphs {len(result['paragraphs'])} | "
           f"tables {len(result['tables'])} | figures {len(result['figures'])} | "
           f"formulas {len(result['formulas'])} | references {len(result['references'])}", ""]
    if fc_stats:
        rep += ["## 提得全（覆盖核验）", "",
                f"- 非页边块 {fc_stats['blocks_non_margin']} 个，被引用 {fc_stats['blocks_referenced']} 个，"
                f"覆盖率 {fc_stats['coverage_ratio']}",
                f"- 未覆盖块：{fc_stats['uncovered_blocks'][:20] or '（无）'}", "",
                "## 核得回（保真核验）", "",
                f"- 逐字保真比对 {fc_stats['fidelity_checked']} 条，通过 {fc_stats['fidelity_ok']} 条"
                "（词重合度 ≥0.8 或 change_record 有修改依据）", ""]
    else:
        rep += ["## 覆盖/保真核验", "", "- 未提供 --layout，跳过（校验为可选项）", ""]
    if result.get("change_record"):
        rep += ["## 修改留痕", ""]
        for c in result["change_record"]:
            rep.append(f"- {json.dumps(c, ensure_ascii=False) if isinstance(c, dict) else c}")
        rep.append("")
    if result.get("uncertainty"):
        rep += ["## 未报告与不确定", "", f"- {result['uncertainty']}", ""]
    rep += ["## 校验明细", ""]
    rep += [f"- {w}" for w in warnings] or ["- 无 warning"]
    rep.append("")
    with open(os.path.join(args.out, "parse_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(rep))

    log(f"OK case={spec['case_id']} -> {args.out}"
          + (f" | 覆盖率 {fc_stats['coverage_ratio']} 保真 {fc_stats['fidelity_ok']}/{fc_stats['fidelity_checked']}"
             if fc_stats else "")
          + (f" | warning {len(warnings)}" if warnings else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

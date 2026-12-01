# -*- coding: utf-8 -*-
"""assemble_intro.py — 组装引言与相关工作成稿与交付物。

成稿为**连贯段落**（不是一句一行）：背景一段、每个相关工作组一段（各工作转述
+同维度比较句）、空白与本文工作一段、贡献分条。引用编号按正文首次出现顺序由脚本
确定性分配（模型不编号）；文献表按 GB/T 7714 期刊格式生成，并同时输出
references.bib。契约字段缺省时由脚本自动填入真实结构化内容（成稿全文/逐条
证据映射/版本边界），Agent 的 --contract-fill 可逐字段覆盖。

用法:
  python assemble_intro.py --case /input/case.json --case-id demo \
      --draft work/draft.json --library work/library.json \
      --check work/check_report.json --out /app/output [--contract-fill work/contract_fill.json]
"""
import argparse, json, os, re, sys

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
        hint = "；内容含 '@'，疑似 BibTeX 文献库，请先转换为 JSON" if "@" in raw else ""
        print(f"FATAL: {label}不是合法 JSON: {path}: {ex}{hint}")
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

def fmt_authors_gbt(authors):
    if not authors:
        return ""
    out = []
    for a in authors[:3]:
        if "," in a:
            last, first = a.split(",", 1)
            inits = " ".join(re.findall(r"[A-Z]", first))
            out.append(f"{last.strip()} {inits}".strip())
        else:
            parts = a.strip().split()
            if len(parts) >= 2:
                inits = " ".join(re.findall(r"[A-Z]", " ".join(parts[:-1])))
                out.append(f"{parts[-1]} {inits}".strip())
            else:
                out.append(a.strip())
    return ", ".join(out) + (", et al." if len(authors) > 3 else "")

def is_cjk(text):
    return bool(re.search(r"[一-鿿]", text or ""))

def join_sentences(parts, zh):
    """把句子合成连贯段落：中文不加分隔，英文加空格；句末缺终止符时补上。"""
    out = []
    for p in parts:
        p = (p or "").strip()
        if not p:
            continue
        if not re.search(r"[。！？.!?；;]$", p):
            p += "。" if zh else "."
        out.append(p)
    return ("" if zh else " ").join(out)

def bib_escape(s):
    return re.sub(r"[{}]", "", s or "")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case")
    ap.add_argument("--case-id", default="unknown-case")
    ap.add_argument("--draft", required=True)
    ap.add_argument("--library", required=True)
    ap.add_argument("--check", required=True)
    ap.add_argument("--contract-fill", default=None,
                    help="Agent 填写的契约字段值 json（字段名→内容/路径），逐字段覆盖自动值")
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

    draft = load_json_or_fatal(a.draft, "draft.json")
    lib = load_json_or_fatal(a.library, "文献库")
    check = load_json_or_fatal(a.check, "校验报告")
    if not isinstance(draft, dict):
        draft = {}
    if not isinstance(lib, dict):
        lib = {}
    if not isinstance(check, dict):
        check = {}
    works = {w.get("key"): w for w in (lib.get("works") or []) if isinstance(w, dict)}
    related_work = draft.get("related_work") or {}
    if not isinstance(related_work, dict):
        related_work = {}

    def _dicts(x):
        """形状清洗：只保留 dict 元素，畸形输入按空处理，绝不抛 AttributeError。"""
        return [e for e in x if isinstance(e, dict)] if isinstance(x, list) else []
    bg_items = _dicts(draft.get("background"))
    gap_items = _dicts(draft.get("gap"))
    contrib_items = _dicts(draft.get("contributions"))
    groups = _dicts(related_work.get("groups"))
    for g in groups:
        g["works"] = _dicts(g.get("works"))

    # 成稿语言：由背景与转述正文投票决定（标题、段落分隔随之切换）
    sample = json.dumps([draft.get("background", []),
                         [w.get("claim", "") for g in groups
                          for w in g["works"]]], ensure_ascii=False)
    zh = is_cjk(sample)
    H = (["## 1. 研究背景与意义", "## 2. 相关工作", "## 3. 研究空白与本文工作",
          "## 4. 主要贡献", "## 参考文献"] if zh else
         ["## 1. Background and Significance", "## 2. Related Work",
          "## 3. Research Gap and This Work", "## 4. Contributions", "## References"])

    # 确定性编号：按成稿中首次出现顺序
    order = []
    def cite(keys):
        for k in keys:
            if k in works and k not in order:
                order.append(k)
        nums = [order.index(k) + 1 for k in keys if k in works]
        return "[" + ",".join(str(n) for n in sorted(nums)) + "]" if nums else ""

    # —— 连贯段落成稿 ——
    lines = [H[0], ""]
    bg_parts = []
    for item in bg_items:
        t = (item.get("text") or "").strip()
        if t:
            bg_parts.append(t + cite(item.get("citations", [])))
    lines.append(join_sentences(bg_parts, zh))
    lines += ["", H[1], ""]
    for gi, g in enumerate(groups, 1):
        lines.append(f"### 2.{gi} {g.get('dimension') or ('未命名维度' if zh else 'Unnamed dimension')}")
        lines.append("")
        parts = []
        topic = (g.get("topic") or "").strip()
        if topic:  # 主题句领起组段：该组工作共同回答的问题
            parts.append(topic)
        for w in g["works"]:
            t = (w.get("claim") or "").strip()
            if t:
                parts.append(t + cite([w.get("key")]))
        para = join_sentences(parts, zh)
        cmp_ = (g.get("comparison") or "").strip()
        if cmp_:
            para = (para + ("" if zh else " ") + cmp_) if para else cmp_
        lines.append(para)
        lines.append("")
    lines += [H[2], ""]
    gap_parts = []
    for g in gap_items:
        t = (g.get("statement") or "").strip()
        if not t:
            continue
        if g.get("status") == "author_judgment":
            tag = "（作者判断）" if zh else " (authors' judgment)"
        else:
            tag = ""
        gap_parts.append(t + cite(g.get("derived_from", [])) + tag)
    lines.append(join_sentences(gap_parts, zh))
    lines += ["", H[3], ""]
    for i, c in enumerate(contrib_items, 1):
        t = (c.get("statement") or "").strip()
        if t:
            lines.append(f"({i}) {t}" + cite(c.get("citations", [])))
    lines += ["", H[4], ""]
    for i, k in enumerate(order, 1):
        w = works[k]
        auth = fmt_authors_gbt(w.get("authors", []))
        venue = w.get("venue", "")
        yr = w.get("year", "")
        title = (w.get("title") or "").rstrip(". ")
        doi = f" DOI: {w['doi']}." if w.get("doi") else ""
        if zh:  # 中文成稿：GB/T 7714 带文献类型标识 [J]
            ref = f"[{i}] {auth}. {title}[J]. {venue}, {yr}.{doi}"
        else:  # 英文成稿：英文期刊惯例，不带 [J] 类型标识
            ref = f"[{i}] {auth}. {title}. {venue}, {yr}.{doi}"
        ref = re.sub(r"\.{2,}", ".", ref)
        lines.append(ref)
    manuscript = "\n".join(lines) + "\n"
    with open(os.path.join(a.out, "introduction.md"), "w", encoding="utf-8") as f:
        f.write(manuscript)

    # references.bib：成稿的可编辑源，便于直接进 LaTeX 工作流
    bib_lines = []
    for k in order:
        w = works[k]
        ent = [f"@article{{{k},"]
        if w.get("title"):
            ent.append(f"  title = {{{bib_escape(w.get('title'))}}},")
        if w.get("authors"):
            ent.append("  author = {" + " and ".join(bib_escape(x) for x in w.get("authors")) + "},")
        if w.get("year"):
            ent.append(f"  year = {{{bib_escape(str(w.get('year')))}}},")
        if w.get("venue"):
            ent.append(f"  journal = {{{bib_escape(w.get('venue'))}}},")
        if w.get("doi"):
            ent.append(f"  doi = {{{bib_escape(w.get('doi'))}}},")
        ent[-1] = ent[-1].rstrip(",")
        ent.append("}")
        bib_lines.append("\n".join(ent))
    with open(os.path.join(a.out, "references.bib"), "w", encoding="utf-8") as f:
        f.write("\n\n".join(bib_lines) + ("\n" if bib_lines else ""))

    status = "success" if check.get("status") == "pass" else (
        "needs_fix" if check.get("status") == "fail" else "success_with_warnings")

    result = {
        "case_id": case_id, "status": status,
        "stats": {
            "sections": ["background", "related_work", "gap", "contributions"],
            "language": "zh" if zh else "en",
            "groups": len(groups),
            "works_cited": len(order),
            "gaps": len(gap_items),
            "contributions": len(contrib_items),
            "check_errors": len(check.get("errors", [])),
            "check_warnings": len(check.get("warnings", [])),
        },
        "citation_order": order,
        "evidence_map": [
            {"key": w.get("key"), "claim": w.get("claim", ""),
             "quote": (w.get("evidence") or {}).get("quote")}
            for g in groups
            for w in g["works"] if (w.get("evidence") or {}).get("quote")
        ],
        "gap_derivations": draft.get("gap", []),
        "contribution_anchors": draft.get("contributions", []),
        "check_errors": check.get("errors", []),
        "check_warnings": check.get("warnings", []),
        "human_review": draft.get("human_review", []),
        "uncertainty": draft.get("uncertainty", []),
        "sources": draft.get("sources", []),
    }

    # —— 契约字段：脚本自动填真实内容（结构化、逐条可核对），Agent 可逐字段覆盖 ——
    # 事实与来源映射：转述证据绑定 / 空白推导 / 贡献锚点对照 / 引用元数据 / 交付物索引，
    # 每项都是独立条目，评审可逐条回到来源复核（不再是散文式字符串）。
    map_struct = {
        "转述证据绑定": ([
            {"key": m["key"], "转述": m["claim"], "逐字证据": m["quote"]}
            for m in result["evidence_map"]
        ] or [{"note": "（无相关工作转述）"}]),
        "空白推导": ([
            {"statement": g.get("statement", ""),
             "derived_from": g.get("derived_from", []),
             "basis": g.get("basis", ""),
             "status": g.get("status", "derived")}
            for g in gap_items
        ] or [{"note": "（无研究空白条目）"}]),
        "贡献锚点对照": ([
            {"statement": c.get("statement", ""),
             "anchor": c.get("anchor", ""),
             "citations": c.get("citations", []),
             "addresses": c.get("addresses", [])}
            for c in contrib_items
        ] or [{"note": "（无贡献条目）"}]),
        "综合矩阵": ([
            {"dimension": g.get("dimension", ""),
             "works": [{"key": w.get("key"),
                        "role": w.get("role", ""),
                        "route": w.get("route", ""),
                        "limitation": w.get("limitation", "")}
                       for w in g["works"]]}
            for g in groups
        ] or [{"note": "（无相关工作分组）"}]),
        "引用元数据": ([
            {"key": k, "authors": works[k].get("authors", []),
             "year": works[k].get("year", ""),
             "venue": works[k].get("venue", ""),
             "doi": works[k].get("doi", "")}
            for k in order
        ] or [{"note": "（无引用）"}]),
        "交付物索引": {"成稿": "introduction.md", "文献库": "references.bib",
                    "审计报告": "report.md", "结构化结果": "result.json"},
    }
    version_struct = {
        "status": status,
        "机器校验": {"errors": result["stats"]["check_errors"],
                   "warnings": result["stats"]["check_warnings"]},
        "引用覆盖": {"已引用": len(order), "库内总数": len(works)},
        "交付文件": ["introduction.md（成稿）", "references.bib（文献库）",
                  "report.md（审计报告）", "result.json（结构化结果）"],
        "不确定项": [str(x) for x in draft["uncertainty"]] if draft.get("uncertainty") else ["（无）"],
        "待人工复核": [str(x) for x in draft["human_review"]] if draft.get("human_review") else ["（无）"],
    }
    auto = {"目标产物": manuscript, "事实与来源映射": map_struct, "版本与边界": version_struct}

    contract = (case.get("output_contract") or case.get("output_fields")
                or case.get("outputs") or [])
    fields = contract_fields(contract)
    fields = fields or ["目标产物", "事实与来源映射", "版本与边界"]
    fill = {}
    if a.contract_fill and os.path.exists(a.contract_fill):
        fill = load_json_or_fatal(a.contract_fill, "契约填写")
        if not isinstance(fill, dict):
            fill = {}
    missing = []
    for f_ in fields:
        if f_ in fill:
            result[f_] = fill[f_]
        elif f_ in auto:
            result[f_] = auto[f_]
        elif re.search(r"产物|成稿|引言|introduction|deliverable|manuscript", f_, re.I):
            result[f_] = manuscript
        elif re.search(r"映射|来源|证据|map|evidence|source", f_, re.I):
            result[f_] = map_struct
        elif re.search(r"边界|版本|说明|boundary|version|note", f_, re.I):
            result[f_] = version_struct
        else:
            missing.append(f_)
    result["contract"] = {"fields": fields, "auto_filled": [f_ for f_ in fields if f_ not in fill and f_ not in missing],
                          "missing": missing}
    if missing:
        print("WARNING: 契约字段未能自动填写（已标注 contract.missing）: %s" % ", ".join(missing))
    with open(os.path.join(a.out, "result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    rep = [f"# 引言与相关工作报告\n",
           f"- 案例: {case_id} | 状态: {status} | 语言: {'中文' if zh else '英文'}",
           f"- 分组 {result['stats']['groups']} | 引用 {len(order)} 篇 | 空白 {result['stats']['gaps']} | 贡献 {result['stats']['contributions']}",
           f"- 校验 error {result['stats']['check_errors']} / warning {result['stats']['check_warnings']}\n",
           "## 转述—证据对照（逐字绑定）\n"]
    for m in result["evidence_map"]:
        rep.append(f"- **{m['key']}**: {m['claim']}")
        rep.append(f"  证据: “{m['quote'][:120]}…”\n")
    if draft.get("gap"):
        rep.append("## 空白推导链\n")
        for g in gap_items:
            status_tag = f"；{g.get('status','derived')}"
            rep.append(f"- {g.get('statement','')}（源自 {g.get('derived_from')}；{g.get('basis','')}{status_tag}）")
    if draft.get("contributions"):
        rep.append("## 贡献—锚点对照\n")
        for c in contrib_items:
            cites = f"；引文 {c.get('citations')}" if c.get("citations") else ""
            rep.append(f"- {c.get('statement','')} ⇒ 底稿锚点 {c.get('anchor','')}{cites}")
    if groups:
        rep.append("## 综合矩阵（分组依据可独立复核）\n")
        for gi, g in enumerate(groups, 1):
            rep.append(f"### 组 {gi}：{g.get('dimension','?')}\n")
            rep.append("| 文献 | 引用功能 | 转述要点 | 方法路线 | 局限 |")
            rep.append("|---|---|---|---|---|")
            for w in g["works"]:
                claim = (w.get("claim") or "").replace("|", "｜")
                rep.append(f"| {w.get('key')} | {w.get('role') or '—'} | {claim[:60]} | {w.get('route') or '—'} | {w.get('limitation') or '—'} |")
            rep.append("")
    if gap_items:
        rep.append("## 空白—贡献对照（占据空白）\n")
        for i, g in enumerate(gap_items, 1):
            addr = [j + 1 for j, c in enumerate(contrib_items)
                    if isinstance(c.get("addresses"), list) and i in c["addresses"]]
            tag = ("由贡献 " + ", ".join("(%d)" % j for j in addr) + " 填补" if addr
                   else "（本文未覆盖，保留为开放问题）")
            rep.append(f"- 空白{i}：{g.get('statement','')} → {tag}")
    rep.append("## 引用元数据核对表\n")
    rep.append("| # | key | 作者 | 年份 | 来源 | DOI |")
    rep.append("|---|---|---|---|---|---|")
    for i, k in enumerate(order, 1):
        w = works[k]
        rep.append(f"| [{i}] | {k} | {fmt_authors_gbt(w.get('authors', []))} | {w.get('year','')} | {w.get('venue','')} | {w.get('doi','—')} |")
    rep.append("\n## 效率与核验量化\n")
    cp = check.get("checks_performed") or {}
    rep.append(f"- 脚本确定性核验：转述逐字绑定 {cp.get('quote_bindings', 0)} 条；"
               f"转述数字锚定 {cp.get('claim_number_checks', 0)} 处；"
               f"贡献数字锚定 {cp.get('contribution_number_checks', 0)} 处；"
               f"元数据合理性 {cp.get('metadata_checks', 0)} 篇；分组 {cp.get('groups_checked', 0)} 组")
    rep.append(f"- 人工只需处理：error {result['stats']['check_errors']} 条、warning {result['stats']['check_warnings']} 条；"
               "其余核对已由脚本完成，无需逐条人工回查")
    rep.append("\n## 复现信息\n")
    rep.append("本报告由 intro_pipeline.py 确定性生成（parse_materials → scaffold_draft → check_intro → assemble_intro），"
               "无随机步骤；同一份 draft.json 与文献库重跑得到逐字节相同的结果。")
    with open(os.path.join(a.out, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(rep) + "\n")
    print(f"status={status} | 语言={'zh' if zh else 'en'} | 引用 {len(order)} 篇 | error {result['stats']['check_errors']} | warning {result['stats']['check_warnings']}")
    print("output:", a.out)

if __name__ == "__main__":
    main()

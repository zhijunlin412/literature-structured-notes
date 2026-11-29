# -*- coding: utf-8 -*-
"""intro_pipeline.py — 一条命令跑完引言与相关工作流水线。

阶段：
1. 材料发现：在 --work 目录自动识别事实底稿（含 anchors 的 json）与文献库
   （含 works 的 json，或 .bib 自动转换为 library.json）；
2. 清点：parse_materials.py → inventory.json（外部分母）；
3. 骨架：work 下没有 draft.json 时，scaffold_draft.py 生成 draft.skeleton.json
   （预填候选证据句与贡献槽位），打印填写指引后退出——模型只写散文；
4. 校验+组装：有 draft.json 时 check_intro.py → assemble_intro.py，
   成稿/文献库/报告/result.json 全部落到 --out。

用法:
  python intro_pipeline.py --work /app/work --out /app/output --case /input/case.json
  python intro_pipeline.py --work /app/work --out /app/output --rescaffold
"""
import argparse, glob, json, os, re, subprocess, sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.normpath(os.path.join(SCRIPT_DIR, "..", "assets"))

def read_json(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return None

def run(script, args, label, tolerate_fail=False):
    cmd = [sys.executable, os.path.join(SCRIPT_DIR, script)] + args
    print(f">>> {label}")
    r = subprocess.run(cmd)
    if r.returncode == 2:
        print(f"FATAL: {label} 失败（exit 2）")
        sys.exit(2)
    if r.returncode != 0 and not tolerate_fail:
        print(f"FATAL: {label} 失败（exit {r.returncode}）")
        sys.exit(2)
    return r.returncode

# —— BibTeX → library.json（brace 感知，stdlib）——
BIB_ENTRY = re.compile(r"@(\w+)\s*\{\s*([^,\s]+)\s*,(.*?)\n?\}\s*(?=@|\Z)", re.S)

def _split_bib_fields(body):
    fields, i, n = {}, 0, len(body)
    while i < n:
        m = re.match(r"\s*(\w+)\s*=\s*", body[i:])
        if not m:
            break
        name = m.group(1).lower()
        i += m.end()
        if i < n and body[i] == "{":
            depth, j = 1, i + 1
            while j < n and depth:
                if body[j] == "{":
                    depth += 1
                elif body[j] == "}":
                    depth -= 1
                j += 1
            val = body[i + 1:j - 1]
            i = j
        elif i < n and body[i] == '"':
            j = body.find('"', i + 1)
            j = n if j < 0 else j
            val = body[i + 1:j]
            i = j + 1
        else:
            m2 = re.match(r"[^,\s]+", body[i:])
            val = m2.group(0) if m2 else ""
            i += len(val)
        # 去掉 BibTeX 转义（\& \% \$ \_），避免漏进成稿文献表
        val = re.sub(r"\\([&%$_])", r"\1", val)
        fields[name] = re.sub(r"\s+", " ", val).strip()
        while i < n and body[i] in " \t\r\n,":
            i += 1
    return fields

def bib_to_library(bib_path, out_path):
    with open(bib_path, encoding="utf-8-sig") as f:
        raw = f.read()
    works = []
    for m in BIB_ENTRY.finditer(raw + "\n"):
        f_ = _split_bib_fields(m.group(3))
        authors = [x.strip() for x in re.split(r"\s+and\s+", f_.get("author", "")) if x.strip()]
        works.append({
            "key": m.group(2),
            "title": re.sub(r"[{}]", "", f_.get("title", "")),
            "authors": authors,
            "year": f_.get("year", ""),
            "venue": f_.get("journal") or f_.get("booktitle", ""),
            "doi": f_.get("doi", ""),
            "text": f_.get("abstract") or f_.get("note", ""),
        })
    if not works:
        print(f"FATAL: BibTeX 文件未解析出任何条目: {bib_path}")
        sys.exit(2)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"works": works}, f, ensure_ascii=False, indent=2)
    print(f"BibTeX 转换：{bib_path} → {out_path}（{len(works)} 条）")
    return out_path

def discover(work):
    """在 work 目录识别事实底稿与文献库；返回 (fact_draft_path, library_path)。"""
    fact = lib = None
    for p in sorted(glob.glob(os.path.join(work, "*.json"))):
        base = os.path.basename(p)
        if base in ("draft.json", "draft.skeleton.json", "inventory.json",
                    "check_report.json", "contract_fill.json"):
            continue
        d = read_json(p)
        if not isinstance(d, dict):
            continue
        if fact is None and isinstance(d.get("anchors"), list):
            fact = p
        elif lib is None and isinstance(d.get("works"), list):
            lib = p
    if lib is None:
        bibs = sorted(glob.glob(os.path.join(work, "*.bib")))
        if bibs:
            lib = bib_to_library(bibs[0], os.path.join(work, "library.json"))
    return fact, lib

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--case", default=None)
    ap.add_argument("--case-id", default="unknown-case")
    ap.add_argument("--contract-fill", default=None)
    ap.add_argument("--rescaffold", action="store_true",
                    help="强制重新生成骨架（不覆盖已有 draft.json，写到 draft.skeleton.json）")
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    os.makedirs(a.out, exist_ok=True)

    fact, lib = discover(a.work)
    if not fact or not lib:
        print("FATAL: 材料未备齐：")
        if not fact:
            print("  - 缺事实底稿：请在 work 目录放含 anchors 数组的 JSON（如 fact_draft.json，格式见 assets/draft_schema.json）")
        if not lib:
            print("  - 缺文献库：请在 work 目录放含 works 数组的 JSON 或 .bib 文件")
        sys.exit(2)
    print(f"材料：底稿={os.path.basename(fact)} | 文献库={os.path.basename(lib)}")

    run("parse_materials.py", ["--fact-draft", fact, "--library", lib,
                               "--out", os.path.join(a.work, "inventory.json")], "清点材料")

    draft = os.path.join(a.work, "draft.json")
    if a.rescaffold or not os.path.exists(draft):
        skel = os.path.join(a.work, "draft.skeleton.json")
        run("scaffold_draft.py", ["--fact-draft", fact, "--library", lib, "--out", skel], "生成草稿骨架")
        if not os.path.exists(draft):
            print("\n=== 现在请填写 draft.skeleton.json 的散文字段，另存为 draft.json 后重跑本命令 ===")
            sys.exit(0)

    phrases = os.path.join(ASSETS, "boilerplate_phrases.json")
    zh_ph = os.path.join(ASSETS, "zh_phrasing.json")
    check_args = ["--draft", draft, "--fact-draft", fact, "--library", lib,
                  "--phrases", phrases, "--out", os.path.join(a.work, "check_report.json")]
    if os.path.exists(zh_ph):
        check_args += ["--zh-phrasing", zh_ph]
    en_ph = os.path.join(ASSETS, "en_phrasing.json")
    if os.path.exists(en_ph):
        check_args += ["--en-phrasing", en_ph]
    wd = os.path.join(ASSETS, "scientific_wording.json")
    if os.path.exists(wd):
        check_args += ["--wording", wd]
    run("check_intro.py", check_args, "机器校验", tolerate_fail=True)

    asm = ["--draft", draft, "--library", lib,
           "--check", os.path.join(a.work, "check_report.json"),
           "--out", a.out, "--case-id", a.case_id]
    if a.case:
        asm += ["--case", a.case]
    cf = a.contract_fill or os.path.join(a.work, "contract_fill.json")
    if os.path.exists(cf):
        asm += ["--contract-fill", cf]
    run("assemble_intro.py", asm, "组装交付")
    print("\n=== 流水线完成：成稿/文献库/报告/result.json 已落盘 ===")

if __name__ == "__main__":
    main()

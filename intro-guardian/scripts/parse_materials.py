# -*- coding: utf-8 -*-
"""parse_materials.py — 读取事实底稿与文献库，建立独立清单（外部分母）。

清点：底稿锚点（贡献可引用的全部证据位）、文献库条目与必备元数据、
各文献可用证据文本长度——覆盖率的分母来自材料本身，不来自 Agent 自报。

用法:
  python parse_materials.py --fact-draft fact_draft.json --library library.json --out inventory.json
"""
import argparse, json, sys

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
        hint = "；内容含 '@'，疑似 BibTeX 文献库，请先转换为 JSON（{\"works\": [...]}）" if "@" in raw else ""
        print(f"FATAL: {label}不是合法 JSON: {path}: {ex}{hint}")
        sys.exit(2)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fact-draft", required=True)
    ap.add_argument("--library", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    fd = load_json_or_fatal(a.fact_draft, "事实底稿")
    lib = load_json_or_fatal(a.library, "文献库")
    if not isinstance(fd, dict):
        print(f"FATAL: 事实底稿应为 JSON 对象（含 anchors 数组），收到 {type(fd).__name__}: {a.fact_draft}")
        sys.exit(2)
    if not isinstance(lib, dict):
        print(f"FATAL: 文献库应为 JSON 对象（含 works 数组），收到 {type(lib).__name__}: {a.library}")
        sys.exit(2)
    anchors = fd.get("anchors") or []
    works = lib.get("works") or []
    if not isinstance(anchors, list):
        print("FATAL: 事实底稿 anchors 应为数组")
        sys.exit(2)
    if not isinstance(works, list):
        print("FATAL: 文献库 works 应为数组")
        sys.exit(2)
    anchors = [x if isinstance(x, dict) else {} for x in anchors]
    works = [w if isinstance(w, dict) else {} for w in works]

    problems = []
    anchor_ids = [x.get("id") for x in anchors]
    if any(i is None for i in anchor_ids):
        problems.append("事实底稿存在缺 id 的锚点")
    if len(anchor_ids) != len(set(anchor_ids)):
        problems.append("事实底稿锚点 id 有重复")
    keys = [w.get("key") for w in works]
    if any(k is None for k in keys):
        problems.append("文献库存在缺 key 的条目")
    if len(keys) != len(set(keys)):
        problems.append("文献库 key 有重复")
    for w in works:
        for f in ("title", "authors", "year"):
            if not w.get(f):
                problems.append(f"文献 {w.get('key','?')} 缺元数据字段 {f}")
        if not (w.get("text") or "").strip():
            problems.append(f"文献 {w.get('key','?')} 无证据文本（text 为空，无法支撑逐字转述核验）")

    inv = {
        "anchor_ids": anchor_ids,
        "work_keys": keys,
        "works": [{"key": w.get("key"), "title": w.get("title"), "year": w.get("year"),
                   "text_chars": len(w.get("text") or "")} for w in works],
        "problems": problems,
    }
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(inv, f, ensure_ascii=False, indent=2)
    print(f"底稿锚点 {len(anchor_ids)} | 文献 {len(works)} 篇 | 材料问题 {len(problems)}")
    for p in problems:
        print("  !", p)
    print("written:", a.out)

if __name__ == "__main__":
    main()

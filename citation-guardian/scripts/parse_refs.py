# -*- coding: utf-8 -*-
"""parse_refs.py — 解析稿件与文献库，建立独立清单（覆盖率的"外部分母"）。

从原文本身清点：正文引用标记（含所在句）、文献条目原文——不依赖 Agent 自报。

用法:
  python parse_refs.py --manuscript manuscript.md --library refs.txt --out inventory.json
  library 支持：编号列表（"1 ..." / "[1] ..."）、BibTeX（@article{...}）、JSON 数组。
输出 inventory.json: {markers: [...], entries: [...], summary: {...}, warnings: [...]}
"""
import argparse, json, re, sys, unicodedata

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

RE_MARKER = re.compile(r"\[(\d+(?:\s*[,\-–]\s*\d+)*)\]")
# 条目结尾 } 后须紧跟下一条目(@)、注释(%)或文本结束，兼容紧凑单行与嵌套花括号
RE_BIB = re.compile(r"@(\w+)\s*\{\s*([^,]+),(.*?)\}(?=\s*(?:[@%]|$))", re.S)
# 字段值支持一层嵌套花括号或双引号，单行/多行均可
RE_FIELD = re.compile(r'(\w+)\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|"((?:[^"\\]|\\.)*)")', re.S)
# 稿件内嵌的文献表标题（该段不计入正文引用标记扫描）
RE_REFLIST_HEAD = re.compile(r"(?im)^\s{0,3}#{1,6}\s*(?:参考文献|文献列表|references|bibliography)\s*[：:]?\s*$")

def read_text_or_fatal(path, label, binary_hint=False):
    """读取文本文件；不可读/非 UTF-8 都 FATAL exit 2，绝不抛 traceback。"""
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read()
    except UnicodeDecodeError:
        if binary_hint:
            print(f"FATAL: {label}疑似二进制（docx/pdf）或不可读，请先转纯文本: {path}")
        else:
            print(f"FATAL: {label}不是有效 UTF-8 文本（疑似二进制或编码不符）: {path}")
        sys.exit(2)
    except OSError as ex:
        print(f"FATAL: 无法读取{label} {path}: {ex}")
        sys.exit(2)

def norm(t):
    return unicodedata.normalize("NFC", t).replace("−", "-").replace("–", "-")

def split_reference_section(text):
    """切出稿件内嵌的文献表段（## 参考文献 / ## References 起，到文末）。

    返回 (正文, 文献表段 or None)。文献表段不参与正文引用标记扫描/改写。
    """
    m = RE_REFLIST_HEAD.search(text)
    if m:
        return text[:m.start()], text[m.start():]
    return text, None

def sentence_of(text, pos):
    """取 pos 所在的句子（按 . ! ? 。！？ 切）。"""
    start = max(text.rfind(". ", 0, pos), text.rfind("! ", 0, pos),
                text.rfind("? ", 0, pos), text.rfind("。", 0, pos),
                text.rfind("\n", 0, pos)) + 1
    m = re.search(r"[.!?。！？]\s", text[pos:])
    end = pos + m.end() if m else len(text)
    return text[start:end].strip()

def expand_marker(body):
    """'4,6-8' -> [4,6,7,8]"""
    out = []
    for part in re.split(r"\s*,\s*", body):
        m = re.match(r"(\d+)\s*[-–]\s*(\d+)$", part)
        if m:
            out.extend(range(int(m.group(1)), int(m.group(2)) + 1))
        elif part.strip().isdigit():
            out.append(int(part.strip()))
    return out

def parse_manuscript(text):
    # 稿件内嵌的文献表段落不计入正文标记扫描（[1] 是列表标签，不是正文引用）
    body, _refsec = split_reference_section(text)
    markers = []
    paras = [p for p in re.split(r"\n\s*\n", body) if p.strip()]
    for i, para in enumerate(paras, 1):
        for m in RE_MARKER.finditer(para):
            nums = expand_marker(m.group(1))
            sent = sentence_of(para, m.start())
            markers.append({
                "raw": m.group(0), "numbers": nums,
                "paragraph": i, "sentence": sent,
                "is_paragraph_end": para.rstrip().rstrip(".。").endswith(m.group(0)) or m.end() >= len(para.rstrip()) - 2,
                "n_sentences_in_paragraph": len(re.findall(r"[.!?。！？](?:\s|$)", para)),
            })
    return markers, len(paras)

def parse_library(text):
    entries = []
    s = text.strip()
    if s.startswith("["):
        # JSON 数组：[{"key": "1", "authors": [...], "title": "...", "year": "...", "doi": "..."}]
        try:
            data = json.loads(s)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list) and all(isinstance(x, dict) for x in data):
            for i, d in enumerate(data, 1):
                key = str(d.get("key") or d.get("id") or i)
                fields = {k: v for k, v in d.items() if k not in ("key", "id")}
                entries.append({"key": key,
                                "entry_type": str(d.get("type", "")).lower(),
                                "fields": fields,
                                "raw": json.dumps(d, ensure_ascii=False)})
            return entries
        # 不是合法的 JSON 对象数组：按纯文本继续解析
    if "@" in text and "{" in text:  # BibTeX
        for m in RE_BIB.finditer(text):
            fields = {}
            for fm in RE_FIELD.finditer(m.group(3)):
                v = fm.group(2) if fm.group(2) is not None else (fm.group(3) or "")
                fields[fm.group(1).lower()] = v.strip()
            entries.append({"key": m.group(2).strip(), "entry_type": m.group(1).lower(),
                            "fields": fields, "raw": m.group(0)})
    else:
        # 编号列表：每条以 "数字 " 或 "[数字] " 起头
        chunks = re.split(r"\n\s*(?=\[?\d+\]?\s)", text)
        for c in chunks:
            c = c.strip()
            m = re.match(r"\[?(\d+)\]?\s+(.*)", c, re.S)
            if m:
                entries.append({"key": m.group(1), "raw": re.sub(r"\s+", " ", m.group(2)).strip()})
    return entries

def guess_fields(raw):
    """尽力从自由文本条目猜字段（供 Agent 核对，不作最终依据）。"""
    g = {}
    y = re.search(r"\b(19|20)\d{2}\b", raw)
    if y:
        g["year"] = y.group(0)
    d = re.search(r"(?:doi[:\s]*|https?://doi\.org/)(10\.\d{4,9}/\S+)", raw, re.I)
    if d:
        g["doi"] = d.group(1).rstrip(".")
    p = re.search(r"\b(\d+)\s*[-–]\s*(\d+)\s*\.?\s*$", raw)
    if p:
        g["pages"] = p.group(1) + "-" + p.group(2)
    return g

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manuscript", required=True)
    ap.add_argument("--library", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    mtext = norm(read_text_or_fatal(a.manuscript, "稿件", binary_hint=True))
    ltext = norm(read_text_or_fatal(a.library, "文献库", binary_hint=True))

    markers, n_paras = parse_manuscript(mtext)
    entries = parse_library(ltext)
    if not entries and "@" in ltext and "{" in ltext:
        print("FATAL: 文献库含 '@' BibTeX 条目标记但解析出 0 条，"
              "请检查条目格式（应为 @类型{key, 字段={值}, ...}，可多行或单行）:", a.library)
        sys.exit(2)
    for e in entries:
        if "fields" not in e:
            e["fields"] = guess_fields(e.get("raw", ""))

    warns = []
    if not entries:
        warns.append("文献库解析出 0 条：覆盖率分母为空，请确认文献库格式（编号列表 / BibTeX / JSON 数组）")
    if not markers:
        warns.append("正文未检测到 [n] 引用标记：无法核对引用一致性（若稿件内嵌文献表，其列表标签不计入）")

    cited_nums = sorted({n for mk in markers for n in mk["numbers"]})
    inv = {
        "markers": markers,
        "entries": entries,
        "summary": {
            "paragraphs": n_paras,
            "markers": len(markers),
            "distinct_cited": len(cited_nums),
            "cited_numbers": cited_nums,
            "entries": len(entries),
            "orphan_entries": [e["key"] for e in entries
                               if e["key"].isdigit() and int(e["key"]) not in cited_nums],
            "dangling_markers": [n for n in cited_nums
                                 if not any(e["key"] == str(n) for e in entries)],
        },
        "warnings": warns,
    }
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(inv, f, ensure_ascii=False, indent=2)
    s = inv["summary"]
    print(f"段落 {s['paragraphs']} | 引用标记 {s['markers']}（去重 {s['distinct_cited']} 个号）| "
          f"条目 {s['entries']} | 未被引用条目 {len(s['orphan_entries'])} | 悬空引用 {len(s['dangling_markers'])}")
    for wtext in warns:
        print("WARNING:", wtext)
    print("written:", a.out)

if __name__ == "__main__":
    main()

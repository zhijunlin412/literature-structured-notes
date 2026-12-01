#!/usr/bin/env python3
"""Deterministic PDF layout parser, v2 (stdlib only).

Turns a real scientific PDF into numbered, anchored structure blocks
(headings H.., paragraphs P.., captions C.., tables T.., formulas F..,
references R..) with page+bbox anchors, ready for Agent refinement and
independent review.

Pipeline:
  1. text layer : pdftotext -bbox (stdout mode, no intermediate files)
  2. scanned    : pdftoppm + tesseract TSV -> word-level coordinates (OCR),
                  intermediates staged as uniquely-named files at the temp root
  3. column detection via x-center gap clustering (on body region)
  4. XY-cut-style band segmentation: lines crossing the inter-column
     boundary are full-width barriers (mixed title/abstract + two-column
     pages); reading order = barriers in place, segments read columns L->R
  5. line -> paragraph merging (vertical gap + first-line indent +
     dehyphenation + header/footer boundary), caption continuation absorption
  6. heading/caption/table/formula(+equation number)/reference detection,
     header/footer separation at line level (never merged into body)
  7. flags: margin / order_suspect (possible column interleaving) /
     continues_next_page
  8. writes layout.json (blocks with page+bbox anchors) and parsed.md
     (reading order restored, block ids in HTML comments)

Never invents text; unreadable content is marked honestly.
"""
import argparse
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

MATH_CHARS = set("=<>≤≥±×÷∑∫√∂∇∝∞≈≠∈αβγδεζηθικλμνξπρστυφχψωΓΔΘΛΞΠΣΦΨΩ")
SUB = str.maketrans("0123456789+-=()", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎")
SUP = str.maketrans("0123456789+-=()", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾")
SENT_END = tuple('.!?:;”")]}')


def log(m):
    try:
        print(m, flush=True)
    except UnicodeEncodeError:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        print(m, flush=True)


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, **kw)


# ---------- word extraction ----------

def parse_bbox_content(content):
    pages = []
    page_re = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">(.*?)</page>', re.S)
    word_re = re.compile(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>', re.S)
    for pm in page_re.finditer(content):
        w, h = float(pm.group(1)), float(pm.group(2))
        words = []
        for wm in word_re.finditer(pm.group(3)):
            words.append({
                "x": float(wm.group(1)), "y": float(wm.group(2)),
                "x2": float(wm.group(3)), "y2": float(wm.group(4)),
                "text": html.unescape(wm.group(5)),
            })
        pages.append({"page": len(pages) + 1, "width": w, "height": h, "words": words})
    return pages


def parse_tsv(path):
    """tesseract TSV -> word list with coordinates (top-origin)."""
    words = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        header = None
        for line in f:
            cols = line.rstrip("\n").split("\t")
            if header is None:
                header = cols
                continue
            if len(cols) < 12:
                continue
            try:
                level = int(cols[0])
                wordnum = int(cols[5])
                left, top, width, height = (int(cols[6]), int(cols[7]), int(cols[8]), int(cols[9]))
                conf, text = float(cols[10]), cols[11]
            except (ValueError, IndexError):
                continue
            if level == 5 and wordnum > 0 and text.strip() and conf >= 0:
                words.append({"x": float(left), "y": float(top),
                              "x2": float(left + width), "y2": float(top + height),
                              "text": text})
    return words


# ---------- layout helpers ----------

def is_rotated(w):
    wd = w["x2"] - w["x"]
    ht = w["y2"] - w["y"]
    return wd < 0.5 * ht and ht > 12.0


def cx(w):
    return (w["x"] + w["x2"]) / 2


def cy(w):
    return (w["y"] + w["y2"]) / 2


def group_lines(words, page_width=None):
    """词 → 行：按基线聚合；行内若出现远超正常词距的横向大间隙（页边栏、
    时间戳、装饰元素与正文的间隔），在该处拆成两个行片段——防止边栏文字
    与正文拼成一句（实测边栏-正文间隙可达 90+ pt，正常词距约 2 pt）。"""
    if not words:
        return []
    ws = sorted(words, key=lambda w: (cy(w), cx(w)))
    lines = []
    for w in ws:
        placed = False
        for ln in lines:
            avg = sum(cy(t) for t in ln) / len(ln)
            if abs(cy(w) - avg) < 0.6 * max(w["y2"] - w["y"], 6.0):
                ln.append(w)
                placed = True
                break
        if not placed:
            lines.append([w])
    split_lines = []
    for ln in lines:
        ln.sort(key=cx)
        gaps = [ln[i + 1]["x"] - ln[i]["x2"] for i in range(len(ln) - 1)]
        med = sorted(gaps)[len(gaps) // 2] if gaps else 2.0
        thresh = max(0.015 * page_width if page_width else 9.0, 5.0 * med, 10.0)
        cur = [ln[0]]
        for i, g in enumerate(gaps):
            if g > thresh:
                split_lines.append(cur)
                cur = [dict(ln[i + 1], _xgap=round(g, 1))]  # 片段起点记录缝宽
            else:
                cur.append(ln[i + 1])
        split_lines.append(cur)
    split_lines.sort(key=lambda ln: (max(cy(w) for w in ln), min(cx(w) for w in ln)))
    return split_lines


def reconstruct_subsup(ln):
    """Merge small raised/lowered words into the previous word as sub/superscript."""
    if len(ln) < 2:
        return " ".join(w["text"] for w in ln)
    hs = sorted(w["y2"] - w["y"] for w in ln)
    H = hs[len(hs) // 2] if hs else 8.0
    ys = sorted(cy(w) for w in ln)
    Y = ys[len(ys) // 2] if ys else 0.0
    out = []
    for w in ln:
        ht = w["y2"] - w["y"]
        dy = cy(w) - Y
        if out and ht < 0.8 * H and abs(dy) > 0.18 * H:
            kind = SUP if dy < 0 else SUB
            out[-1] = out[-1] + w["text"].translate(kind)
        else:
            out.append(w["text"])
    return " ".join(out)


def line_text(ln):
    return reconstruct_subsup(ln)


def line_bbox(ln):
    return [min(w["x"] for w in ln), min(w["y"] for w in ln),
            max(w["x2"] for w in ln), max(w["y2"] for w in ln)]


def median_height(ln):
    hs = sorted(w["y2"] - w["y"] for w in ln)
    return hs[len(hs) // 2] if hs else 8.0


HEAD_RE = re.compile(r"^\s*(\d+(?:\.\d+)*\.?)\s+(.*)$")
CAP_RE = re.compile(r"^\s*(Fig(?:ure)?\.?|Table\s*\d+|Scheme\s*\d+|图\s*\d+|表\s*\d+)\b", re.I)
KNOWN_HEAD = {"abstract", "introduction", "results and discussion", "conclusion",
              "conclusions", "references", "methods", "experimental", "experimental section",
              "acknowledgements", "acknowledgments", "supporting information",
              "摘要", "引言", "结果与讨论", "结论", "参考文献", "方法", "致谢", "附录"}


def classify_line(text, h_median):
    low = text.strip().lower()
    m = HEAD_RE.match(text)
    if m:
        num_str = m.group(1).rstrip(".")
        rest = m.group(2).strip()
        try:
            num = int(num_str.split(".")[0])
        except ValueError:
            num = 99
        has_period = m.group(1).endswith(".")
        is_known = any(k in rest.lower() for k in KNOWN_HEAD)
        # section headings use "2." with a trailing period, or start with a known heading word;
        # references ("1 J. Zhang") and numbered sentences ("10 mA cm-2") do neither
        if num <= 20 and len(rest) <= 60 and (has_period or is_known):
            return "heading", len(num_str.split(".")), rest
        return "body", None, text.strip()
    if low in KNOWN_HEAD:
        return "heading", 1, text.strip()
    if CAP_RE.match(text):
        return "caption", None, text.strip()
    if sum(1 for c in text if c in MATH_CHARS) >= 3 and len(text) < 200:
        return "formula", None, text.strip()
    return "body", None, text.strip()


def looks_like_table_grid(lines):
    """consecutive lines (>=3) whose word x-centers align to a shared tight grid
    -> markdown table. Conservative on purpose: misjudging prose as a table
    hurts more than missing a table."""
    if len(lines) < 3:
        return None
    rows = []
    for ln in lines:
        if len(ln) < 3:
            return None
        rows.append([(cx(w), w["text"]) for w in ln])
    all_x = sorted(x for r in rows for x, _ in r)
    cols = []
    for x in all_x:
        if not cols or x - cols[-1][-1] > 20:
            cols.append([x])
        else:
            cols[-1].append(x)
    good = [c for c in cols if len(c) >= 0.7 * len(rows) and (max(c) - min(c)) <= 12.0]
    if len(good) < 2:
        return None
    centers = [sum(c) / len(c) for c in good]
    md_rows = []
    for r in rows:
        cells = ["" for _ in centers]
        for x, t in r:
            best = min(range(len(centers)), key=lambda i: abs(centers[i] - x))
            cells[best] = (cells[best] + " " + t).strip()
        if any(len(c.split()) > 4 for c in cells):
            return None
        md_rows.append("| " + " | ".join(cells) + " |")
    sep = "| " + " | ".join(["---"] * len(centers)) + " |"
    return "\n".join([md_rows[0], sep] + md_rows[1:])


# ---------- paragraph merging ----------

def merge_paragraphs(line_items):
    """Merge consecutive body lines into paragraphs.

    A new paragraph starts when:
      - the item is not 'body', or
      - vertical gap before this line is large (> 1.7x median interline gap), or
      - the line is indented AND the previous line ended a sentence.
    Dehyphenation: a line ending in '-' joins the next word directly.
    """
    gaps = []
    for a, b in zip(line_items, line_items[1:]):
        if a["page"] == b["page"]:
            g = b["bbox"][1] - a["bbox"][3]
            if g > 0:
                gaps.append(g)
    g0 = sorted(gaps)[len(gaps) // 2] if gaps else 3.0

    paras = []
    cur = None
    for it in line_items:
        if it["type"] != "body":
            if cur:
                paras.append(cur)
                cur = None
            it["parts"] = [dict(it)]
            paras.append(it)
            continue
        if cur is None:
            cur = dict(it)
            cur["parts"] = [it]
            continue
        prev = cur["parts"][-1]
        same_page = prev["page"] == it["page"]
        vgap = it["bbox"][1] - prev["bbox"][3] if same_page else 1e9
        prev_text = prev["text"].rstrip()
        indented = it["indent"] > 0.012
        broke_sentence = prev_text.endswith(SENT_END)
        big_gap = same_page and vgap > max(1.7 * g0, 0.45 * prev["height"])
        # 页眉/页脚行与正文行不并段：margin 归属变化即切段（页眉页脚分离）
        margin_switch = it.get("margin") != prev.get("margin")
        # 行内大缝拆出的片段不并段（页边栏/装饰元素与正文不拼成一句）
        frag_split = bool(it.get("x_gap_before"))
        # 跨版式区（XY-cut 切出的区域）不并段；唯一例外是两个**窄栏区**之间的
        # 栏底→栏顶续行（vgap 大幅为负）。通栏区（标题/摘要，span ≥ 0.6 页宽）
        # 不参与跨区并段——边栏底部行在几何上与栏底同形，只能靠栏宽区分
        cross_region = it.get("region") != prev.get("region")
        both_narrow = (prev.get("rspan", 1.0) < 0.6 and it.get("rspan", 1.0) < 0.6)
        col_wrap = same_page and both_narrow and vgap < -0.15 * (prev.get("ph") or 800)
        new_para = ((not same_page) or big_gap or (indented and broke_sentence)
                    or margin_switch or frag_split or (cross_region and not col_wrap))
        if new_para:
            paras.append(cur)
            cur = dict(it)
            cur["parts"] = [it]
        else:
            cur["parts"].append(it)
            cur["bbox"] = [min(cur["bbox"][0], it["bbox"][0]), min(cur["bbox"][1], it["bbox"][1]),
                           max(cur["bbox"][2], it["bbox"][2]), max(cur["bbox"][3], it["bbox"][3])]
    if cur:
        paras.append(cur)

    # absorb unfinished captions: a caption that does not end a sentence
    # continues into the following body unit(s) until it does
    merged = []
    for p in paras:
        if (merged and merged[-1]["type"] == "caption" and p["type"] == "body"
                and not merged[-1]["text"].rstrip().endswith(SENT_END)):
            prev = merged[-1]
            vgap = p["bbox"][1] - prev["bbox"][3] if p["page"] == prev["page"] else None
            both_narrow = (prev.get("rspan", 1.0) < 0.6 and p.get("rspan", 1.0) < 0.6)
            absorbable = (p["page"] != prev["page"]
                          or p.get("region") == prev.get("region")
                          or (both_narrow and vgap is not None
                              and vgap < -0.15 * (prev.get("ph") or 800)))
            if not absorbable:
                merged.append(p)
                continue
            prev["parts"].extend(p.get("parts", [p]))
            prev["bbox"] = [min(prev["bbox"][0], p["bbox"][0]), min(prev["bbox"][1], p["bbox"][1]),
                            max(prev["bbox"][2], p["bbox"][2]), max(prev["bbox"][3], p["bbox"][3])]
        else:
            merged.append(p)
    paras = merged

    # join line texts with dehyphenation; line-level margin + order-suspect flags
    for p in paras:
        text = ""
        for part in p["parts"]:
            t = part["text"]
            if text.endswith("-") and not text.endswith(" -"):
                text = text[:-1] + t
            else:
                text = (text + " " + t).strip()
        p["text"] = text
        # only prose-like blocks can continue across a page; headings/tables do not
        p["continues_next_page"] = bool(p["type"] in ("body", "caption")
                                        and p["parts"] and not p["text"].rstrip().endswith(SENT_END))
        margins = {part.get("margin") for part in p["parts"]}
        p["margin"] = margins.pop() if len(margins) == 1 else None
        starts = sorted(part["bbox"][0] for part in p["parts"])
        if len(p["parts"]) >= 3 and starts[-1] - starts[0] > 90:
            p["order_suspect"] = True  # line starts in two distant x clusters: possible column interleaving
        del p["parts"]
    return paras


# ---------- per-page processing ----------

def _gaps(words, axis, min_gap):
    """在 axis（'x' 或 'y'）方向上找所有“无词跨越”的间隙，按宽度降序。
    任何词盒都不跨过该间隙——这是 XY-cut 的合法性条件。"""
    if len(words) < 2:
        return []
    a1, a2 = (("x", "x2") if axis == "x" else ("y", "y2"))
    ws = sorted(words, key=lambda w: w[a1])
    out = []
    max_end = ws[0][a2]
    for i in range(1, len(ws)):
        gap = ws[i][a1] - max_end
        if gap >= min_gap:
            out.append((max_end, ws[i][a1]))
        max_end = max(max_end, ws[i][a2])
    out.sort(key=lambda g: g[1] - g[0], reverse=True)
    return out


def xy_cut(words, page_width, depth=0):
    """递归 XY-cut（Nagy & Seth 1984 的经典版式切分）：每个区域先尝试 x 切（栏），
    再尝试 y 切（带）；候选间隙按宽度降序逐个尝试，直到两侧规模都合法；
    超宽净缝（≥6×最小缝宽）允许切出极小侧（页边栏、页码等孤立元素）。
    都切不动则该区域作为整体返回（内部再按行组织）。混排页上通栏摘要会横跨
    任何栏间缝隙 → 页面级 x 切非法 → 先 y 切出通栏区与双栏区 → 双栏区再 x 切。
    返回按阅读顺序排列的词区列表。"""
    if len(words) < 12 or depth >= 8:
        return [words]
    min_side = max(4, int(0.03 * len(words)))
    hs = sorted(w["y2"] - w["y"] for w in words)
    h_med = hs[len(hs) // 2] if hs else 8.0
    for axis, min_g in (("x", max(0.012 * page_width, 8.0)),
                        ("y", max(1.1 * h_med, 5.0))):
        for g in _gaps(words, axis, min_g):
            side_req = 1 if (g[1] - g[0]) >= 6 * min_g else min_side
            cut = (g[0] + g[1]) / 2
            if axis == "x":
                side_a = [w for w in words if w["x2"] <= cut]
                side_b = [w for w in words if w["x"] >= cut]
            else:
                side_a = [w for w in words if w["y2"] <= cut]
                side_b = [w for w in words if w["y"] >= cut]
            if len(side_a) >= side_req and len(side_b) >= side_req \
                    and len(side_a) + len(side_b) == len(words):
                return xy_cut(side_a, page_width, depth + 1) + xy_cut(side_b, page_width, depth + 1)
    return [words]


def margin_zone_of(bbox, page_height):
    if bbox[1] < 0.08 * page_height:
        return "top"
    if bbox[3] > 0.92 * page_height:
        return "bottom"
    return None


def resolve_margins(items, total_pages):
    """页眉页脚判定（跨页复现法）：页边带内的行，其文本（去数字归一化）在 ≥2 页
    同一位置复现 → 判定为页眉/页脚（期刊页眉页脚逐页复现；正文行不会）。
    单页文档退化为“页边带 + 短行”。一次性内容（摘要末行 DOI 注、段末短行）
    不再被位置启发式误伤。"""
    from collections import defaultdict
    pages_of = defaultdict(set)
    for it in items:
        if it.get("margin_zone"):
            key = re.sub(r"\d+", "", it["text"].lower()).strip()
            pages_of[(it["margin_zone"], key)].add(it["page"])
    for it in items:
        zone = it.pop("margin_zone", None)
        it["margin"] = None
        if not zone:
            continue
        key = re.sub(r"\d+", "", it["text"].lower()).strip()
        recurrent = len(pages_of.get((zone, key), ())) >= 2
        short_single = total_pages == 1 and len(it["text"].split()) <= 8
        if recurrent or short_single:
            it["margin"] = zone


def page_line_items(p):
    words = [w for w in p["words"] if not is_rotated(w) and w["x2"] >= 0.04 * p["width"]]
    if not words:
        return []
    all_h = sorted(w["y2"] - w["y"] for w in words)
    h_median = all_h[len(all_h) // 2] if all_h else 8.0
    items = []
    # 递归 XY-cut 得到按阅读顺序排列的词区；每区内部行化
    for ri, region in enumerate(xy_cut(words, p["width"])):
        col_lines = group_lines(region, p["width"])
        rspan = (max(w["x2"] for w in region) - min(w["x"] for w in region)) / p["width"]
        col_left = min(w["x"] for w in region)
        i = 0
        while i < len(col_lines):
            grid = looks_like_table_grid(col_lines[i:i + 8])
            if grid:
                seg = col_lines[i:i + 8]
                bbox = line_bbox([w for ln in seg for w in ln])
                items.append({"type": "table", "level": None, "text": grid, "bbox": bbox,
                              "height": median_height(col_lines[i]), "page": p["page"], "indent": 0.0,
                              "region": ri, "ph": p["height"], "rspan": rspan,
                              "margin_zone": margin_zone_of(bbox, p["height"])})
                i += min(8, len(col_lines[i:i + 8]))
                continue
            ln = col_lines[i]
            txt = line_text(ln)
            i += 1
            if not txt.strip():
                continue
            typ, level, _ = classify_line(txt, h_median)
            indent = max(0.0, (min(w["x"] for w in ln) - col_left) / p["width"])
            bbox = line_bbox(ln)
            it = {"type": typ, "level": level, "text": txt, "bbox": bbox,
                  "height": median_height(ln), "page": p["page"], "indent": indent,
                  "region": ri, "ph": p["height"], "rspan": rspan,
                  "margin_zone": margin_zone_of(bbox, p["height"])}
            if ln[0].get("_xgap"):
                it["x_gap_before"] = ln[0]["_xgap"]  # 行内大缝起点：禁止跨缝并段
            if typ == "formula":
                m = re.search(r"\((\d+[a-z]?)\)\s*$", txt)
                if m:
                    it["eq"] = m.group(1)
            items.append(it)
    return items


# ---------- id assignment ----------

PREFIX = {"heading": "H", "body": "P", "caption": "C", "table": "T", "formula": "F"}


def assign_ids(blocks):
    counters = {"H": 0, "P": 0, "C": 0, "T": 0, "F": 0, "R": 0}
    in_refs = False
    for b in blocks:
        t = b["type"]
        if t == "heading" and b["text"].strip().lower() in ("references", "参考文献"):
            in_refs = True
        if in_refs and t == "body" and not b.get("margin"):
            t = "reference"
            b["type"] = t
        key = PREFIX.get(t, "R")
        counters[key] += 1
        b["id"] = f"{key}{counters[key]}"
    return blocks


# ---------- reference entry splitting ----------

REF_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(\d{1,3})\s+(?=[A-Z])")


def split_reference_entries(blocks):
    """数字编号式参考文献（RSC/ACS 等）：跨行/跨栏误并的条目按
    '句末. 编号 作者大写姓氏' 模式拆成逐条条目。仅在 reference 块内生效。"""
    out = []
    for b in blocks:
        if b["type"] != "reference" or not b.get("text"):
            out.append(b)
            continue
        text = b["text"]
        cuts = [m.start() for m in REF_SPLIT_RE.finditer(text)]
        cuts = [c for c in cuts if text[c:].lstrip()[:4].split()[0].isdigit()]
        if len(cuts) <= 0:
            out.append(b)
            continue
        bounds = [0] + cuts + [len(text)]
        for i in range(len(bounds) - 1):
            piece = text[bounds[i]:bounds[i + 1]].strip()
            if not piece:
                continue
            nb = dict(b)
            nb["text"] = piece
            if i > 0:
                nb["id"] = b["id"] + f".{i}"
                nb["split_from"] = b["id"]
            out.append(nb)
    return out


# ---------- markdown rendering ----------

def build_markdown(blocks):
    lines = []
    for b in blocks:
        tag = f"<!-- {b['id']} p{b['page']} -->"
        if b["type"] == "heading":
            lines.append(f"\n{'#' * (b['level'] or 1)} {b['text']} {tag}\n")
        elif b["type"] == "caption":
            lines.append(f"> {b['text']} {tag}\n")
        elif b["type"] == "formula":
            lines.append(f"$$\n{b['text']}\n$$ {tag}\n")
        elif b["type"] == "table":
            lines.append(f"{b['text']}\n{tag}\n")
        elif b["type"] == "reference":
            lines.append(f"{b['text']} {tag}\n")
        else:
            lines.append(f"{b['text']} {tag}\n\n")
    return "\n".join(lines)


# ---------- OCR ----------

def ocr_pipeline(pdf):
    """Render + OCR. Intermediates go to uniquely-named files in the temp root
    (no subdir: restricted sandboxes may allow writes only at the temp root;
    poppler/tesseract may also fail on non-ASCII paths, so stage an ASCII copy)."""
    pages = []
    tmp = tempfile.gettempdir()
    prefix = "pdfparse_%d_" % os.getpid()
    staged = os.path.join(tmp, prefix + "src.pdf")
    try:
        shutil.copyfile(pdf, staged)
        r = run(["pdftoppm", "-r", "300", "-png", staged, os.path.join(tmp, prefix + "pg")])
        if r.returncode != 0:
            log("WARN pdftoppm failed; OCR unavailable")
            return pages
        langs = ["eng+chi_sim", "eng"]
        pngs = sorted(f for f in os.listdir(tmp) if f.startswith(prefix + "pg") and f.endswith(".png"))
        for i, f in enumerate(pngs):
            words = []
            for lang in langs:
                base = os.path.join(tmp, os.path.splitext(f)[0])
                try:
                    rr = run(["tesseract", os.path.join(tmp, f), base, "-l", lang, "tsv"])
                except FileNotFoundError:
                    log("WARN tesseract not found; OCR unavailable")
                    return pages
                tsv = base + ".tsv"
                if rr.returncode == 0 and os.path.exists(tsv):
                    words = parse_tsv(tsv)
                    if words:
                        break
            if words:
                pages.append({"page": i + 1, "width": 2480, "height": 3508, "words": words, "ocr": True})
        return pages
    except (OSError, shutil.Error) as e:
        log(f"WARN OCR staging failed: {e}")
        return pages
    finally:
        for f in os.listdir(tmp):
            if f.startswith(prefix):
                try:
                    os.remove(os.path.join(tmp, f))
                except OSError:
                    pass


# ---------- main ----------

def parse_pdf(pdf, out_dir, force_ocr=False):
    os.makedirs(out_dir, exist_ok=True)
    # text layer via stdout: no intermediate files, no path-encoding issues
    # (capture bytes and decode as UTF-8 ourselves: locale codecs may be GBK etc.)
    staged = None
    src = pdf
    try:
        if not pdf.isascii():
            tmp = tempfile.gettempdir()
            staged = os.path.join(tmp, "pdfparse_%d_src.pdf" % os.getpid())
            shutil.copyfile(pdf, staged)
            src = staged
    except (OSError, shutil.Error):
        staged = None
        src = pdf
    try:
        r = subprocess.run(["pdftotext", "-bbox", src, "-"], capture_output=True)
    finally:
        if staged:
            try:
                os.remove(staged)
            except OSError:
                pass
    content = r.stdout.decode("utf-8", errors="replace") if r.returncode == 0 else ""
    pages = parse_bbox_content(content) if content else []
    total_words = sum(len(p["words"]) for p in pages)
    ocr_used = False
    if total_words < 20 or force_ocr:
        pages = ocr_pipeline(pdf)
        ocr_used = True

    items = []
    for p in pages:
        items.extend(page_line_items(p))
    resolve_margins(items, len(pages))
    blocks = merge_paragraphs(items)
    blocks = assign_ids(blocks)
    blocks = split_reference_entries(blocks)
    for b in blocks:
        b.pop("indent", None)
        b.pop("height", None)
        b.pop("region", None)
        b.pop("ph", None)
        b.pop("rspan", None)
        b.pop("x_gap_before", None)
        b["bbox"] = [round(v, 1) for v in b["bbox"]]

    counts = {}
    for b in blocks:
        counts[b["type"]] = counts.get(b["type"], 0) + 1
    layout = {
        "source": pdf,
        "ocr_used": ocr_used,
        "stats": {"pages": len(pages),
                  "words": sum(len(p["words"]) for p in pages),
                  "blocks": counts},
        "pages_brief": [{"page": p["page"], "width": p["width"], "height": p["height"],
                         "words": len(p["words"])} for p in pages],
        "blocks": blocks,
    }
    with open(os.path.join(out_dir, "layout.json"), "w", encoding="utf-8") as f:
        json.dump(layout, f, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, "parsed.md"), "w", encoding="utf-8") as f:
        f.write(build_markdown(blocks))
    return layout


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--ocr", action="store_true")
    args = ap.parse_args()
    try:
        layout = parse_pdf(args.pdf, args.out, args.ocr)
        s = layout["stats"]
        log(f"OK pages={s['pages']} words={s['words']} blocks={s['blocks']} ocr={layout['ocr_used']} -> {args.out}")
        return 0
    except FileNotFoundError as e:
        log(f"FATAL missing tool: {e}")
        return 2
    except Exception as e:
        log(f"FATAL {type(e).__name__}: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())

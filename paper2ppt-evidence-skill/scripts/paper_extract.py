#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
paper_extract.py -- paper parsing module of the "paper to academic PPT" skill.

Reads a paper PDF (plus optional auxiliary text materials) and writes
paper_evidence.json: page-anchored text, detected sections, figure/table
captions, numeric claims with units, and best-effort extracted figure bitmap
assets. See INTERFACES.md ("paper_evidence.json" section) for the contract.

CLI:
    paper_extract.py --preflight preflight_report.json --work-dir /app/work \
        --out /app/work/paper_evidence.json [--pdf FILE] [--material FILE]... \
        [--ocr-auto] [--render-pages]

Design rules (from INTERFACES.md):
  * Python 3.8+, stdlib core; optional deps probed at runtime, never assumed.
  * Text extraction cascade: fitz -> pdfplumber -> pypdf -> pdftotext -layout
    -> stdlib zlib FlateDecode stream scan. The used level is recorded in
    ``extractor_used``; failed higher-priority levels are recorded as
    EXTRACTOR_FAILED uncertainties.
  * Encrypted PDFs: status "encrypted", no fabricated text, ENCRYPTED_PDF.
  * Scanned heuristic: mean chars/page < 80 and page_count > 0 -> status
    "scanned"; with --ocr-auto and tesseract + a renderer (fitz or pdftoppm)
    available, pages are rendered at 200 dpi and OCRed via the tesseract CLI
    (extractor_used "ocr"), otherwise SCANNED_PDF_OCR_UNAVAILABLE is recorded.
  * Never crashes on a single bad document: that document gets status
    "error" + uncertainty, the rest continue.
  * Exit codes: 0 = ok / degraded-ok, 1 = fatal input error.
"""

import argparse
import hashlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import zlib

# --------------------------------------------------------------------------
# Optional dependency probes (never assumed, never required)
# --------------------------------------------------------------------------
try:
    import fitz as _fitz  # PyMuPDF
except Exception:
    _fitz = None
try:
    import pdfplumber as _pdfplumber
except Exception:
    _pdfplumber = None
try:
    import pypdf as _pypdf
except Exception:
    _pypdf = None
try:
    from PIL import Image as _PILImage
except Exception:
    _PILImage = None

PDFTOTEXT = shutil.which("pdftotext")
PDFTOPPM = shutil.which("pdftoppm")
PDFINFO = shutil.which("pdfinfo")
TESSERACT = shutil.which("tesseract")

SCANNED_MEAN_CHARS = 80.0
MAX_NUMERIC_CLAIMS = 400
CAPTION_MAX_CHARS = 600
MIN_ASSET_PX = 40
CROP_PAGE_FRACTION = 2.0 / 3.0  # crop at most the upper 2/3 above the caption

# --------------------------------------------------------------------------
# Regexes / vocabularies
# --------------------------------------------------------------------------
SECTION_NUMBERED = re.compile(r'^\s*(\d+(?:\.\d+)*)\s+([A-Z][\w].{0,80})$')
SECTION_NUMBERED_CJK = re.compile(
    u'^\\s*(\\d+(?:\\.\\d+)*)\\s+([\u4e00-\u9fff][^。\n]{0,40})$')
COMMON_SECTION_WORDS = set([
    "abstract", "introduction", "background", "related work", "preliminaries",
    "method", "methods", "methodology", "approach", "experiments",
    "experimental setup", "experiment", "evaluation", "results",
    "results and discussion", "discussion", "analysis", "conclusion",
    "conclusions", "conclusion and future work", "references", "bibliography",
    "acknowledgments", "acknowledgements", "appendix", "limitations",
    u"摘要", u"引言", u"概述", u"背景", u"相关工作", u"方法", u"方法学",
    u"实验", u"实验设置", u"结果", u"结果与讨论", u"讨论", u"分析",
    u"结论", u"结论与展望", u"参考文献", u"致谢", u"附录", u"局限性",
])
CAPTION_RE = re.compile(
    r'^\s*(Figure|Fig\.?|FIGURE|图|Table|TABLE|表)\s*([A-Z]?\d+)\b',
    re.MULTILINE)
FIG_WORDS = ("Figure", "Fig", "Fig.", "FIGURE", u"图")
SCHEMATIC_KW = ("schematic", "architecture", "pipeline", "framework",
                "overview", "diagram", "workflow",
                u"示意", u"框架", u"流程")
DATA_KW = ("result", "performance", "accuracy", "comparison", "evaluation",
           "curve", "ablation", "benchmark",
           u"实验", u"结果", u"对比")

CLAIM_PATTERNS = [
    ("pm", re.compile(r'(?<![\w.])(\d+(?:\.\d+)?)\s*±\s*(\d+(?:\.\d+)?)\s*(%?)')),
    ("pval", re.compile(r'(?i)\bp\s*<\s*(0?\.\d+)')),
    ("metric", re.compile(
        r'(?i)\b(F1-?score|F1|BLEU-?\d?|ROUGE(?:-[A-Za-z0-9]+)?|AUC|accuracy|'
        r'precision|recall)\b\s*(?:score)?\s*'
        r'(?:of|=|:|is|by|to|at|reached|achieves?)?\s*(\d+(?:\.\d+)?)\s*(%?)')),
    ("percent", re.compile(r'(?<![\w.])(\d+(?:\.\d+)?)\s*%')),
    ("time", re.compile(
        r'(?<![\w.])(\d+(?:\.\d+)?)\s*'
        r'(ms|milliseconds?|seconds?|secs?|minutes?|mins?|hours?|hrs?|min|s|h)\b',
        re.IGNORECASE)),
    ("size", re.compile(
        r'(?<![\w.])(\d+(?:\.\d+)?)\s*(KB|MB|GB|TB|KiB|MiB|GiB|TiB)\b')),
    ("magnitude", re.compile(r'(?<![\w.])(\d+(?:\.\d+)?)([KMGB])(?![A-Za-z])')),
    ("mult", re.compile(r'(?<![\w.])(\d+(?:\.\d+)?)\s*[×xX]\s*(\d+(?:\.\d+)?)?')),
]


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
def run_cmd(cmd, timeout=120):
    """Run a command; never raises. Returns (rc, stdout, stderr)."""
    try:
        proc = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace", timeout=timeout)
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except FileNotFoundError:
        return 127, "", "executable not found: %s" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "", "timeout after %ss" % timeout
    except Exception as exc:  # pragma: no cover - defensive
        return 1, "", "spawn failed: %s" % exc


def uentry(code, severity, message):
    return {"code": code, "severity": severity, "message": message}


def _err(exc):
    return ("%s: %s" % (type(exc).__name__, exc))[:200]


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def read_text(path):
    return read_bytes(path).decode("utf-8", "replace")


def write_json(path, obj):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def capabilities():
    return {
        "python": sys.version.split()[0],
        "fitz": _fitz is not None,
        "pdfplumber": _pdfplumber is not None,
        "pypdf": _pypdf is not None,
        "PIL": _PILImage is not None,
        "pdftotext": PDFTOTEXT,
        "pdftoppm": PDFTOPPM,
        "pdfinfo": PDFINFO,
        "tesseract": TESSERACT,
    }


def cli_safe_path(path, assets_dir):
    """poppler CLIs may fail on non-ASCII Windows paths; copy to an ASCII
    scratch name when needed. Returns the path to hand to the CLI."""
    try:
        path.encode("ascii")
        return path
    except UnicodeEncodeError:
        pass
    if os.name != "nt":
        return path
    safe_dir = os.path.join(assets_dir, "_tmp_cli")
    try:
        os.makedirs(safe_dir, exist_ok=True)
        digest = hashlib.md5(os.path.abspath(path).encode("utf-8")).hexdigest()[:10]
        safe = os.path.join(safe_dir, "in_%s.pdf" % digest)
        if (not os.path.isfile(safe)
                or os.path.getsize(safe) != os.path.getsize(path)):
            shutil.copyfile(path, safe)
        return safe
    except Exception:
        return path


def cleanup_cli_tmp(assets_dir):
    shutil.rmtree(os.path.join(assets_dir, "_tmp_cli"), ignore_errors=True)


# --------------------------------------------------------------------------
# stdlib zlib FlateDecode stream scan (last-resort text extraction)
# --------------------------------------------------------------------------
_WS1 = b" \t\r\n\x0c\x00"


def _op_at(data, i, op):
    if data[i:i + len(op)] != op:
        return False
    if i > 0 and data[i - 1:i] not in _WS1 and data[i - 1:i] not in b"[]<>()/":
        return False
    j = i + len(op)
    if j < len(data) and data[j:j + 1] not in _WS1 + b"[]<>()/":
        return False
    return True


def _decode_pdf_bytes(b):
    if b.startswith(b"\xfe\xff"):
        try:
            return b[2:].decode("utf-16-be", "replace")
        except Exception:
            pass
    if len(b) >= 4 and len(b) % 2 == 0 and all(x == 0 for x in b[0::2]):
        try:
            return b.decode("utf-16-be", "replace")
        except Exception:
            pass
    return b.decode("latin-1", "replace")


def _scan_literal(data, i):
    """data[i] == '('. Returns (decoded_string, index_after_closing_paren)."""
    depth = 1
    j = i + 1
    n = len(data)
    buf = bytearray()
    while j < n and depth > 0:
        c = data[j]
        if c == 0x5C:  # backslash
            if j + 1 >= n:
                j += 1
                break
            nxt = data[j + 1]
            if nxt in b"nrtbf":
                buf.append({ord("n"): 10, ord("r"): 13, ord("t"): 9,
                            ord("b"): 8, ord("f"): 12}[nxt])
                j += 2
            elif nxt in b"()\\":
                buf.append(nxt)
                j += 2
            elif 0x30 <= nxt <= 0x37:  # octal escape \ddd (1-3 digits)
                k = j + 1
                val = 0
                cnt = 0
                while k < n and cnt < 3 and 0x30 <= data[k] <= 0x37:
                    val = val * 8 + (data[k] - 0x30)
                    k += 1
                    cnt += 1
                buf.append(val & 0xFF)
                j = k
            elif nxt in (0x0D, 0x0A):  # line continuation
                j += 2
                if nxt == 0x0D and j < n and data[j] == 0x0A:
                    j += 1
            else:
                buf.append(nxt)
                j += 2
        elif c == 0x28:  # (
            depth += 1
            buf.append(c)
            j += 1
        elif c == 0x29:  # )
            depth -= 1
            if depth > 0:
                buf.append(c)
            j += 1
        else:
            buf.append(c)
            j += 1
    return _decode_pdf_bytes(bytes(buf)), j


def _scan_hex(data, i):
    """data[i] == '<' (and not '<<'). Returns (raw_bytes, index_after_>) or
    (None, i)."""
    j = i + 1
    n = len(data)
    hexchars = bytearray()
    while j < n and data[j] != 0x3E:  # >
        c = data[j]
        if c in b"0123456789abcdefABCDEF":
            hexchars.append(c)
        elif c in b" \t\r\n":
            pass
        else:
            return None, i
        j += 1
    if j >= n or not hexchars:
        return None, i
    if len(hexchars) % 2:
        hexchars.append(ord("0"))
    try:
        raw = bytes(hexchars).decode("ascii")
        return bytes.fromhex(raw), j + 1
    except Exception:
        return None, i


def _scan_tj_array(data, i):
    """data[i] == '['. Returns (list_of_strings, index_after_]) or (None, i)."""
    parts = []
    j = i + 1
    n = len(data)
    limit = i + 200000
    while j < n and j < limit:
        c = data[j]
        if c == 0x28:  # (
            s, j = _scan_literal(data, j)
            parts.append(s)
            continue
        if c == 0x3C and data[j:j + 2] != b"<<":
            hs, j2 = _scan_hex(data, j)
            if hs is None:
                return None, i
            parts.append(_decode_pdf_bytes(hs))
            j = j2
            continue
        if c == 0x5D:  # ]
            return parts, j + 1
        if c in b"0123456789+-. \t\r\n":
            j += 1
            continue
        return None, i
    return None, i


def _extract_text_ops(data):
    """Extract text-showing operands (Tj / TJ / ' / ") from a PDF content
    stream. Inserts newlines at Td/TD/T*/Tm/ET for a rough line structure."""
    out = []
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        if b == 0x28:  # ( ... )
            s, i = _scan_literal(data, i)
            j = i
            while j < n and data[j:j + 1] in _WS1:
                j += 1
            op2 = data[j:j + 2]
            op1 = data[j:j + 1]
            if op2 in (b"Tj", b"TJ") and _op_at(data, j, op2):
                out.append(s)
            elif op1 in (b"'", b'"'):
                out.append("\n")
                out.append(s)
        elif b == 0x3C and data[i:i + 2] != b"<<":  # <hex>
            hs, i2 = _scan_hex(data, i)
            if hs is not None:
                j = i2
                while j < n and data[j:j + 1] in _WS1:
                    j += 1
                if data[j:j + 2] in (b"Tj", b"TJ") and _op_at(data, j, data[j:j + 2]):
                    out.append(_decode_pdf_bytes(hs))
                    i = i2
                elif data[j:j + 1] in (b"'", b'"'):
                    out.append("\n")
                    out.append(_decode_pdf_bytes(hs))
                    i = i2
        elif b == 0x5B:  # [ ... ] TJ
            arr, i2 = _scan_tj_array(data, i)
            if arr is not None:
                j = i2
                while j < n and data[j:j + 1] in _WS1:
                    j += 1
                if data[j:j + 2] == b"TJ" and _op_at(data, j, b"TJ"):
                    out.append("".join(arr))
                    i = i2
        else:
            for op in (b"Td", b"TD", b"T*", b"Tm", b"ET"):
                if _op_at(data, i, op):
                    out.append("\n")
                    i += len(op)
                    break
        i += 1
    return "".join(out).replace("\r", "\n")


def _stream_to_text(body):
    m = re.search(rb"stream\r?\n", body)
    if not m:
        return ""
    start = m.end()
    end = body.find(b"endstream", start)
    if end == -1:
        return ""
    data = body[start:end]
    if data.endswith(b"\r\n"):
        data = data[:-2]
    elif data.endswith(b"\n") or data.endswith(b"\r"):
        data = data[:-1]
    if b"FlateDecode" in body:
        try:
            data = zlib.decompress(data)
        except Exception:
            try:
                data = zlib.decompressobj().decompress(data)
            except Exception:
                return ""
    return _extract_text_ops(data)


def stdlib_zlib_pages(raw):
    """Last-resort extraction: parse objects, map /Type /Page -> /Contents
    streams, inflate FlateDecode and pull Tj/TJ text operands.
    Returns (pages_list, page_count)."""
    objs = {}
    for m in re.finditer(rb"(\d+)\s+(\d+)\s+obj\b", raw):
        num = int(m.group(1))
        start = m.end()
        end = raw.find(b"endobj", start)
        if end == -1:
            continue
        objs[num] = raw[start:end]
    kids_order = []
    for num, body in objs.items():
        if re.search(rb"/Type\s*/Pages\b", body):
            mk = re.search(rb"/Kids\s*\[(.*?)\]", body, re.S)
            if mk:
                kids_order = [int(x) for x in
                              re.findall(rb"(\d+)\s+\d+\s+R", mk.group(1))]
    page_dicts = {}
    for num, body in objs.items():
        if re.search(rb"/Type\s*/Page\b", body):
            page_dicts[num] = body
    if kids_order:
        page_nums = [k for k in kids_order if k in page_dicts]
        for k in sorted(page_dicts):
            if k not in page_nums:
                page_nums.append(k)
    else:
        page_nums = sorted(page_dicts)
    texts = []
    for num in page_nums:
        body = page_dicts[num]
        refs = []
        mc = re.search(rb"/Contents\s*\[(.*?)\]", body, re.S)
        if mc:
            refs = [int(x) for x in re.findall(rb"(\d+)\s+\d+\s+R", mc.group(1))]
        else:
            mc = re.search(rb"/Contents\s+(\d+)\s+\d+\s+R", body)
            if mc:
                refs = [int(mc.group(1))]
        parts = []
        for r in refs:
            if r in objs:
                t = _stream_to_text(objs[r])
                if t:
                    parts.append(t)
        texts.append("\n".join(parts))
    if not texts:
        alltxt = []
        for num in sorted(objs):
            t = _stream_to_text(objs[num])
            if t and t.strip():
                alltxt.append(t)
        if alltxt:
            texts = ["\n".join(alltxt)]
    return texts, len(texts)


# --------------------------------------------------------------------------
# Text extraction cascade
# --------------------------------------------------------------------------
def _pdfinfo_pages(path):
    if not PDFINFO:
        return 0
    rc, out, _ = run_cmd([PDFINFO, path], timeout=60)
    if rc != 0:
        return 0
    m = re.search(r"^Pages:\s*(\d+)", out, re.M)
    return int(m.group(1)) if m else 0


def extract_pdf_text(path, raw, assets_dir):
    """Cascade: fitz -> pdfplumber -> pypdf -> pdftotext -layout -> stdlib
    zlib. Returns a result dict, or None if every extractor failed."""
    head = raw[:262144]
    tail = raw[-262144:] if len(raw) > 262144 else b""
    marker = (b"/Encrypt" in head) or (b"/Encrypt" in tail)
    attempts = []

    # --- 1. fitz (PyMuPDF) ---
    if _fitz is not None:
        try:
            doc = _fitz.open(path)
            try:
                if getattr(doc, "is_encrypted", False) or getattr(doc, "needs_pass", False):
                    auth = 0
                    try:
                        auth = doc.authenticate("")
                    except Exception:
                        auth = 0
                    if not auth:
                        attempts.append(("fitz", "encrypted; empty-password auth failed"))
                        return {"encrypted": True, "attempts": attempts}
                pages = []
                for p in doc:
                    try:
                        pages.append(p.get_text("text") or "")
                    except Exception:
                        pages.append("")
                meta = {}
                try:
                    meta = doc.metadata or {}
                except Exception:
                    meta = {}
                pc = doc.page_count
            finally:
                try:
                    doc.close()
                except Exception:
                    pass
            return {"extractor": "fitz", "pages": pages, "page_count": pc,
                    "title": (meta.get("title") or "").strip(),
                    "authors": (meta.get("author") or "").strip(),
                    "attempts": attempts, "encrypted_hint": marker,
                    "encrypted": False}
        except Exception as exc:
            attempts.append(("fitz", _err(exc)))

    # --- 2. pdfplumber ---
    if _pdfplumber is not None:
        try:
            with _pdfplumber.open(path) as pdf:
                pages = []
                for p in pdf.pages:
                    try:
                        pages.append(p.extract_text() or "")
                    except Exception:
                        pages.append("")
                pc = len(pdf.pages)
            return {"extractor": "pdfplumber", "pages": pages, "page_count": pc,
                    "title": "", "authors": "", "attempts": attempts,
                    "encrypted_hint": marker, "encrypted": False}
        except Exception as exc:
            msg = _err(exc)
            attempts.append(("pdfplumber", msg))
            if "encrypt" in msg.lower() or "password" in msg.lower():
                return {"encrypted": True, "attempts": attempts}

    # --- 3. pypdf ---
    if _pypdf is not None:
        try:
            reader = _pypdf.PdfReader(path)
            if getattr(reader, "is_encrypted", False):
                try:
                    reader.decrypt("")
                except Exception:
                    pass
                if reader.is_encrypted:
                    attempts.append(("pypdf", "encrypted; empty-password auth failed"))
                    return {"encrypted": True, "attempts": attempts}
            pages = []
            for pg in reader.pages:
                try:
                    pages.append(pg.extract_text() or "")
                except Exception:
                    pages.append("")
            meta_title = meta_author = ""
            try:
                md = reader.metadata
                if md:
                    meta_title = (getattr(md, "title", "") or "").strip()
                    meta_author = (getattr(md, "author", "") or "").strip()
            except Exception:
                pass
            return {"extractor": "pypdf", "pages": pages,
                    "page_count": len(reader.pages), "title": meta_title,
                    "authors": meta_author, "attempts": attempts,
                    "encrypted_hint": marker, "encrypted": False}
        except Exception as exc:
            msg = _err(exc)
            attempts.append(("pypdf", msg))
            if "encrypt" in msg.lower() or "password" in msg.lower():
                return {"encrypted": True, "attempts": attempts}

    if marker:
        # Encryption marker seen and no library could open it: do not
        # fabricate text via the raw stream scan of encrypted bytes.
        return {"encrypted": True, "attempts": attempts}

    # --- 4. pdftotext -layout ---
    if PDFTOTEXT:
        cli_path = cli_safe_path(path, assets_dir)
        rc, out, err = run_cmd(
            [PDFTOTEXT, "-layout", "-enc", "UTF-8", cli_path, "-"], timeout=120)
        if rc == 0 and out is not None:
            pages = out.split("\f")
            if pages and pages[-1].strip() == "":
                pages.pop()  # artifact of the trailing form feed
            real = _pdfinfo_pages(cli_path)
            if real > len(pages):
                pages += [""] * (real - len(pages))
            return {"extractor": "pdftotext", "pages": pages,
                    "page_count": len(pages), "title": "", "authors": "",
                    "attempts": attempts, "encrypted_hint": marker,
                    "encrypted": False}
        attempts.append(("pdftotext",
                         (err or "").strip()[:160] or ("rc=%d" % rc)))

    # --- 5. stdlib zlib stream scan ---
    try:
        pages, pc = stdlib_zlib_pages(raw)
        return {"extractor": "stdlib_zlib", "pages": pages, "page_count": pc,
                "title": "", "authors": "", "attempts": attempts,
                "encrypted_hint": marker, "encrypted": False}
    except Exception as exc:
        attempts.append(("stdlib_zlib", _err(exc)))
    return None


# --------------------------------------------------------------------------
# Analysis: sections, captions, numeric claims, title/authors
# --------------------------------------------------------------------------
def parse_sections(pages):
    sections = []
    seen = set()
    for pno, text in enumerate(pages, 1):
        if not text:
            continue
        for line in text.splitlines():
            line = line.rstrip()
            if not line.strip():
                continue
            m = SECTION_NUMBERED.match(line)
            if not m:
                m = SECTION_NUMBERED_CJK.match(line)
            if m:
                sid, title = m.group(1), m.group(2).strip()
                segs = sid.split(".")
                try:
                    if any(int(s) > 50 for s in segs):
                        continue  # e.g. years like "2024 ..." at line start
                except ValueError:
                    continue
                if title.endswith("."):
                    continue  # body sentence, not a heading
                if len(title.split()) > 14:
                    continue
                level = sid.count(".") + 1
                key = (sid, title.lower())
                if key in seen:
                    continue
                seen.add(key)
                sections.append({"id": sid, "title": title,
                                 "page": pno, "level": level})
                continue
            s = line.strip()
            if 2 <= len(s) <= 40:
                low = s.lower().rstrip(":").strip()
                if low in COMMON_SECTION_WORDS:
                    key = ("", low)
                    if key in seen:
                        continue
                    seen.add(key)
                    sections.append({"id": "", "title": s.rstrip(":").strip(),
                                     "page": pno, "level": 1})
    return sections


def classify_kind(caption):
    low = caption.lower()
    if any(k in low for k in SCHEMATIC_KW):
        return "schematic_diagram"
    if any(k in low for k in DATA_KW):
        return "experimental_data"
    return "unknown"


def parse_captions(pages):
    figures, tables = [], []
    fig_counts, tab_counts = {}, {}
    for pno, text in enumerate(pages, 1):
        if not text:
            continue
        for m in CAPTION_RE.finditer(text):
            word, num = m.group(1), m.group(2)
            tail = text[m.start():m.start() + CAPTION_MAX_CHARS]
            # the ^\s* of CAPTION_RE may swallow preceding blank lines;
            # drop them before cutting at the next blank line
            lead = len(tail) - len(tail.lstrip())
            tail = tail.lstrip()
            blank = re.search(r"\n[ \t]*\n", tail)
            caption_raw = tail[:blank.start()] if blank else tail
            caption = re.sub(r"\s+", " ", caption_raw).strip()
            is_fig = word in FIG_WORDS
            label = (word + num) if word in (u"图", u"表") else (word + " " + num)
            if is_fig:
                n = fig_counts.get(num, 0)
                fig_counts[num] = n + 1
                fid = "fig:%s" % num + ("" if n == 0 else chr(ord("a") + n - 1))
                figures.append({
                    "figure_id": fid, "label": label,
                    "caption": caption[:CAPTION_MAX_CHARS], "page": pno,
                    "kind": classify_kind(caption),
                    "asset_path": None, "asset_note": "",
                })
            else:
                n = tab_counts.get(num, 0)
                tab_counts[num] = n + 1
                tid = "table:%s" % num + ("" if n == 0 else chr(ord("a") + n - 1))
                after_start = m.start() + lead + len(caption_raw)
                after = text[after_start:after_start + 500]
                tblock = re.sub(r"\s+", " ", after).strip()[:300]
                tables.append({
                    "table_id": tid, "label": label,
                    "caption": caption[:CAPTION_MAX_CHARS], "page": pno,
                    "text_block": tblock,
                })
    return figures, tables


def _claim_entry(kind, m):
    g = m.groups()
    if kind == "pm":
        return ("%s ± %s%s" % (g[0], g[1], g[2] or "")).strip(), "±"
    if kind == "pval":
        return "p<%s" % g[0], "p<"
    if kind == "metric":
        return re.sub(r"\s+", " ", m.group(0)).strip(), g[0]
    if kind == "percent":
        return "%s%%" % g[0], "%"
    if kind == "time":
        return "%s %s" % (g[0], g[1].lower()), g[1].lower()
    if kind == "size":
        return "%s %s" % (g[0], g[1]), g[1]
    if kind == "magnitude":
        return "%s%s" % (g[0], g[1]), g[1]
    if kind == "mult":
        return re.sub(r"\s+", " ", m.group(0)).strip(), "×"
    return m.group(0).strip(), ""


def extract_numeric_claims(pages, cap=MAX_NUMERIC_CLAIMS):
    claims = []
    seen = set()
    for pno, text in enumerate(pages, 1):
        if not text:
            continue
        flat = re.sub(r"\s+", " ", text)
        found = []
        for kind, rx in CLAIM_PATTERNS:
            for m in rx.finditer(flat):
                txt, unit = _claim_entry(kind, m)
                if not txt:
                    continue
                found.append((m.start(), txt, unit, m.end()))
        found.sort(key=lambda t: t[0])
        for start, txt, unit, end in found:
            key = (pno, unit, txt)
            if key in seen:
                continue
            seen.add(key)
            ctx = flat[max(0, start - 80):end + 80]
            claims.append({"text": txt, "unit": unit,
                           "page": pno, "context": ctx})
            if len(claims) >= cap:
                return claims
    return claims


def guess_title_authors(pages):
    if not pages:
        return "", ""
    lines = [l.strip() for l in pages[0].splitlines()]
    lines = [l for l in lines if l]
    title, authors = "", ""
    tidx = -1
    for i, l in enumerate(lines[:8]):
        low = l.lower()
        if 8 <= len(l) <= 220 and not low.startswith(("abstract", u"摘要")):
            title, tidx = l, i
            break
    if title:
        for l in lines[tidx + 1:tidx + 4]:
            if (3 <= len(l) <= 200 and not l.endswith(".")
                    and ("," in l or " and " in l
                         or re.match(r"^[A-Z][a-zA-Z\-]+ [A-Z]", l))):
                authors = l
                break
    return title, authors


def _clean_text(t):
    t = t.replace("\r\n", "\n").replace("\r", "\n")
    t = "".join(ch for ch in t if ch in "\n\t" or ord(ch) >= 32)
    if len(t) > 60000:
        t = t[:60000]
    return t


def _mean_chars(pages, pc):
    if pc <= 0:
        return 0.0
    return round(sum(len((p or "").strip()) for p in pages) / float(pc), 1)


# --------------------------------------------------------------------------
# Figure asset extraction (best effort; every claim must be a real file)
# --------------------------------------------------------------------------
def _fig_number(fig):
    m = re.search(r"([A-Z]?\d+)[a-z]?$", fig.get("figure_id", ""))
    return m.group(1) if m else ""


def _fig_fail(doc, fig, reason):
    fig["asset_path"] = None
    fig["asset_note"] = "unextracted: %s" % reason
    doc["uncertainty"].append(uentry(
        "FIGURE_ASSET_UNEXTRACTED", "warning",
        "%s (%s) on page %s: %s" % (fig.get("figure_id"), fig.get("label"),
                                    fig.get("page"), reason)))


def _asset_name(doc, fig, ext="png"):
    safe = fig["figure_id"].replace(":", "_")
    return "%s_%s.%s" % (doc["doc_id"], safe, ext)


def render_all_pages(pdf_path, out_dir, dpi=200, assets_dir=None, max_pages=None):
    """Render every page to PNG (fitz preferred, else pdftoppm).
    Returns sorted list of PNG paths (page order) or []."""
    try:
        os.makedirs(out_dir, exist_ok=True)
    except Exception:
        return []
    if _fitz is not None:
        try:
            doc = _fitz.open(pdf_path)
            paths = []
            for i, page in enumerate(doc, 1):
                if max_pages is not None and i > max_pages:
                    break
                pix = page.get_pixmap(dpi=dpi)
                p = os.path.join(out_dir, "page-%d.png" % i)
                pix.save(p)
                paths.append(p)
            doc.close()
            if paths:
                return paths
        except Exception:
            pass
    if PDFTOPPM:
        cli_path = cli_safe_path(pdf_path, assets_dir or out_dir)
        prefix = os.path.join(out_dir, "page")
        command = [PDFTOPPM, "-png", "-r", str(dpi)]
        if max_pages is not None:
            command += ["-f", "1", "-l", str(int(max_pages))]
        command += [cli_path, prefix]
        rc, _, _ = run_cmd(command, timeout=180)
        names = [n for n in os.listdir(out_dir)
                 if n.startswith("page") and n.lower().endswith(".png")]
        keyed = []
        for n in names:
            m = re.search(r"(\d+)\.png$", n)
            if m:
                keyed.append((int(m.group(1)), n))
        keyed.sort()
        return [os.path.join(out_dir, n) for _, n in keyed]
    return []


def parse_bbox_pages(xhtml):
    pages = []
    for pm in re.finditer(
            r'<page\s+width="([\d.]+)"\s+height="([\d.]+)"[^>]*>(.*?)</page>',
            xhtml, re.S):
        body = pm.group(3)
        words = []
        for wm in re.finditer(
                r'<word\s+xMin="([\d.]+)"\s+yMin="([\d.]+)"\s+xMax="([\d.]+)"\s+'
                r'yMax="([\d.]+)">(.*?)</word>', body, re.S):
            words.append({
                "x0": float(wm.group(1)), "y0": float(wm.group(2)),
                "x1": float(wm.group(3)), "y1": float(wm.group(4)),
                "t": html.unescape(wm.group(5)),
            })
        pages.append({"w": float(pm.group(1)), "h": float(pm.group(2)),
                      "words": words})
    return pages


def find_caption_positions(bbox_page):
    """Map (kind, number) -> (y0, y1, x0, x1) of caption label words."""
    words = bbox_page["words"]
    res = {}
    for i, w in enumerate(words):
        t = (w["t"] or "").strip()
        low = t.lower().rstrip(".")
        kind = None
        num = None
        m2 = re.match(r"^(图|表)\s*([A-Z]?\d+)", t)
        if m2:
            kind = "fig" if m2.group(1) == u"图" else "table"
            num = m2.group(2)
        elif low in ("figure", "fig"):
            kind = "fig"
        elif low == "table":
            kind = "table"
        if kind and num is None and i + 1 < len(words):
            w2 = words[i + 1]
            if abs(w2["y0"] - w["y0"]) <= 3.0:
                m3 = re.match(r"^([A-Z]?\d+)", (w2["t"] or "").strip())
                if m3:
                    num = m3.group(1)
        if kind and num is not None and (kind, num) not in res:
            res[(kind, num)] = (w["y0"], w["y1"], w["x0"], w["x1"])
    return res


def crop_figure_from_page(img_path, bbox_page, number, out_path):
    """Crop the region above the caption line from a rendered page image.
    pdftotext -bbox coordinates are top-left-origin points; the rendered
    image is scaled by (img_height / page_height_pt)."""
    pos = find_caption_positions(bbox_page)
    key = ("fig", number)
    if key not in pos:
        return False, "caption_not_found_in_bbox"
    y0, _y1, _x0, _x1 = pos[key]
    img = _PILImage.open(img_path)
    W, H = img.size
    scale = H / bbox_page["h"] if bbox_page["h"] else 1.0
    cap_top = y0 * scale
    prev_bottom = 0.0
    for k2, (a0, a1, _b0, _b1) in pos.items():
        if k2 != key and a1 < y0:
            prev_bottom = max(prev_bottom, a1 * scale)
    top = max(prev_bottom + 4.0, cap_top - CROP_PAGE_FRACTION * H, 0.0)
    bottom = cap_top - 2.0
    if bottom - top < MIN_ASSET_PX or W < MIN_ASSET_PX:
        return False, "crop_region_too_small"
    img.crop((0, int(top), W, int(bottom))).save(out_path)
    return True, "region_crop_pdftoppm"


def _find_caption_rect(page, fig):
    label = fig.get("label") or ""
    variants = [label]
    if label.startswith("Fig"):
        variants.append(label.replace("Fig.", "Figure").replace("Fig ", "Figure "))
    for variant in variants:
        if not variant:
            continue
        try:
            rects = page.search_for(variant)
        except Exception:
            rects = []
        if rects:
            return rects[0]
    return None


def _assets_fitz(doc, pdf_path, assets_dir):
    """fitz path: embedded bitmaps first, else caption-anchored region
    render. Returns True if it handled all figures (failures recorded per
    figure), False if it could not run at all."""
    try:
        d = _fitz.open(pdf_path)
    except Exception:
        return False
    try:
        by_page = {}
        for f in doc["figures"]:
            by_page.setdefault(f["page"], []).append(f)
        for pno in sorted(by_page):
            figs = by_page[pno]
            if pno < 1 or pno > d.page_count:
                for f in figs:
                    _fig_fail(doc, f, "page out of range")
                continue
            page = d[pno - 1]
            bitmaps = []
            try:
                seen_xref = set()
                for img in page.get_images(full=True):
                    xref = img[0]
                    if xref in seen_xref:
                        continue
                    seen_xref.add(xref)
                    try:
                        info = d.extract_image(xref)
                    except Exception:
                        continue
                    if (info.get("width", 0) >= MIN_ASSET_PX
                            and info.get("height", 0) >= MIN_ASSET_PX):
                        info["xref"] = xref
                        try:
                            info["rects"] = list(page.get_image_rects(xref))
                        except Exception:
                            info["rects"] = []
                        bitmaps.append(info)
            except Exception:
                bitmaps = []
            used_xrefs = set()
            for idx, f in enumerate(figs):
                outp = os.path.join(assets_dir, _asset_name(doc, f))
                caption_rect = _find_caption_rect(page, f)
                candidates = []
                for order, bitmap in enumerate(bitmaps):
                    if bitmap.get("xref") in used_xrefs:
                        continue
                    rects = bitmap.get("rects") or []
                    if not rects:
                        score = 1000000.0 + order
                        candidates.append((score, order, bitmap))
                        continue
                    for rect in rects:
                        if caption_rect is not None:
                            if rect.y1 > caption_rect.y0 + 8.0:
                                continue
                            if len(bitmaps) > 1 and (rect.width < 35 or rect.height < 35):
                                continue  # logos/icons are not the nearest data figure
                            vertical = max(0.0, caption_rect.y0 - rect.y1)
                            horizontal = abs((rect.x0 + rect.x1) * 0.5 - (caption_rect.x0 + caption_rect.x1) * 0.5)
                            score = vertical + 0.15 * horizontal
                        else:
                            score = 1000.0 + order
                        candidates.append((score, order, bitmap))
                b = None
                if candidates:
                    candidates.sort(key=lambda item: item[0])
                    b = candidates[0][2]
                if b is not None:
                    try:
                        data = b["image"]
                        ext = (b.get("ext") or "png").lower()
                        if ext == "png":
                            with open(outp, "wb") as fh:
                                fh.write(data)
                        elif _PILImage is not None:
                            _PILImage.open(io.BytesIO(data)).convert("RGB").save(outp)
                        else:
                            outp = os.path.splitext(outp)[0] + "." + ext
                            with open(outp, "wb") as fh:
                                fh.write(data)
                        if os.path.isfile(outp):
                            f["asset_path"] = os.path.abspath(outp)
                            f["asset_note"] = "embedded_bitmap_spatial_match"
                            used_xrefs.add(b.get("xref"))
                            continue
                    except Exception:
                        pass  # fall through to region render
                ok, note = _fitz_region_render(page, f, outp)
                if ok and os.path.isfile(outp):
                    f["asset_path"] = os.path.abspath(outp)
                    f["asset_note"] = note
                else:
                    _fig_fail(doc, f, note)
        return True
    finally:
        try:
            d.close()
        except Exception:
            pass


def _fitz_region_render(page, fig, outp):
    r = _find_caption_rect(page, fig)
    if r is None:
        return False, "caption_not_found_on_page"
    pr = page.rect
    top_limit = max(0.0, r.y0 - CROP_PAGE_FRACTION * pr.height)
    graphic_rects = []
    # Actual image/vector bounds are more reliable than the caption label width.
    try:
        for image in page.get_images(full=True):
            for rect in page.get_image_rects(image[0]):
                if rect.y1 <= r.y0 + 4 and rect.y1 >= top_limit and rect.width >= 15 and rect.height >= 15:
                    graphic_rects.append(rect)
    except Exception:
        pass
    try:
        for drawing in page.get_drawings():
            rect = drawing.get("rect")
            if rect is None:
                continue
            if rect.width > 0.95 * pr.width and rect.height > 0.90 * pr.height:
                continue  # page background
            if rect.y1 <= r.y0 + 4 and rect.y1 >= top_limit and rect.width >= 8 and rect.height >= 3:
                graphic_rects.append(rect)
    except Exception:
        pass
    if graphic_rects:
        x0 = max(0.0, min(rect.x0 for rect in graphic_rects) - 6.0)
        x1 = min(pr.width, max(rect.x1 for rect in graphic_rects) + 6.0)
        top = max(0.0, min(rect.y0 for rect in graphic_rects) - 6.0)
        method = "graphics_bounds_fitz"
    else:
        # Fall back to a two-column test based on body text, never label width.
        try:
            blocks = [b for b in page.get_text("blocks") if b[1] < r.y0 and str(b[4] or "").strip()]
        except Exception:
            blocks = []
        left_text = any(b[0] < 0.45 * pr.width and b[2] < 0.60 * pr.width for b in blocks)
        right_text = any(b[0] > 0.45 * pr.width for b in blocks)
        two_columns = left_text and right_text and r.width < 0.60 * pr.width
        if two_columns:
            if (r.x0 + r.x1) * 0.5 >= pr.width * 0.5:
                x0, x1 = pr.width * 0.5 + 4.0, pr.width
            else:
                x0, x1 = 0.0, pr.width * 0.5 - 4.0
        else:
            x0, x1 = 0.0, pr.width
        top = top_limit
        method = "text_column_region_fitz"
    clip = _fitz.Rect(x0, top, x1, max(top + 1.0, r.y0 - 2.0))
    if clip.width < 20 or clip.height < 20:
        return False, "clip_too_small"
    try:
        pix = page.get_pixmap(dpi=200, clip=clip)
    except Exception as exc:
        return False, "pixmap_failed: %s" % _err(exc)
    if pix.width < MIN_ASSET_PX or pix.height < MIN_ASSET_PX:
        return False, "render_too_small"
    try:
        pix.save(outp)
    except Exception as exc:
        return False, "save_failed: %s" % _err(exc)
    return True, method


def _assets_pdftoppm(doc, pdf_path, assets_dir):
    """Fallback: pdftoppm whole-page render at 200 dpi + pdftotext -bbox
    caption word positions + PIL crop of the region above the caption."""
    tmp = os.path.join(assets_dir, "_tmp_" + doc["doc_id"])
    try:
        os.makedirs(tmp, exist_ok=True)
        pngs = render_all_pages(pdf_path, tmp, dpi=200, assets_dir=assets_dir)
        if not pngs:
            return False
        cli_path = cli_safe_path(pdf_path, assets_dir)
        rc, xhtml, _ = run_cmd([PDFTOTEXT, "-bbox", cli_path, "-"], timeout=120)
        if rc != 0 or not xhtml:
            return False
        bpages = parse_bbox_pages(xhtml)
        for f in doc["figures"]:
            pno = f["page"]
            outp = os.path.join(assets_dir, _asset_name(doc, f))
            if pno < 1 or pno > len(pngs) or pno > len(bpages):
                _fig_fail(doc, f, "page out of rendered/bbox range")
                continue
            num = _fig_number(f)
            try:
                ok, note = crop_figure_from_page(pngs[pno - 1], bpages[pno - 1],
                                                 num, outp)
            except Exception as exc:
                ok, note = False, "crop_failed: %s" % _err(exc)
            if ok and os.path.isfile(outp):
                f["asset_path"] = os.path.abspath(outp)
                f["asset_note"] = note
            else:
                _fig_fail(doc, f, note)
        return True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def attach_figure_assets(doc, pdf_path, assets_dir):
    figs = doc["figures"]
    if not figs:
        return
    handled = False
    if _fitz is not None:
        try:
            handled = _assets_fitz(doc, pdf_path, assets_dir)
        except Exception:
            handled = False
    if not handled and PDFTOPPM and _PILImage is not None and PDFTOTEXT:
        try:
            handled = _assets_pdftoppm(doc, pdf_path, assets_dir)
        except Exception:
            handled = False
    if not handled:
        for f in figs:
            if f["asset_path"] is None:
                _fig_fail(doc, f, "no figure extraction backend available")


# --------------------------------------------------------------------------
# OCR (only with --ocr-auto; tesseract CLI, never pytesseract)
# --------------------------------------------------------------------------
def ocr_pdf(pdf_path, tmp_dir, assets_dir):
    """Render pages at 200 dpi and OCR each with the tesseract CLI.
    Returns (pages_text, ok_any, n_rendered)."""
    pngs = render_all_pages(pdf_path, tmp_dir, dpi=200, assets_dir=assets_dir, max_pages=12)
    pages = []
    ok_any = False
    for i, png in enumerate(pngs, 1):
        outbase = os.path.join(tmp_dir, "ocr-%d" % i)
        rc, _, _ = run_cmd([TESSERACT, png, outbase, "--dpi", "200"],
                           timeout=45)
        txt = ""
        if os.path.isfile(outbase + ".txt"):
            try:
                txt = read_text(outbase + ".txt")
            except Exception:
                txt = ""
        pages.append(txt)
        if txt.strip():
            ok_any = True
    return pages, ok_any, len(pngs)


# --------------------------------------------------------------------------
# Document builders
# --------------------------------------------------------------------------
def base_document(doc_id, path, fmt):
    return {
        "doc_id": doc_id,
        "path": os.path.abspath(path),
        "sha256": None,
        "format": fmt,
        "status": "error",
        "extractor_used": None,
        "page_count": 0,
        "title": "",
        "authors": "",
        "mean_chars_per_page": 0.0,
        "sections": [],
        "pages": [],
        "figures": [],
        "tables": [],
        "numeric_claims": [],
        "uncertainty": [],
    }


def process_pdf(path, doc_id, assets_dir, ocr_auto=False, render_pages=False):
    doc = base_document(doc_id, path, "pdf")
    unc = doc["uncertainty"]
    try:
        if not os.path.isfile(path):
            doc["status"] = "error"
            unc.append(uentry("FILE_NOT_FOUND", "error",
                              "input PDF not found: %s" % path))
            return doc
        raw = read_bytes(path)
        doc["sha256"] = hashlib.sha256(raw).hexdigest()
        res = extract_pdf_text(path, raw, assets_dir)
        if res is None:
            doc["status"] = "error"
            unc.append(uentry("TEXT_EXTRACTION_FAILED", "error",
                              "all extractors failed"))
            return doc
        for name, err in res.get("attempts", []):
            unc.append(uentry("EXTRACTOR_FAILED", "warning",
                              "%s failed: %s" % (name, err)))
        if res.get("encrypted"):
            doc["status"] = "encrypted"
            unc.append(uentry(
                "ENCRYPTED_PDF", "error",
                "PDF is encrypted; no text extracted (nothing fabricated)"))
            return doc
        doc["extractor_used"] = res.get("extractor")
        if res.get("encrypted_hint"):
            unc.append(uentry(
                "ENCRYPTED_PDF", "info",
                "encryption marker present; opened with empty password"))
        pages = [(p or "") for p in res["pages"]]
        pc = res["page_count"]
        if pc <= 0:
            doc["status"] = "partial"
            unc.append(uentry("TEXT_EXTRACTION_EMPTY", "error",
                              "no pages extracted"))
            return doc
        while len(pages) < pc:
            pages.append("")
        doc["page_count"] = pc

        mean = _mean_chars(pages, pc)
        if mean < SCANNED_MEAN_CHARS:
            if ocr_auto and TESSERACT and (_fitz is not None or PDFTOPPM):
                tmp = os.path.join(assets_dir, "_tmp_" + doc_id)
                try:
                    opages, ok_any, nrender = ocr_pdf(path, tmp, assets_dir)
                except Exception as exc:
                    opages, ok_any, nrender = [], False, 0
                    unc.append(uentry("OCR_FAILED", "error",
                                      "ocr pipeline error: %s" % _err(exc)))
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
                if ok_any:
                    pages = opages
                    while len(pages) < pc:
                        pages.append("")
                    pages = pages[:pc]
                    doc["extractor_used"] = "ocr"
                    doc["ocr_used"] = True
                    unc.append(uentry(
                        "OCR_EXTRACTED_TEXT", "info",
                        "OCR applied to %d rendered pages at 200 dpi" % nrender))
                    if nrender < pc:
                        unc.append(uentry(
                            "OCR_PAGE_LIMIT", "warning",
                            "OCR limited to first %d of %d pages to preserve the 900 s budget; later pages remain unverified" % (nrender, pc)))
                    mean = _mean_chars(pages, pc)
                    doc["status"] = "ok" if mean >= SCANNED_MEAN_CHARS else "partial"
                    if mean < SCANNED_MEAN_CHARS:
                        unc.append(uentry("OCR_LOW_YIELD", "warning",
                                          "OCR text yield still low"))
                else:
                    doc["status"] = "scanned"
                    unc.append(uentry("OCR_FAILED", "error",
                                      "OCR produced no usable text"))
            else:
                doc["status"] = "scanned"
                unc.append(uentry(
                    "SCANNED_PDF_OCR_UNAVAILABLE", "warning",
                    "mean chars/page < 80; OCR not requested or "
                    "tesseract/renderer unavailable"))
        else:
            doc["status"] = "ok"

        title = (res.get("title") or "").strip()
        authors = (res.get("authors") or "").strip()
        if not title:
            t2, a2 = guess_title_authors(pages)
            title = title or t2
            authors = authors or a2
        doc["title"], doc["authors"] = title, authors
        doc["pages"] = [
            {"page": i + 1, "char_count": len(t.strip()),
             "text": _clean_text(t)}
            for i, t in enumerate(pages)
        ]
        doc["mean_chars_per_page"] = _mean_chars(pages, pc)
        doc["sections"] = parse_sections(pages)
        figs, tabs = parse_captions(pages)
        doc["figures"], doc["tables"] = figs, tabs
        doc["numeric_claims"] = extract_numeric_claims(pages)
        if figs:
            attach_figure_assets(doc, path, assets_dir)
        if render_pages:
            rp_dir = os.path.join(assets_dir, doc_id + "_pages")
            rpaths = render_all_pages(path, rp_dir, dpi=150,
                                      assets_dir=assets_dir)
            if rpaths:
                doc["rendered_pages"] = [os.path.abspath(p) for p in rpaths]
            else:
                unc.append(uentry(
                    "PAGE_RENDER_UNAVAILABLE", "warning",
                    "no fitz/pdftoppm renderer for --render-pages"))
        return doc
    finally:
        cleanup_cli_tmp(assets_dir)


def _suffix_fmt(path):
    ext = os.path.splitext(path)[1].lstrip(".").lower()
    return ext or "txt"


def process_text(path, doc_id, assets_dir):
    doc = base_document(doc_id, path, _suffix_fmt(path))
    unc = doc["uncertainty"]
    if not os.path.isfile(path):
        doc["status"] = "error"
        unc.append(uentry("FILE_NOT_FOUND", "error",
                          "material not found: %s" % path))
        return doc
    raw = read_bytes(path)
    doc["sha256"] = hashlib.sha256(raw).hexdigest()
    text = raw.decode("utf-8", "replace")
    doc["status"] = "ok"
    doc["extractor_used"] = "direct_text"
    doc["page_count"] = 1
    doc["mean_chars_per_page"] = float(len(text.strip()))
    doc["pages"] = [{"page": 1, "char_count": len(text.strip()),
                     "text": _clean_text(text)}]
    t2, _a2 = guess_title_authors([text])
    doc["title"] = t2
    doc["sections"] = parse_sections([text])
    figs, tabs = parse_captions([text])
    for f in figs:
        f["asset_note"] = "no_renderable_source_for_text_material"
    doc["figures"], doc["tables"] = figs, tabs
    doc["numeric_claims"] = extract_numeric_claims([text])
    return doc


# --------------------------------------------------------------------------
# Input resolution & main
# --------------------------------------------------------------------------
def _resolve_relative(p, preflight_path):
    if os.path.isabs(p) or not preflight_path:
        return p
    cand = os.path.join(os.path.dirname(os.path.abspath(preflight_path)), p)
    return cand if os.path.isfile(cand) else p


def collect_inputs(args, top_unc):
    pdf_paths, material_paths = [], []
    if args.preflight:
        pre = None
        try:
            with open(args.preflight, "r", encoding="utf-8") as fh:
                pre = json.load(fh)
        except Exception as exc:
            top_unc.append(uentry(
                "PREFLIGHT_UNREADABLE", "error",
                "cannot read preflight report %s: %s" % (args.preflight,
                                                         _err(exc))))
        if isinstance(pre, dict):
            case = pre.get("case") or {}
            paper = case.get("paper_pdf")
            if isinstance(paper, str) and paper:
                pdf_paths.append(_resolve_relative(paper, args.preflight))
            others = case.get("other_materials") or []
            if not isinstance(others, list):
                others = [others]
            for m in others:
                p = m.get("path") if isinstance(m, dict) else m
                if isinstance(p, str) and p:
                    p = _resolve_relative(p, args.preflight)
                    (pdf_paths if p.lower().endswith(".pdf")
                     else material_paths).append(p)
    for p in args.pdf or []:
        if p:
            pdf_paths.append(p)
    for m in args.material or []:
        if not m:
            continue
        (pdf_paths if m.lower().endswith(".pdf")
         else material_paths).append(m)
    ordered, seen = [], set()
    for p in pdf_paths + material_paths:
        key = os.path.normcase(os.path.abspath(p))
        if key in seen:
            continue
        seen.add(key)
        ordered.append(p)
    return ordered


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Extract paper evidence (text/sections/captions/claims/"
                    "figure assets) into paper_evidence.json.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="exit code: 0 = ok/degraded-ok, 1 = fatal input error")
    ap.add_argument("--preflight", help="preflight_report.json from env_probe.py")
    ap.add_argument("--work-dir", default=".",
                    help="work directory; assets go to <work-dir>/assets")
    ap.add_argument("--out", required=True, help="output paper_evidence.json path")
    ap.add_argument("--pdf", action="append", default=[],
                    help="explicit paper PDF path (repeatable)")
    ap.add_argument("--material", action="append", default=[],
                    help="auxiliary material (.tex/.md/.txt/.csv/.json/.bib), "
                         "repeatable")
    ap.add_argument("--ocr-auto", action="store_true",
                    help="OCR scanned pages when tesseract + renderer exist")
    ap.add_argument("--render-pages", action="store_true",
                    help="also render every page PNG into assets/<doc>_pages/")
    args = ap.parse_args(argv)

    work_dir = os.path.abspath(args.work_dir)
    try:
        os.makedirs(work_dir, exist_ok=True)
    except Exception as exc:
        sys.stderr.write("cannot create work dir: %s\n" % exc)
        return 1
    assets_dir = os.path.join(work_dir, "assets")
    try:
        os.makedirs(assets_dir, exist_ok=True)
    except Exception as exc:
        sys.stderr.write("cannot create assets dir: %s\n" % exc)
        return 1

    top_unc = []
    ordered = collect_inputs(args, top_unc)
    if not ordered:
        top_unc.append(uentry(
            "NO_INPUT_DOCUMENTS", "error",
            "no paper PDF or materials from --preflight/--pdf/--material"))
        evidence = {"schema_version": "1.0", "documents": [],
                    "assets_dir": assets_dir,
                    "capabilities": capabilities(),
                    "uncertainty": top_unc}
        try:
            write_json(args.out, evidence)
        except Exception as exc:
            sys.stderr.write("cannot write --out: %s\n" % exc)
        return 1

    docs = []
    for i, p in enumerate(ordered):
        doc_id = "doc_%d" % i
        try:
            if p.lower().endswith(".pdf"):
                doc = process_pdf(p, doc_id, assets_dir,
                                  ocr_auto=args.ocr_auto,
                                  render_pages=args.render_pages)
            else:
                doc = process_text(p, doc_id, assets_dir)
        except Exception as exc:  # never crash on a single document
            doc = base_document(
                doc_id, p, "pdf" if p.lower().endswith(".pdf") else _suffix_fmt(p))
            doc["status"] = "error"
            doc["uncertainty"].append(uentry(
                "DOCUMENT_ERROR", "error", "unhandled error: %s" % _err(exc)))
        docs.append(doc)

    evidence = {"schema_version": "1.0", "documents": docs,
                "assets_dir": assets_dir,
                "capabilities": capabilities(),
                "uncertainty": top_unc}
    try:
        write_json(args.out, evidence)
    except Exception as exc:
        sys.stderr.write("cannot write --out: %s\n" % exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

# -*- coding: utf-8 -*-
"""实测层：重新打开导出的真实文件并量测，绝不采用内存中的声明值。

PDF 优先用 PyMuPDF（fitz）量测；环境缺失时降级到标准库解析器
（matplotlib 产出的常规 PDF 可解析：页面尺寸、内容流线宽、字体对象、
文本操作、图像对象、透明度资源），引擎名如实写入结果。
"""
from __future__ import annotations

import io
import math
import re
import zlib
from pathlib import Path

from PIL import Image

MM_PER_PT = 25.4 / 72.0

try:  # 评测环境预装 pymupdf；本地降级路径同样必须可用
    import pymupdf as fitz  # type: ignore

    _FITZ_ERROR = None
except Exception as exc:  # pragma: no cover - 取决于环境
    try:
        import fitz  # type: ignore

        _FITZ_ERROR = None
    except Exception as exc2:  # pragma: no cover
        fitz = None
        _FITZ_ERROR = f"{type(exc2).__name__}: {exc2}"


def _round(value, digits=3):
    if value is None:
        return None
    value = float(value)
    if not math.isfinite(value):
        return None
    return round(value, digits)


# ---------------------------------------------------------------- TIFF

_COMPRESSION_TAGS = {1: "none", 5: "LZW", 8: "deflate", 32773: "packbits", 32946: "deflate"}


def inspect_tiff(path: Path) -> dict:
    measured = {"container": "TIFF", "errors": []}
    signature = path.read_bytes()[:8]
    measured["signature_valid"] = signature[:4] in (b"II*\x00", b"MM\x00*")
    try:
        with Image.open(path) as img:
            img.load()
            info = dict(img.info)
            tags = dict(img.tag_v2) if hasattr(img, "tag_v2") else {}
            measured.update({
                "pil_format": img.format,
                "width_px": int(img.width),
                "height_px": int(img.height),
                "pil_mode": img.mode,
                "n_frames": int(getattr(img, "n_frames", 1)),
                "compression_tag": int(tags.get(259, 1)),
            })
            dpi_info = info.get("dpi")
            if dpi_info and len(dpi_info) >= 2:
                measured["dpi_x"] = _round(float(dpi_info[0]), 3)
                measured["dpi_y"] = _round(float(dpi_info[1]), 3)
    except Exception as exc:
        measured["errors"].append(f"Pillow 无法解码: {type(exc).__name__}: {exc}")
        measured["readable"] = False
        return measured

    measured["readable"] = bool(measured["signature_valid"] and measured["pil_format"] == "TIFF")
    measured["page_count"] = measured.get("n_frames", 1)
    try:
        extrema = img.getextrema()
        if not isinstance(extrema[0], tuple):
            extrema = (extrema,)
        measured["nonblank"] = any(lo != hi for lo, hi in extrema)
    except Exception:
        measured["nonblank"] = None
    measured["compression"] = _COMPRESSION_TAGS.get(
        measured["compression_tag"], f"tag_{measured['compression_tag']}"
    )
    mode = measured["pil_mode"]
    if mode.startswith("CMYK"):
        color, has_alpha = "CMYK", False
    elif mode in ("L", "I;16", "I", "1"):
        color, has_alpha = "Grayscale", False
    elif mode == "LA":
        color, has_alpha = "Grayscale", True
    elif mode == "RGB":
        color, has_alpha = "RGB", False
    else:
        color, has_alpha = "RGB", True  # RGBA/RGBa/RGBX
    measured["color_mode"] = color
    measured["alpha_channel_present"] = has_alpha
    if measured.get("dpi_x") and measured["dpi_x"] > 0:
        measured["width_mm"] = _round(measured["width_px"] / measured["dpi_x"] * 25.4)
    if measured.get("dpi_y") and measured["dpi_y"] > 0:
        measured["height_mm"] = _round(measured["height_px"] / measured["dpi_y"] * 25.4)
    return measured


# ---------------------------------------------------------------- PDF（PyMuPDF）

def _pdf_fitz(path: Path) -> dict:
    measured = {"container": "PDF", "engine": f"pymupdf {getattr(fitz, 'VersionBind', '?')}", "errors": []}
    try:
        doc = fitz.open(str(path))
    except Exception as exc:
        measured["readable"] = False
        measured["errors"].append(f"PyMuPDF 无法打开: {type(exc).__name__}: {exc}")
        return measured
    try:
        measured["page_count"] = int(doc.page_count)
        page = doc[0]
        rect = page.rect
        measured["width_mm"] = _round(rect.width * MM_PER_PT)
        measured["height_mm"] = _round(rect.height * MM_PER_PT)
        measured["page_size_pt"] = [_round(rect.width, 3), _round(rect.height, 3)]
        measured["readable"] = True

        # 渲染冒烟测试：证明文件可以被正常渲染且非空白
        try:
            pix = page.get_pixmap(dpi=36)
            measured["render_ok"] = bool(pix.width > 0 and pix.height > 0)
            samples = pix.samples
            if samples:
                measured["render_nonblank"] = samples.count(samples[0]) != len(samples)
            else:
                measured["render_nonblank"] = None
        except Exception as exc:
            measured["render_ok"] = False
            measured["errors"].append(f"渲染失败: {type(exc).__name__}: {exc}")

        # 矢量描边线宽（get_drawings 返回经 CTM 换算后的实际宽度，单位 pt）
        widths = []
        drawing_count = 0
        try:
            drawings = page.get_drawings()
            drawing_count = len(drawings)
            for item in drawings:
                width = item.get("width")
                kind = item.get("type", "")
                if width and width > 0 and ("s" in str(kind)):
                    widths.append(float(width))
        except Exception as exc:
            measured["errors"].append(f"drawings 解析失败: {type(exc).__name__}: {exc}")
        measured["drawing_count"] = drawing_count
        measured["stroke_widths_pt_min"] = _round(min(widths), 4) if widths else None
        measured["stroke_count"] = len(widths)

        # 字体：嵌入性 + 类型 + 可提取文字
        font_records = []
        try:
            for entry in page.get_fonts(full=True):
                xref = int(entry[0])
                ext = str(entry[1]) if len(entry) > 1 else ""
                ftype = str(entry[2]) if len(entry) > 2 else ""
                basefont = str(entry[3]) if len(entry) > 3 else ""
                embedded = False
                program_bytes = 0
                try:
                    extracted = doc.extract_font(xref)
                    content = extracted[3] if extracted and len(extracted) > 3 else b""
                    if content:
                        embedded = True
                        program_bytes = len(content)
                except Exception:
                    pass
                if not embedded:
                    try:
                        obj = doc.xref_object(xref, compressed=False)
                        if re.search(r"/FontFile(2|3)?\b|/CharProcs", obj):
                            embedded = True
                    except Exception:
                        pass
                font_records.append({
                    "type": ftype, "basefont": basefont, "extension": ext,
                    "embedded": bool(embedded), "program_bytes": program_bytes,
                })
        except Exception as exc:
            measured["errors"].append(f"字体枚举失败: {type(exc).__name__}: {exc}")
        measured["font_records"] = font_records
        try:
            text = page.get_text("text") or ""
        except Exception:
            text = ""
        measured["extractable_text_chars"] = len(text.strip())

        # 文本块交叠（span 级 bbox，交叠面积/较小框 > 0.15 计为冲突对）
        try:
            spans = []
            data = page.get_text("dict")
            for block in data.get("blocks", []):
                for line in block.get("lines", []) or []:
                    for span in line.get("spans", []) or []:
                        content = str(span.get("text") or "").strip()
                        if not content:
                            continue
                        x0, y0, x1, y1 = (float(v) for v in span.get("bbox", (0, 0, 0, 0)))
                        if x1 > x0 and y1 > y0:
                            spans.append((content, (x0, y0, x1, y1)))
            overlap = {"checked_spans": len(spans), "max_ratio": 0.0, "pair_count": 0, "pairs": []}
            for i in range(len(spans)):
                for j in range(i + 1, len(spans)):
                    (ta, ba), (tb, bb) = spans[i], spans[j]
                    iw = min(ba[2], bb[2]) - max(ba[0], bb[0])
                    ih = min(ba[3], bb[3]) - max(ba[1], bb[1])
                    if iw <= 0 or ih <= 0:
                        continue
                    inter = iw * ih
                    smaller = min((ba[2] - ba[0]) * (ba[3] - ba[1]),
                                  (bb[2] - bb[0]) * (bb[3] - bb[1]))
                    if smaller <= 0:
                        continue
                    ratio = inter / smaller
                    if ratio > overlap["max_ratio"]:
                        overlap["max_ratio"] = ratio
                    if ratio > 0.15:
                        overlap["pair_count"] += 1
                        if len(overlap["pairs"]) < 10:
                            overlap["pairs"].append({
                                "texts": [ta[:30], tb[:30]], "ratio": round(ratio, 4)})
            overlap["max_ratio"] = _round(overlap["max_ratio"], 4)
            measured["label_overlap"] = overlap
        except Exception as exc:
            measured["errors"].append(f"文本交叠分析失败: {type(exc).__name__}: {exc}")

        # 内嵌位图与有效分辨率
        images = []
        try:
            for item in page.get_images(full=True):
                xref = int(item[0])
                name = item[7] if len(item) > 7 else ""
                record = {"xref": xref}
                try:
                    info = doc.extract_image(xref)
                    record["width_px"] = int(info.get("width", 0))
                    record["height_px"] = int(info.get("height", 0))
                    record["has_smask"] = bool(int(item[1])) if len(item) > 1 else None
                except Exception as exc:
                    record["error"] = f"{type(exc).__name__}: {exc}"
                try:
                    bbox = page.get_image_bbox(name) if name else None
                    if bbox and bbox.width > 0 and bbox.height > 0:
                        record["bbox_pt"] = [_round(bbox.width, 3), _round(bbox.height, 3)]
                        if record.get("width_px"):
                            record["effective_dpi_x"] = _round(
                                record["width_px"] / (bbox.width / 72.0), 1)
                        if record.get("height_px"):
                            record["effective_dpi_y"] = _round(
                                record["height_px"] / (bbox.height / 72.0), 1)
                except Exception as exc:
                    record["bbox_error"] = f"{type(exc).__name__}: {exc}"
                images.append(record)
        except Exception as exc:
            measured["errors"].append(f"图像枚举失败: {type(exc).__name__}: {exc}")
        measured["images"] = images

        measured["transparency"] = _pdf_transparency_scan(doc)
    finally:
        doc.close()
    return measured


def _pdf_transparency_scan(doc) -> dict:
    """扫描全部间接对象：SMask / 严格半透明的 ca、CA（0<α<1）/ 混合模式。

    α=0 是“不可见”而非半透明（matplotlib 用 CA 0 表达“不描边”），单独计数
    但不判违规；α=1 完全不透明。
    """
    hits = {"smask": 0, "ca": [], "zero_alpha": 0, "blend_mode": [], "transparency_group": 0}
    try:
        for xref in range(1, doc.xref_length()):
            try:
                obj = doc.xref_object(xref, compressed=False)
            except Exception:
                continue
            if "/SMask" in obj:
                hits["smask"] += 1
            for key in ("/ca", "/CA"):
                for match in re.finditer(re.escape(key) + r"\s+([0-9]*\.?[0-9]+)", obj):
                    try:
                        value = float(match.group(1))
                    except ValueError:
                        continue
                    if 1e-9 < value < 1.0 - 1e-9:
                        hits["ca"].append(round(value, 6))
                    elif value <= 1e-9:
                        hits["zero_alpha"] += 1
            if re.search(r"/BM\s*/(?!Normal\b)[A-Za-z]+", obj):
                hits["blend_mode"].append(obj[:80])
            if "/Transparency" in obj and "/Group" in obj:
                hits["transparency_group"] += 1
    except Exception:
        pass
    present = bool(hits["smask"] or hits["ca"] or hits["blend_mode"])
    return {"present": present, **{k: v for k, v in hits.items()}}


# ---------------------------------------------------------------- PDF（标准库兜底）

_OBJ_RE = re.compile(rb"(\d+)\s+(\d+)\s+obj(.*?)endobj", re.DOTALL)
_STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.DOTALL)
_NUM = rb"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"


def _pdf_stdlib(path: Path) -> dict:
    """标准库解析 matplotlib 风格 PDF；量不出的项如实置 None。"""
    measured = {"container": "PDF", "engine": "stdlib-regex-parser", "errors": []}
    data = path.read_bytes()
    measured["readable"] = data.startswith(b"%PDF-")
    if not measured["readable"]:
        measured["errors"].append("文件头不是 %PDF-")
        return measured
    objects = {}
    for match in _OBJ_RE.finditer(data):
        objects[int(match.group(1))] = match.group(3)
    measured["page_count"] = len(re.findall(rb"/Type\s*/Page[^s]", data))

    mediabox = None
    for body in objects.values():
        if re.search(rb"/Type\s*/Page[^s]", body):
            box = re.search(
                rb"/MediaBox\s*\[\s*(%s)\s+(%s)\s+(%s)\s+(%s)\s*\]"
                % (_NUM, _NUM, _NUM, _NUM), body)
            if box:
                x0, y0, x1, y1 = (float(g) for g in box.groups())
                mediabox = (x1 - x0, y1 - y0)
                break
    if mediabox is None:
        box = re.search(
            rb"/MediaBox\s*\[\s*(%s)\s+(%s)\s+(%s)\s+(%s)\s*\]"
            % (_NUM, _NUM, _NUM, _NUM), data)
        if box:
            x0, y0, x1, y1 = (float(g) for g in box.groups())
            mediabox = (x1 - x0, y1 - y0)
    if mediabox:
        measured["width_mm"] = _round(mediabox[0] * MM_PER_PT)
        measured["height_mm"] = _round(mediabox[1] * MM_PER_PT)
        measured["page_size_pt"] = [_round(mediabox[0], 3), _round(mediabox[1], 3)]
    measured["render_ok"] = None  # 无渲染器，如实置未知

    # 解压全部 FlateDecode 流，拼接为内容文本
    streams_text = []
    for match in _STREAM_RE.finditer(data):
        raw = match.group(1)
        try:
            streams_text.append(zlib.decompress(raw).decode("latin-1", errors="replace"))
        except Exception:
            try:
                streams_text.append(raw.decode("latin-1", errors="replace"))
            except Exception:
                continue
    content = "\n".join(streams_text)

    # 线宽：跟踪 q/Q 与 cm 变换栈，计算 CTM 缩放后的有效宽度
    measured.update(_content_stream_metrics(content))

    # 字体对象（FontFile2=TrueType 程序、FontFile3=CFF、FontFile=Type1）
    font_records = []
    descriptor_has_ttf = any(
        re.search(rb"/Type\s*/FontDescriptor", other) and re.search(rb"/FontFile2\b", other)
        for other in objects.values()
    )
    for xref, body in objects.items():
        if re.search(rb"/Type\s*/Font\b", body):
            subtype = re.search(rb"/Subtype\s*/([A-Za-z0-9]+)", body)
            basefont = re.search(rb"/BaseFont\s*/([^\s/>()\[\]]+)", body)
            embedded = bool(
                re.search(rb"/FontFile2?\b|/FontFile3\b|/CharProcs", body)
                or any(
                    re.search(rb"/FontFile2?\b|/FontFile3\b|/CharProcs", other)
                    for other in objects.values()
                    if re.search(rb"/Type\s*/FontDescriptor", other)
                )
            )
            extension = ""
            if descriptor_has_ttf or re.search(rb"/FontFile2\b", body):
                extension = "ttf"
            elif re.search(rb"/FontFile3\b", body) or any(
                re.search(rb"/FontFile3\b", other)
                for other in objects.values()
                if re.search(rb"/Type\s*/FontDescriptor", other)
            ):
                extension = "cff"
            font_records.append({
                "type": subtype.group(1).decode() if subtype else "",
                "basefont": basefont.group(1).decode("latin-1") if basefont else "",
                "embedded": embedded, "extension": extension, "program_bytes": 0,
            })
    measured["font_records"] = font_records
    text_ops = len(re.findall(r"\)\s*Tj|\]\s*TJ|'\s*|\"\s*", content))
    measured["extractable_text_chars"] = text_ops  # 近似：文本显示操作计数

    image_map = _xobject_image_map(objects)
    image_usage = _image_display_sizes(content, image_map)
    images = []
    for name, info in sorted(image_map.items()):
        record = {"name": name, "xref": info["xref"],
                  "width_px": info.get("width_px"), "height_px": info.get("height_px"),
                  "has_smask": info.get("has_smask")}
        usage = image_usage.get(name)
        if usage:
            record["bbox_pt"] = [_round(usage[0], 3), _round(usage[1], 3)]
            if info.get("width_px") and usage[0] > 0:
                record["effective_dpi_x"] = _round(info["width_px"] / (usage[0] / 72.0), 1)
            if info.get("height_px") and usage[1] > 0:
                record["effective_dpi_y"] = _round(info["height_px"] / (usage[1] / 72.0), 1)
        images.append(record)
    measured["images"] = images

    # 透明度扫描只用"对象字典（剔除压缩流）+ 解压后的内容流"，
    # 压缩流中的随机字节可能伪造 '/ca 0.x' 字面量。
    dict_text = _STREAM_RE.sub(b" ", data).decode("latin-1", errors="replace")
    transparency = {"smask": 0, "ca": [], "zero_alpha": 0, "blend_mode": [], "transparency_group": 0}
    text_all = dict_text + "\n" + content
    transparency["smask"] = text_all.count("/SMask")
    for key in ("/ca", "/CA"):
        for match in re.finditer(re.escape(key) + r"\s+([0-9]*\.?[0-9]+)", text_all):
            try:
                value = float(match.group(1))
            except ValueError:
                continue
            if 1e-9 < value < 1.0 - 1e-9:
                transparency["ca"].append(round(value, 6))
            elif value <= 1e-9:
                transparency["zero_alpha"] += 1
    if re.search(r"/BM\s*/(?!Normal\b)[A-Za-z]+", text_all):
        transparency["blend_mode"].append("found")
    transparency["present"] = bool(
        transparency["smask"] or transparency["ca"] or transparency["blend_mode"]
    )
    measured["transparency"] = transparency
    return measured


def _xobject_image_map(objects: dict) -> dict:
    """资源名(/Im0) -> 图像对象信息（像素尺寸、SMask）。支持内联与间接资源字典。"""
    name_to_xref = {}

    def harvest(block: bytes):
        for entry in re.finditer(
            rb"/([A-Za-z0-9_.\-]+)\s+(\d+)\s+\d+\s+R", block
        ):
            name_to_xref[entry.group(1).decode()] = int(entry.group(2))

    for body in objects.values():
        for match in re.finditer(
            rb"/XObject\s*<<((?:[^<>]|<[^<>]*>)*)>>", body, re.DOTALL
        ):
            harvest(match.group(1))
        for match in re.finditer(rb"/XObject\s+(\d+)\s+\d+\s+R", body):
            ref = objects.get(int(match.group(1)))
            if ref is not None:
                harvest(ref)
    result = {}
    for name, xref in name_to_xref.items():
        body = objects.get(xref)
        if body is None or not re.search(rb"/Subtype\s*/Image", body):
            continue
        w = re.search(rb"/Width\s+(\d+)", body)
        h = re.search(rb"/Height\s+(\d+)", body)
        result[name] = {
            "xref": xref,
            "width_px": int(w.group(1)) if w else None,
            "height_px": int(h.group(1)) if h else None,
            "has_smask": b"/SMask" in body,
        }
    return result


def _image_display_sizes(content: str, image_map: dict) -> dict:
    """跟踪 q/Q/cm 栈，计算每个 /Name Do 的显示尺寸（pt，单位方块经 CTM 缩放）。"""
    tokens = re.findall(
        r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?|/[A-Za-z0-9_.\-]+|[A-Za-z*'\"]{1,3}",
        content,
    )
    stack = []
    gstate = []
    ctm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    sizes = {}
    for token in tokens:
        if token == "q":
            gstate.append(list(ctm))
            stack.clear()
        elif token == "Q":
            if gstate:
                ctm = gstate.pop()
            stack.clear()
        elif token == "cm":
            if len(stack) >= 6:
                try:
                    a, b, c, d, e, f = (float(v) for v in stack[-6:])
                    ctm = [
                        a * ctm[0] + b * ctm[2], a * ctm[1] + b * ctm[3],
                        c * ctm[0] + d * ctm[2], c * ctm[1] + d * ctm[3],
                        e * ctm[0] + f * ctm[2] + ctm[4],
                        e * ctm[1] + f * ctm[3] + ctm[5],
                    ]
                except ValueError:
                    pass
            stack.clear()
        elif token == "Do":
            if stack:
                name = stack[-1].lstrip("/")
                if name in image_map:
                    sizes[name] = (math.hypot(ctm[0], ctm[1]), math.hypot(ctm[2], ctm[3]))
            stack.clear()
        elif re.fullmatch(r"[A-Za-z*'\"]{1,3}", token) and not token.startswith("/"):
            stack.clear()
        else:
            stack.append(token)
    return sizes


def _content_stream_metrics(content: str) -> dict:
    """从内容流提取线宽（含 cm 缩放）与绘制/文本操作的粗略统计。"""
    tokens = re.findall(
        r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?|/[A-Za-z0-9]+|\(|\)|\[|\]|[A-Za-z*'\"]{1,3}",
        content,
    )
    stack = []          # 操作数栈
    gstate = []         # q/Q 图形状态栈（含 CTM）
    ctm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    linewidth = 1.0
    widths = []
    strokes = 0
    text_ops = 0

    def current_width():
        sx = math.hypot(ctm[0], ctm[1]) or 1.0
        sy = math.hypot(ctm[2], ctm[3]) or 1.0
        return linewidth * min(sx, sy)

    for token in tokens:
        if token == "q":
            gstate.append((list(ctm), linewidth))
            stack.clear()
        elif token == "Q":
            if gstate:
                ctm, linewidth = gstate.pop()
            stack.clear()
        elif token == "cm":
            if len(stack) >= 6:
                try:
                    a, b, c, d, e, f = (float(v) for v in stack[-6:])
                    # ctm = m * ctm（PDF 矩阵左乘）
                    ctm = [
                        a * ctm[0] + b * ctm[2], a * ctm[1] + b * ctm[3],
                        c * ctm[0] + d * ctm[2], c * ctm[1] + d * ctm[3],
                        e * ctm[0] + f * ctm[2] + ctm[4],
                        e * ctm[1] + f * ctm[3] + ctm[5],
                    ]
                except ValueError:
                    pass
            stack.clear()
        elif token == "w":
            if stack:
                try:
                    linewidth = float(stack[-1])
                except ValueError:
                    pass
            stack.clear()
        elif token in ("S", "s", "B", "B*", "b", "b*"):
            if linewidth > 0:
                widths.append(current_width())
                strokes += 1
            stack.clear()
        elif token in ("Tj", "TJ", "'", '"'):
            text_ops += 1
            stack.clear()
        elif token in ("f", "F", "f*", "n", "W", "W*", "Do", "re", "m", "l", "c", "h",
                       "BT", "ET", "Tf", "Td", "TD", "Tm", "T*", "rg", "RG", "g", "G",
                       "k", "K", "cs", "CS", "sc", "SC", "scn", "SCN", "gs", "J", "j",
                       "M", "d", "ri", "i", "Tc", "Tw", "Tz", "TL", "Tr", "Ts", "sh"):
            stack.clear()
        else:
            stack.append(token)
    return {
        "stroke_widths_pt_min": _round(min(widths), 4) if widths else None,
        "stroke_count": strokes,
        "drawing_count": strokes,
        "content_text_ops": text_ops,
    }


def inspect_pdf(path: Path) -> dict:
    if fitz is not None:
        try:
            return _pdf_fitz(path)
        except Exception as exc:
            # PyMuPDF 版本差异不得让整个量测崩溃：降级到标准库解析器并如实记录
            fallback = _pdf_stdlib(path)
            fallback.setdefault("errors", []).append(
                f"PyMuPDF 引擎异常，已降级: {type(exc).__name__}: {exc}")
            fallback["engine"] = f"stdlib (fitz failed: {type(exc).__name__})"
            return fallback
    return _pdf_stdlib(path)


# ---------------------------------------------------------------- EPS

_EPS_NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"


def inspect_eps(path: Path) -> dict:
    measured = {"container": "EPS", "engine": "text-scan", "errors": []}
    data = path.read_bytes()
    measured["readable"] = data.startswith(b"%!PS")
    if not measured["readable"]:
        measured["errors"].append("文件头不是 %!PS")
        return measured
    text = data.decode("latin-1", errors="replace")
    measured["page_count"] = 1 if re.search(r"(?m)^%%Pages:\s*1\b", text) or "%%Pages:" not in text else None

    hires = re.findall(
        rf"(?m)^%%HiResBoundingBox:\s*({_EPS_NUM})\s+({_EPS_NUM})\s+({_EPS_NUM})\s+({_EPS_NUM})\s*$",
        text)
    bbox = re.findall(
        rf"(?m)^%%BoundingBox:\s*({_EPS_NUM})\s+({_EPS_NUM})\s+({_EPS_NUM})\s+({_EPS_NUM})\s*$",
        text)
    chosen = hires[-1] if hires else (bbox[-1] if bbox else None)
    if chosen:
        x0, y0, x1, y1 = (float(v) for v in chosen)
        measured["width_mm"] = _round((x1 - x0) * MM_PER_PT)
        measured["height_mm"] = _round((y1 - y0) * MM_PER_PT)
        measured["page_size_pt"] = [_round(x1 - x0, 3), _round(y1 - y0, 3)]
        measured["bbox_source"] = "HiResBoundingBox" if hires else "BoundingBox"
    else:
        measured["errors"].append("未找到 BoundingBox")
        measured["readable"] = False

    widths = [float(v) for v in re.findall(r"(%s)\s+setlinewidth" % _EPS_NUM, text)]
    positive = [w for w in widths if w > 0]
    measured["stroke_widths_pt_min"] = _round(min(positive), 4) if positive else None
    measured["stroke_count"] = len(positive)
    measured["drawing_count"] = len(re.findall(r"\b(?:stroke|fill|newpath)\b", text))

    # 字体：selectfont 资源 + 嵌入字体程序
    font_uses = re.findall(r"/([A-Za-z0-9+_.\-]+)\s+[0-9.]+\s+selectfont", text)
    has_type42 = bool(re.search(r"/FontType\s+42\b|sfnts", text))
    has_type3 = bool(re.search(r"/FontType\s+3\b|/CharProcs", text))
    show_ops = len(re.findall(r"\b(?:show|glyphshow|ashow|awidthshow)\b", text))
    font_records = []
    if font_uses:
        font_records.append({
            "type": "TrueType" if has_type42 else ("Type3" if has_type3 else "unknown"),
            "basefont": sorted(set(font_uses))[:8],
            "embedded": bool(has_type42 or has_type3),
            "extension": "", "program_bytes": 0,
        })
    measured["font_records"] = font_records
    measured["extractable_text_chars"] = show_ops
    # 内嵌位图：<sx> <sy> scale + <w> <h> 8 [ ... ] colorimage → 有效 dpi
    images = []
    for imatch in re.finditer(
        rf"({_EPS_NUM})\s+({_EPS_NUM})\s+scale\s*\n"
        rf"(?:/DataString\s+\d+\s+string\s+def\s*\n)?"
        rf"(\d+)\s+(\d+)\s+8\s+\[",
        text,
    ):
        scale_x, scale_y = float(imatch.group(1)), float(imatch.group(2))
        width_px, height_px = int(imatch.group(3)), int(imatch.group(4))
        record = {
            "width_px": width_px, "height_px": height_px,
            "bbox_pt": [_round(scale_x, 3), _round(scale_y, 3)],
        }
        if scale_x > 0:
            record["effective_dpi_x"] = _round(width_px / (scale_x / 72.0), 1)
        if scale_y > 0:
            record["effective_dpi_y"] = _round(height_px / (scale_y / 72.0), 1)
        images.append(record)
    if not images and re.search(r"\bcolorimage\b|\bimage\b", text):
        images = [{"colorimage_ops": len(re.findall(r"\bcolorimage\b", text))}]
    measured["images"] = images
    measured["transparency"] = {
        "present": bool(re.search(r"setopacityalpha|/SMask|setblendmode", text)),
        "smask": 0, "ca": [], "blend_mode": [], "transparency_group": 0,
    }
    measured["render_ok"] = None  # 无 Ghostscript，EPS 渲染如实置未知
    return measured


# ---------------------------------------------------------------- 调度

def inspect_artwork(path: Path, fmt: str) -> dict:
    fmt = fmt.upper()
    if fmt == "TIFF":
        return inspect_tiff(path)
    if fmt == "PDF":
        return inspect_pdf(path)
    if fmt == "EPS":
        return inspect_eps(path)
    raise ValueError(f"未知格式: {fmt!r}")

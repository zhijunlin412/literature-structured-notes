# -*- coding: utf-8 -*-
"""把实测结果组装成契约规定的 preflight.json（required/measured/pass/all_pass）。"""
from __future__ import annotations

from pathlib import Path

WIDTH_TOLERANCE_MM = 0.5
MB = 1024 * 1024


def _check(required, measured, passed) -> dict:
    return {"required": required, "measured": measured, "pass": bool(passed)}


def _norm_font_type(record) -> str:
    """把 PyMuPDF/解析器的原始类型归一到可读的字体类型名。"""
    ext = str(record.get("extension") or "").lower()
    ftype = str(record.get("type") or "").replace(" ", "")
    if ext in ("ttf", "ttc", "otf"):
        return "TrueType"
    if ftype.lower() in ("truetype", "cidfonttype2"):
        return "TrueType"
    if ftype.lower() == "type3":
        return "Type3"
    if ftype.lower() in ("type1", "type1c", "cidfonttype0", "cidfonttype0c"):
        return "Type1"
    return ftype or "unknown"


def _fonts_measured(font_records, extractable_chars) -> str:
    if not font_records:
        return "none"
    types = sorted({_norm_font_type(r) for r in font_records})
    embedded = all(r.get("embedded") for r in font_records)
    suffix = "" if embedded else " (not embedded)"
    return "/".join(types) + suffix


def build_preflight(req: dict, measured: dict, target: Path) -> dict:
    fmt = req["format"]
    checks = {}

    # ---- format：真实容器 + 单页 + 可读
    actual = measured.get("container") if measured.get("readable") else "unreadable"
    single_page_ok = True
    if fmt in ("PDF", "EPS"):
        page_count = measured.get("page_count")
        if page_count is not None:
            single_page_ok = page_count == 1
    checks["format"] = _check(
        fmt, actual,
        actual == fmt and bool(measured.get("readable")) and single_page_ok,
    )

    # ---- width_mm：±0.5 mm
    width = measured.get("width_mm")
    checks["width_mm"] = _check(
        req["width_mm"], width,
        width is not None and abs(width - req["width_mm"]) <= WIDTH_TOLERANCE_MM,
    )

    # ---- height_mm：≤ max_height_mm
    height = measured.get("height_mm")
    checks["height_mm"] = _check(
        f"<= {req['max_height_mm']:g}", height,
        height is not None and height <= req["max_height_mm"] + 1e-6,
    )

    # ---- file_size_mb
    size_bytes = target.stat().st_size if target.is_file() else 0
    size_mb = size_bytes / MB
    checks["file_size_mb"] = _check(
        f"<= {req['max_file_size_mb']:g}", round(size_mb, 3),
        size_mb <= req["max_file_size_mb"] + 1e-9,
    )

    if fmt == "TIFF":
        dpi_values = [v for v in (measured.get("dpi_x"), measured.get("dpi_y")) if v]
        dpi_min = min(dpi_values) if dpi_values else None
        checks["dpi"] = _check(
            req["dpi"], dpi_min,
            dpi_min is not None and abs(dpi_min - req["dpi"]) <= 0.5,
        )
        color = measured.get("color_mode")
        required_color = req["color_mode"] or "RGB"
        checks["color_mode"] = _check(required_color, color, color == required_color)
        if req["compression"] == "LZW":
            compression = measured.get("compression")
            checks["compression"] = _check("LZW", compression, compression == "LZW")
    else:
        # fonts: embed -> 嵌入非 Type3 字体且文字可提取；outline -> 无字体无可提取文字
        font_records = measured.get("font_records") or []
        extractable = int(measured.get("extractable_text_chars") or 0)
        if req["fonts"] == "outline":
            fonts_measured = "none" if not font_records else _fonts_measured(
                font_records, extractable)
            has_vector = (measured.get("drawing_count") or 0) > 0 or (
                measured.get("stroke_count") or 0) > 0
            outline_ok = (
                not font_records and extractable == 0 and has_vector
            )
            checks["fonts"] = _check("outline", fonts_measured, outline_ok)
        else:
            fonts_measured = _fonts_measured(font_records, extractable)
            embedded_ok = all(r.get("embedded") for r in font_records)
            no_type3 = all(_norm_font_type(r) != "Type3" for r in font_records)
            if font_records:
                embed_ok = embedded_ok and no_type3 and extractable > 0
            else:
                embed_ok = extractable == 0  # 无文字的图稿，无字体对象即满足
            checks["fonts"] = _check("embed", fonts_measured, embed_ok)

        # min_line_width_pt
        if req["min_line_width_pt"] is not None:
            minimum = measured.get("stroke_widths_pt_min")
            checks["min_line_width_pt"] = _check(
                f">= {req['min_line_width_pt']:g}", minimum,
                minimum is not None and minimum >= req["min_line_width_pt"] - 1e-9,
            )

        # dpi（仅当 PDF 内嵌位图时必检）
        images = measured.get("images") or []
        real_images = [im for im in images if im.get("width_px")]
        if fmt == "PDF" and real_images:
            effective = []
            for im in real_images:
                for key in ("effective_dpi_x", "effective_dpi_y"):
                    if im.get(key) is not None:
                        effective.append(im[key])
            dpi_min = min(effective) if effective else None
            checks["dpi"] = _check(
                req["dpi"], dpi_min,
                dpi_min is not None and dpi_min >= req["dpi"] - 0.05,
            )

    # ---- transparency（仅当不允许时必检）
    if not req["transparency_allowed"]:
        if fmt == "TIFF":
            present = bool(measured.get("alpha_channel_present"))
        else:
            present = bool((measured.get("transparency") or {}).get("present"))
        checks["transparency"] = _check(
            "none", "present" if present else "none", not present
        )

    return {
        "file": req["file_name"],
        "checks": checks,
        "all_pass": all(item["pass"] for item in checks.values()),
    }


def failure_preflight(req, stage: str, exc: BaseException, file_name=None) -> dict:
    checks = {}
    if req is not None:
        # 已读到的要求按实列出，未能量测的项如实判失败
        checks["format"] = _check(req["format"], "unreadable", False)
    checks["pipeline"] = _check(
        f"stage {stage} succeeded",
        f"{type(exc).__name__}: {exc}",
        False,
    )
    return {
        "file": file_name or (req["file_name"] if req else None),
        "checks": checks,
        "all_pass": False,
    }

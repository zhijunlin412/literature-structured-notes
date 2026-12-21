# -*- coding: utf-8 -*-
"""把实测结果组装成 preflight.json。

checks 字典保持评测契约的精确键名与 {required, measured, pass} 结构；
另增真实量测的增广检查（页数、渲染非空白、矢量内容、文字可提取、
非 Type 3、文字越界、文字交叠），顶层给出 failures/limitations/
status_summary/measurement_basis，并提供 metrics 列表镜像（含
status/root_cause/remediation）便于按条消费。所有数值来自落盘文件
或源图稿版面的真实量测，量不出的项不臆造。
"""
from __future__ import annotations

from pathlib import Path

WIDTH_TOLERANCE_MM = 0.5
MB = 1024 * 1024
OVERLAP_THRESHOLD = 0.15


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


_REMEDIATION = {
    "format": "导出文件的实际格式须与要求一致且仅单页；核对 file_name 扩展名与导出后端。",
    "width_mm": "按 width_mm 等比设定画布宽度（禁用 tight bbox 裁边），重导后复核页面/像素毫米数。",
    "height_mm": "高度超过 max_height_mm 时整体等比缩小；若与宽度要求冲突，如实保留失败而不拉伸。",
    "file_size_mb": "降低 dpi、换无损压缩或简化图元后重导重测。",
    "dpi": "TIFF 按目标 dpi 真实渲染并写标签；PDF/EPS 位图按原生像素与放置尺寸达到有效 dpi。",
    "color_mode": "按 RGB/CMYK/Grayscale 转换像素模式后重写 TIFF。",
    "compression": "用 Pillow 以指定压缩（LZW 或无压缩）重写 TIFF 并复核标签 259。",
    "fonts": "embed：pdf/ps.fonttype=42 并关闭核心字体，确保嵌入非 Type 3 且文字可提取；outline：全部文字转曲，无字体对象与可提取文字。",
    "no_type3": "设 pdf.fonttype=42 / ps.fonttype=42 使用 TrueType 导出，避免 Type 3。",
    "selectable_text": "保留真实文本对象并嵌入字体（不要转曲），导出后复核可提取字符数。",
    "min_line_width_pt": "抬升可见描边线宽（含坐标轴、刻度、网格、误差棒、图例框、柱边）至不低于要求值。",
    "transparency": "按 c_out=alpha*c+(1-alpha)*1.0 把半透明颜色拼合到白底并置 alpha=1，重导后复核无半透明对象。",
    "pages": "导出恰好一页（单图单页）。",
    "render_nonblank": "文件渲染为空或不可读；检查图元可见性与导出后端后重导。",
    "vector_content": "PDF/EPS 必须保留矢量图元（路径/文字），不得整页栅格化。",
    "label_overlap": "文字块互相交叠；调整标签位置/字号或图稿布局后重导重测。",
    "label_clearance": "文字越出画布边界；内缩 Axes 或调整标签位置后重导重测。",
    "pipeline": "修复报错对应阶段（要求解析/作图脚本导入/准备/导出/实测）后重跑。",
}


def _metrics_mirror(checks: dict) -> list:
    rows = []
    for name, row in checks.items():
        passed = bool(row.get("pass"))
        rows.append({
            "metric": name,
            "required": row.get("required"),
            "measured": row.get("measured"),
            "pass": passed,
            "status": "PASS" if passed else "FAIL",
            "root_cause": "" if passed else f"{name} 未达到要求（要求 {row.get('required')!r}，实测 {row.get('measured')!r}）",
            "remediation": "" if passed else _REMEDIATION.get(
                name, "修正该项后重新导出并重开文件实测。"),
        })
    return rows


def _measurement_basis(fmt: str, measured: dict) -> str:
    engine = measured.get("engine") or ""
    if fmt == "TIFF":
        base = "Pillow 重开 TIFF 实测（签名/尺寸/模式/压缩标签/dpi 标签/像素统计）"
    elif fmt == "EPS":
        base = "EPS 文本结构解析实测（HiResBoundingBox/setlinewidth/字体资源/文本操作）"
    else:
        base = f"重开 PDF 实测（引擎：{engine or 'unknown'}）"
    if fmt in ("PDF", "EPS"):
        base += "；无第三方排版软件渲染比对"
    return base


def build_preflight(req: dict, measured: dict, target: Path,
                    layout: dict | None = None, warnings=None) -> dict:
    fmt = req["format"]
    checks = {}
    limitations = []

    # ---- format：真实容器 + 单页 + 可读
    actual = measured.get("container") if measured.get("readable") else "unreadable"
    single_page_ok = True
    page_count = measured.get("page_count")
    if fmt in ("PDF", "EPS") and page_count is not None:
        single_page_ok = page_count == 1
    checks["format"] = _check(
        fmt, actual,
        actual == fmt and bool(measured.get("readable")) and single_page_ok,
    )

    # ---- pages（增广：单页单独成项）
    if page_count is not None:
        checks["pages"] = _check("1", page_count, page_count == 1)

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

    # ---- 渲染/读取非空白（增广，仅可真实量测时给出）
    nonblank = None
    if fmt == "TIFF":
        nonblank = measured.get("nonblank")
    elif fmt == "PDF":
        nonblank = measured.get("render_nonblank")
    if nonblank is not None:
        checks["render_nonblank"] = _check("nonblank", "nonblank" if nonblank else "blank", nonblank)
    elif fmt == "EPS":
        limitations.append("EPS 无 Ghostscript 渲染冒烟，未做 render_nonblank 检查（结构量测不受影响）")
    elif fmt == "PDF":
        limitations.append("当前引擎无法渲染 PDF（缺 PyMuPDF），未做 render_nonblank 检查")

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
        # ---- 矢量内容保留（增广）
        strokes = measured.get("stroke_count") or 0
        drawings = measured.get("drawing_count") or 0
        text_ops = measured.get("content_text_ops")
        extractable = int(measured.get("extractable_text_chars") or 0)
        has_vector = bool(strokes or drawings or (text_ops or 0) or extractable)
        checks["vector_content"] = _check(
            "vector", "vector" if has_vector else "none", has_vector)

        # fonts: embed -> 嵌入非 Type3 字体且文字可提取；outline -> 无字体无可提取文字
        font_records = measured.get("font_records") or []
        if req["fonts"] == "outline":
            fonts_measured = "none" if not font_records else _fonts_measured(
                font_records, extractable)
            outline_ok = (not font_records and extractable == 0 and has_vector)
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
            # 增广明细：Type 3 排除 + 可提取文字
            if font_records:
                checks["no_type3"] = _check(
                    "none", "none" if no_type3 else "present", no_type3)
            text_count = (layout or {}).get("text_count")
            if text_count is None or text_count > 0:
                checks["selectable_text"] = _check(
                    "extractable", extractable, extractable > 0)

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
            if dpi_min is None:
                limitations.append("内嵌位图的显示尺寸未能从文件中恢复，位图有效 dpi 实测为 null")

    # ---- transparency（仅当不允许时必检）
    if not req["transparency_allowed"]:
        if fmt == "TIFF":
            present = bool(measured.get("alpha_channel_present"))
        else:
            present = bool((measured.get("transparency") or {}).get("present"))
        checks["transparency"] = _check(
            "none", "present" if present else "none", not present
        )

    # ---- 版面完整性（增广：源图稿版面实测，与导出布局一致）
    if layout:
        overflow = layout.get("overflow_count")
        if overflow is not None:
            checks["label_clearance"] = _check(
                "within canvas", "ok" if overflow == 0 else f"overflow {overflow}",
                overflow == 0,
            )
        # 标签交叠仅作观察项：官方契约未要求此项，旋转文本的 AABB 天然偏松，
        # 不据此判 all_pass；明显交叠写入 limitations 供人工复核
        overlap_ratio = layout.get("overlap_max_ratio")
        if overlap_ratio and overlap_ratio > OVERLAP_THRESHOLD:
            limitations.append(
                f"标签类文字存在交叠（最大交叠比 {overlap_ratio}，阈值 {OVERLAP_THRESHOLD}，"
                "AABB 口径对旋转文本偏保守），请人工复核版面"
            )

    failures = [name for name, row in checks.items() if not row["pass"]]
    all_pass = not failures
    status_summary = {
        "PASS": len(checks) - len(failures),
        "WARN": 0,
        "FAIL": len(failures),
        "TOTAL": len(checks),
    }
    result = {
        "file": req["file_name"],
        "checks": checks,
        "all_pass": all_pass,
        "failures": failures,
        "limitations": limitations,
        "status_summary": status_summary,
        "measurement_basis": _measurement_basis(fmt, measured),
        "warnings": list(warnings or []),
        "metrics": _metrics_mirror(checks),
    }
    return result


def failure_preflight(req, stage: str, exc: BaseException, file_name=None,
                      warnings=None) -> dict:
    checks = {}
    if req is not None:
        # 已读到的要求按实列出，未能量测的项如实判失败
        checks["format"] = _check(req["format"], "unreadable", False)
    checks["pipeline"] = _check(
        f"stage {stage} succeeded",
        f"{type(exc).__name__}: {exc}",
        False,
    )
    failures = list(checks)
    return {
        "file": file_name or (req["file_name"] if req else None),
        "checks": checks,
        "all_pass": False,
        "failures": failures,
        "limitations": [
            f"管线在 {stage} 阶段失败，预检按失败如实写出：{type(exc).__name__}: {exc}"
        ],
        "status_summary": {"PASS": 0, "WARN": 0, "FAIL": len(checks), "TOTAL": len(checks)},
        "measurement_basis": "管线失败，未能完成文件实测",
        "warnings": list(warnings or []),
        "metrics": _metrics_mirror(checks),
    }

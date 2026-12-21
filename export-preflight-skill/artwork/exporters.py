# -*- coding: utf-8 -*-
"""真实导出：TIFF（经 PNG 渲染 + Pillow 转换）、PDF、EPS。"""
from __future__ import annotations

import os
import re
from io import BytesIO
from pathlib import Path

import matplotlib
from PIL import Image

from .prepare import outlined_text, savefig_facecolor


def _atomic_replace(data_producer, target: Path):
    tmp = target.with_name(target.name + ".part")
    try:
        data_producer(tmp)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _quantize_pixels(fig, dpi: int, ops):
    """按保存 dpi 把画布量化到整像素，避免 Agg 截断造成 ±1 像素偏差。"""
    w_in, h_in = (float(v) for v in fig.get_size_inches())
    px_w = max(1, int(round(w_in * dpi)))
    px_h = max(1, int(round(h_in * dpi)))
    if abs(px_w / dpi - w_in) > 1e-9 or abs(px_h / dpi - h_in) > 1e-9:
        fig.set_size_inches(px_w / dpi, px_h / dpi, forward=True)
        ops.append({
            "operation": "quantize_canvas_to_native_pixels",
            "target_pixels": [px_w, px_h],
            "quantized_mm": [round(px_w / dpi * 25.4, 6), round(px_h / dpi * 25.4, 6)],
            "pixel_interpolation_or_detail_upscaling": False,
        })
    return px_w, px_h


def save_tiff(fig, target: Path, req, ops) -> None:
    dpi = int(req["dpi"])
    _quantize_pixels(fig, dpi, ops)
    facecolor = savefig_facecolor(fig, req["transparency_allowed"])
    buffer = BytesIO()
    rc = {"savefig.bbox": "standard", "savefig.transparent": False,
          "savefig.dpi": "figure"}
    with matplotlib.rc_context(rc=rc):
        fig.savefig(
            buffer, format="png", dpi=dpi,
            facecolor=facecolor, edgecolor="none",
            transparent=False,
            bbox_inches=None, pad_inches=0,
        )
    buffer.seek(0)
    with Image.open(buffer) as rendered:
        rendered.load()
        rgba = rendered.convert("RGBA")

    # 统一白底拼合（TIFF 各目标模式均不含 alpha 通道）
    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    flat = Image.alpha_composite(background, rgba).convert("RGB")

    mode = req["color_mode"] or "RGB"
    if mode == "CMYK":
        image = flat.convert("CMYK")
        conversion_note = "Pillow RGBA->白底拼合->RGB->CMYK 朴素转换（非 ICC 校准）"
    elif mode == "Grayscale":
        image = flat.convert("L")
        conversion_note = "Pillow RGBA->白底拼合->L 亮度转换"
    else:
        image = flat
        conversion_note = "RGBA->白底拼合->RGB"

    compression = "tiff_lzw" if req["compression"] == "LZW" else "raw"

    def producer(tmp):
        image.save(tmp, format="TIFF", compression=compression, dpi=(dpi, dpi))

    _atomic_replace(producer, target)
    ops.append({
        "operation": "export_tiff",
        "dpi": dpi, "color_mode": mode,
        "compression": "LZW" if req["compression"] == "LZW" else "none",
        "color_conversion": conversion_note,
        "dpi_tag_written": True,
        "detail_upscaling": False,
    })


_VECTOR_RC_BASE = {
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
    "pdf.use14corefonts": False,
    "ps.useafm": False,
    "text.usetex": False,
    "svg.fonttype": "path",
    # 作图脚本可能在 import 时污染 savefig.*，导出必须按契约口径而非脚本口径
    "savefig.bbox": "standard",
    "savefig.transparent": False,
    "savefig.dpi": "figure",
}


def save_vector(fig, target: Path, req, ops, rc_overrides=None) -> None:
    fmt = req["format"].lower()  # "pdf" or "eps"
    rc = dict(_VECTOR_RC_BASE)
    if rc_overrides:
        rc.update(rc_overrides)
    facecolor = savefig_facecolor(fig, req["transparency_allowed"])

    outline = req.get("fonts") == "outline"
    with matplotlib.rc_context(rc=rc):
        ctx = outlined_text() if outline else _nullcontext()
        with ctx:
            fig.savefig(
                target, format=fmt, dpi=int(req["dpi"]),
                facecolor=facecolor, edgecolor="none",
                transparent=False,
                bbox_inches=None, pad_inches=0,
            )
    if fmt == "eps":
        _normalize_eps_dsc(target)
    ops.append({
        "operation": f"export_{fmt}",
        "fonts": req.get("fonts") or "embed",
        "fonttype": 42 if not outline else "paths",
        "raster_component_dpi": int(req["dpi"]),
        "vector_rasterized": False,
    })


class _nullcontext:
    def __enter__(self):
        return None

    def __exit__(self, *exc):
        return False


def _normalize_eps_dsc(path: Path) -> None:
    """规整 EPS 的 DSC 头部：Title 用目标文件名，保证 %%EOF 收尾。"""
    data = path.read_bytes()
    title = path.name.encode("latin-1", errors="replace")
    data = re.sub(rb"(?m)^%%Title:.*$", b"%%Title: " + title, data)
    data = re.sub(
        rb"(?m)^%%CreationDate:.*$",
        b"%%CreationDate: Sat Jan  1 00:00:00 2000",
        data,
    )
    if b"%%EOF" not in data:
        if not data.endswith(b"\n"):
            data += b"\n"
        data += b"%%EOF\n"
    path.write_bytes(data)

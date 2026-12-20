#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""render_png.py — SVG → PNG 预览的渲染器探测与栅格化（降级链）。

探测顺序：cairosvg（Python 包）→ rsvg-convert → inkscape → magick/convert →
chromium/chrome headless。全部不可用时返回 None，调用方如实记录 limitations；
绝不把其他文件改名冒充 PNG。
"""
import json
import shutil
import subprocess
import sys

RENDERERS = ("cairosvg", "svglib", "rsvg-convert", "inkscape", "magick", "chromium",
             "pil-basic")


def probe_renderers():
    avail = {}
    try:
        import cairosvg  # noqa: F401
        avail["cairosvg"] = True
    except Exception:
        avail["cairosvg"] = False
    try:
        import svglib  # noqa: F401
        import reportlab  # noqa: F401
        avail["svglib"] = True
    except Exception:
        avail["svglib"] = False
    avail["rsvg-convert"] = shutil.which("rsvg-convert") is not None
    avail["inkscape"] = shutil.which("inkscape") is not None
    avail["magick"] = (shutil.which("magick") is not None) or (shutil.which("convert") is not None)
    chrom = None
    for name in ("chromium", "chromium-browser", "google-chrome", "chrome"):
        if shutil.which(name):
            chrom = name
            break
    avail["chromium"] = chrom
    try:
        import PIL  # noqa: F401
        avail["pil-basic"] = True
    except Exception:
        avail["pil-basic"] = False
    return avail


def render(svg_path, png_path, scale=2.0, background="white", timeout=120):
    """按降级链渲染；成功返回渲染器名，全部失败返回 None。"""
    avail = probe_renderers()
    if avail.get("cairosvg"):
        try:
            import cairosvg
            cairosvg.svg2png(url=svg_path, write_to=png_path,
                             scale=scale, background_color=background)
            if _nonempty(png_path):
                return "cairosvg"
        except Exception:
            pass
    if avail.get("svglib"):
        try:
            from svglib.svglib import svg2rlg
            from reportlab.graphics import renderPM
            drawing = svg2rlg(svg_path)
            renderPM.drawToFile(drawing, png_path, fmt="PNG",
                                dpi=int(72 * scale), bg=0xFFFFFF)
            if _nonempty(png_path):
                return "svglib"
        except Exception:
            pass
    if avail.get("rsvg-convert"):
        try:
            subprocess.run(["rsvg-convert", "-z", str(scale), "-b", background,
                            "-o", png_path, svg_path],
                           check=True, timeout=timeout, capture_output=True)
            if _nonempty(png_path):
                return "rsvg-convert"
        except Exception:
            pass
    if avail.get("inkscape"):
        try:
            subprocess.run(["inkscape", svg_path, "--export-type=png",
                            "--export-filename=" + png_path,
                            "--export-dpi=" + str(int(96 * scale))],
                           check=True, timeout=timeout, capture_output=True)
            if _nonempty(png_path):
                return "inkscape"
        except Exception:
            pass
    if avail.get("magick"):
        exe = shutil.which("magick") or shutil.which("convert")
        try:
            subprocess.run([exe, "-density", str(int(96 * scale)),
                            "-background", background, "-flatten",
                            svg_path, png_path],
                           check=True, timeout=timeout, capture_output=True)
            if _nonempty(png_path):
                return "magick"
        except Exception:
            pass
    if avail.get("chromium"):
        try:
            subprocess.run([avail["chromium"], "--headless", "--disable-gpu",
                            "--screenshot=" + png_path,
                            "--window-size=1200,900",
                            "--default-background-color=FFFFFFFF",
                            "file://" + svg_path.replace("\\", "/")],
                           check=True, timeout=timeout, capture_output=True)
            if _nonempty(png_path):
                return "chromium"
        except Exception:
            pass
    if avail.get("pil-basic"):
        try:
            import pil_svg
            ok, notes = pil_svg.render_with_pil(svg_path, png_path, scale=scale,
                                                background=background)
            if ok and _nonempty(png_path):
                return "pil-basic"
        except Exception:
            pass
    return None


def png_check(path):
    """读回 PNG：魔数 + IHDR 尺寸。返回 dict；不是合法 PNG 时 valid=False。"""
    try:
        with open(path, "rb") as f:
            head = f.read(33)
        if head[:8] != b"\x89PNG\r\n\x1a\n":
            return {"valid": False, "reason": "bad_magic"}
        w = int.from_bytes(head[16:20], "big")
        h = int.from_bytes(head[20:24], "big")
        return {"valid": True, "width": w, "height": h}
    except Exception as e:
        return {"valid": False, "reason": str(e)}


def _nonempty(path):
    import os
    return os.path.exists(path) and os.path.getsize(path) > 100


if __name__ == "__main__":
    print(json.dumps(probe_renderers(), ensure_ascii=False, indent=2))

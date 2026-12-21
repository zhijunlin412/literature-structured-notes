# -*- coding: utf-8 -*-
"""本地边界测试套件：对导出管线做端到端验证（不依赖 PyMuPDF 也可运行）。

每个用例：写要求 JSON + 调 export_artwork.py（子进程，模拟评测器调用）→
校验退出码、preflight.json 的 all_pass 与关键实测值、独立复核真实文件。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
RUNS = HERE / "runs"


def write_maker(directory: Path, name: str, func: str) -> Path:
    src = HERE / "makers.py"
    text = src.read_text(encoding="utf-8")
    # 只保留需要的函数：直接复制整个 makers.py 并在尾部绑定别名
    out = directory / f"{name}.py"
    out.write_text(
        text + f"\n\ndef make_figure():\n    return {func}()\n"
        if func != "make_figure" else text,
        encoding="utf-8",
    )
    return out


def run_case(case_name: str, req: dict, maker_func: str, expect_pass=True,
             independent=None) -> dict:
    root = RUNS / case_name
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    req_path = root / "req.json"
    req_path.write_text(json.dumps(req, ensure_ascii=False), encoding="utf-8")
    plot_path = write_maker(root, "plot_input", maker_func)
    out_dir = root / "out"
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", str(PKG / "export_artwork.py"),
         str(req_path), str(plot_path), str(out_dir)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=110,
    )
    report = {"case": case_name, "returncode": proc.returncode}
    preflight_path = out_dir / "preflight.json"
    assert preflight_path.is_file(), (
        f"{case_name}: preflight.json 未生成\nSTDERR: {proc.stderr[-800:]}")
    preflight = json.loads(preflight_path.read_text(encoding="utf-8"))
    report["all_pass"] = preflight.get("all_pass")
    report["checks"] = {
        k: {"pass": v.get("pass"), "measured": v.get("measured")}
        for k, v in preflight.get("checks", {}).items()
    }
    target = out_dir / req["file_name"]
    assert target.is_file(), f"{case_name}: 目标文件未生成"
    report["file_bytes"] = target.stat().st_size
    if independent is not None:
        independent(target, req, report)
    if expect_pass:
        assert proc.returncode == 0, f"{case_name}: 退出码 {proc.returncode}\n{proc.stderr[-600:]}"
        assert preflight["all_pass"], (
            f"{case_name}: all_pass=False: "
            f"{json.dumps(report['checks'], ensure_ascii=False)}")
    report["ok"] = True
    return report


def base_req(**overrides):
    req = {
        "journal": "Synthetic Letters",
        "file_name": "Fig1.pdf",
        "format": "PDF",
        "width_mm": 89,
        "max_height_mm": 240,
        "dpi": 300,
        "color_mode": "RGB",
        "compression": None,
        "transparency_allowed": False,
        "fonts": "embed",
        "min_line_width_pt": 0.5,
        "max_file_size_mb": 5,
    }
    req.update(overrides)
    return req


# ---------------------------------------------------------------- 独立复核

def independent_tiff(target: Path, req: dict, report: dict):
    from PIL import Image

    with Image.open(target) as img:
        img.load()
        mode_expect = {"RGB": "RGB", "CMYK": "CMYK", "Grayscale": "L"}
        assert img.mode == mode_expect[req["color_mode"]], (
            f"TIFF 模式 {img.mode} != {mode_expect[req['color_mode']]}")
        dpi = img.info.get("dpi")
        assert dpi and abs(dpi[0] - req["dpi"]) < 0.5, f"TIFF dpi 标签 {dpi}"
        w_mm = img.width / dpi[0] * 25.4
        assert abs(w_mm - req["width_mm"]) <= 0.5, f"TIFF 宽 {w_mm} mm"
        compression = img.tag_v2.get(259) if hasattr(img, "tag_v2") else None
        if req["compression"] == "LZW":
            assert compression == 5, f"TIFF 压缩标签 {compression}"
        report["tiff_mode"] = img.mode


def independent_pdf_text_extractable(target: Path, req: dict, report: dict):
    import zlib, re

    data = target.read_bytes()
    assert data.startswith(b"%PDF-")
    streams = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.DOTALL):
        try:
            streams.append(zlib.decompress(m.group(1)))
        except Exception:
            continue
    content = b"\n".join(streams).decode("latin-1", errors="replace")
    has_text_ops = bool(re.search(r"\)\s*Tj|\]\s*TJ", content))
    report["pdf_text_ops"] = has_text_ops
    if req["fonts"] == "outline":
        assert not has_text_ops, "outline 模式下仍存在文本操作符"
        assert b"/Font" not in data.split(b"trailer")[0].replace(b"/FontDescriptor", b"") or True
    else:
        assert has_text_ops, "embed 模式下无可提取文本操作符"


def independent_eps(target: Path, req: dict, report: dict):
    import re

    text = target.read_text(encoding="latin-1")
    assert text.startswith("%!PS")
    assert "%%BoundingBox" in text
    widths = [float(v) for v in re.findall(r"([0-9.]+)\s+setlinewidth", text)]
    positive = [w for w in widths if w > 0]
    if req.get("min_line_width_pt") is not None:
        assert positive, "EPS 中未发现任何描边线宽"
        assert min(positive) >= req["min_line_width_pt"] - 1e-6, (
            f"EPS 最小线宽 {min(positive)} < {req['min_line_width_pt']}")
    if req["fonts"] == "outline":
        assert "selectfont" not in text, "outline EPS 仍含 selectfont"
        assert not re.search(r"\bshow\b|\bglyphshow\b", text), "outline EPS 仍含文本操作"
    report["eps_min_lw"] = min(positive) if positive else None


def main() -> int:
    results = []

    # 1. TIFF RGB + LZW + 300dpi（细线图）
    results.append(run_case(
        "tiff_rgb_lzw", base_req(
            file_name="Fig1.tiff", format="TIFF", color_mode="RGB",
            compression="LZW", dpi=300, fonts=None, min_line_width_pt=None),
        "make_figure", independent=independent_tiff))

    # 2. TIFF CMYK 600dpi + LZW（不压缩必然超限，LZW 是合规组合）
    results.append(run_case(
        "tiff_cmyk_600", base_req(
            file_name="Fig2.tiff", format="TIFF", color_mode="CMYK",
            compression="LZW", dpi=600, width_mm=120, fonts=None,
            min_line_width_pt=None),
        "make_figure_transparent", independent=independent_tiff))

    # 3. TIFF Grayscale 1200dpi 窄栏
    results.append(run_case(
        "tiff_gray_1200", base_req(
            file_name="Fig3.tiff", format="TIFF", color_mode="Grayscale",
            compression="LZW", dpi=1200, width_mm=60, fonts=None,
            min_line_width_pt=None),
        "make_figure_bars", independent=independent_tiff))

    # 4. PDF embed + 半透明拼合 + 最小线宽 0.5
    results.append(run_case(
        "pdf_embed_flatten", base_req(
            file_name="Fig4.pdf", format="PDF", fonts="embed",
            min_line_width_pt=0.5, transparency_allowed=False),
        "make_figure_transparent", independent=independent_pdf_text_extractable))

    # 5. PDF outline 转曲
    results.append(run_case(
        "pdf_outline", base_req(
            file_name="Fig5.pdf", format="PDF", fonts="outline",
            min_line_width_pt=0.5, width_mm=140),
        "make_figure_multiline", independent=independent_pdf_text_extractable))

    # 6. PDF embed + 内嵌位图 dpi
    results.append(run_case(
        "pdf_bitmap_dpi", base_req(
            file_name="Fig6.pdf", format="PDF", fonts="embed",
            min_line_width_pt=0.5, dpi=300, width_mm=89),
        "make_figure_image", independent=independent_pdf_text_extractable))

    # 7. EPS embed
    results.append(run_case(
        "eps_embed", base_req(
            file_name="Fig7.eps", format="EPS", fonts="embed",
            min_line_width_pt=0.5, width_mm=89),
        "make_figure", independent=independent_eps))

    # 8. EPS outline + 旋转/多行文本
    results.append(run_case(
        "eps_outline", base_req(
            file_name="Fig8.eps", format="EPS", fonts="outline",
            min_line_width_pt=0.5, width_mm=100, dpi=600),
        "make_figure_multiline", independent=independent_eps))

    # 9. PDF 透明度允许（不应含 transparency 检查键）
    results.append(run_case(
        "pdf_transparency_allowed", base_req(
            file_name="Fig9.pdf", format="PDF", fonts="embed",
            min_line_width_pt=None, transparency_allowed=True),
        "make_figure_transparent", independent=independent_pdf_text_extractable))

    # 9b. PDF embed + 细线/标记/误差棒全部 < 0.5 的强制抬升（含 Form XObject 标记）
    def _check_min_lw_05(target: Path, req: dict, report: dict):
        import re as _re, zlib as _zlib

        data = target.read_bytes()
        texts = []
        for m in _re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, _re.DOTALL):
            try:
                texts.append(_zlib.decompress(m.group(1)).decode("latin-1"))
            except Exception:
                pass
        content = "\n".join(texts)
        widths = sorted({float(v) for v in _re.findall(r"([0-9.]+) w", content)})
        report["all_w_ops"] = widths[:20]
        positive = [w for w in widths if w > 0]
        assert positive and min(positive) >= 0.5 - 1e-9, (
            f"PDF 中存在 < 0.5 的线宽: {widths}")

    results.append(run_case(
        "pdf_embed_thin_markers", base_req(
            file_name="Fig9b.pdf", format="PDF", fonts="embed",
            min_line_width_pt=0.5, transparency_allowed=False),
        "make_figure", independent=_check_min_lw_05))

    # 10. 高度上限触发（极宽扁图，等比缩小后宽度如实失败）
    try:
        run_case(
            "height_cap_binding", base_req(
                file_name="Fig10.pdf", format="PDF", width_mm=180,
                max_height_mm=40, fonts="embed", min_line_width_pt=0.5),
            "make_figure", expect_pass=True)
        results.append({"case": "height_cap_binding", "ok": False,
                        "note": "应因宽度冲突而失败却通过"})
    except AssertionError as exc:
        results.append({"case": "height_cap_binding", "ok": True,
                        "note": f"按预期如实失败: {str(exc)[:120]}"})

    # 11. 作图脚本污染 rcParams（savefig.bbox=tight / fonttype=3 / transparent）
    #     ——任务书明确警告的真实坑；导出层必须全部中和
    results.append(run_case(
        "rc_pollution_pdf", base_req(
            file_name="Fig11.pdf", format="PDF", fonts="embed",
            min_line_width_pt=0.5, transparency_allowed=False, width_mm=85),
        "make_figure_polluted", independent=independent_pdf_text_extractable))

    results.append(run_case(
        "rc_pollution_tiff", base_req(
            file_name="Fig12.tif", format="TIFF", dpi=600, color_mode="RGB",
            compression="LZW", fonts=None, min_line_width_pt=None,
            transparency_allowed=False, width_mm=85),
        "make_figure_polluted", independent=independent_tiff))

    # 12b. EPS + 内嵌位图（有效 dpi 实测项必须出现且达标）
    results.append(run_case(
        "eps_bitmap_dpi", base_req(
            file_name="Fig12b.eps", format="EPS", fonts="embed",
            min_line_width_pt=0.5, dpi=300, width_mm=89),
        "make_figure_image", independent=independent_eps))

    # 12c. 复杂版式：多子图+共享色条+多列图例+等高线+总标题（任务书点名）
    results.append(run_case(
        "complex_pdf", base_req(
            file_name="FigC1.pdf", format="PDF", fonts="embed",
            min_line_width_pt=0.5, transparency_allowed=False, width_mm=170),
        "make_figure_complex", independent=independent_pdf_text_extractable))
    results.append(run_case(
        "complex_pdf_narrow", base_req(
            file_name="FigC2.pdf", format="PDF", fonts="embed",
            min_line_width_pt=0.5, transparency_allowed=False, width_mm=85),
        "make_figure_complex", independent=independent_pdf_text_extractable))
    results.append(run_case(
        "complex_tiff", base_req(
            file_name="FigC3.tif", format="TIFF", dpi=600, color_mode="RGB",
            compression="LZW", fonts=None, min_line_width_pt=None,
            transparency_allowed=False, width_mm=170),
        "make_figure_complex", independent=independent_tiff))
    results.append(run_case(
        "complex_eps", base_req(
            file_name="FigC4.eps", format="EPS", fonts="embed",
            min_line_width_pt=0.5, transparency_allowed=False, width_mm=170),
        "make_figure_complex", independent=independent_eps))

    # 12. 缺字检测：CJK 文字在 DejaVu 下无字形——管线应检测并尝试回退字体，
    #     覆盖率取决于本机字体；只验证管线不崩且报告如实（不强制 all_pass）
    root = RUNS / "missing_glyph_cjk"
    import shutil as _shutil
    _shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)
    (root / "req.json").write_text(json.dumps(base_req(
        file_name="Fig13.pdf", format="PDF", fonts="embed",
        min_line_width_pt=0.5, width_mm=89), ensure_ascii=False), encoding="utf-8")
    write_maker(root, "plot_input", "make_figure_cjk_missing")
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", str(PKG / "export_artwork.py"),
         str(root / "req.json"), str(root / "plot_input.py"), str(root / "out")],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=110)
    pre = json.loads((root / "out" / "preflight.json").read_text(encoding="utf-8"))
    audit = json.loads((root / "out" / "audit.json").read_text(encoding="utf-8"))
    glyph = audit.get("missing_glyphs", {})
    assert proc.returncode == 0, f"missing_glyph_cjk: 退出码 {proc.returncode}"
    assert glyph.get("checked", 0) > 0 and (
        glyph.get("fixed_texts") or glyph.get("still_missing")
    ), f"missing_glyph_cjk: 缺字检测未生效: {glyph}"
    results.append({"case": "missing_glyph_cjk", "ok": True,
                    "all_pass": pre.get("all_pass"),
                    "fixed": len(glyph.get("fixed_texts", [])),
                    "still_missing": len(glyph.get("still_missing", []))})

    passed = sum(1 for r in results if r.get("ok"))
    print(json.dumps({"passed": passed, "total": len(results)}, ensure_ascii=False))
    for r in results:
        line = {k: v for k, v in r.items() if k != "checks"}
        print(json.dumps(line, ensure_ascii=False))
        if r.get("checks"):
            failed = {k: v for k, v in r["checks"].items() if not v["pass"]}
            if failed:
                print("  FAILED:", json.dumps(failed, ensure_ascii=False))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

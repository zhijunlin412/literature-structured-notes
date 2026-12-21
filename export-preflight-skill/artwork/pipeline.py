# -*- coding: utf-8 -*-
"""主流程装配：读要求 → 取图 → 准备 → 导出 → 重开实测 → 报告 → 合同收尾。"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import platform
import sys
import traceback
from pathlib import Path

import matplotlib

matplotlib.use("Agg", force=True)
import matplotlib.pyplot as plt
from matplotlib.backend_bases import FigureCanvasBase
from matplotlib.figure import Figure

from . import __version__, exporters, harbor, inspectors, preflight as preflight_mod
from .prepare import (
    analyze_layout,
    apply_target_size,
    enforce_min_line_width,
    fit_layout,
    fix_missing_glyphs,
    flatten_transparency,
    min_linewidth_rc_overrides,
)
from .requirements import load_requirements


def _json_write(path: Path, value) -> None:
    Path(path).write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_figure(plot_path):
    """导入作图脚本并调用无参 make_figure()；只取 Figure，不改科学数据。"""
    plot_path = Path(plot_path).resolve()
    if not plot_path.is_file():
        raise ValueError(f"作图脚本不存在: {plot_path}")
    module_name = "artwork_input_" + hashlib.sha256(
        str(plot_path).encode("utf-8")
    ).hexdigest()[:16]
    spec = importlib.util.spec_from_file_location(module_name, plot_path)
    if spec is None or spec.loader is None:
        raise ValueError("无法导入作图脚本")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    sys.path.insert(0, str(plot_path.parent))
    old_cwd = Path.cwd()
    try:
        os.chdir(plot_path.parent)  # 脚本内的相对数据引用按脚本所在目录解析
        spec.loader.exec_module(module)
        maker = getattr(module, "make_figure", None)
        if not callable(maker):
            raise ValueError("作图脚本必须定义可调用的 make_figure()")
        figure = maker()
    finally:
        os.chdir(old_cwd)
        if sys.path and sys.path[0] == str(plot_path.parent):
            sys.path.pop(0)
    if not isinstance(figure, Figure):
        # 有的作图脚本不显式返回 Figure；此时取当前 pyplot 图（须确有其物）
        candidate = plt.gcf()
        if figure is None and isinstance(candidate, Figure) and candidate.axes:
            figure = candidate
        else:
            raise ValueError(
                f"make_figure() 必须返回 matplotlib.figure.Figure，实际为 {type(figure).__name__}"
            )
    if figure.canvas is None:
        FigureCanvasBase(figure)
    return figure


def _audit_document(req, req_path, plot_path, target, measured, ops, preflight):
    return {
        "tool": {"name": "export_artwork", "version": __version__},
        "environment": {
            "python": platform.python_version(),
            "matplotlib": matplotlib.__version__,
            "pillow": __import__("PIL").__version__,
            "pymupdf": getattr(inspectors.fitz, "VersionBind", None)
            if inspectors.fitz is not None else None,
            "pdf_inspection_engine": measured.get("engine"),
        },
        "inputs": {
            "requirements": {"name": Path(req_path).name, "sha256": _sha256(req_path)},
            "plot_script": {"name": Path(plot_path).name, "sha256": _sha256(plot_path)},
        },
        "normalized_requirements": {
            k: v for k, v in req.items() if not k.startswith("_")
        },
        "requirement_mapping": req.get("_mapping", []),
        "warnings": req.get("_warnings", []),
        "presentation_operations": ops,
        "target": {
            "file_name": Path(target).name,
            "bytes": Path(target).stat().st_size,
            "sha256": _sha256(target),
        },
        "independent_measurements": measured,
        "all_pass": preflight.get("all_pass"),
        "honesty_notes": [
            "所有通过结论来自对落盘文件的重新打开与实测，不采用内存声明值。",
            "未在任何第三方投稿/排版软件中实际验证兼容性，不作此类声称。",
            "内嵌位图未做插值放大或细节伪造；低原生分辨率会如实导致 dpi 检查失败。",
        ],
    }


def run_export(req_path, plot_path, output_dir) -> int:
    req_path = Path(req_path)
    plot_path = Path(plot_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    req = None
    target = None
    stage = "requirements"
    try:
        req = load_requirements(req_path)
        target = output_dir / req["file_name"]
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target.unlink()

        stage = "import_plot_script"
        figure = load_figure(plot_path)

        ops = []
        try:
            stage = "prepare"
            apply_target_size(figure, req, ops)
            # 重新排版：画布变小后按新尺寸重跑 tight_layout（constrained
            # layout 的图稿除外），随后再做文字包围盒级修正
            try:
                if figure.get_layout_engine() is None:
                    figure.tight_layout(pad=0.4)
                    ops.append({
                        "operation": "tight_layout_reflow",
                        "pad": 0.4,
                        "reason": "目标画布下重排子图使标签留在图幅内",
                        "scientific_data_modified": False,
                    })
            except Exception as exc:
                ops.append({"operation": "tight_layout_reflow",
                            "skipped": f"{type(exc).__name__}: {exc}"})
            glyph_report = fix_missing_glyphs(figure, ops)
            if req["min_line_width_pt"] is not None and req["format"] in ("PDF", "EPS"):
                enforce_min_line_width(figure, req["min_line_width_pt"], ops)
            if not req["transparency_allowed"]:
                flatten_transparency(figure, ops)
            # 版面完整性：平移居中 ⇄ 内缩 Axes ⇄ 缩字号 的组合修正
            layout = analyze_layout(figure)
            if layout.get("overflow_count"):
                layout = fit_layout(figure, layout, ops)
            rc_overrides = {}
            if req["min_line_width_pt"] is not None and req["format"] in ("PDF", "EPS"):
                rc_overrides = min_linewidth_rc_overrides(req["min_line_width_pt"])

            stage = "export"
            if req["format"] == "TIFF":
                exporters.save_tiff(figure, target, req, ops)
            else:
                exporters.save_vector(figure, target, req, ops, rc_overrides)

            stage = "inspection"
            measured = inspectors.inspect_artwork(target, req["format"])
            preflight = preflight_mod.build_preflight(
                req, measured, target, layout=layout,
                warnings=req.get("_warnings", []),
            )
            if glyph_report.get("still_missing"):
                preflight["limitations"].append(
                    "以下字符在当前环境与回退字体中均无字形，导出文件中可能缺失: "
                    + "; ".join(f"{item['text']} -> {item['chars']}"
                                for item in glyph_report["still_missing"][:5])
                )
            if glyph_report.get("fixed_texts"):
                families = sorted({item["fallback"]
                                   for item in glyph_report["fixed_texts"]})
                preflight["limitations"].append(
                    f"{len(glyph_report['fixed_texts'])} 处文字因原字体缺字形改用 "
                    f"{'/'.join(families)} 渲染（文字内容未改）"
                )
            if req["format"] in ("PDF", "EPS") and any(
                getattr(ax, "images", None) for ax in figure.axes
            ):
                preflight["limitations"].append(
                    "内嵌位图由 matplotlib 后端按导出 dpi 重采样写入"
                    "（插值放大不恢复原生细节，如实声明）；有效分辨率以落盘文件实测为准"
                )
            audit = _audit_document(
                req, req_path, plot_path, target, measured, ops, preflight
            )
            audit["layout_analysis"] = layout
            audit["missing_glyphs"] = glyph_report
        finally:
            try:
                plt.close(figure)
            except Exception:
                pass

        _json_write(output_dir / "preflight.json", preflight)
        try:
            _json_write(output_dir / "audit.json", audit)
        except Exception:
            pass  # audit.json 是附加证据，写失败不拖垮案例
        try:
            harbor.finalize_result(output_dir, req_path, req, preflight, target, ops)
        except Exception:
            pass
        print(json.dumps({
            "status": "ok", "file": req["file_name"],
            "all_pass": preflight["all_pass"],
            "failed_checks": [k for k, v in preflight["checks"].items() if not v["pass"]],
        }, ensure_ascii=False))
        return 0
    except Exception as exc:
        preflight = preflight_mod.failure_preflight(
            req, stage, exc, file_name=req["file_name"] if req else None
        )
        preflight["error_traceback_tail"] = traceback.format_exc()[-3000:]
        try:
            _json_write(output_dir / "preflight.json", preflight)
        except Exception:
            pass
        try:
            harbor.finalize_result(output_dir, req_path, req, preflight, target, [])
        except Exception:
            pass
        print(
            f"export_artwork: {stage}: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1

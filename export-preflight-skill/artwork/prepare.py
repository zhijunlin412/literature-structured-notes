# -*- coding: utf-8 -*-
"""图稿准备：尺寸、最小线宽、透明度白底拼合、文字转曲（渲染器级补丁）。

所有操作只改呈现层（画布尺寸、线宽、颜色拼合、文字栅格化路径），
绝不改写科学数据数组的数值。
"""
from __future__ import annotations

import contextlib
import math

import numpy as np
from matplotlib import rcParams
from matplotlib.collections import Collection
from matplotlib.colors import to_rgba, to_rgba_array
from matplotlib.image import AxesImage
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.text import Text


# ---------------------------------------------------------------- 尺寸

def apply_target_size(fig, req, ops):
    """保持原纵横比把宽度调到 width_mm；高度超限时整体等比缩小。"""
    w0, h0 = (float(v) for v in fig.get_size_inches())
    if not (math.isfinite(w0) and math.isfinite(h0)) or w0 <= 0 or h0 <= 0:
        w0, h0 = 6.4, 4.8
    aspect = h0 / w0
    target_w_mm = float(req["width_mm"])
    target_h_mm = target_w_mm * aspect
    capped = False
    if target_h_mm > float(req["max_height_mm"]) + 1e-9:
        target_h_mm = float(req["max_height_mm"])
        target_w_mm = target_h_mm / aspect
        capped = True
    fig.set_size_inches(target_w_mm / 25.4, target_h_mm / 25.4, forward=True)
    ops.append({
        "operation": "set_figure_size",
        "original_size_in": [round(w0, 6), round(h0, 6)],
        "target_width_mm": round(target_w_mm, 6),
        "target_height_mm": round(target_h_mm, 6),
        "aspect_preserved": True,
        "height_cap_binding": capped,
        "note": ("高度上限触发，等比缩小后宽度小于要求值，width_mm 检查将如实失败"
                 if capped else None),
        "scientific_data_modified": False,
    })
    return capped


# ---------------------------------------------------------------- 最小线宽

_RC_LINEWIDTH_KEYS = (
    "axes.linewidth", "xtick.major.width", "xtick.minor.width",
    "ytick.major.width", "ytick.minor.width", "grid.linewidth",
    "lines.linewidth", "lines.markeredgewidth", "patch.linewidth",
)


def min_linewidth_rc_overrides(min_pt: float) -> dict:
    """Axis.draw 在建 tick 时读取 rcParams，保存期需同步抬高。"""
    overrides = {}
    for key in _RC_LINEWIDTH_KEYS:
        try:
            overrides[key] = max(float(rcParams[key]), float(min_pt))
        except Exception:
            continue
    return overrides


def enforce_min_line_width(fig, min_pt: float, ops):
    """把每个可见正线宽抬到 min_pt（零宽=不绘制，保持不动）。"""
    min_pt = float(min_pt)
    changed = 0
    skipped = []
    for artist in fig.findobj(include_self=True):
        try:
            if isinstance(artist, Line2D):
                if not artist.get_visible():
                    continue
                lw = float(artist.get_linewidth())
                if 0 < lw < min_pt:
                    artist.set_linewidth(min_pt)
                    changed += 1
                marker = artist.get_marker()
                if marker not in (None, "", "None", "none", " "):
                    mew = float(artist.get_markeredgewidth())
                    if 0 < mew < min_pt:
                        artist.set_markeredgewidth(min_pt)
                        changed += 1
            elif isinstance(artist, Collection):
                lws = artist.get_linewidths()
                if lws is None:
                    continue
                arr = np.atleast_1d(np.asarray(lws, dtype=float))
                if arr.size == 0:
                    continue
                mask = (arr > 0) & (arr < min_pt)
                if mask.any():
                    artist.set_linewidths(np.where(mask, min_pt, arr))
                    changed += 1
            elif isinstance(artist, Patch):
                if not artist.get_visible():
                    continue
                lw = artist.get_linewidth()
                if lw is None:
                    continue
                lw = float(lw)
                if 0 < lw < min_pt:
                    artist.set_linewidth(min_pt)
                    changed += 1
        except Exception as exc:  # 奇异 artist 不静默赋值，记录后由实测兜底
            skipped.append({"artist": type(artist).__name__,
                            "error": f"{type(exc).__name__}: {exc}"})
    ops.append({
        "operation": "raise_min_line_width",
        "minimum_pt": min_pt,
        "artists_changed": changed,
        "skipped_artists": skipped,
        "zero_width_lines_untouched": True,
        "scientific_data_modified": False,
    })


# ---------------------------------------------------------------- 透明度拼合

def _flatten_color_array(rgba, base):
    """rgba (n,4) 按白底等效公式拼合到 base 色上，alpha 全部置 1。"""
    out = np.asarray(rgba, dtype=float).copy()
    alpha = out[:, 3].copy()
    blend = alpha < 1.0 - 1e-12
    if blend.any():
        for ch in range(3):
            out[blend, ch] = alpha[blend] * out[blend, ch] + (1.0 - alpha[blend]) * base[ch]
        out[:, 3] = 1.0
    return out


def _artist_base_rgb(artist, fig_base):
    """就近取 axes 底色作为拼合基底，否则用图底色。"""
    ax = getattr(artist, "axes", None)
    if ax is not None:
        try:
            fc = to_rgba(ax.get_facecolor())
            if fc[3] > 0:
                b = tuple(
                    fc[3] * fc[i] + (1 - fc[3]) * fig_base[i] for i in range(3)
                )
                return b
        except Exception:
            pass
    return fig_base


def flatten_transparency(fig, ops):
    """透明度不允许时：所有半透明颜色按白底等效拼合，并去掉 alpha。"""
    fig_fc = to_rgba(fig.patch.get_facecolor())
    fig_base = (
        tuple(fig_fc[3] * fig_fc[i] + (1 - fig_fc[3]) * 1.0 for i in range(3))
        if fig_fc[3] < 1.0 else fig_fc[:3]
    )
    if fig_fc[3] < 1.0:
        fig.patch.set_facecolor((*fig_base, 1.0))

    getter_pairs = (
        ("get_color", "set_color"),
        ("get_facecolor", "set_facecolor"),
        ("get_edgecolor", "set_edgecolor"),
        ("get_markerfacecolor", "set_markerfacecolor"),
        ("get_markeredgecolor", "set_markeredgecolor"),
    )
    changed = 0
    for artist in fig.findobj(include_self=True):
        if isinstance(artist, AxesImage):
            arr = artist.get_array()
            if arr is not None and getattr(arr, "ndim", 0) == 3 and arr.shape[-1] == 4:
                base = _artist_base_rgb(artist, fig_base)
                data = np.asarray(arr, dtype=float)
                alpha = data[..., 3:4]
                data[..., :3] = alpha * data[..., :3] + (1.0 - alpha) * np.asarray(base)
                artist.set_data(data[..., :3])
                changed += 1
            continue
        try:
            a0 = artist.get_alpha()
            a0 = 1.0 if a0 is None else float(a0)
        except Exception:
            a0 = 1.0
        artist_touched = False
        for getter_name, setter_name in getter_pairs:
            getter = getattr(artist, getter_name, None)
            setter = getattr(artist, setter_name, None)
            if not (callable(getter) and callable(setter)):
                continue
            try:
                value = getter()
                if value is None or (isinstance(value, str) and value.lower() == "none"):
                    continue
                rgba = to_rgba_array(value)
            except Exception:
                continue
            base = _artist_base_rgb(artist, fig_base)
            rgba = np.asarray(rgba, dtype=float)
            rgba[:, 3] = rgba[:, 3] * a0
            flattened = _flatten_color_array(rgba, base)
            if not np.allclose(flattened, np.asarray(to_rgba_array(value), dtype=float)):
                try:
                    setter(flattened if flattened.shape[0] > 1 else tuple(flattened[0]))
                    artist_touched = True
                except Exception:
                    continue
        if artist_touched:
            changed += 1
        if a0 < 1.0:
            try:
                artist.set_alpha(1.0)
            except Exception:
                pass
    ops.append({
        "operation": "flatten_transparency_on_background",
        "background_rgb": [round(c, 6) for c in fig_base],
        "artists_flattened": changed,
        "formula": "c_out = alpha*c + (1-alpha)*background, alpha -> 1",
        "scientific_data_modified": False,
    })
    return fig_base


def savefig_facecolor(fig, transparency_allowed: bool):
    if transparency_allowed:
        return "auto"
    fc = to_rgba(fig.patch.get_facecolor())
    if fc[3] < 1.0:
        return (1.0, 1.0, 1.0, 1.0)
    return fc


# ---------------------------------------------------------------- 文字转曲

def _outline_draw_text(self, gc, x, y, s, prop, angle, ismath=False, mtext=None):
    """draw_text 的转曲替代：把字形轮廓作为填充路径绘制。

    draw_text 与 draw_path 的坐标约定并不一致：draw_path 一律接收 y 轴向上的
    display 坐标；而 draw_text 在 flipy() 为真的后端（Agg）收到的是 y 轴向下
    的坐标。因此这里先把 y 折算回 display 坐标，再按 angle 逆时针旋转，
    最后交给本渲染器的 draw_path 完成各自单位换算。
    """
    from matplotlib.textpath import TextPath
    from matplotlib.transforms import Affine2D, IdentityTransform

    if isinstance(s, str) and s:
        fontsize = prop.get_size_in_points()
        try:
            if self.flipy():
                y = float(self.get_canvas_width_height()[1]) - y
        except Exception:
            pass
        path = TextPath((x, y), s, size=fontsize, prop=prop)
        if angle:
            path = path.transformed(Affine2D().rotate_deg_around(x, y, angle))
        try:
            gc.set_linewidth(0.0)
        except Exception:
            pass
        self.draw_path(gc, path, IdentityTransform(), rgbFace=gc.get_rgb())


@contextlib.contextmanager
def outlined_text():
    """在上下文内把 PDF/PS/Agg 后端的 draw_text 替换为转曲绘制。"""
    import importlib

    patched = []
    targets = [
        ("matplotlib.backends.backend_pdf", "RendererPdf"),
        ("matplotlib.backends.backend_ps", "RendererPS"),
        ("matplotlib.backends.backend_agg", "RendererAgg"),
    ]
    for module_name, class_name in targets:
        try:
            module = importlib.import_module(module_name)
            cls = getattr(module, class_name)
            original = cls.draw_text
            cls.draw_text = _outline_draw_text
            patched.append((cls, original))
        except Exception:
            continue
    try:
        yield len(patched)
    finally:
        for cls, original in patched:
            try:
                cls.draw_text = original
            except Exception:
                pass


# ---------------------------------------------------------------- 版面完整性

def _text_bboxes(fig):
    """返回 [(text_artist, bbox_display_px, is_tick_label)]；clip_on 的文字取裁剪后的可见范围。

    触发一次 Agg 绘制以拿到真实渲染器；字号/位置即最终导出几何，
    PDF/EPS 与此布局一致（矢量导出不改相对排布），TIFF 即该布局的栅格化。
    """
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    tick_labels = set()
    for ax in fig.axes:
        try:
            tick_labels.update(id(t) for t in ax.get_xticklabels())
            tick_labels.update(id(t) for t in ax.get_yticklabels())
            for axis in (ax.xaxis, ax.yaxis):
                tick_labels.update(id(t) for t in axis.get_minorticklabels())
        except Exception:
            continue
    records = []
    for text in fig.findobj(Text):
        try:
            if not text.get_visible() or not str(text.get_text()).strip():
                continue
            bbox = text.get_window_extent(renderer=renderer)
        except Exception:
            continue
        if bbox.width <= 0 or bbox.height <= 0:
            continue  # 被完全裁掉的文字没有可见范围
        records.append((text, bbox, id(text) in tick_labels))
    return records


def analyze_layout(fig, overlap_threshold: float = 0.15) -> dict:
    """版面完整性实测：文字是否越出画布、标签两两交叠比（交叠/较小框）。

    交叠分析只针对标签类文字（轴标题、图题、图例、注释、图级文字）；
    刻度标签之间在角落的轻微交叠属于常规排版，不计入交叠对，但仍参与
    越界（裁切）检查。返回 dict，供自动修正与预检引用；不修改图稿。
    """
    width_px, height_px = (float(v) for v in fig.canvas.get_width_height())
    records = _text_bboxes(fig)
    overflow = []
    union = None
    for text, bbox, _is_tick in records:
        outside = (
            bbox.x0 < -0.5 or bbox.y0 < -0.5
            or bbox.x1 > width_px + 0.5 or bbox.y1 > height_px + 0.5
        )
        if outside:
            overflow.append(str(text.get_text())[:40])
        union = bbox if union is None else union.union([union, bbox])
    labels = [(t, b) for (t, b, is_tick) in records if not is_tick]
    pairs = []
    max_ratio = 0.0
    for i in range(len(labels)):
        for j in range(i + 1, len(labels)):
            (ta, ba), (tb, bb) = labels[i], labels[j]
            inter_w = min(ba.x1, bb.x1) - max(ba.x0, bb.x0)
            inter_h = min(ba.y1, bb.y1) - max(ba.y0, bb.y0)
            if inter_w <= 0 or inter_h <= 0:
                continue
            inter = inter_w * inter_h
            smaller = min(ba.width * ba.height, bb.width * bb.height)
            if smaller <= 0:
                continue
            ratio = inter / smaller
            if ratio > max_ratio:
                max_ratio = ratio
            if ratio > overlap_threshold:
                pairs.append({
                    "texts": [str(ta.get_text())[:30], str(tb.get_text())[:30]],
                    "ratio": round(ratio, 4),
                })
    return {
        "text_count": len(records),
        "canvas_px": [width_px, height_px],
        "text_union_px": (
            [round(union.x0, 1), round(union.y0, 1), round(union.x1, 1), round(union.y1, 1)]
            if union is not None else None
        ),
        "overflow_texts": overflow,
        "overflow_count": len(overflow),
        "overlap_max_ratio": round(max_ratio, 4),
        "overlap_threshold": overlap_threshold,
        "overlap_pairs": pairs[:10],
        "overlap_pair_count": len(pairs),
        "measurement_basis": (
            "matplotlib 渲染器对源图稿的版面实测；矢量导出与该布局一致，"
            "栅格导出为该布局的像素化"
        ),
    }


def recenter_axes_for_clearance(fig, layout: dict, ops) -> dict:
    """文字块整体偏移时平移所有 Axes 使其居中（不改变尺寸与字号）。

    图级文字（suptitle 等 fig.texts）按同一位移移动。返回新的版面分析。
    """
    if not layout.get("overflow_count"):
        return layout
    union = layout.get("text_union_px")
    canvas = layout.get("canvas_px")
    if not union or not canvas:
        return layout
    width_px, height_px = canvas
    dx_px = width_px / 2.0 - (union[0] + union[2]) / 2.0
    dy_px = height_px / 2.0 - (union[1] + union[3]) / 2.0
    if abs(dx_px) < 0.75 and abs(dy_px) < 0.75:
        return layout
    dx = dx_px / width_px
    dy = dy_px / height_px
    for ax in fig.axes:
        try:
            pos = ax.get_position()
            ax.set_position([pos.x0 + dx, pos.y0 + dy, pos.width, pos.height])
        except Exception:
            continue
    for text in fig.texts:
        try:
            x, y = text.get_position()
            text.set_position((x + dx, y + dy))
        except Exception:
            continue
    ops.append({
        "operation": "recenter_axes_for_text_clearance",
        "shift_fraction": [round(dx, 6), round(dy, 6)],
        "reason": "文字块整体偏离画布中心，平移 Axes 使文字块居中",
        "canvas_size_unchanged": True,
        "scientific_data_modified": False,
    })
    return analyze_layout(fig)


def fit_layout(fig, layout: dict, ops, axes_floor: float = 0.5,
               font_floor: float = 0.5, rounds: int = 3) -> dict:
    """把越界文字纳入画布的组合修正：平移居中 ⇄ 内缩 Axes ⇄ 缩字号。

    交替执行是因为三者互相影响（缩 Axes 后文字相对变大，缩字号后
    又出现内缩空间）。到下限仍越界则停止，label_clearance 检查将如实
    失败。返回最终版面分析。
    """
    current = layout
    for _ in range(rounds):
        if not current.get("overflow_count"):
            break
        current = recenter_axes_for_clearance(fig, current, ops)
        current = shrink_axes_for_clearance(fig, current, ops, floor=axes_floor)
        if not current.get("overflow_count"):
            break
        current = shrink_fonts_for_clearance(fig, current, ops, floor=font_floor)
        current = recenter_axes_for_clearance(fig, current, ops)
    return current


# ---------------------------------------------------------------- 缺字

def fix_missing_glyphs(fig, ops, fallback_family: str = "DejaVu Sans") -> dict:
    """检测当前字体无法渲染的字符，并把对应文字改到能覆盖的回退字体。

    缺字在导出文件里呈现为 .notdef 方块（“特殊符号缺失”），属于图文完整
    性缺陷；回退字体只改字形来源，不改文字内容。数学式（$...$）走独立的
    mathtext 字体，跳过。回退按候选链取第一个覆盖缺失字符且本机可用的
    字体。返回 {"checked", "fixed_texts", "still_missing"}。
    """
    from matplotlib import font_manager, ft2font

    report = {"checked": 0, "fixed_texts": [], "still_missing": []}
    candidates = [fallback_family, "Noto Sans CJK SC", "Noto Sans CJK",
                  "SimHei", "Microsoft YaHei", "Arial Unicode MS",
                  "WenQuanYi Zen Hei", "sans-serif"]
    fallback_maps = []
    for name in candidates:
        try:
            path = font_manager.findfont(
                font_manager.FontProperties(family=name),
                fallback_to_default=False)
            fallback_maps.append((name, ft2font.FT2Font(path).get_charmap()))
        except Exception:
            continue

    for text in fig.findobj(Text):
        content = str(text.get_text())
        if not content.strip() or "$" in content:
            continue
        report["checked"] += 1
        try:
            path = font_manager.findfont(text.get_fontproperties())
            cmap = ft2font.FT2Font(path).get_charmap()
        except Exception:
            continue
        missing = sorted({
            ch for ch in content
            if ord(ch) > 32 and ord(ch) not in cmap
        })
        if not missing:
            continue
        chosen = None
        for name, fmap in fallback_maps:
            if all(ord(ch) in fmap for ch in missing):
                chosen = name
                break
        if chosen is not None:
            try:
                text.set_fontfamily(chosen)
                report["fixed_texts"].append({
                    "text": content[:40],
                    "chars": "".join(missing),
                    "fallback": chosen,
                })
                continue
            except Exception:
                pass
        report["still_missing"].append({
            "text": content[:40], "chars": "".join(missing)})
    if report["fixed_texts"]:
        ops.append({
            "operation": "fallback_font_for_missing_glyphs",
            "fixed": len(report["fixed_texts"]),
            "still_missing": report["still_missing"],
            "text_content_modified": False,
            "scientific_data_modified": False,
        })
    return report


def shrink_axes_for_clearance(fig, layout: dict, ops, floor: float = 0.65,
                              max_iter: int = 6) -> dict:
    """文字越出画布时把各 Axes 等比内缩（画布物理尺寸不变，字号不变）。

    字号不随 Axes 缩放，单次估计偏乐观，故按实测结果迭代，直到文字全部
    进入画布或触及缩放下限；到下限仍越界则停止并如实留在检查结果里。
    返回最终版面分析。
    """
    if not layout.get("overflow_count"):
        return layout
    axes_list = [ax for ax in fig.axes]
    if not axes_list:
        return layout
    total_scale = 1.0
    current = layout
    for _ in range(max_iter):
        union = current.get("text_union_px")
        canvas = current.get("canvas_px")
        if not current.get("overflow_count") or not union or not canvas:
            break
        width_px, height_px = canvas
        span_x = max(union[2] - union[0], 1.0)
        span_y = max(union[3] - union[1], 1.0)
        margin = 2.0
        scale = min((width_px - 2 * margin) / span_x,
                    (height_px - 2 * margin) / span_y, 1.0)
        if total_scale * scale < floor:
            scale = floor / total_scale
        if scale >= 0.999:
            break
        for ax in axes_list:
            try:
                pos = ax.get_position()
                ax.set_position([
                    0.5 + (pos.x0 - 0.5) * scale,
                    0.5 + (pos.y0 - 0.5) * scale,
                    pos.width * scale,
                    pos.height * scale,
                ])
            except Exception:
                continue
        total_scale *= scale
        current = analyze_layout(fig)
        if total_scale <= floor + 1e-9 and current.get("overflow_count"):
            break
    if total_scale < 0.999:
        ops.append({
            "operation": "shrink_axes_for_text_clearance",
            "scale": round(total_scale, 6),
            "reason": "文字越出画布，等比内缩 Axes 以纳入画布",
            "remaining_overflow": current.get("overflow_count", 0),
            "canvas_size_unchanged": True,
            "scientific_data_modified": False,
        })
    return current


def shrink_fonts_for_clearance(fig, layout: dict, ops, floor: float = 0.72,
                               max_iter: int = 14) -> dict:
    """Axes 内缩仍越界时按比例缩小全部文字字号（任务允许“字号适当缩小”）。

    每轮按文字块总跨度与可用画布的比例缩字号并重排，直到全部进入画布
    或到下限；到下限仍越界则停止并如实留在检查结果里。返回最终版面分析。
    """
    current = layout
    total = 1.0
    for _ in range(max_iter):
        if not current.get("overflow_count"):
            break
        union = current.get("text_union_px")
        canvas = current.get("canvas_px")
        if not union or not canvas:
            break
        width_px, height_px = canvas
        span_x = max(union[2] - union[0], 1.0)
        span_y = max(union[3] - union[1], 1.0)
        margin = 2.0
        factor = min((width_px - 2 * margin) / span_x,
                     (height_px - 2 * margin) / span_y, 1.0)
        if factor >= 0.9995:
            break
        if total * factor < floor:
            factor = floor / total
        changed = False
        for text in fig.findobj(Text):
            try:
                size = float(text.get_fontsize())
                text.set_fontsize(size * factor)
                changed = True
            except Exception:
                continue
        if not changed:
            break
        total *= factor
        current = analyze_layout(fig)
        if total <= floor + 1e-9 and current.get("overflow_count"):
            break
    if total < 0.999:
        ops.append({
            "operation": "shrink_fonts_for_text_clearance",
            "font_scale": round(total, 6),
            "reason": "文字越出画布且 Axes 内缩不足，按比例缩小字号以纳入画布",
            "remaining_overflow": current.get("overflow_count", 0),
            "canvas_size_unchanged": True,
            "scientific_data_modified": False,
        })
    return current

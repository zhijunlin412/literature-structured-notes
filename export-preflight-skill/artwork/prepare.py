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

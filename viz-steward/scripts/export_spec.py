# -*- coding: utf-8 -*-
"""export_spec.py — 发表级导出规格、配色与可读性检查（纯 Python 标准库）。

包含：
- 期刊/报告画布规格预设（栏宽 mm、dpi 下限、字号/线宽下限）；
- Okabe–Ito 色盲友好调色板与灰度备用线型/填充；
- 相对亮度、灰度可辨性、色觉障碍（deuteranopia 近似）模拟对比检查；
- 导出规格合规检查，返回可写入 quality_check.json 的结构化结果。

所有检查均为确定性计算，不做任何外部依赖。
"""

PT_PER_MM = 72.0 / 25.4  # 1 mm = 2.8346 pt

# ---------------------------------------------------------------- 期刊规格
# 栏宽为公开投稿指南中的常见值（mm）；仅作预设，plan 可覆盖。
JOURNALS = {
    "generic": {
        "label": "通用报告",
        "single_mm": 89.0, "double_mm": 183.0,
        "min_dpi": 300, "min_font_pt": 5.0, "min_line_pt": 0.5,
    },
    "nature": {
        "label": "Nature 系（单栏 89 mm / 双栏 183 mm，5–7 pt）",
        "single_mm": 89.0, "double_mm": 183.0,
        "min_dpi": 300, "min_font_pt": 5.0, "max_font_pt": 7.0,
        "min_line_pt": 0.5,
    },
    "science": {
        "label": "Science 系（单栏 55 mm / 双栏 174 mm）",
        "single_mm": 55.0, "double_mm": 174.0,
        "min_dpi": 300, "min_font_pt": 5.5, "min_line_pt": 0.5,
    },
    "acs": {
        "label": "ACS 系（单栏 82.6 mm / 双栏 177.8 mm）",
        "single_mm": 82.6, "double_mm": 177.8,
        "min_dpi": 300, "min_font_pt": 4.5, "min_line_pt": 0.5,
    },
}

# ---------------------------------------------------------------- 调色板
# Okabe–Ito（色盲友好，8 色）；第 1 个黑色常用于坐标/文字。
OKABE_ITO = [
    "#000000",  # black
    "#E69F00",  # orange
    "#56B4E9",  # sky blue
    "#009E73",  # bluish green
    "#F0E442",  # yellow
    "#0072B2",  # blue
    "#D55E00",  # vermillion
    "#CC79A7",  # reddish purple
]
# 系列用色（跳过纯黑，黑色留给文字与坐标轴）
SERIES_COLORS = OKABE_ITO[1:]

# 灰度打印备用：SVG 填充图案（hatch）按系列轮换
HATCHES = ["none", "diag", "cross", "dots", "hline"]

# deuteranopia 模拟（Vienot 1999 简化矩阵，sRGB 线性域近似）
_DEUT = ((0.625, 0.375, 0.0), (0.7, 0.3, 0.0), (0.0, 0.3, 0.7))


def _hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _srgb_to_lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def rel_luminance(hexc):
    """WCAG 相对亮度，0（黑）–1（白）。"""
    r, g, b = (_srgb_to_lin(c) for c in _hex_to_rgb(hexc))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def simulate_deuteranopia(hexc):
    lin = [_srgb_to_lin(c) for c in _hex_to_rgb(hexc)]
    out = []
    for row in _DEUT:
        c = sum(row[i] * lin[i] for i in range(3))
        c = min(max(c, 0.0), 1.0)
        # 回到 sRGB
        s = 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055
        out.append(round(min(max(s, 0.0), 1.0) * 255))
    return "#{:02X}{:02X}{:02X}".format(*out)


def _rgb_dist(h1, h2):
    a, b = _hex_to_rgb(h1), _hex_to_rgb(h2)
    return (sum((a[i] - b[i]) ** 2 for i in range(3))) ** 0.5


def check_palette(colors, min_lum_gap=0.12, min_deut_dist=0.12):
    """检查一组系列用色：灰度（亮度差）与 deuteranopia 模拟下的可分性。

    返回 {"ok": bool, "pairs": [...], "luminance": {...}}。
    阈值是保守经验值：亮度差<0.12 或模拟后 RGB 距离<0.12 视为相邻系列
    在灰度/色觉障碍条件下可能混淆，建议加形状/线型/填充图案区分。
    """
    pairs = []
    ok = True
    deut = [simulate_deuteranopia(c) for c in colors]
    lums = [rel_luminance(c) for c in colors]
    for i in range(len(colors)):
        for j in range(i + 1, len(colors)):
            lum_gap = abs(lums[i] - lums[j])
            dd = _rgb_dist(deut[i], deut[j])
            bad = lum_gap < min_lum_gap and dd < min_deut_dist
            if bad:
                ok = False
            pairs.append({"i": i, "j": j, "lum_gap": round(lum_gap, 4),
                          "deut_dist": round(dd, 4), "risk": bad})
    return {"ok": ok, "pairs": pairs,
            "luminance": {c: round(l, 4) for c, l in zip(colors, lums)}}


def series_palette(n):
    """取 n 个系列色；n>7 时循环并提示需要形状/分面辅助。"""
    cols = [SERIES_COLORS[i % len(SERIES_COLORS)] for i in range(n)]
    return cols, n > len(SERIES_COLORS)


def check_export(width_mm, dpi=None, font_pts=(), line_pts=(), journal="generic",
                 fmt="svg"):
    """按期刊预设检查导出合规性，返回违规列表（空 = 通过）。"""
    spec = JOURNALS.get(journal, JOURNALS["generic"])
    viol = []
    if width_mm > spec["double_mm"] + 0.5:
        viol.append("画布宽 %.1f mm 超过 %s 双栏宽 %.1f mm"
                    % (width_mm, journal, spec["double_mm"]))
    if fmt in ("png", "tif", "jpg") and dpi is not None and dpi < spec["min_dpi"]:
        viol.append("位图 dpi=%d 低于 %s 下限 %d" % (dpi, journal, spec["min_dpi"]))
    for fp in font_pts:
        if fp < spec["min_font_pt"]:
            viol.append("字号 %.1f pt 低于 %s 下限 %.1f pt"
                        % (fp, journal, spec["min_font_pt"]))
        if "max_font_pt" in spec and fp > spec["max_font_pt"] + 2.0:
            viol.append("字号 %.1f pt 明显超过 %s 建议上限 %.1f pt"
                        % (fp, journal, spec["max_font_pt"]))
    for lp in line_pts:
        if lp < spec["min_line_pt"]:
            viol.append("线宽 %.2f pt 低于 %s 下限 %.2f pt"
                        % (lp, journal, spec["min_line_pt"]))
    return viol

# -*- coding: utf-8 -*-
"""render_svg.py — 纯 Python SVG 科研图渲染器（零第三方依赖）。

输入 figure spec（dict，由 viz_run 从源数据计算生成），输出发表级 SVG：
- 坐标轴：左/下脊线、外向刻度、刻度值、含单位的轴标题；
- 系列：bar(+误差棒) / boxplot(+抖动散点) / scatter(+回归线) / line / histogram；
- 显著性括号、图例、面板编号、灰度备用填充图案；
- 字体走系统回退链，文字为真实 <text>（CJK 安全，不转曲）。

所有几何计算以 mm 为用户单位；字号用 pt（SVG 自动换算）。
渲染器只画 spec 中给出的数值，不自算统计量 —— 数值与源数据的一致性
由 self_check 独立复核。
"""
import math
from xml.sax.saxutils import escape

import export_spec as es

FONT = "Helvetica, Arial, 'Microsoft YaHei', 'Noto Sans CJK SC', sans-serif"


# ------------------------------------------------------------------ 刻度
def nice_ticks(vmin, vmax, n_target=5):
    """1/2/2.5/5×10^k 漂亮刻度。返回 (ticks, lo, hi)。"""
    if vmin == vmax:
        vmin -= 0.5
        vmax += 0.5
    span = vmax - vmin
    step0 = span / max(n_target - 1, 1)
    mag = 10 ** math.floor(math.log10(step0))
    best = None
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if step >= step0 * 0.999:
            best = step
            break
    step = best or 10 * mag
    lo = math.floor(vmin / step) * step
    hi = math.ceil(vmax / step) * step
    ticks = []
    t = lo
    while t <= hi + 1e-12 * step:
        ticks.append(0.0 if abs(t) < 1e-12 * step else t)
        t += step
    return ticks, lo, hi


def log_ticks(vmin, vmax):
    """对数轴刻度：每十年内 1..9，跨度过大时只留 1×10^k。"""
    lo = math.floor(math.log10(max(vmin, 1e-300)))
    hi = math.ceil(math.log10(vmax))
    major = [10.0 ** k for k in range(lo, hi + 1)]
    if hi - lo <= 2:
        ticks = [m * d for m in major for d in range(1, 10)
                 if vmin * 0.999 <= m * d <= vmax * 1.001]
        return ticks or major, major
    return major, major


def fmt_tick(v):
    if v == 0:
        return "0"
    av = abs(v)
    if av >= 1e5 or av < 1e-3:
        return "%.0e" % v if av >= 1e5 else "%.1e" % v
    if av >= 100:
        return "%g" % round(v, 4)
    return "%g" % round(v, 6)


# ------------------------------------------------------------------ 面板
class Panel:
    def __init__(self, spec, x0, y0, w, h, legend_w):
        self.s = spec
        self.ox, self.oy = x0, y0          # 面板外框原点（mm，含边距）
        self.w, self.h = w, h
        self.legend_w = legend_w
        # 绘图区（去边距）
        self.ml = spec.get("margin_left", 13.0)
        self.mr = 2.0
        self.mt = 4.0
        self.mb = spec.get("margin_bottom", 10.0)
        self.pw = w - self.ml - self.mr - legend_w
        self.ph = h - self.mt - self.mb
        self.x_axis = spec["x"]
        self.y_axis = spec["y"]
        self._build_scales()

    def _build_scales(self):
        ya = self.y_axis
        self.y_log = ya.get("scale") == "log"
        lo, hi = ya["range"]
        self.y_lo, self.y_hi = lo, hi
        xa = self.x_axis
        self.x_log = xa.get("scale") == "log"
        if xa.get("type") == "categorical":
            self.x_cat = xa["labels"]
            self.x_lo, self.x_hi = -0.5, len(self.x_cat) - 0.5
        else:
            self.x_cat = None
            self.x_lo, self.x_hi = xa["range"]

    def _tx(self, v):
        if self.x_cat is not None:
            frac = (v - self.x_lo) / (self.x_hi - self.x_lo)
        elif self.x_log:
            frac = ((math.log10(max(v, 1e-300)) - math.log10(self.x_lo))
                    / (math.log10(self.x_hi) - math.log10(self.x_lo)))
        else:
            frac = (v - self.x_lo) / (self.x_hi - self.x_lo)
        return self.ox + self.ml + frac * self.pw

    def _ty(self, v):
        if self.y_log:
            frac = ((math.log10(max(v, 1e-300)) - math.log10(self.y_lo))
                    / (math.log10(self.y_hi) - math.log10(self.y_lo)))
        else:
            frac = (v - self.y_lo) / (self.y_hi - self.y_lo)
        return self.oy + self.mt + (1 - frac) * self.ph


# ------------------------------------------------------------------ 画元语
def _t(x, y, s, size=7, anchor="middle", weight="normal", rotate=None, style=""):
    tr = ' transform="rotate(%g %.3f %.3f)"' % (rotate, x, y) if rotate else ""
    st = (' style="%s"' % style) if style else ""
    return ('<text x="%.3f" y="%.3f" font-size="%gpt" text-anchor="%s" '
            'font-weight="%s"%s%s>%s</text>'
            % (x, y, size, anchor, weight, tr, st, escape(str(s))))


def _l(x1, y1, x2, y2, w=0.5, color="#000000", dash=None):
    d = ' stroke-dasharray="%s"' % dash if dash else ""
    return ('<line x1="%.3f" y1="%.3f" x2="%.3f" y2="%.3f" stroke="%s" '
            'stroke-width="%gpt"%s/>' % (x1, y1, x2, y2, color, w, d))


def _r(x, y, w, h, fill, stroke="#000000", sw=0.5, hatch="none", opacity=1.0):
    extra = ""
    if hatch and hatch != "none":
        extra = ('<rect x="%.3f" y="%.3f" width="%.3f" height="%.3f" '
                 'fill="url(#hatch-%s)" stroke="none"/>'
                 % (x, y, w, h, hatch))
    return ('<rect x="%.3f" y="%.3f" width="%.3f" height="%.3f" fill="%s" '
            'fill-opacity="%.2f" stroke="%s" stroke-width="%gpt"/>%s'
            % (x, y, w, h, fill, opacity, stroke, sw, extra))


def _c(x, y, r, fill, opacity=0.85, stroke="none"):
    return ('<circle cx="%.3f" cy="%.3f" r="%.2f" fill="%s" fill-opacity="%.2f" '
            'stroke="%s"/>' % (x, y, r, fill, opacity, stroke))


def _err(p, x, ylo, yhi, color, w=0.6, cap=1.6):
    a, b = p._ty(ylo), p._ty(yhi)
    cx = p._tx(x)
    return (_l(cx, a, cx, b, w, color)
            + _l(cx - cap / 2, a, cx + cap / 2, a, w, color)
            + _l(cx - cap / 2, b, cx + cap / 2, b, w, color))


def _hatch_defs():
    d = ['<defs>']
    pat = {
        "diag": '<pattern id="hatch-diag" width="2" height="2" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="2" height="2" fill="none"/><line x1="0" y1="0" x2="0" y2="2" stroke="#000000" stroke-width="0.35"/></pattern>',
        "cross": '<pattern id="hatch-cross" width="2.4" height="2.4" patternUnits="userSpaceOnUse"><path d="M0,0 l2.4,2.4 M2.4,0 l-2.4,2.4" stroke="#000000" stroke-width="0.3"/></pattern>',
        "dots": '<pattern id="hatch-dots" width="2" height="2" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r="0.35" fill="#000000"/></pattern>',
        "hline": '<pattern id="hatch-hline" width="2" height="2" patternUnits="userSpaceOnUse"><line x1="0" y1="1" x2="2" y2="1" stroke="#000000" stroke-width="0.35"/></pattern>',
    }
    d.extend(pat.values())
    d.append('</defs>')
    return "".join(d)


# ------------------------------------------------------------------ 轴
def _draw_axes(p, base_size, tick_size):
    out = []
    x0, x1 = p._tx(p.x_lo), p._tx(p.x_hi)
    y0, y1 = p._ty(p.y_lo), p._ty(p.y_hi)
    out.append(_l(x0, y0, x1, y0, 0.7))   # x 轴
    out.append(_l(x0, y0, x0, y1, 0.7))   # y 轴
    # y 刻度
    for tv in p.y_axis["ticks"]:
        ty = p._ty(tv)
        out.append(_l(x0 - 1.0, ty, x0, ty, 0.5))
        out.append(_t(x0 - 1.6, ty + tick_size * 0.12, fmt_tick(tv),
                      size=tick_size, anchor="end"))
    # x 刻度
    if p.x_cat is not None:
        for i, lab in enumerate(p.x_cat):
            tx = p._tx(i)
            out.append(_l(tx, y0, tx, y0 + 1.0, 0.5))
            rot = -30 if len(str(lab)) > 8 or len(p.x_cat) > 8 else None
            out.append(_t(tx, y0 + (3.4 if rot else 2.8), lab, size=tick_size,
                          anchor="end" if rot else "middle", rotate=rot))
    else:
        for tv in p.x_axis["ticks"]:
            tx = p._tx(tv)
            out.append(_l(tx, y0, tx, y0 + 1.0, 0.5))
            out.append(_t(tx, y0 + 2.8, fmt_tick(tv), size=tick_size))
    # 轴标题（含单位）
    xt = p.x_axis.get("title", "")
    if p.x_axis.get("unit"):
        xt += " (%s)" % p.x_axis["unit"]
    out.append(_t((x0 + x1) / 2, p.oy + p.h - 1.2, xt, size=base_size))
    yt = p.y_axis.get("title", "")
    if p.y_axis.get("unit"):
        yt += " (%s)" % p.y_axis["unit"]
    out.append(_t(p.ox + 2.2, (y0 + y1) / 2, yt, size=base_size, rotate=-90))
    # 面板编号
    if p.s.get("panel_label"):
        out.append(_t(p.ox + 0.5, p.oy + 3.0, p.s["panel_label"],
                      size=base_size + 1, weight="bold", anchor="start"))
    return "".join(out)


# ------------------------------------------------------------------ 系列
def _draw_series(p):
    out = []
    kind = p.s["kind"]
    for s in p.s["series"]:
        col = s.get("color", "#0072B2")
        hatch = s.get("hatch", "none")
        if kind == "bar":
            bw = p.s.get("bar_width", 0.62)
            for b in s["bars"]:
                cx = p._tx(b["x"] + s.get("offset", 0.0))
                yv, ybase = p._ty(b["value"]), p._ty(b.get("base", 0.0))
                out.append(_r(cx - bw * p._bw() / 2, min(yv, ybase),
                              bw * p._bw(), abs(ybase - yv), col, hatch=hatch))
                if b.get("yerr") is not None:
                    out.append(_err(p, b["x"] + s.get("offset", 0.0),
                                    b["value"] - b["yerr"], b["value"] + b["yerr"],
                                    "#000000"))
        elif kind == "boxplot":
            for bx in s["boxes"]:
                cx = p._tx(bx["x"])
                bw = 0.55 * p._bw()
                q1, med, q3 = (p._ty(bx[k]) for k in ("q1", "median", "q3"))
                wl, wh = p._ty(bx["whis_lo"]), p._ty(bx["whis_hi"])
                out.append(_r(cx - bw / 2, q3, bw, q1 - q3, col, hatch=hatch,
                              opacity=0.55))
                out.append(_l(cx - bw / 2, med, cx + bw / 2, med, 0.9, "#000000"))
                out.append(_l(cx, q3, cx, wh, 0.5, "#000000"))
                out.append(_l(cx, q1, cx, wl, 0.5, "#000000"))
                out.append(_l(cx - bw / 4, wh, cx + bw / 4, wh, 0.5, "#000000"))
                out.append(_l(cx - bw / 4, wl, cx + bw / 4, wl, 0.5, "#000000"))
                for fy in bx.get("fliers", []):
                    out.append(_c(cx, p._ty(fy), 0.5, "none", stroke="#000000"))
            for pt in s.get("points", []):
                out.append(_c(p._tx(pt["x"]), p._ty(pt["y"]), 0.42, col,
                              opacity=0.45))
        elif kind == "scatter":
            for pt in s["points"]:
                out.append(_c(p._tx(pt["x"]), p._ty(pt["y"]),
                              s.get("size", 0.6), col,
                              opacity=s.get("alpha", 0.85)))
            if s.get("regression"):
                r = s["regression"]
                xs, xe = r["x_range"]
                out.append(_l(p._tx(xs), p._ty(r["slope"] * xs + r["intercept"]),
                              p._tx(xe), p._ty(r["slope"] * xe + r["intercept"]),
                              0.8, r.get("color", "#000000"), dash="2,1"))
        elif kind == "line":
            # 缺测处以 {"break": true} 断开，不在缺失区间连线
            segs, cur = [], []
            for d in s["points"]:
                if d.get("break"):
                    if cur:
                        segs.append(cur)
                        cur = []
                else:
                    cur.append(d)
            if cur:
                segs.append(cur)
            for seg in segs:
                pts = [(p._tx(d["x"]), p._ty(d["y"])) for d in seg]
                if len(pts) >= 2:
                    path = " ".join("%.3f,%.3f" % xy for xy in pts)
                    out.append('<polyline points="%s" fill="none" stroke="%s" '
                               'stroke-width="0.8pt"/>' % (path, col))
                for x, y in pts:
                    out.append(_c(x, y, 0.55, col))
        elif kind == "histogram":
            for b in s["bins"]:
                x0, x1 = p._tx(b["x0"]), p._tx(b["x1"])
                yv, ybase = p._ty(b["count"]), p._ty(0.0)
                out.append(_r(x0, yv, x1 - x0, ybase - yv, col, hatch=hatch,
                              opacity=0.75))
    # 轴内注释文本（轴分数坐标 fx/fy ∈ [0,1]）
    for tx in p.s.get("texts", []):
        xx = p.ox + p.ml + tx.get("fx", 0.05) * p.pw
        yy = p.oy + p.mt + tx.get("fy", 0.08) * p.ph
        out.append(_t(xx, yy, tx["text"], size=tx.get("size", 6),
                      anchor=tx.get("anchor", "start")))
    # 显著性括号
    for br in p.s.get("brackets", []):
        xa, xb, yv = p._tx(br["x1"]), p._tx(br["x2"]), p._ty(br["y"])
        out.append(_l(xa, yv, xb, yv, 0.5))
        out.append(_l(xa, yv, xa, yv + 1.0, 0.5))
        out.append(_l(xb, yv, xb, yv + 1.0, 0.5))
        out.append(_t((xa + xb) / 2, yv - 0.8, br["label"], size=6))
    return "".join(out)


# ------------------------------------------------------------------ 热图
def _div_color(t):
    """发散色映射 t∈[0,1]：#2166AC → #F7F7F7 → #B2182B（RdBu 近似）。"""
    lo, mid, hi = ((0x21, 0x66, 0xAC), (0xF7, 0xF7, 0xF7), (0xB2, 0x18, 0x2B))
    t = min(max(t, 0.0), 1.0)
    if t < 0.5:
        u = t * 2
        c = tuple(round(lo[i] + (mid[i] - lo[i]) * u) for i in range(3))
    else:
        u = (t - 0.5) * 2
        c = tuple(round(mid[i] + (hi[i] - mid[i]) * u) for i in range(3))
    return "#{:02X}{:02X}{:02X}".format(*c)


def _draw_heatmap(p, base_size, tick_size):
    out = []
    s = p.s["series"][0]
    labels = s["labels"]
    mat = s["matrix"]
    n = len(labels)
    cb = p.s["colorbar"]
    vmin, vmax = cb["range"]
    x0, y0 = p.ox + p.ml, p.oy + p.mt
    cw = p.pw / n
    ch = p.ph / n
    for i in range(n):
        for j in range(n):
            v = mat[i][j]
            t = (v - vmin) / (vmax - vmin) if vmax > vmin else 0.5
            fill = _div_color(t)
            out.append(_r(x0 + j * cw, y0 + i * ch, cw, ch, fill,
                          stroke="#FFFFFF", sw=0.4))
            lum = es.rel_luminance(fill)
            tcol = "#000000" if lum > 0.35 else "#FFFFFF"
            out.append('<text x="%.3f" y="%.3f" font-size="%gpt" '
                       'text-anchor="middle" fill="%s">%s</text>'
                       % (x0 + (j + 0.5) * cw, y0 + (i + 0.62) * ch,
                          tick_size - 0.5, tcol, "%.2f" % v))
    for j, lab in enumerate(labels):
        out.append(_t(x0 + (j + 0.5) * cw, y0 + n * ch + 2.6, lab,
                      size=tick_size, anchor="end",
                      rotate=-40, ))
    for i, lab in enumerate(labels):
        out.append(_t(x0 - 1.2, y0 + (i + 0.62) * ch, lab, size=tick_size,
                      anchor="end"))
    out.append(_l(x0, y0 + n * ch, x0 + n * cw, y0 + n * ch, 0.7))
    out.append(_l(x0, y0, x0, y0 + n * ch, 0.7))
    # 色标（线性渐变 + 三处刻度 + 标签）
    bx = x0 + n * cw + 2.5
    bw, bh = 2.2, min(p.ph, 30.0)
    by = y0
    out.append('<defs><linearGradient id="cbar-grad" x1="0" y1="1" '
               'x2="0" y2="0">'
               '<stop offset="0" stop-color="#2166AC"/>'
               '<stop offset="0.5" stop-color="#F7F7F7"/>'
               '<stop offset="1" stop-color="#B2182B"/>'
               '</linearGradient></defs>')
    out.append('<rect x="%.3f" y="%.3f" width="%.3f" height="%.3f" '
               'fill="url(#cbar-grad)" stroke="#000000" stroke-width="0.4pt"/>'
               % (bx, by, bw, bh))
    for frac, val in ((0.0, vmin), (0.5, (vmin + vmax) / 2), (1.0, vmax)):
        ty = by + (1 - frac) * bh
        out.append(_l(bx + bw, ty, bx + bw + 0.8, ty, 0.4))
        out.append(_t(bx + bw + 1.2, ty + 1.0, "%.2g" % val,
                      size=tick_size - 0.5, anchor="start"))
    out.append(_t(bx + bw / 2, by + bh + 3.0, cb.get("label", ""),
                  size=tick_size, anchor="middle"))
    if p.s.get("panel_label"):
        out.append(_t(p.ox + 0.5, p.oy + 3.0, p.s["panel_label"],
                      size=base_size + 1, weight="bold", anchor="start"))
    return "".join(out)


def _draw_legend(p, x, y, size=6):
    out = []
    for i, s in enumerate(p.s["series"]):
        yy = y + i * 4.2
        out.append(_r(x, yy - 2.0, 3.0, 2.4, s.get("color", "#0072B2"),
                      hatch=s.get("hatch", "none")))
        out.append(_t(x + 3.8, yy, s.get("name", ""), size=size, anchor="start"))
    return "".join(out)


Panel._bw = lambda self: self.pw / max(len(self.x_cat), 1) if self.x_cat else 1.0


# ------------------------------------------------------------------ 主入口
def render(spec):
    """figure spec → SVG 字符串。"""
    cv = spec["canvas"]
    W, H = cv["width_mm"], cv["height_mm"]
    base_size = spec.get("font_pt", 7)
    tick_size = max(base_size - 1, 5)
    panels = spec["panels"]
    ncol = cv.get("ncol", len(panels))
    nrow = (len(panels) + ncol - 1) // ncol
    footer_h = 4.5 if spec.get("footer") else 0.0
    layout_h = H - footer_h
    pw = W / ncol
    ph = layout_h / nrow
    body = [_hatch_defs(),
            '<rect width="%.3f" height="%.3f" fill="#FFFFFF"/>' % (W, H)]
    for i, ps in enumerate(panels):
        r, c = divmod(i, ncol)
        legend_w = 0.0
        if ps.get("legend") and len(ps.get("series", [])) > 1:
            longest = max((len(str(s.get("name", ""))) for s in ps["series"]),
                          default=0)
            legend_w = min(4.0 + longest * 1.5, pw * 0.35)
        p = Panel(ps, c * pw, r * ph, pw, ph, legend_w)
        if ps.get("kind") == "heatmap":
            labels = ps["series"][0]["labels"] if ps.get("series") else []
            longest = max((len(str(x)) for x in labels), default=0)
            p.ml = ps.get("margin_left",
                          min(4.0 + longest * 1.55, pw * 0.42))
            p.mb = ps.get("margin_bottom", min(6.0 + longest * 1.1,
                                               ph * 0.40))
            p.pw = pw - p.ml - p.mr - 8.0   # 右侧留色标位
            p.ph = ph - p.mt - p.mb
            body.append(_draw_heatmap(p, base_size, tick_size))
        else:
            body.append(_draw_axes(p, base_size, tick_size))
            body.append(_draw_series(p))
        if legend_w > 0:
            body.append(_draw_legend(p, p.ox + p.ml + p.pw + 1.5,
                                     p.oy + p.mt + 3.0))
    if spec.get("footer"):
        body.append(_t(2.0, H - 0.8, spec["footer"],
                       size=max(base_size - 1, 5), anchor="start"))
    prov = ""
    if spec.get("provenance"):
        prov = ("<!-- %s -->\n"
                % str(spec["provenance"]).replace("--", "—"))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n%s'
            '<svg xmlns="http://www.w3.org/2000/svg" width="%.1fmm" '
            'height="%.1fmm" viewBox="0 0 %.3f %.3f" '
            'font-family="%s">\n%s\n</svg>\n'
            % (prov, W, H, W, H, FONT, "\n".join(body)))


def validate_spec(spec):
    """渲染前结构校验，返回问题列表（空=可渲染）。"""
    probs = []
    if "canvas" not in spec or "panels" in spec.get("canvas", {}):
        pass
    for k in ("width_mm", "height_mm"):
        if k not in spec.get("canvas", {}):
            probs.append("canvas 缺少 %s" % k)
    if not spec.get("panels"):
        probs.append("panels 为空")
    for i, p in enumerate(spec.get("panels", [])):
        for k in ("kind", "x", "y", "series"):
            if k not in p:
                probs.append("panel %d 缺少 %s" % (i, k))
        if p.get("kind") not in ("bar", "boxplot", "scatter", "line",
                                 "histogram", "heatmap"):
            probs.append("panel %d 未知 kind=%r" % (i, p.get("kind")))
    return probs

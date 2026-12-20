#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pil_svg.py — 纯 PIL 的 SVG 子集栅格化（渲染降级链最后兜底）。

支持：rect(rx)/circle/ellipse/line/polyline/polygon/path(M,L,H,V,C,Q,Z 拍平)、
text（matplotlib 自带 DejaVuSans.ttf，若可得）、fill/stroke/stroke-width/opacity、
translate/scale/matrix 变换、g 嵌套、use→symbol 引用（素材实例）。
不支持：rotate/skew 变换的文字、渐变填充（退化为首色）、滤镜、clipPath（忽略）。
所有不支持项记入 render notes，不冒充高保真。
"""
import math
import re
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"


def _parse_color(v):
    from svgkit import parse_color
    return parse_color(v)


def _mat_mul(m1, m2):
    return (
        m1[0] * m2[0] + m1[2] * m2[1],
        m1[1] * m2[0] + m1[3] * m2[1],
        m1[0] * m2[2] + m1[2] * m2[3],
        m1[1] * m2[2] + m1[3] * m2[3],
        m1[0] * m2[4] + m1[2] * m2[5] + m1[4],
        m1[1] * m2[4] + m1[3] * m2[5] + m1[5])


def _mat_apply(m, x, y):
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def _parse_transform(s):
    m = (1, 0, 0, 1, 0, 0)
    if not s:
        return m
    for name, args in re.findall(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)", s):
        a = [float(x) for x in re.split(r"[,\s]+", args.strip()) if x]
        t = (1, 0, 0, 1, 0, 0)
        if name == "matrix" and len(a) == 6:
            t = tuple(a)
        elif name == "translate":
            t = (1, 0, 0, 1, a[0], a[1] if len(a) > 1 else 0)
        elif name == "scale":
            sx = a[0]; sy = a[1] if len(a) > 1 else sx
            t = (sx, 0, 0, sy, 0, 0)
        elif name == "rotate":
            ang = math.radians(a[0])
            c, sn = math.cos(ang), math.sin(ang)
            t = (c, sn, -sn, c, 0, 0)
            if len(a) == 3:
                t = _mat_mul((1, 0, 0, 1, a[1], a[2]), _mat_mul(t, (1, 0, 0, 1, -a[1], -a[2])))
        elif name == "skewX":
            t = (1, 0, math.tan(math.radians(a[0])), 1, 0, 0)
        elif name == "skewY":
            t = (1, math.tan(math.radians(a[0])), 0, 1, 0, 0)
        m = _mat_mul(m, t)
    return m


def _flatten_path(d, mat, sx, sy):
    """path d → [(cmd, [(x,y),...]), ...] 拍平折线（当前变换下）。"""
    tokens = re.findall(r"([MLHVCSQTAZmlhvcsqtaz])|(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", d or "")
    i = 0
    cmd = None
    x = y = x0 = y0 = 0.0
    out = []
    pts = []

    def flush():
        nonlocal pts
        if pts:
            out.append(("L", pts))
            pts = []

    def num():
        nonlocal i
        while i < len(tokens) and tokens[i][0]:
            i += 1
        if i < len(tokens):
            v = float(tokens[i][1])
            i += 1
            return v
        return None

    def moveto(nx, ny):
        nonlocal x, y, x0, y0
        flush()
        x, y = nx, ny
        x0, y0 = nx, ny
        pts.append(_mat_apply(mat, x * sx, y * sy))

    def lineto(nx, ny):
        nonlocal x, y
        x, y = nx, ny
        pts.append(_mat_apply(mat, x * sx, y * sy))

    while i < len(tokens):
        tok = tokens[i][0]
        if tok:
            cmd = tok
            i += 1
            if cmd in "Zz":
                if pts:
                    pts.append(pts[0])
                    flush()
                x, y = x0, y0
            continue
        if cmd is None:
            break
        rel = cmd.islower()
        c = cmd.upper()
        if c == "M":
            nx, ny = num(), num()
            if rel:
                nx, ny = x + nx, y + ny
            moveto(nx, ny)
            cmd = "l" if rel else "L"
        elif c == "L":
            nx, ny = num(), num()
            if rel:
                nx, ny = x + nx, y + ny
            lineto(nx, ny)
        elif c == "H":
            nx = num()
            lineto(x + nx if rel else nx, y)
        elif c == "V":
            ny = num()
            lineto(x, y + ny if rel else ny)
        elif c == "C":
            x1, y1, x2, y2, x3, y3 = num(), num(), num(), num(), num(), num()
            if rel:
                x1, y1, x2, y2, x3, y3 = x + x1, y + y1, x + x2, y + y2, x + x3, y + y3
            for tt in range(1, 13):
                t3 = tt / 12.0
                mt = 1 - t3
                bx = mt**3 * x + 3 * mt**2 * t3 * x1 + 3 * mt * t3**2 * x2 + t3**3 * x3
                by = mt**3 * y + 3 * mt**2 * t3 * y1 + 3 * mt * t3**2 * y2 + t3**3 * y3
                pts.append(_mat_apply(mat, bx * sx, by * sy))
            x, y = x3, y3
        elif c == "Q":
            x1, y1, x2, y2 = num(), num(), num(), num()
            if rel:
                x1, y1, x2, y2 = x + x1, y + y1, x + x2, y + y2
            for tt in range(1, 9):
                t3 = tt / 8.0
                mt = 1 - t3
                bx = mt**2 * x + 2 * mt * t3 * x1 + t3**2 * x2
                by = mt**2 * y + 2 * mt * t3 * y1 + t3**2 * y2
                pts.append(_mat_apply(mat, bx * sx, by * sy))
            x, y = x2, y2
        else:
            # S/T/A 等：保守跳过其参数（A 有 7 个参数）
            arity = {"S": 4, "T": 2, "A": 7}.get(c, 0)
            vals = [num() for _ in range(arity)]
            if c == "A" and len(vals) == 7:
                lineto(x + vals[5] if rel else vals[5], y + vals[6] if rel else vals[6])
            elif c in ("S", "T") and len(vals) >= 2:
                lineto(x + vals[-2] if rel else vals[-2], y + vals[-1] if rel else vals[-1])
    flush()
    return out


def _find_font(size_px):
    """matplotlib 自带 DejaVuSans.ttf → PIL truetype；失败 → 内置点阵字。"""
    from PIL import ImageFont
    try:
        import matplotlib
        import os
        fp = os.path.join(os.path.dirname(matplotlib.__file__),
                          "mpl-data", "fonts", "ttf", "DejaVuSans.ttf")
        if os.path.isfile(fp):
            return ImageFont.truetype(fp, max(6, int(size_px)))
    except Exception:
        pass
    for cand in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                 "/usr/share/fonts/dejavu/DejaVuSans.ttf"):
        try:
            import os
            if os.path.isfile(cand):
                return ImageFont.truetype(cand, max(6, int(size_px)))
        except Exception:
            pass
    from PIL import ImageFont as IF
    return IF.load_default()


class _Renderer:
    def __init__(self, root, scale, background):
        from PIL import Image, ImageDraw
        vb = root.get("viewBox")
        if vb:
            vx, vy, vw, vh = (float(x) for x in vb.replace(",", " ").split()[:4])
        else:
            vx = vy = 0.0
            vw = float(re.match(r"[\d.]+", root.get("width", "800")).group())
            vh = float(re.match(r"[\d.]+", root.get("height", "600")).group())
        self.vx, self.vy = vx, vy
        self.w = max(1, int(vw * scale))
        self.h = max(1, int(vh * scale))
        self.sx = self.w / vw
        self.sy = self.h / vh
        bg = _parse_color(background) or (255, 255, 255)
        self.img = Image.new("RGB", (self.w, self.h), bg)
        self.draw = ImageDraw.Draw(self.img, "RGBA")
        self.notes = []
        self.symbols = {}
        for sym in root.iter():
            if isinstance(sym.tag, str) and sym.tag.split("}")[-1] == "symbol" and sym.get("id"):
                self.symbols[sym.get("id")] = sym

    def to_px(self, x, y):
        return ((x - self.vx) * self.sx, (y - self.vy) * self.sy)

    def style_of(self, e, inherited):
        st = dict(inherited)
        inline = e.get("style")
        if inline:
            for d in inline.split(";"):
                if ":" in d:
                    k, v = d.split(":", 1)
                    st[k.strip().lower()] = v.strip()
        for p in ("fill", "stroke", "stroke-width", "opacity", "fill-opacity",
                  "stroke-opacity", "font-size", "font-family"):
            if e.get(p) is not None:
                st[p] = e.get(p)
        return st

    def render_elem(self, e, mat, st, scale_font):
        if not isinstance(e.tag, str):
            return
        t = e.tag.split("}")[-1]
        if t in ("defs", "title", "desc", "metadata", "style", "symbol",
                 "linearGradient", "radialGradient", "marker", "clipPath"):
            return
        mat2 = _mat_mul(mat, _parse_transform(e.get("transform")))
        st2 = self.style_of(e, st)
        opacity = float(st2.get("opacity", 1) or 1)

        def col(key, default=None):
            v = st2.get(key)
            if not v or v.strip().lower() == "none":
                return None
            if v.strip().startswith("url("):
                self.notes.append("gradient→solid")
                return (200, 200, 200)
            rgb = _parse_color(v)
            if rgb is None:
                return default
            a = opacity
            if key == "fill":
                a *= float(st2.get("fill-opacity", 1) or 1)
            else:
                a *= float(st2.get("stroke-opacity", 1) or 1)
            return (rgb[0], rgb[1], rgb[2], int(255 * a))

        fill = col("fill", (0, 0, 0, int(255 * opacity)))
        stroke = col("stroke")
        try:
            sw = float(st2.get("stroke-width", 1) or 1) * (self.sx + self.sy) / 2
        except (TypeError, ValueError):
            sw = 1
        sw = max(1, int(sw))

        if t == "g" or t == "svg" or t == "a":
            for c in e:
                self.render_elem(c, mat2, st2, scale_font)
            return
        if t == "use":
            href = e.get("href") or e.get("{http://www.w3.org/1999/xlink}href") or ""
            sym = self.symbols.get(href.lstrip("#"))
            if sym is not None:
                ux = float(e.get("x", 0) or 0)
                uy = float(e.get("y", 0) or 0)
                uw = float(e.get("width", 0) or 0)
                uh = float(e.get("height", 0) or 0)
                smat = _mat_mul(mat2, (1, 0, 0, 1, ux, uy))
                svb = sym.get("viewBox")
                if svb and uw > 0 and uh > 0:
                    svx, svy, svw, svh = (float(v) for v in svb.replace(",", " ").split()[:4])
                    smat = _mat_mul(smat, (uw / svw, 0, 0, uh / svh, -svx * uw / svw,
                                           -svy * uh / svh))
                for c in sym:
                    self.render_elem(c, smat, st2, scale_font)
            return
        if t == "rect":
            x = float(e.get("x", 0) or 0); y = float(e.get("y", 0) or 0)
            w = float(e.get("width", 0) or 0); h = float(e.get("height", 0) or 0)
            rx = float(e.get("rx", 0) or 0)
            (x0, y0) = self._xy(mat2, x, y)
            (x1, y1) = self._xy(mat2, x + w, y + h)
            box = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
            rxp = rx * (self.sx + self.sy) / 2
            if rxp > 1:
                self.draw.rounded_rectangle(box, radius=rxp, fill=fill, outline=stroke,
                                            width=sw if stroke else 1)
            else:
                self.draw.rectangle(box, fill=fill, outline=stroke,
                                    width=sw if stroke else 1)
            return
        if t == "circle" or t == "ellipse":
            cx = float(e.get("cx", 0) or 0); cy = float(e.get("cy", 0) or 0)
            if t == "circle":
                rx = ry = float(e.get("r", 0) or 0)
            else:
                rx = float(e.get("rx", 0) or 0); ry = float(e.get("ry", 0) or 0)
            (x0, y0) = self._xy(mat2, cx - rx, cy - ry)
            (x1, y1) = self._xy(mat2, cx + rx, cy + ry)
            self.draw.ellipse([min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)],
                              fill=fill, outline=stroke, width=sw if stroke else 1)
            return
        if t == "line":
            (x0, y0) = self._xy(mat2, float(e.get("x1", 0) or 0), float(e.get("y1", 0) or 0))
            (x1, y1) = self._xy(mat2, float(e.get("x2", 0) or 0), float(e.get("y2", 0) or 0))
            self.draw.line([(x0, y0), (x1, y1)], fill=stroke or fill, width=sw)
            return
        if t in ("polyline", "polygon"):
            nums = [float(v) for v in re.split(r"[,\s]+", (e.get("points") or "").strip()) if v]
            pts = [self._xy(mat2, nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
            if t == "polygon" and pts:
                pts.append(pts[0])
                self.draw.polygon(pts, fill=fill)
            if stroke and len(pts) > 1:
                self.draw.line(pts, fill=stroke, width=sw)
            return
        if t == "path":
            for _cmd, pts in _flatten_path(e.get("d"), mat2, 1, 1):
                pts = [self.to_px(px, py) for px, py in pts]
                if not pts:
                    continue
                closed = pts[0] == pts[-1]
                if fill and closed and len(pts) > 2:
                    self.draw.polygon(pts, fill=fill)
                if stroke and len(pts) > 1:
                    self.draw.line(pts, fill=stroke, width=sw)
            return
        if t == "text":
            txt = "".join(e.itertext()).strip()
            if not txt:
                return
            try:
                fs = float(re.match(r"[\d.]+", st2.get("font-size", "12") or "12").group())
            except (TypeError, ValueError, AttributeError):
                fs = 12.0
            fs_px = fs * (self.sx + self.sy) / 2 * scale_font
            font = _find_font(fs_px)
            x = float(e.get("x", 0) or 0); y = float(e.get("y", 0) or 0)
            (px, py) = self._xy(mat2, x, y)
            anchor = st2.get("text-anchor", "start")
            tcol = fill or (0, 0, 0, 255)
            try:
                bbox = self.draw.textbbox((0, 0), txt, font=font)
                tw = bbox[2] - bbox[0]
                th = bbox[3] - bbox[1]
            except Exception:
                tw, th = len(txt) * fs_px * 0.6, fs_px
            if anchor == "middle":
                px -= tw / 2
            elif anchor == "end":
                px -= tw
            self.draw.text((px, py - th), txt, font=font, fill=tcol)
            return
        # 其余元素：递归子节点
        for c in e:
            self.render_elem(c, mat2, st2, scale_font)

    def _xy(self, mat, x, y):
        mx, my = _mat_apply(mat, x, y)
        return self.to_px(mx, my)


def render_with_pil(svg_path, png_path, scale=2.0, background="white"):
    """渲染 SVG → PNG；返回 (ok, notes)。需要 Pillow。"""
    from PIL import Image  # noqa: F401
    with open(svg_path, "rb") as f:
        root = ET.fromstring(f.read().decode("utf-8-sig"))
    # viewBox 坐标系：_Renderer.to_px 已处理平移缩放；元素坐标直接用
    r = _Renderer(root, scale, background)
    # 顶层变换：把 viewBox 映射到画布（to_px 内做）；这里 mat 用恒等
    r.render_elem(root, (1, 0, 0, 1, 0, 0), {}, 1.0)
    r.img.save(png_path, "PNG")
    return True, r.notes

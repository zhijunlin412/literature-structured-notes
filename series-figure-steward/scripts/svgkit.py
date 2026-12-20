#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""svgkit.py — SVG 解析、样式计算与风格统一的确定性内核（仅标准库）。

设计原则（本包纪律）：
1. 只改白名单展示属性（fill/stroke/stroke-width/font-family/font-size/opacity 等），
   科学内容（text/tspan 文本、几何属性、viewBox、元素结构）一律冻结。
2. 统一结果同时写入 inline style（优先级高于 <style> 规则与展示属性），
   含 !important 的旧规则会被检测并计入 warnings，不静默覆盖。
3. 所有修改生成 change log；前后指纹（文本多重集、几何哈希序列）必须一致，否则报错。

不依赖第三方库；XML 用 ElementTree，命名空间显式注册，避免 ns0 前缀。
"""
import copy
import hashlib
import json
import math
import re
import sys
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

NS = "{" + SVG_NS + "}"
XLINK = "{" + XLINK_NS + "}"

# 允许统一的展示属性（其他属性一律不动）
TARGET_PROPS = ("fill", "stroke", "stroke-width", "font-family", "font-size")
# 参与继承计算的属性
INHERITED_PROPS = ("fill", "stroke", "stroke-width", "font-family", "font-size",
                   "font-weight", "font-style", "opacity", "fill-opacity", "stroke-opacity")
# 几何元素及其几何属性（指纹用，不含任何展示属性）
GEOM_ATTRS = {
    "path": ("d",),
    "rect": ("x", "y", "width", "height", "rx", "ry"),
    "circle": ("cx", "cy", "r"),
    "ellipse": ("cx", "cy", "rx", "ry"),
    "line": ("x1", "y1", "x2", "y2"),
    "polyline": ("points",),
    "polygon": ("points",),
}
CONTAINER_TAGS = ("svg", "g", "defs", "symbol", "marker", "clipPath", "mask",
                  "pattern", "linearGradient", "radialGradient", "title", "desc",
                  "metadata", "style", "switch", "text")
DEFS_LIKE = ("defs", "symbol", "marker", "clipPath", "mask", "pattern",
             "linearGradient", "radialGradient")

ASSET_MARK = "data-asset-instance"   # 插入的素材子树根带此标记，计数/指纹时排除


# ---------------------------------------------------------------- 颜色工具

NAMED_COLORS = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
    "green": (0, 128, 0), "blue": (0, 0, 255), "gray": (128, 128, 128),
    "grey": (128, 128, 128), "yellow": (255, 255, 0), "orange": (255, 165, 0),
    "purple": (128, 0, 128), "brown": (165, 42, 42), "pink": (255, 192, 203),
    "cyan": (0, 255, 255), "magenta": (255, 0, 255), "lime": (0, 255, 0),
    "navy": (0, 0, 128), "teal": (0, 128, 128), "olive": (128, 128, 0),
    "maroon": (128, 0, 0), "silver": (192, 192, 192), "none": None,
    "transparent": None,
}


def parse_color(value):
    """把 SVG 颜色字符串解析为 (r,g,b) 0-255 元组；none/透明/未知返回 None。

    支持 #rgb #rrggbb #rrggbbaa #rgba、rgb()/rgba()（含百分比）、常见命名色。
    """
    if value is None:
        return None
    v = value.strip().lower()
    if not v or v in ("none", "transparent"):
        return None
    if v.startswith("url("):
        return None  # 渐变/图案引用，不做颜色吸附
    m = re.match(r"^#([0-9a-f]{3,8})$", v)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            return tuple(int(c * 2, 16) for c in h[:3])
        if len(h) in (6, 8):
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    m = re.match(r"^rgba?\(([^)]+)\)$", v)
    if m:
        parts = [p.strip() for p in re.split(r"[,\s/]+", m.group(1)) if p.strip()]
        if len(parts) >= 3:
            out = []
            for p in parts[:3]:
                try:
                    if p.endswith("%"):
                        out.append(round(float(p[:-1]) * 2.55))
                    else:
                        out.append(round(float(p)))
                except ValueError:
                    return None
            return tuple(max(0, min(255, c)) for c in out)
    if v in NAMED_COLORS:
        return NAMED_COLORS[v]
    return None


def to_hex(rgb):
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def _srgb_to_linear(c):
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def rgb_to_lab(rgb):
    """sRGB → CIE Lab（D65）。用于 ΔE76 吸附。"""
    r, g, b = (_srgb_to_linear(c) for c in rgb)
    x = (r * 0.4124 + g * 0.3576 + b * 0.1805) / 0.95047
    y = r * 0.2126 + g * 0.7152 + b * 0.0722
    z = (r * 0.0193 + g * 0.1192 + b * 0.9505) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116

    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def delta_e76(lab1, lab2):
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(lab1, lab2)))


def luminance(rgb):
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def is_gray(rgb, chroma_thresh=12.0):
    """低彩度判定：Lab 中 sqrt(a^2+b^2) 小于阈值视为灰阶。"""
    lab = rgb_to_lab(rgb)
    return math.hypot(lab[1], lab[2]) < chroma_thresh


# ---------------------------------------------------------------- CSS 解析

_SIMPLE_SEL_RE = re.compile(
    r"^(?P<tag>[a-zA-Z][\w-]*)?(?P<id>#[\w-]+)?(?P<cls>(?:\.[\w-]+)*)(?P<attr>(?:\[[\w-]+\])*)$")


def _parse_selector(sel):
    """解析简单选择器 → (tag, id, classes, attrs)。不支持的组合器返回 None。"""
    sel = sel.strip()
    if not sel or any(op in sel for op in (" ", ">", "+", "~", ":")):
        if sel == "*":
            return ("*", None, (), ())
        return None
    if sel == "*":
        return ("*", None, (), ())
    m = _SIMPLE_SEL_RE.match(sel)
    if not m:
        return None
    tag = m.group("tag") or None
    idv = m.group("id")[1:] if m.group("id") else None
    clss = tuple(c[1:] for c in re.findall(r"\.[\w-]+", m.group("cls") or ""))
    attrs = tuple(a[1:-1] for a in re.findall(r"\[[\w-]+\]", m.group("attr") or ""))
    return (tag, idv, clss, attrs)


def _specificity(parsed):
    tag, idv, clss, attrs = parsed
    return ((1 if idv else 0), len(clss) + len(attrs), 1 if tag and tag != "*" else 0)


def _matches(parsed, elem):
    tag, idv, clss, attrs = parsed
    t = elem.tag if isinstance(elem.tag, str) else ""
    t = t.split("}")[-1]
    if tag and tag != "*" and t != tag:
        return False
    if idv and elem.get("id") != idv:
        return False
    ecls = (elem.get("class") or "").split()
    if any(c not in ecls for c in clss):
        return False
    if any(elem.get(a) is None for a in attrs):
        return False
    return True


def parse_css_rules(css_text):
    """解析 <style> 文本 → [(selector_parsed, {prop: (value, important)}, specificity), ...]"""
    css_text = re.sub(r"/\*.*?\*/", "", css_text, flags=re.S)
    rules = []
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css_text):
        sels = [s.strip() for s in m.group(1).split(",") if s.strip()]
        decls = {}
        for d in m.group(2).split(";"):
            if ":" not in d:
                continue
            prop, val = d.split(":", 1)
            prop = prop.strip().lower()
            val = val.strip()
            important = bool(re.search(r"!\s*important\s*$", val, re.I))
            val = re.sub(r"!\s*important\s*$", "", val, flags=re.I).strip()
            if prop:
                decls[prop] = (val, important)
        for s in sels:
            p = _parse_selector(s)
            if p is not None:
                rules.append((p, decls, _specificity(p)))
    return rules


def parse_inline_style(style_attr):
    out = {}
    for d in (style_attr or "").split(";"):
        if ":" in d:
            k, v = d.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def dump_inline_style(d):
    return ";".join("{}:{}".format(k, v) for k, v in d.items())


# ---------------------------------------------------------------- SVG 文档封装

class SvgDoc:
    """一个 SVG 文档的解析视图：级联计算、样式统计、统一、指纹。"""

    def __init__(self, path=None, root=None, source_name=""):
        self.path = path
        self.source_name = source_name or (path or "<memory>")
        if root is not None:
            self.root = root
        else:
            with open(path, "rb") as f:
                raw = f.read()
            text = raw.decode("utf-8-sig")  # BOM 容忍（纪律：JSON/XML 一律 utf-8-sig）
            self.root = ET.fromstring(text)
        self._elems = None
        self._css_rules = None

    # ---- 基础遍历 ----
    def all_elements(self):
        if self._elems is None:
            self._elems = list(self.root.iter())
        return self._elems

    def refresh(self):
        self._elems = None
        self._css_rules = None

    def css_rules(self):
        if self._css_rules is None:
            rules = []
            for e in self.all_elements():
                if e.tag == NS + "style" or e.tag == "style":
                    rules.extend(parse_css_rules("".join(e.itertext())))
            self._css_rules = rules
        return self._css_rules

    def _parent_map(self):
        return {c: p for p in self.root.iter() for c in p}

    def _ancestors(self, elem, pmap):
        chain = []
        cur = pmap.get(elem)
        while cur is not None:
            chain.append(cur)
            cur = pmap.get(cur)
        chain.reverse()
        return chain

    def computed_style(self, elem, pmap=None):
        """计算元素的生效展示属性（继承 + CSS 规则 + 属性 + inline）。"""
        pmap = pmap if pmap is not None else self._parent_map()
        chain = self._ancestors(elem, pmap) + [elem]
        style = {}
        # 1) 继承：自根向下
        for e in chain:
            for p in INHERITED_PROPS:
                v = e.get(p)
                if v is not None:
                    style[p] = v
                inline = parse_inline_style(e.get("style"))
                if p in inline:
                    style[p] = inline[p]
        # 2) CSS 规则（按 specificity 升序应用，跳过 !important 之外无法覆盖的……
        #    !important 的规则最后应用）
        matched = []
        for parsed, decls, spec in self.css_rules():
            if _matches(parsed, elem):
                matched.append((spec, decls))
        matched.sort(key=lambda x: x[0])
        normal, important = [], []
        for spec, decls in matched:
            (important if any(v[1] for v in decls.values()) else normal).append(decls)
        for decls in normal + important:
            for p, (v, _imp) in decls.items():
                style[p] = v
        # 3) 元素自身属性与 inline 最高优先
        for p in INHERITED_PROPS:
            v = elem.get(p)
            if v is not None:
                style[p] = v
        inline = parse_inline_style(elem.get("style"))
        for p in INHERITED_PROPS:
            if p in inline:
                style[p] = inline[p]
        return style

    def has_important_on_targets(self):
        """检测 <style> 中是否存在针对 TARGET_PROPS 的 !important 规则。"""
        hits = []
        for parsed, decls, spec in self.css_rules():
            for p in TARGET_PROPS:
                if p in decls and decls[p][1]:
                    hits.append({"selector": parsed, "prop": p})
        return hits

    # ---- 样式统计（inspect 用）----
    def style_stats(self):
        fonts, sizes, fills, strokes, widths = {}, {}, {}, {}, {}
        pmap = self._parent_map()
        for e in self.all_elements():
            if not isinstance(e.tag, str) or e.tag.startswith("{" + SVG_NS + "}") is False \
               and e.tag in DEFS_LIKE:
                continue
            st = self.computed_style(e, pmap)
            for prop, bucket in (("font-family", fonts), ("font-size", sizes),
                                 ("fill", fills), ("stroke", strokes),
                                 ("stroke-width", widths)):
                v = st.get(prop)
                if v:
                    bucket[v] = bucket.get(v, 0) + 1
        return {"font-family": fonts, "font-size": sizes, "fill": fills,
                "stroke": strokes, "stroke-width": widths}

    # ---- 指纹（内容保留证明）----
    def text_items(self, exclude_assets=True):
        """按文档序收集全部可见文本（text/tspan 的逐字内容）。

        排除素材实例子树与 defs/symbol 等定义容器内部（定义不是画面内容）。
        """
        items = []
        pmap = self._parent_map()
        for e in self.all_elements():
            if exclude_assets and self._inside_asset(e, pmap):
                continue
            if self._inside_defs(e, pmap):
                continue
            t = e.tag.split("}")[-1] if isinstance(e.tag, str) else ""
            # 只按 text 元素取整行（tspan 不单独计，与替换写回模型一致）
            if t == "text":
                txt = "".join(e.itertext())
                items.append(txt)
        return items

    def geometry_fingerprints(self, exclude_assets=True):
        """几何元素的 (tag, 几何属性) 哈希序列（文档序，排除定义容器内部）。"""
        fps = []
        pmap = self._parent_map()
        for e in self.all_elements():
            if exclude_assets and self._inside_asset(e, pmap):
                continue
            if self._inside_defs(e, pmap):
                continue
            t = e.tag.split("}")[-1] if isinstance(e.tag, str) else ""
            if t in GEOM_ATTRS:
                payload = "|".join("{}={}".format(a, e.get(a, "")) for a in GEOM_ATTRS[t])
                fps.append(t + ":" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16])
        return fps

    def count_drawn_nodes(self, exclude_assets=True):
        """计入"节点数"的可见图元数（排除 defs/symbol 等定义容器内部）。"""
        n = 0
        for e in self.all_elements():
            if exclude_assets and self._inside_asset(e):
                continue
            t = e.tag.split("}")[-1] if isinstance(e.tag, str) else ""
            if t in GEOM_ATTRS or t == "text":
                if not self._inside_defs(e):
                    n += 1
        return n

    def _inside_defs(self, elem, pmap=None):
        pmap = pmap if pmap is not None else self._parent_map()
        cur = pmap.get(elem)
        while cur is not None:
            t = cur.tag.split("}")[-1] if isinstance(cur.tag, str) else ""
            if t in DEFS_LIKE:
                return True
            cur = pmap.get(cur)
        return False

    def _inside_asset(self, elem, pmap=None):
        pmap = pmap if pmap is not None else self._parent_map()
        cur = elem
        while cur is not None:
            if cur.get(ASSET_MARK) == "1":
                return True
            cur = pmap.get(cur)
        return False

    def viewbox(self):
        return (self.root.get("viewBox"), self.root.get("width"), self.root.get("height"))

    # ---- 统一核心 ----
    def unify(self, style_ir, log):
        """按 style_ir 统一展示属性。log 为变更记录列表（原地追加）。

        style_ir 结构见 plan_wizard.normalize_style_ir：
          palette: [hex,...]（角色色板）, grays: [hex,...],
          color_map: {旧色: 新色}, font_family: "...", font_sizes: [..],
          stroke_widths: [..], snap: {delta_e: 12, font_size_tol: 0.5, width_tol: 0.4}
        """
        snap = style_ir.get("snap", {})
        de_thresh = float(snap.get("delta_e", 12.0))
        fs_tol = float(snap.get("font_size_tol", 0.5))
        sw_tol = float(snap.get("width_tol", 0.4))

        palette = []   # [(hex, lab)]
        for h in style_ir.get("palette", []):
            rgb = parse_color(h)
            if rgb:
                palette.append((to_hex(rgb), rgb_to_lab(rgb)))
        grays = []
        for h in style_ir.get("grays", []):
            rgb = parse_color(h)
            if rgb:
                grays.append((to_hex(rgb), rgb_to_lab(rgb), luminance(rgb)))
        color_map = {}
        for old, new in (style_ir.get("color_map") or {}).items():
            o, n = parse_color(old), parse_color(new)
            if o and n:
                color_map[to_hex(o)] = to_hex(n)
        font_family = style_ir.get("font_family")
        font_sizes = sorted(float(s) for s in style_ir.get("font_sizes", []) if _is_num(s))
        stroke_widths = sorted(float(s) for s in style_ir.get("stroke_widths", []) if _is_num(s))

        important_hits = self.has_important_on_targets()
        if important_hits:
            log.append({"kind": "warning", "what": "important_rules_present",
                        "detail": important_hits[:20]})

        pmap = self._parent_map()
        n_fill = n_stroke = n_font = n_size = n_width = 0
        for e in self.all_elements():
            if not isinstance(e.tag, str):
                continue
            t = e.tag.split("}")[-1]
            if t in DEFS_LIKE or t in ("style", "title", "desc", "metadata"):
                continue
            if self._inside_asset(e):
                continue  # 素材永不重着色
            st = self.computed_style(e, pmap)
            inline = parse_inline_style(e.get("style"))
            changed = {}

            # fill / stroke：类型色 > 显式 color_map > 色板吸附
            e_type = e.get("data-object-type") or e.get("data-type")
            if not e_type:
                ecls = (e.get("class") or "").split()
                e_type = next((c for c in ecls if c not in ("node", "link", "label", "box")),
                              None)
            type_color = None
            if e_type and style_ir.get("type_colors"):
                variants = [e_type, e_type.lower(),
                            re.sub(r"^(node|obj|object|type|asset)-", "", e_type.lower())]
                tc = None
                for v in variants:
                    for k, vv in style_ir["type_colors"].items():
                        if k.lower() == v:
                            tc = vv
                            break
                    if tc:
                        break
                if tc:
                    rgb_tc = parse_color(tc)
                    if rgb_tc:
                        type_color = to_hex(rgb_tc)
            for prop, counter in (("fill", "f"), ("stroke", "s")):
                cur = st.get(prop)
                if cur is None:
                    continue
                if cur.strip().lower() in ("none", "transparent") or cur.strip().startswith("url("):
                    continue
                rgb = parse_color(cur)
                if rgb is None:
                    continue
                hx = to_hex(rgb)
                new = None
                if type_color and prop == "fill":
                    new = type_color
                if new is None:
                    new = color_map.get(hx)
                if new is None:
                    lab = rgb_to_lab(rgb)
                    pool = grays if (grays and is_gray(rgb)) else palette
                    if pool:
                        if pool is grays:
                            best = min(pool, key=lambda g: abs(g[2] - luminance(rgb)))
                            if delta_e76(lab, best[1]) <= max(de_thresh, 18.0):
                                new = best[0]
                        else:
                            best = min(pool, key=lambda c: delta_e76(lab, c[1]))
                            if delta_e76(lab, best[1]) <= de_thresh:
                                new = best[0]
                if new and new.lower() != hx.lower():
                    changed[prop] = new
                    if prop == "fill":
                        n_fill += 1
                    else:
                        n_stroke += 1

            # font-family
            if font_family and st.get("font-family"):
                cur = _primary_family(st["font-family"])
                tgt = _primary_family(font_family)
                if cur and tgt and cur.lower() != tgt.lower():
                    changed["font-family"] = font_family
                    n_font += 1

            # font-size 吸附到档位
            if font_sizes and st.get("font-size"):
                v = _parse_length(st["font-size"])
                if v is not None:
                    nearest = min(font_sizes, key=lambda s: abs(s - v))
                    if 0 < abs(nearest - v) <= max(fs_tol, v * 0.15):
                        changed["font-size"] = _fmt_num(nearest)
                        n_size += 1

            # stroke-width 吸附
            if stroke_widths and st.get("stroke-width"):
                v = _parse_length(st["stroke-width"])
                if v is not None:
                    nearest = min(stroke_widths, key=lambda s: abs(s - v))
                    if 0 < abs(nearest - v) <= max(sw_tol, v * 0.2):
                        changed["stroke-width"] = _fmt_num(nearest)
                        n_width += 1

            if changed:
                for p, v in changed.items():
                    inline.pop(p, None)      # 先清旧 inline，再写新值（inline 优先于 CSS 规则）
                    inline[p] = v
                    if e.get(p) is not None:
                        e.set(p, v)          # 同步清属性层，读回核验两种通道都一致
                e.set("style", dump_inline_style(inline))
                for p, v in changed.items():
                    log.append({"kind": "set", "elem": t, "prop": p, "to": v,
                                "id": e.get("id", "")})
        log.append({"kind": "summary", "fill": n_fill, "stroke": n_stroke,
                    "font-family": n_font, "font-size": n_size, "stroke-width": n_width})

    # ---- 素材插入 ----
    def insert_asset(self, asset_path, asset_id, placement, log):
        """把外部 SVG 素材以 <defs><symbol>+<use> 方式插入，id 全部前缀隔离。

        placement: {x, y, width, height, anchor}（相对 viewBox 坐标系；缺省右上）
        素材内部展示属性一律不改（素材永不重着色）。
        """
        with open(asset_path, "rb") as f:
            aroot = ET.fromstring(f.read().decode("utf-8-sig"))
        prefix = "asset-{}-".format(re.sub(r"[^A-Za-z0-9_-]", "_", asset_id))
        id_renames = {}

        def _rewrite(e):
            eid = e.get("id")
            if eid:
                id_renames[eid] = prefix + eid
                e.set("id", prefix + eid)
            for attr in list(e.attrib):
                v = e.attrib[attr]
                if isinstance(v, str) and "url(#" in v:
                    e.attrib[attr] = re.sub(r"url\(#([^)]+)\)",
                                            lambda m: "url(#" + prefix + m.group(1) + ")", v)
            href = e.get("href") or e.get(XLINK + "href")
            if href and href.startswith("#"):
                e.set("href", "#" + prefix + href[1:])
                if e.get(XLINK + "href"):
                    e.set(XLINK + "href", "#" + prefix + href[1:])
            for c in e:
                _rewrite(c)

        for c in list(aroot):
            _rewrite(c)

        defs = self.root.find(NS + "defs")
        if defs is None:
            defs = ET.Element(NS + "defs")
            self.root.insert(0, defs)
        sym = ET.Element(NS + "symbol", {"id": prefix + "root"})
        vb = aroot.get("viewBox")
        if vb:
            sym.set("viewBox", vb)
        else:
            w, h = aroot.get("width", "100"), aroot.get("height", "100")
            sym.set("viewBox", "0 0 {} {}".format(_strip_unit(w), _strip_unit(h)))
        for c in list(aroot):
            sym.append(c)
        defs.append(sym)

        # 放置：<use> 挂在根下，坐标按 viewBox
        vb_attr, _, _ = self.viewbox()
        if vb_attr:
            vx, vy, vw, vh = (float(x) for x in vb_attr.replace(",", " ").split()[:4])
        else:
            vx, vy, vw, vh = 0.0, 0.0, 800.0, 600.0
        w = float(placement.get("width", vw * 0.12))
        h = float(placement.get("height", w))
        x = float(placement.get("x", vx + vw - w - vw * 0.03))
        y = float(placement.get("y", vy + vh * 0.03))
        # 画布内收拢：放置坐标钳制在 viewBox 内
        x = max(vx, min(x, vx + vw - w))
        y = max(vy, min(y, vy + vh - h))
        use = ET.Element(NS + "use", {
            "href": "#" + prefix + "root",
            "x": _fmt_num(x), "y": _fmt_num(y),
            "width": _fmt_num(w), "height": _fmt_num(h),
            ASSET_MARK: "1", "data-asset-id": asset_id,
        })
        self.root.append(use)
        self.refresh()
        log.append({"kind": "asset_insert", "asset": asset_id,
                    "instances": 1, "renamed_ids": len(id_renames),
                    "placement": {"x": x, "y": y, "width": w, "height": h}})
        return use

    # ---- 序列化 ----
    def write(self, path):
        raw = ET.tostring(self.root, encoding="unicode")
        raw = '<?xml version="1.0" encoding="UTF-8"?>\n' + raw
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(raw)


# ---------------------------------------------------------------- 小工具

def _is_num(x):
    try:
        float(x)
        return True
    except (TypeError, ValueError):
        return False


def _parse_length(v):
    if v is None:
        return None
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*(px|pt|em|%)?\s*$", str(v))
    return float(m.group(1)) if m else None


def _strip_unit(v):
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)", str(v))
    return m.group(1) if m else "100"


def _fmt_num(x):
    s = ("%.3f" % float(x)).rstrip("0").rstrip(".")
    return s if s else "0"


def _primary_family(stack):
    return (stack or "").split(",")[0].strip().strip("'\"")


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def fingerprint_report(doc):
    """生成一份可 JSON 化的指纹快照，供前后对比。"""
    return {
        "texts": doc.text_items(),
        "geometry": doc.geometry_fingerprints(),
        "drawn_nodes": doc.count_drawn_nodes(),
        "viewbox": doc.viewbox(),
    }


# ---------------------------------------------------------------- 背景与对比度

def rel_luminance_wcag(rgb):
    def f(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (f(x) for x in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(rgb1, rgb2):
    l1, l2 = rel_luminance_wcag(rgb1), rel_luminance_wcag(rgb2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def detect_background(doc, style_ir=None):
    """画布背景色：style_ir 声明 > 满幅 rect > 白。返回 (hex, rgb, source)。"""
    ir = style_ir or {}
    for key in ("background", "canvas_background"):
        v = ir.get(key)
        if isinstance(v, str):
            rgb = parse_color(v)
            if rgb:
                return to_hex(rgb), rgb, "style_ir"
    # 满幅 rect（viewBox 覆盖率 ≥95% 且 fill 非 none 的最底层元素）
    vb, _, _ = doc.viewbox()
    if vb:
        try:
            vx, vy, vw, vh = (float(x) for x in vb.replace(",", " ").split()[:4])
        except ValueError:
            vx, vy, vw, vh = 0, 0, 0, 0
        for e in doc.all_elements():
            t = e.tag.split("}")[-1] if isinstance(e.tag, str) else ""
            if t != "rect":
                continue
            try:
                x = float(e.get("x", 0)); y = float(e.get("y", 0))
                w = float(e.get("width", 0)); h = float(e.get("height", 0))
            except ValueError:
                continue
            if vw > 0 and w * h >= 0.95 * vw * vh:
                fill = e.get("fill")
                if fill is None:
                    st = parse_inline_style(e.get("style"))
                    fill = st.get("fill")
                rgb = parse_color(fill)
                if rgb:
                    return to_hex(rgb), rgb, "fullbleed_rect"
    return "#ffffff", (255, 255, 255), "default_white"


def apply_background(doc, bg_hex, log):
    """style.json 声明背景色时：把满幅背景 rect 的 fill 改为声明色（不插入新元素）。

    找不到满幅 rect 时不动（透明底由交付环境决定），返回 False。
    """
    target = parse_color(bg_hex)
    if target is None:
        return False
    vb, _, _ = doc.viewbox()
    if not vb:
        return False
    try:
        vx, vy, vw, vh = (float(x) for x in vb.replace(",", " ").split()[:4])
    except ValueError:
        return False
    first_drawn = None
    for e in doc.all_elements():
        t0 = e.tag.split("}")[-1] if isinstance(e.tag, str) else ""
        if t0 in GEOM_ATTRS and not doc._inside_defs(e):
            first_drawn = e
            break
    for e in doc.all_elements():
        t = e.tag.split("}")[-1] if isinstance(e.tag, str) else ""
        if t != "rect":
            continue
        try:
            w = float(e.get("width", 0)); h = float(e.get("height", 0))
        except ValueError:
            continue
        # 只把"第一个绘制的图元"当背景：大内容 rect 不误染（v4 教训）
        if vw > 0 and w * h >= 0.95 * vw * vh and e is first_drawn:
            cur = parse_color(e.get("fill"))
            if cur and to_hex(cur).lower() == to_hex(target).lower():
                return False
            inline = parse_inline_style(e.get("style"))
            inline.pop("fill", None)
            inline["fill"] = to_hex(target)
            e.set("style", dump_inline_style(inline))
            if e.get("fill") is not None:
                e.set("fill", to_hex(target))
            log.append({"kind": "background", "to": to_hex(target)})
            return True
    return False


# ---------------------------------------------------------------- 术语替换

# 默认受保护的科学实体（不被术语替换误改）
PROTECTED_PATTERNS = [
    r"\bpH\s*\d+(?:\.\d+)?", r"\b\d+(?:\.\d+)?\s*°[CF]\b", r"\bOD\s*\d+\b",
    r"\bOD\d{3}\b", r"\bPBS\b", r"\b\d+(?:\.\d+)?\s*(?:μL|µL|mL|nL|L|mg|μg|µg|ng|g|mM|nM|μM|µM|M)\b",
    r"\bn\s*=\s*\d+\b",
]


def apply_term_replacements(doc, rules, extra_protected, log):
    """把 (alias→canonical) 规则应用到可见文本。跨 tspan 匹配会合并改写。

    rules: [(alias, canonical)]，按 alias 长度降序应用；
    extra_protected: 额外保护正则列表；返回替换计数。
    只改 text/tspan 的文本载荷，不动 id/class/data-*。
    """
    rules = sorted([(a, c) for a, c in rules if a and c and a != c],
                   key=lambda rc: len(rc[0]), reverse=True)
    protected = [re.compile(p) for p in PROTECTED_PATTERNS]
    for p in extra_protected or []:
        try:
            protected.append(re.compile(p))
        except re.error:
            pass
    total = 0
    texts = [e for e in doc.all_elements()
             if isinstance(e.tag, str) and e.tag.split("}")[-1] == "text"]
    for te in texts:
        spans = [e for e in te.iter() if e is not te and isinstance(e.tag, str)
                 and e.tag.split("}")[-1] == "tspan"]
        if spans:
            pieces = ["".join(sp.itertext()) for sp in spans]
            joined = "".join(pieces)
            direct = te.text or ""
            if direct.strip():
                joined = direct + joined
                pieces = [direct] + pieces
                spans = [None] + spans
        else:
            joined = "".join(te.itertext())
            pieces = [joined]
            spans = [None]
        if not joined.strip():
            continue
        new_joined, cnt = _replace_preserving_protection(joined, rules, protected)
        if cnt == 0:
            continue
        total += cnt
        if new_joined == joined:
            continue
        # 回写：长度不变的按原分段切回；长度变化的合并进首段、清空后续段
        if len(spans) > 1 and len(new_joined) == len(joined):
            pos = 0
            for sp, piece in zip(spans, pieces):
                seg = new_joined[pos:pos + len(piece)]
                _set_text(sp if sp is not None else te, seg)
                pos += len(piece)
        else:
            _set_text(spans[0] if spans[0] is not None else te, new_joined)
            for sp in spans[1:]:
                _set_text(sp, "")
        log.append({"kind": "term_replace", "count": cnt,
                    "text_before": joined[:120], "text_after": new_joined[:120]})
    return total


def _replace_preserving_protection(s, rules, protected):
    """在保护段不被改动的前提下做别名→正名替换。返回 (新串, 替换次数)。"""
    spans_prot = []
    for pat in protected:
        for m in pat.finditer(s):
            spans_prot.append((m.start(), m.end()))
    spans_prot.sort()
    # 合并重叠保护段
    merged = []
    for a, b in spans_prot:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))

    def _in_prot(pos, end):
        return any(pos < b and end > a for a, b in merged)

    cnt = 0
    for alias, canon in rules:
        pat = re.compile(r"(?<![\w])" + re.escape(alias) + r"(?![\w])")
        out = []
        last = 0
        for m in pat.finditer(s):
            if _in_prot(m.start(), m.end()):
                continue
            out.append(s[last:m.start()])
            out.append(canon)
            last = m.end()
            cnt += 1
        out.append(s[last:])
        s = "".join(out)
        # 保护段坐标在长度变化后失效，重建
        merged2 = []
        for p in protected:
            for m in p.finditer(s):
                merged2.append((m.start(), m.end()))
        merged2.sort()
        merged = []
        for a, b in merged2:
            if merged and a <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], b))
            else:
                merged.append((a, b))
    return s, cnt


def _set_text(elem, value):
    """设置 text/tspan 的首段文本。"""
    elem.text = value


def expected_texts_after(before_texts, rules):
    """对 before 文本序列应用同一替换规则，得到期望的 after 文本（C3 授权变更核验用）。"""
    rules = sorted([(a, c) for a, c in rules if a and c and a != c],
                   key=lambda rc: len(rc[0]), reverse=True)
    protected = [re.compile(p) for p in PROTECTED_PATTERNS]
    out = []
    for t in before_texts:
        s, _ = _replace_preserving_protection(t, rules, protected)
        out.append(s)
    return out


# ---------------------------------------------------------------- 节点定位（素材放置）

def find_node_positions(doc, keys):
    """按 data-node-id / id / class 片段 / 文本内容匹配节点，返回 {key: (x, y, w, h)}。

    坐标取形状属性或 text 的 x/y；<g> 取子元素并集。找不到的 key 不出现在结果里。
    """
    found = {}
    if not keys:
        return found
    for e in doc.all_elements():
        if not isinstance(e.tag, str):
            continue
        t = e.tag.split("}")[-1]
        cand = set()
        for attr in ("data-node-id", "id", "data-object-type", "data-asset-id"):
            v = e.get(attr)
            if v:
                cand.add(v)
        for c in (e.get("class") or "").split():
            cand.add(c)
        if t == "text":
            txt = "".join(e.itertext()).strip()
            if txt:
                cand.add(txt)
        hit = next((k for k in keys if k in cand), None)
        if not hit or hit in found:
            continue
        pos = None
        try:
            if t == "rect":
                pos = (float(e.get("x", 0)), float(e.get("y", 0)),
                       float(e.get("width", 0)), float(e.get("height", 0)))
            elif t == "circle":
                r = float(e.get("r", 0))
                pos = (float(e.get("cx", 0)) - r, float(e.get("cy", 0)) - r, 2 * r, 2 * r)
            elif t == "ellipse":
                rx = float(e.get("rx", 0)); ry = float(e.get("ry", 0))
                pos = (float(e.get("cx", 0)) - rx, float(e.get("cy", 0)) - ry, 2 * rx, 2 * ry)
            elif t == "text":
                pos = (float(e.get("x", 0)), float(e.get("y", 0)), 60.0, 16.0)
        except (TypeError, ValueError):
            pos = None
        if pos:
            found[hit] = pos
    return found


def compare_fingerprints(before, after):
    """返回不一致列表；空列表 = 内容完整保留。"""
    diffs = []
    if before["texts"] != after["texts"]:
        diffs.append({"kind": "text_changed",
                      "before_n": len(before["texts"]), "after_n": len(after["texts"])})
    if before["geometry"] != after["geometry"]:
        diffs.append({"kind": "geometry_changed",
                      "before_n": len(before["geometry"]), "after_n": len(after["geometry"])})
    if before["drawn_nodes"] != after["drawn_nodes"]:
        diffs.append({"kind": "node_count_changed",
                      "before": before["drawn_nodes"], "after": after["drawn_nodes"]})
    if before["viewbox"] != after["viewbox"]:
        diffs.append({"kind": "viewbox_changed",
                      "before": before["viewbox"], "after": after["viewbox"]})
    return diffs

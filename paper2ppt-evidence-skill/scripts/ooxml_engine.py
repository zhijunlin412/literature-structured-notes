#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ooxml_engine.py -- pure-stdlib PPTX generation engine.

Builds real, editable PowerPoint files (zipfile + xml.etree.ElementTree only)
that PowerPoint and LibreOffice open, play and edit:

- ``make_default_template(path)`` writes a minimal but complete 16:9 template
  package (1 master, 3 layouts, theme, notesMaster).
- ``build_from_plan(plan_path, template_spec_path, out_pptx, work_dir,
  assets_dir=None)`` builds (or in adapt mode edits) a deck from an
  agent-authored deck_plan.json, preserving the real template's masters,
  layouts, theme and footers. Returns a build_report dict.

Honesty rules: an image is embedded only from real bytes on disk; any slide
that fails is recorded in uncertainty and skipped; the function never raises.
"""
from __future__ import annotations

import json
import os
import copy
import posixpath
import re
import struct
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

# --------------------------------------------------------------------------
# namespaces
# --------------------------------------------------------------------------

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dc": "http://purl.org/dc/elements/1.1/",
}
for _pfx, _uri in NS.items():
    ET.register_namespace(_pfx, _uri)
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
CT_SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
CT_NOTES = "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"
CT_MASTER = "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"
CT_LAYOUT = "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"
CT_THEME = "application/vnd.openxmlformats-officedocument.theme+xml"
CT_PRES = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
CT_NOTES_MASTER = "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"
CT_CORE = "application/vnd.openxmlformats-package.core-properties+xml"
CT_APP = "application/vnd.openxmlformats-officedocument.extended-properties+xml"
RT_OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
RT_SLIDE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
RT_LAYOUT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout"
RT_MASTER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster"
RT_THEME = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme"
RT_NOTES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"
RT_NOTES_MASTER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesMaster"
RT_IMAGE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
RT_CORE = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"
RT_APP = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties"

EMU = 914400
CJK_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿　-〿＀-￯]")
XML_DECL = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'


def qn(tag):
    pfx, local = tag.split(":", 1)
    return "{%s}%s" % (NS[pfx], local)


def _el(tag, attrs=None, text=None):
    if isinstance(attrs, str) and text is None:
        attrs, text = None, attrs
    e = ET.Element(qn(tag))
    if attrs:
        for k, v in attrs.items():
            e.set(k, str(v))
    if text is not None:
        e.text = text
    return e


def _sub(parent, tag, attrs=None, text=None):
    e = _el(tag, attrs, text)
    parent.append(e)
    return e


def _xml_bytes(root):
    return XML_DECL + ET.tostring(root, encoding="unicode").encode("utf-8")


def _serialize_with_default_ns(root, ns_uri):
    ET.register_namespace("", ns_uri)
    try:
        return XML_DECL + ET.tostring(root, encoding="unicode").encode("utf-8")
    finally:
        try:
            ET.register_namespace("", "http://__none__")
        except ValueError:
            pass


# --------------------------------------------------------------------------
# relationships / content-types documents (default-namespace literals)
# --------------------------------------------------------------------------

class Rels(object):
    def __init__(self):
        self.items = []

    def add(self, rid, rtype, target):
        self.items.append((rid, rtype, target))

    def max_rid(self):
        best = 0
        for rid, _t, _g in self.items:
            m = re.match(r"rId(\d+)$", rid or "")
            if m:
                best = max(best, int(m.group(1)))
        return best

    @staticmethod
    def parse(data):
        rels = Rels()
        try:
            root = ET.fromstring(data)
        except Exception:
            return rels
        for rel in root.iter("{%s}Relationship" % REL_NS):
            rels.add(rel.get("Id"), rel.get("Type"), rel.get("Target"))
        return rels

    def tobytes(self):
        root = ET.Element("{%s}Relationships" % REL_NS)
        for rid, rtype, target in self.items:
            e = ET.SubElement(root, "{%s}Relationship" % REL_NS)
            e.set("Id", str(rid))
            e.set("Type", str(rtype))
            e.set("Target", str(target))
        return _serialize_with_default_ns(root, REL_NS)


class ContentTypes(object):
    def __init__(self):
        self.defaults = {}
        self.overrides = {}

    def ensure_default(self, ext, ctype):
        self.defaults.setdefault(ext.lower(), ctype)

    def ensure_override(self, part, ctype):
        self.overrides.setdefault(part, ctype)

    def set_override(self, part, ctype):
        self.overrides[part] = ctype

    @staticmethod
    def parse(data):
        ct = ContentTypes()
        try:
            root = ET.fromstring(data)
        except Exception:
            return ct
        for d in root.iter("{%s}Default" % CT_NS):
            ct.defaults[(d.get("Extension") or "").lower()] = d.get("ContentType")
        for o in root.iter("{%s}Override" % CT_NS):
            ct.overrides[o.get("PartName")] = o.get("ContentType")
        return ct

    def tobytes(self):
        root = ET.Element("{%s}Types" % CT_NS)
        for ext, ctype in self.defaults.items():
            e = ET.SubElement(root, "{%s}Default" % CT_NS)
            e.set("Extension", ext)
            e.set("ContentType", ctype)
        for part, ctype in self.overrides.items():
            e = ET.SubElement(root, "{%s}Override" % CT_NS)
            e.set("PartName", part)
            e.set("ContentType", ctype)
        return _serialize_with_default_ns(root, CT_NS)


_IMG_CT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
           ".gif": "image/gif", ".bmp": "image/bmp"}


# --------------------------------------------------------------------------
# image size detection (PIL when present, else header sniffing)
# --------------------------------------------------------------------------

def image_size(path):
    """(w, h) pixels or None. Never raises."""
    try:
        with open(str(path), "rb") as fh:
            data = fh.read(4 * 1024 * 1024)
    except OSError:
        return None
    try:
        import io
        from PIL import Image  # type: ignore
        with Image.open(io.BytesIO(data)) as im:
            return tuple(im.size)
    except Exception:
        pass
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", data[16:24])
            return int(w), int(h)
        if data[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                if data[i + 1] in (0xC0, 0xC1, 0xC2):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return int(w), int(h)
                seg = struct.unpack(">H", data[i + 2:i + 4])[0]
                i += 2 + seg
        if data[:6] in (b"GIF87a", b"GIF89a"):
            w, h = struct.unpack("<HH", data[6:10])
            return int(w), int(h)
        if data[:2] == b"BM":
            w, h = struct.unpack("<ii", data[18:26])
            return abs(int(w)), abs(int(h))
    except Exception:
        return None
    return None


# --------------------------------------------------------------------------
# default template parts
# --------------------------------------------------------------------------

def _theme_xml():
    theme = _el("a:theme", {"name": "Office Theme"})
    elems = _sub(theme, "a:themeElements")
    clr = _sub(elems, "a:clrScheme", {"name": "Office"})
    for name, val in (("dk1", "000000"), ("lt1", "FFFFFF"), ("dk2", "44546A"),
                      ("lt2", "E7E6E6"), ("accent1", "4472C4"), ("accent2", "ED7D31"),
                      ("accent3", "A5A5A5"), ("accent4", "FFC000"),
                      ("accent5", "5B9BD5"), ("accent6", "70AD47"),
                      ("hlink", "0563C1"), ("folHlink", "954F72")):
        node = _sub(clr, "a:" + name)
        _sub(node, "a:srgbClr", {"val": val})
    font = _sub(elems, "a:fontScheme", {"name": "Office"})
    for tag, latin, ea in (("a:majorFont", "Calibri Light", ""),
                           ("a:minorFont", "Calibri", "Noto Sans CJK SC")):
        fnode = _sub(font, tag)
        _sub(fnode, "a:latin", {"typeface": latin})
        _sub(fnode, "a:ea", {"typeface": ea})
        _sub(fnode, "a:cs", {"typeface": ""})
    fmt = _sub(elems, "a:fmtScheme", {"name": "Office"})
    fill_lst = _sub(fmt, "a:fillStyleLst")
    for _v in range(3):
        f = _sub(fill_lst, "a:solidFill")
        _sub(f, "a:schemeClr", {"val": "phClr"})
    ln_lst = _sub(fmt, "a:lnStyleLst")
    for w in ("6350", "12700", "19050"):
        ln = _sub(ln_lst, "a:ln", {"w": w, "cap": "flat", "cmpd": "sng", "algn": "ctr"})
        sf = _sub(ln, "a:solidFill")
        _sub(sf, "a:schemeClr", {"val": "phClr"})
        _sub(ln, "a:prstDash", {"val": "solid"})
    eff_lst = _sub(fmt, "a:effectStyleLst")
    for _v in range(3):
        _sub(eff_lst, "a:effectStyle")
    bg_lst = _sub(fmt, "a:bgFillStyleLst")
    for _v in range(3):
        f = _sub(bg_lst, "a:solidFill")
        _sub(f, "a:schemeClr", {"val": "phClr"})
    return theme


def _sp_tree_skeleton():
    tree = _el("p:spTree")
    nv = _sub(tree, "p:nvGrpSpPr")
    _sub(nv, "p:cNvPr", {"id": "1", "name": ""})
    _sub(nv, "p:cNvGrpSpPr")
    _sub(nv, "p:nvPr")
    _sub(tree, "p:grpSpPr")
    return tree


def _ph_sp(shape_id, name, ptype, idx, box=None, empty_text=True):
    """A placeholder shape. box=(x,y,cx,cy) or None (inherit from layout)."""
    sp = _el("p:sp")
    nv = _sub(sp, "p:nvSpPr")
    _sub(nv, "p:cNvPr", {"id": str(shape_id), "name": name})
    _sub(nv, "p:cNvSpPr")
    nvpr = _sub(nv, "p:nvPr")
    ph_attrs = {}
    if ptype:
        ph_attrs["type"] = ptype
    if idx:
        ph_attrs["idx"] = str(idx)
    _sub(nvpr, "p:ph", ph_attrs)
    sppr = _sub(sp, "p:spPr")
    if box is not None:
        xfrm = _sub(sppr, "a:xfrm")
        _sub(xfrm, "a:off", {"x": str(int(box[0])), "y": str(int(box[1]))})
        _sub(xfrm, "a:ext", {"cx": str(int(box[2])), "cy": str(int(box[3]))})
    if empty_text:
        tx = _sub(sp, "p:txBody")
        _sub(tx, "a:bodyPr")
        _sub(tx, "a:lstStyle")
        _sub(tx, "a:p")
    return sp


def _clr_map_ovr(parent):
    ovr = _sub(parent, "p:clrMapOvr")
    _sub(ovr, "a:masterClrMapping")


def _layout_xml(name, type_attr, placeholders):
    root = _el("p:sldLayout", {"type": type_attr, "preserve": "1"})
    csld = _sub(root, "p:cSld", {"name": name})
    tree = _sp_tree_skeleton()
    csld.append(tree)
    sid = 2
    for ptype, idx, box in placeholders:
        tree.append(_ph_sp(sid, "%s %d" % (ptype.title(), idx), ptype, idx, box))
        sid += 1
    _clr_map_ovr(root)
    return root


def _clr_map_attrs():
    return {"bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2",
            "accent1": "accent1", "accent2": "accent2", "accent3": "accent3",
            "accent4": "accent4", "accent5": "accent5", "accent6": "accent6",
            "hlink": "hlink", "folHlink": "folHlink"}


def _master_xml(layout_count):
    root = _el("p:sldMaster", {"preserve": "1"})
    csld = _sub(root, "p:cSld")
    tree = _sp_tree_skeleton()
    csld.append(tree)
    tree.append(_ph_sp(2, "Title Placeholder", "title", 0,
                       (457200, 274638, 8229600, 1143000)))
    tree.append(_ph_sp(3, "Text Placeholder", "body", 1,
                       (457200, 1600200, 8229600, 4525963)))
    tree.append(_ph_sp(4, "Date Placeholder", "dt", 10,
                       (457200, 6356350, 2133600, 365125)))
    tree.append(_ph_sp(5, "Footer Placeholder", "ftr", 11,
                       (3124200, 6356350, 2895600, 365125)))
    tree.append(_ph_sp(6, "Slide Number Placeholder", "sldNum", 12,
                       (6553200, 6356350, 2133600, 365125)))
    _sub(root, "p:clrMap", _clr_map_attrs())
    lst = _sub(root, "p:sldLayoutIdLst")
    for i in range(1, layout_count + 1):
        e = _sub(lst, "p:sldLayoutId", {"id": str(2147483648 + i)})
        e.set(qn("r:id"), "rId%d" % (i + 1))
    tx = _sub(root, "p:txStyles")
    for style in ("p:titleStyle", "p:bodyStyle", "p:otherStyle"):
        s = _sub(tx, style)
        _sub(s, "a:lvl1pPr")
    return root


def _notes_master_xml():
    root = _el("p:notesMaster", {"preserve": "1"})
    csld = _sub(root, "p:cSld")
    tree = _sp_tree_skeleton()
    csld.append(tree)
    tree.append(_ph_sp(2, "Slide Image Placeholder", "sldImg", 1))
    tree.append(_ph_sp(3, "Notes Placeholder", "body", 2,
                       (685800, 4400550, 5486400, 3600450)))
    _sub(root, "p:clrMap", _clr_map_attrs())
    return root


def make_default_template(path):
    """Write a minimal, complete 16:9 template package. Returns a summary dict
    shaped like the relevant parts of template_spec.json."""
    path = str(path)
    layouts = [
        ("Title Slide", "title", [("ctrTitle", 0, (457200, 1600200, 8229600, 1143000)),
                                  ("subTitle", 1, (457200, 2974975, 8229600, 1374775))]),
        ("Title and Content", "obj", [("title", 0, (457200, 274638, 8229600, 1143000)),
                                      ("body", 1, (457200, 1600200, 8229600, 4525963))]),
        ("Blank", "blank", []),
    ]
    ct = ContentTypes()
    ct.ensure_default("rels", "application/vnd.openxmlformats-package.relationships+xml")
    ct.ensure_default("xml", "application/xml")
    for part, ctype in (("/ppt/presentation.xml", CT_PRES),
                        ("/ppt/slideMasters/slideMaster1.xml", CT_MASTER),
                        ("/ppt/notesMasters/notesMaster1.xml", CT_NOTES_MASTER),
                        ("/ppt/theme/theme1.xml", CT_THEME),
                        ("/docProps/core.xml", CT_CORE),
                        ("/docProps/app.xml", CT_APP)):
        ct.ensure_override(part, ctype)
    for i in range(1, len(layouts) + 1):
        ct.ensure_override("/ppt/slideLayouts/slideLayout%d.xml" % i, CT_LAYOUT)

    root_rels = Rels()
    root_rels.add("rId1", RT_OFFICE, "ppt/presentation.xml")
    root_rels.add("rId2", RT_CORE, "docProps/core.xml")
    root_rels.add("rId3", RT_APP, "docProps/app.xml")

    pres = _el("p:presentation")
    mlst = _sub(pres, "p:sldMasterIdLst")
    e = _sub(mlst, "p:sldMasterId", {"id": "2147483648"})
    e.set(qn("r:id"), "rId1")
    nlst = _sub(pres, "p:notesMasterIdLst")
    e = _sub(nlst, "p:notesMasterId")
    e.set(qn("r:id"), "rId2")
    _sub(pres, "p:sldSz", {"cx": "12192000", "cy": "6858000", "type": "screen16x9"})
    _sub(pres, "p:notesSz", {"cx": "6858000", "cy": "9144000"})
    _sub(pres, "p:defaultTextStyle")

    pres_rels = Rels()
    pres_rels.add("rId1", RT_MASTER, "slideMasters/slideMaster1.xml")
    pres_rels.add("rId2", RT_NOTES_MASTER, "notesMasters/notesMaster1.xml")
    pres_rels.add("rId3", RT_THEME, "theme/theme1.xml")

    master_rels = Rels()
    for i in range(1, len(layouts) + 1):
        master_rels.add("rId%d" % (i + 1), RT_LAYOUT,
                        "../slideLayouts/slideLayout%d.xml" % i)
    master_rels.add("rId%d" % (len(layouts) + 2), RT_THEME, "../theme/theme1.xml")

    notes_master_rels = Rels()
    notes_master_rels.add("rId1", RT_THEME, "../theme/theme1.xml")

    core = ET.Element("{%s}coreProperties" % NS["cp"])
    for tag, text in (("dc:title", "Default Template"),
                      ("dc:creator", "paper2ppt-evidence-skill")):
        e = ET.SubElement(core, "{%s}%s" % (NS["dc"], tag.split(":")[1]))
        e.text = text
    app = ET.Element("{http://schemas.openxmlformats.org/officeDocument/2006/extended-properties}Properties")
    ET.SubElement(app, "Application").text = "paper2ppt-evidence-skill ooxml_engine"

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", ct.tobytes())
        zf.writestr("_rels/.rels", root_rels.tobytes())
        zf.writestr("ppt/presentation.xml", _xml_bytes(pres))
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels.tobytes())
        zf.writestr("ppt/slideMasters/slideMaster1.xml", _xml_bytes(_master_xml(len(layouts))))
        zf.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels", master_rels.tobytes())
        zf.writestr("ppt/notesMasters/notesMaster1.xml", _xml_bytes(_notes_master_xml()))
        zf.writestr("ppt/notesMasters/_rels/notesMaster1.xml.rels", notes_master_rels.tobytes())
        zf.writestr("ppt/theme/theme1.xml", _xml_bytes(_theme_xml()))
        zf.writestr("docProps/core.xml", _xml_bytes(core))
        zf.writestr("docProps/app.xml", XML_DECL + ET.tostring(app, encoding="unicode").encode("utf-8"))
        for i, (name, type_attr, phs) in enumerate(layouts, start=1):
            zf.writestr("ppt/slideLayouts/slideLayout%d.xml" % i,
                        _xml_bytes(_layout_xml(name, type_attr, phs)))
            lrels = Rels()
            lrels.add("rId1", RT_MASTER, "../slideMasters/slideMaster1.xml")
            zf.writestr("ppt/slideLayouts/_rels/slideLayout%d.xml.rels" % i,
                        lrels.tobytes())

    return {
        "slide_size": {"cx": 12192000, "cy": 6858000, "aspect": "16:9"},
        "layouts": [
            {"index": 0, "name": "Title Slide", "type_attr": "title",
             "part": "ppt/slideLayouts/slideLayout1.xml",
             "placeholders": [
                 {"idx": 0, "type": "ctrTitle", "x": 457200, "y": 1600200,
                  "cx": 8229600, "cy": 1143000, "resolved": "layout",
                  "estimated_max_chars": 126},
                 {"idx": 1, "type": "subTitle", "x": 457200, "y": 2974975,
                  "cx": 8229600, "cy": 1374775, "resolved": "layout",
                  "estimated_max_chars": 189}]},
            {"index": 1, "name": "Title and Content", "type_attr": "obj",
             "part": "ppt/slideLayouts/slideLayout2.xml",
             "placeholders": [
                 {"idx": 0, "type": "title", "x": 457200, "y": 274638,
                  "cx": 8229600, "cy": 1143000, "resolved": "layout",
                  "estimated_max_chars": 126},
                 {"idx": 1, "type": "body", "x": 457200, "y": 1600200,
                  "cx": 8229600, "cy": 4525963, "resolved": "layout",
                  "estimated_max_chars": 623}]},
            {"index": 2, "name": "Blank", "type_attr": "blank",
             "part": "ppt/slideLayouts/slideLayout3.xml", "placeholders": []},
        ],
        "theme": {"major_font": "Calibri Light", "minor_font": "Calibri",
                  "ea_major": None, "ea_minor": "Noto Sans CJK SC", "colors": {}},
    }


# --------------------------------------------------------------------------
# slide content construction
# --------------------------------------------------------------------------

class _Ids(object):
    def __init__(self, start=100):
        self.n = start

    def next(self):
        self.n += 1
        return self.n


def _text_run(text, lang, sz, latin_font, ea_font, bold=False, italic=False,
              color=None):
    r = _el("a:r")
    rpr_attrs = {"lang": lang, "dirty": "0"}
    if sz:
        rpr_attrs["sz"] = str(int(sz))
    if bold:
        rpr_attrs["b"] = "1"
    if italic:
        rpr_attrs["i"] = "1"
    rpr = _sub(r, "a:rPr", rpr_attrs)
    if color:
        fill = _sub(rpr, "a:solidFill")
        _sub(fill, "a:srgbClr", {"val": color})
    if latin_font:
        _sub(rpr, "a:latin", {"typeface": latin_font})
    if ea_font and CJK_RE.search(text or ""):
        _sub(rpr, "a:ea", {"typeface": ea_font})
    _sub(r, "a:t", text if text is not None else "")
    return r


def _para(text, lang, sz, latin_font, ea_font, level=0, bullet=True, bold=False,
          color=None, bullet_color=None):
    p = _el("a:p")
    ppr = _sub(p, "a:pPr", {"lvl": str(int(level))})
    _sub(ppr, "a:spcAft").append(_el("a:spcPts", {"val": "600" if level == 0 else "300"}))
    if bullet:
        ppr.set("marL", "274320" if level == 0 else "628650")
        ppr.set("indent", "-274320" if level == 0 else "-228600")
        if bullet_color:
            buclr = _sub(ppr, "a:buClr")
            _sub(buclr, "a:srgbClr", {"val": bullet_color})
        _sub(ppr, "a:buFont", {"typeface": "Arial", "panose": "020B0604020202020204",
                               "pitchFamily": "34", "charset": "0"})
        _sub(ppr, "a:buChar", {"char": "•" if level == 0 else "–"})
    else:
        _sub(ppr, "a:buNone")
    p.append(_text_run(text, lang, sz, latin_font, ea_font, bold=bold,
                       color=color))
    return p


def _fill_text_ph(sp, paragraphs, lang, sz, latin_font, ea_font,
                  bullet_color=None, color=None):
    """Replace the txBody of a shape with real paragraphs."""
    for old in sp.findall("p:txBody", NS):
        sp.remove(old)
    tx = _el("p:txBody")
    _sub(tx, "a:bodyPr", {"wrap": "square"})
    _sub(tx, "a:lstStyle")
    for text, level, bullet in paragraphs:
        tx.append(_para(text, lang, sz, latin_font, ea_font, level=level,
                        bullet=bullet, color=color, bullet_color=bullet_color))
    sp.append(tx)


def _ensure_run_font(run, lang, ea_font):
    """Preserve run properties while ensuring language and CJK EA font."""
    text_node = run.find("a:t", NS)
    text = (text_node.text or "") if text_node is not None else ""
    rpr = run.find("a:rPr", NS)
    if rpr is None:
        rpr = _el("a:rPr")
        run.insert(0, rpr)
    if lang:
        rpr.set("lang", lang)
    if ea_font and CJK_RE.search(text):
        ea = rpr.find("a:ea", NS)
        if ea is None:
            ea = _sub(rpr, "a:ea")
        ea.set("typeface", ea_font)


def _replace_body_text_preserve(sp, paragraphs, lang, sz, latin_font, ea_font):
    """Replace text while retaining existing body/list/paragraph/run styling."""
    old_tx = sp.find("p:txBody", NS)
    body_pr = copy.deepcopy(old_tx.find("a:bodyPr", NS)) if old_tx is not None and old_tx.find("a:bodyPr", NS) is not None else _el("a:bodyPr", {"wrap": "square"})
    list_style = copy.deepcopy(old_tx.find("a:lstStyle", NS)) if old_tx is not None and old_tx.find("a:lstStyle", NS) is not None else _el("a:lstStyle")
    first_p = old_tx.find("a:p", NS) if old_tx is not None else None
    template_ppr = copy.deepcopy(first_p.find("a:pPr", NS)) if first_p is not None and first_p.find("a:pPr", NS) is not None else None
    first_run = first_p.find("a:r", NS) if first_p is not None else None
    template_rpr = copy.deepcopy(first_run.find("a:rPr", NS)) if first_run is not None and first_run.find("a:rPr", NS) is not None else None
    if template_rpr is not None:
        for tag in ("a:hlinkClick", "a:hlinkMouseOver"):
            node = template_rpr.find(tag, NS)
            if node is not None:
                template_rpr.remove(node)
    for old in sp.findall("p:txBody", NS):
        sp.remove(old)
    tx = _el("p:txBody")
    tx.append(body_pr)
    tx.append(list_style)
    for text, level, bullet in paragraphs:
        p = _para(text, lang, sz, latin_font, ea_font, level=level, bullet=bullet)
        if template_ppr is not None:
            generated = p.find("a:pPr", NS)
            if generated is not None:
                p.remove(generated)
            ppr = copy.deepcopy(template_ppr)
            ppr.set("lvl", str(int(level)))
            p.insert(0, ppr)
        run = p.find("a:r", NS)
        if run is not None and template_rpr is not None:
            generated = run.find("a:rPr", NS)
            if generated is not None:
                run.remove(generated)
            run.insert(0, copy.deepcopy(template_rpr))
        if run is not None:
            _ensure_run_font(run, lang, ea_font)
        tx.append(p)
    if not paragraphs:
        tx.append(_el("a:p"))
    sp.append(tx)


def _set_shape_box(sp, box):
    sppr = sp.find("p:spPr", NS)
    if sppr is None:
        sppr = _el("p:spPr")
        sp.insert(1, sppr)
    xfrm = sppr.find("a:xfrm", NS)
    if xfrm is None:
        xfrm = _el("a:xfrm")
        sppr.insert(0, xfrm)
    off = xfrm.find("a:off", NS)
    if off is None:
        off = _sub(xfrm, "a:off")
    ext = xfrm.find("a:ext", NS)
    if ext is None:
        ext = _sub(xfrm, "a:ext")
    off.set("x", str(int(box[0]))); off.set("y", str(int(box[1])))
    ext.set("cx", str(int(box[2]))); ext.set("cy", str(int(box[3])))


def _fill_numbered_ph(sp, paragraphs, lang, sz, latin_font, ea_font, decor):
    """Numbered items ('01'-style accent numerals) for conclusion/toc slides."""
    for old in sp.findall("p:txBody", NS):
        sp.remove(old)
    tx = _el("p:txBody")
    _sub(tx, "a:bodyPr", {"wrap": "square"})
    _sub(tx, "a:lstStyle")
    no = 0
    for text, level, _bullet in paragraphs:
        p = _el("a:p")
        ppr = _sub(p, "a:pPr", {"lvl": str(int(level))})
        _sub(ppr, "a:buNone")
        if level == 0:
            no += 1
            p.append(_text_run("%02d  " % no, lang, sz, latin_font, ea_font,
                               bold=True, color=decor.accent))
        p.append(_text_run(text, lang, sz, latin_font, ea_font,
                           color=decor.dark))
        tx.append(p)
    sp.append(tx)


def _textbox_sp(sid, name, box, paragraphs, lang, sz, latin_font, ea_font):
    """paragraphs: (text, level, bullet) or (text, level, bullet, opts) where
    opts may carry bold/italic/color/align."""
    sp = _el("p:sp")
    nv = _sub(sp, "p:nvSpPr")
    _sub(nv, "p:cNvPr", {"id": str(sid), "name": name})
    _sub(nv, "p:cNvSpPr", {"txBox": "1"})
    _sub(nv, "p:nvPr")
    sppr = _sub(sp, "p:spPr")
    xfrm = _sub(sppr, "a:xfrm")
    _sub(xfrm, "a:off", {"x": str(int(box[0])), "y": str(int(box[1]))})
    _sub(xfrm, "a:ext", {"cx": str(int(box[2])), "cy": str(int(box[3]))})
    prst = _sub(sppr, "a:prstGeom", {"prst": "rect"})
    _sub(prst, "a:avLst")
    tx = _sub(sp, "p:txBody")
    body_pr = _sub(tx, "a:bodyPr", {"wrap": "square", "rtlCol": "0"})
    _sub(body_pr, "a:normAutofit")
    _sub(tx, "a:lstStyle")
    for item in paragraphs:
        text, level, bullet = item[0], item[1], item[2]
        opts = item[3] if len(item) > 3 else {}
        psz = int(opts.get("sz", sz))
        p = _el("a:p")
        ppr_attrs = {"lvl": str(int(level))}
        if opts.get("align"):
            ppr_attrs["algn"] = str(opts["align"])
        ppr = _sub(p, "a:pPr", ppr_attrs)
        if bullet:
            _sub(ppr, "a:buChar", {"char": "•"})
        else:
            _sub(ppr, "a:buNone")
        p.append(_text_run(text, lang, psz, latin_font, ea_font,
                           bold=bool(opts.get("bold")),
                           italic=bool(opts.get("italic")),
                           color=opts.get("color")))
        tx.append(p)
    return sp


def _pic_sp(sid, name, rid, box):
    pic = _el("p:pic")
    nv = _sub(pic, "p:nvPicPr")
    _sub(nv, "p:cNvPr", {"id": str(sid), "name": name})
    cnv = _sub(nv, "p:cNvPicPr")
    _sub(cnv, "a:picLocks", {"noChangeAspect": "1"})
    _sub(nv, "p:nvPr")
    blip_fill = _sub(pic, "p:blipFill")
    _sub(blip_fill, "a:blip", {qn("r:embed"): rid})
    stretch = _sub(blip_fill, "a:stretch")
    _sub(stretch, "a:fillRect")
    sppr = _sub(pic, "p:spPr")
    xfrm = _sub(sppr, "a:xfrm")
    _sub(xfrm, "a:off", {"x": str(int(box[0])), "y": str(int(box[1]))})
    _sub(xfrm, "a:ext", {"cx": str(int(box[2])), "cy": str(int(box[3]))})
    prst = _sub(sppr, "a:prstGeom", {"prst": "rect"})
    _sub(prst, "a:avLst")
    return pic


def _table_frame(sid, name, box, headers, rows, lang, latin_font, ea_font,
                 highlight_row=None, decor=None):
    gf = _el("p:graphicFrame")
    nv = _sub(gf, "p:nvGraphicFramePr")
    _sub(nv, "p:cNvPr", {"id": str(sid), "name": name})
    _sub(nv, "p:cNvGraphicFramePr")
    _sub(nv, "p:nvPr")
    xfrm = _sub(gf, "p:xfrm")
    _sub(xfrm, "a:off", {"x": str(int(box[0])), "y": str(int(box[1]))})
    _sub(xfrm, "a:ext", {"cx": str(int(box[2])), "cy": str(int(box[3]))})
    graphic = _sub(gf, "a:graphic")
    gdata = _sub(graphic, "a:graphicData",
                 {"uri": "http://schemas.openxmlformats.org/drawingml/2006/table"})
    ncols = max(1, len(headers) if headers else (len(rows[0]) if rows else 1))
    tbl = _sub(gdata, "a:tbl")
    _sub(tbl, "a:tblPr", {"firstRow": "1", "bandRow": "1"})
    grid = _sub(tbl, "a:tblGrid")
    colw = int(box[2] / ncols)
    for _i in range(ncols):
        _sub(grid, "a:gridCol", {"w": str(colw)})

    def add_cell(tr, text, bold, fill_hex, text_color):
        tc = _sub(tr, "a:tc")
        tx = _sub(tc, "a:txBody")
        _sub(tx, "a:bodyPr")
        _sub(tx, "a:lstStyle")
        p = _sub(tx, "a:p")
        p.append(_text_run(str(text), lang, 1200, latin_font, ea_font, bold=bold,
                           color=text_color))
        tcpr = _sub(tc, "a:tcPr", {"marL": "91440", "marR": "91440",
                                   "marT": "45720", "marB": "45720"})
        if decor is not None:
            for side in ("a:lnL", "a:lnR", "a:lnT", "a:lnB"):
                ln = _sub(tcpr, side, {"w": "6350", "cap": "flat"})
                lfill = _sub(ln, "a:solidFill")
                _sub(lfill, "a:srgbClr", {"val": decor.border})
        if fill_hex:
            cfill = _sub(tcpr, "a:solidFill")
            _sub(cfill, "a:srgbClr", {"val": fill_hex})

    all_rows = ([list(headers)] if headers else []) + [list(r) for r in rows]
    for ri, row in enumerate(all_rows):
        tr = _sub(tbl, "a:tr", {"h": "360000"})
        is_head = bool(headers) and ri == 0
        is_hl = (highlight_row is not None and not is_head
                 and ri == int(highlight_row))
        if decor is None:
            fill_hex, text_color = None, None
        elif is_head:
            fill_hex, text_color = decor.accent, "FFFFFF"
        elif is_hl:
            fill_hex, text_color = decor.tint2, decor.dark
        elif ri % 2 == 0:
            fill_hex, text_color = decor.tint, decor.dark
        else:
            fill_hex, text_color = "FFFFFF", decor.dark
        bold = is_head or is_hl
        for ci in range(ncols):
            text = row[ci] if ci < len(row) else ""
            add_cell(tr, text, bold, fill_hex, text_color)
    return gf


def _fit_box(img_w, img_h, max_w, max_h):
    if img_w <= 0 or img_h <= 0:
        img_w, img_h = 4, 3
    ratio = float(img_w) / float(img_h)
    w = max_w
    h = int(w / ratio)
    if h > max_h:
        h = max_h
        w = int(h * ratio)
    return max(1, int(w)), max(1, int(h))


# --------------------------------------------------------------------------
# decoration system (academic default look; only on the built-in template)
# --------------------------------------------------------------------------

def _blend(hex1, hex2, t):
    """Blend two RRGGBB colors; t = weight of hex1."""
    a = [int(hex1[i:i + 2], 16) for i in (0, 2, 4)]
    b = [int(hex2[i:i + 2], 16) for i in (0, 2, 4)]
    return "".join("%02X" % int(round(a[i] * t + b[i] * (1 - t))) for i in range(3))


class Decor(object):
    """Single-accent academic design system.

    Full slide furniture (cover band, title tab, divider backgrounds, page
    numbers) is applied only when the deck was built on the generated default
    template; content-level styling (accent bullets, styled tables, figure
    cards, captions) is safe on any template.
    """

    DEFAULT_ACCENT = "1F4E79"

    def __init__(self, theme_colors, enabled):
        accent = (theme_colors or {}).get("accent1") or self.DEFAULT_ACCENT
        accent = accent.lstrip("#").upper()
        if not re.fullmatch(r"[0-9A-F]{6}", accent):
            accent = self.DEFAULT_ACCENT
        self.accent = accent
        self.tint = _blend(accent, "FFFFFF", 0.12)
        self.tint2 = _blend(accent, "FFFFFF", 0.30)
        self.border = _blend(accent, "FFFFFF", 0.45)
        self.dark = "1A1A1A"
        self.gray = "595959"
        self.enabled = bool(enabled)


def _rect_sp(sid, name, box, fill_hex=None, line_hex=None, line_w=9525,
             rounded=False):
    sp = _el("p:sp")
    nv = _sub(sp, "p:nvSpPr")
    _sub(nv, "p:cNvPr", {"id": str(sid), "name": name})
    _sub(nv, "p:cNvSpPr")
    _sub(nv, "p:nvPr")
    sppr = _sub(sp, "p:spPr")
    xfrm = _sub(sppr, "a:xfrm")
    _sub(xfrm, "a:off", {"x": str(int(box[0])), "y": str(int(box[1]))})
    _sub(xfrm, "a:ext", {"cx": str(int(box[2])), "cy": str(int(box[3]))})
    prst = _sub(sppr, "a:prstGeom", {"prst": "roundRect" if rounded else "rect"})
    _sub(prst, "a:avLst")
    if fill_hex:
        fill = _sub(sppr, "a:solidFill")
        _sub(fill, "a:srgbClr", {"val": fill_hex})
    else:
        _sub(sppr, "a:noFill")
    if line_hex:
        ln = _sub(sppr, "a:ln", {"w": str(int(line_w))})
        lfill = _sub(ln, "a:solidFill")
        _sub(lfill, "a:srgbClr", {"val": line_hex})
    tx = _sub(sp, "p:txBody")
    _sub(tx, "a:bodyPr")
    _sub(tx, "a:lstStyle")
    _sub(tx, "a:p")
    return sp


def _notes_xml(notes, lang, latin_font, ea_font):
    root = _el("p:notes")
    csld = _sub(root, "p:cSld")
    tree = _sp_tree_skeleton()
    csld.append(tree)
    tree.append(_ph_sp(2, "Slide Image Placeholder", "sldImg", 1))
    body = _ph_sp(3, "Notes Placeholder", "body", 2, empty_text=False)
    tx = _el("p:txBody")
    _sub(tx, "a:bodyPr")
    _sub(tx, "a:lstStyle")
    slots = (("Transition", notes.get("transition")),
             ("Talking points", notes.get("talking_points")),
             ("Emphasis & conditions", notes.get("emphasis")),
             ("Q&A backup", notes.get("qa_backup")))
    for label, content in slots:
        content = (content or "").strip()
        if not content:
            continue
        p = _el("a:p")
        p.append(_text_run("%s: %s" % (label, content), lang, 1200,
                           latin_font, ea_font))
        tx.append(p)
    if not tx.findall("a:p"):
        tx.append(_el("a:p"))
    body.append(tx)
    tree.append(body)
    _clr_map_ovr(root)
    return root


# --------------------------------------------------------------------------
# package writer
# --------------------------------------------------------------------------

class _PkgOut(object):
    """Copy-on-write zip package: base entries plus new/overridden parts."""

    def __init__(self, base_path):
        self.parts = {}
        self.order = []
        with zipfile.ZipFile(str(base_path)) as zf:
            for item in zf.infolist():
                if item.is_dir():
                    continue
                self.parts[item.filename] = zf.read(item.filename)
                self.order.append(item.filename)

    def put(self, part, data):
        if part not in self.parts:
            self.order.append(part)
        self.parts[part] = data

    def read_xml(self, part):
        data = self.parts.get(part)
        if data is None:
            return None
        try:
            return ET.fromstring(data)
        except Exception:
            return None

    def write(self, out_path):
        Path(str(out_path)).parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(str(out_path), "w", zipfile.ZIP_DEFLATED) as zf:
            for part in self.order:
                zf.writestr(part, self.parts[part])


def _next_part_number(parts, prefix):
    best = 0
    rx = re.compile(re.escape(prefix) + r"(\d+)\.xml$")
    for part in parts:
        m = rx.match(part)
        if m:
            best = max(best, int(m.group(1)))
    return best + 1


def build_from_plan(plan_path, template_spec_path, out_pptx, work_dir,
                    assets_dir=None):
    report = {"schema_version": "1.0", "status": "partial", "engine": "ooxml-stdlib",
              "out_pptx": str(out_pptx), "slide_count": 0, "template_used": None,
              "layouts_used": [], "font_audit": [], "change_records": [],
              "uncertainty": [], "warnings": []}
    unc = report["uncertainty"]

    def note(code, msg, severity="warning"):
        entry = {"code": code, "severity": severity, "message": str(msg)}
        if not any(e.get("code") == code and e.get("message") == entry["message"]
                   for e in unc):
            unc.append(entry)

    def change(kind, target, detail, reason):
        report["change_records"].append(
            {"kind": kind, "target": str(target), "detail": str(detail),
             "reason": str(reason)})

    try:
        with open(str(plan_path), "r", encoding="utf-8-sig") as fh:
            plan = json.load(fh)
    except Exception as exc:
        report["status"] = "failed"
        note("PLAN_UNREADABLE", "cannot read deck plan: %s" % exc, "error")
        return report

    spec = {}
    try:
        with open(str(template_spec_path), "r", encoding="utf-8-sig") as fh:
            spec = json.load(fh)
    except Exception as exc:
        note("TEMPLATE_SPEC_UNREADABLE", "cannot read template_spec: %s" % exc)

    slides = plan.get("slides") or []
    if not isinstance(slides, list) or not slides:
        report["status"] = "failed"
        note("PLAN_EMPTY", "deck plan contains no slides", "error")
        return report

    lang = {"zh": "zh-CN", "cn": "zh-CN", "zh-cn": "zh-CN", "en": "en-US"}.get(
        str(plan.get("language") or "en").lower(), "en-US")
    theme = spec.get("theme") or {}
    latin_font = theme.get("minor_font") or "Calibri"
    ea_font = theme.get("ea_minor") or theme.get("ea_major") or "Noto Sans CJK SC"
    slide_size = (spec.get("slide_size")
                  or {"cx": 12192000, "cy": 6858000, "aspect": "16:9"})
    slide_cx = int(slide_size.get("cx", 12192000))
    slide_cy = int(slide_size.get("cy", 6858000))
    zones = spec.get("footer_keepout_zones") or []
    footer_y = int(zones[0].get("y_start")) if zones else int(slide_cy - 0.5 * EMU)

    # ---- base package -----------------------------------------------------
    tmpl_file = spec.get("file") if spec.get("present") else None
    if tmpl_file and os.path.isfile(str(tmpl_file)):
        base_path = str(tmpl_file)
        report["template_used"] = base_path
    else:
        work = Path(str(work_dir))
        work.mkdir(parents=True, exist_ok=True)
        base_path = str(work / "default_template.pptx")
        summary = make_default_template(base_path)
        report["template_used"] = base_path + " (built-in default)"
        if not spec.get("present"):
            spec = dict(spec)
            spec["slide_size"] = summary["slide_size"]
            spec["layouts"] = summary["layouts"]
            spec["theme"] = summary["theme"]
            latin_font = summary["theme"].get("minor_font") or latin_font
            ea_font = summary["theme"].get("ea_minor") or ea_font
        change("template_fallback", base_path,
               "no usable organizer template; generated default 16:9 template",
               "template missing or unreadable")

    try:
        pkg = _PkgOut(base_path)
    except Exception as exc:
        report["status"] = "failed"
        note("BASE_PACKAGE_UNREADABLE", "cannot read base package: %s" % exc, "error")
        return report

    # decoration: full slide furniture only on the built-in default template;
    # content-level styling (tables, captions, accent bullets) applies always
    default_template_used = not (tmpl_file and os.path.isfile(str(tmpl_file)))
    decor = Decor((spec.get("theme") or {}).get("colors"),
                  enabled=default_template_used)

    ct = ContentTypes.parse(pkg.parts.get("[Content_Types].xml", b""))
    ct.ensure_default("rels", "application/vnd.openxmlformats-package.relationships+xml")
    ct.ensure_default("xml", "application/xml")
    ct.set_override("/ppt/presentation.xml", CT_PRES)
    pres = pkg.read_xml("ppt/presentation.xml")
    if pres is None:
        report["status"] = "failed"
        note("PRESENTATION_PART_MISSING",
             "base package lacks ppt/presentation.xml", "error")
        return report
    pres_rels = Rels.parse(pkg.parts.get("ppt/_rels/presentation.xml.rels", b""))

    spec_layouts = spec.get("layouts") or []
    pkg_layout_parts = sorted(
        (p for p in pkg.parts
         if re.match(r"ppt/slideLayouts/slideLayout\d+\.xml$", p)),
        key=lambda n: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", n)])

    def layout_part_for(slide_plan):
        choice = slide_plan.get("layout")
        rec = spec.get("recommendations") or {}
        idx = None
        if isinstance(choice, bool):
            choice = None
        if isinstance(choice, int) and 0 <= choice < len(spec_layouts):
            idx = choice
        elif isinstance(choice, str):
            for lay in spec_layouts:
                if (lay.get("name") or "").lower() == choice.lower():
                    idx = lay.get("index")
                    break
        if idx is None:
            role = str(slide_plan.get("role") or "").lower()
            if role == "title":
                idx = rec.get("title_layout")
            if idx is None and (slide_plan.get("figure") or slide_plan.get("table")):
                idx = rec.get("figure_layout") or rec.get("two_content_layout") \
                    or rec.get("content_layout")
            if idx is None:
                idx = rec.get("content_layout")
            if idx is None:
                idx = rec.get("blank_layout")
        if idx is None:
            idx = 0
        lay = None
        for cand in spec_layouts:
            if cand.get("index") == idx:
                lay = cand
                break
        if lay is None and spec_layouts:
            lay = spec_layouts[min(idx, len(spec_layouts) - 1)]
        part = lay.get("part") if lay else None
        if part and part in pkg.parts:
            return lay, part
        if pkg_layout_parts:
            pos = spec_layouts.index(lay) if lay in spec_layouts else 0
            return lay, pkg_layout_parts[min(pos, len(pkg_layout_parts) - 1)]
        return lay, None

    # ---- ensure notesMaster ----------------------------------------------
    notes_master_part = "ppt/notesMasters/notesMaster1.xml"
    if notes_master_part not in pkg.parts:
        pkg.put(notes_master_part, _xml_bytes(_notes_master_xml()))
        nm_rels = Rels()
        nm_rels.add("rId1", RT_THEME, "../theme/theme1.xml")
        pkg.put("ppt/notesMasters/_rels/notesMaster1.xml.rels", nm_rels.tobytes())
        ct.set_override("/ppt/notesMasters/notesMaster1.xml", CT_NOTES_MASTER)
        rid = "rId%d" % (pres_rels.max_rid() + 1)
        pres_rels.add(rid, RT_NOTES_MASTER, "notesMasters/notesMaster1.xml")
        nml = pres.find("p:notesMasterIdLst", NS)
        if nml is None:
            nml = _el("p:notesMasterIdLst")
            mlst = pres.find("p:sldMasterIdLst", NS)
            if mlst is not None:
                pres.insert(list(pres).index(mlst) + 1, nml)
            else:
                pres.insert(0, nml)
        e = _sub(nml, "p:notesMasterId")
        e.set(qn("r:id"), rid)
        change("add_notes_master", notes_master_part,
               "base package had no notesMaster; added a minimal one",
               "speaker notes require a notesMaster part")

    sldlst = pres.find("p:sldIdLst", NS)
    if sldlst is None:
        sldlst = _el("p:sldIdLst")
        anchor = pres.find("p:notesMasterIdLst", NS)
        if anchor is None:
            anchor = pres.find("p:sldMasterIdLst", NS)
        if anchor is not None:
            pres.insert(list(pres).index(anchor) + 1, sldlst)
        else:
            pres.insert(0, sldlst)
    existing_sld_ids = [int(e.get("id")) for e in sldlst.findall("p:sldId", NS)
                        if (e.get("id") or "").isdigit()]
    next_sld_id = max([255] + existing_sld_ids) + 1

    adapt = (str(plan.get("mode") or "").lower() == "adapt_starting_deck"
             and spec.get("kind") == "starting_deck")
    existing_slide_parts = []
    if adapt:
        rel_map = {rid: target for rid, _t, target in pres_rels.items}
        for e in sldlst.findall("p:sldId", NS):
            target = rel_map.get(e.get(qn("r:id")))
            if target:
                existing_slide_parts.append(
                    posixpath.normpath(posixpath.join("ppt", target)))

    state = {"slide_num": _next_part_number(pkg.parts, "ppt/slides/slide"),
             "notes_num": _next_part_number(pkg.parts, "ppt/notesSlides/notesSlide"),
             "media_num": 1}
    for part in pkg.parts:
        m = re.match(r"ppt/media/image(\d+)\.", part)
        if m:
            state["media_num"] = max(state["media_num"], int(m.group(1)) + 1)

    def default_body_box():
        return (int(0.5 * EMU), int(1.7 * slide_cy / 7.5),
                int(slide_cx - 1.0 * EMU), int(4.6 * slide_cy / 7.5))

    def content_box(lay):
        if lay:
            for ph in lay.get("placeholders") or []:
                if ph.get("type") in ("body", "obj", "pic", "tbl", "subTitle"):
                    return (int(ph["x"]), int(ph["y"]), int(ph["cx"]), int(ph["cy"]))
        return default_body_box()

    # ---- layout-first grid (decor path) ------------------------------------
    def grid_regions(top_in):
        """Partition the slide into aligned regions BEFORE content is placed.
        Everything downstream reads boxes from this grid, so text, figures,
        tables, captions and page numbers share margins, columns and tops."""
        m = int(0.55 * EMU)
        top = int(top_in * EMU)
        bot = footer_y - int(0.40 * EMU)
        height = max(int(1.0 * EMU), bot - top)
        gutter = int(0.45 * EMU)
        full_w = slide_cx - 2 * m
        col_w = (full_w - gutter) // 2
        return {
            "full": (m, top, full_w, height),
            "left": (m, top, col_w, height),
            "right": (m + col_w + gutter, top, col_w, height),
            "text_top": (m, top, full_w, int(height * 0.40)),
            "table_bot": (m, top + int(height * 0.40) + int(0.14 * EMU), full_w,
                          int(height * 0.60) - int(0.14 * EMU)),
            "left_top": (m, top, col_w, int(height * 0.55)),
            "left_bot": (m, top + int(height * 0.55) + int(0.14 * EMU), col_w,
                         int(height * 0.45) - int(0.14 * EMU)),
        }

    def region_capacity(box):
        """Conservative character budget for a region at 16pt body text."""
        w_in = box[2] / float(EMU)
        h_in = box[3] / float(EMU)
        cpl = max(8.0, w_in / 0.118)
        lines = max(1.0, h_in / 0.34)
        return int(cpl * lines * 0.85)

    ids = _Ids(100)
    built = 0
    used_layout_names = []
    section_count = [0]

    def build_slide_root():
        root = _el("p:sld")
        csld = _sub(root, "p:cSld")
        tree = _sp_tree_skeleton()
        csld.append(tree)
        _clr_map_ovr(root)
        return root, tree

    def emit_slide(root, lay, lay_part, notes, images):
        """images: list of (rid, media_part). Returns new slide part name."""
        n = state["slide_num"]
        nn = state["notes_num"]
        state["slide_num"] += 1
        state["notes_num"] += 1
        slide_part = "ppt/slides/slide%d.xml" % n
        notes_part = "ppt/notesSlides/notesSlide%d.xml" % nn
        pkg.put(slide_part, _xml_bytes(root))
        pkg.put(notes_part, _xml_bytes(_notes_xml(notes, lang, latin_font, ea_font)))
        nrels = Rels()
        nrels.add("rId1", RT_SLIDE, "../slides/slide%d.xml" % n)
        nrels.add("rId2", RT_NOTES_MASTER, "../notesMasters/notesMaster1.xml")
        pkg.put("ppt/notesSlides/_rels/notesSlide%d.xml.rels" % nn, nrels.tobytes())
        srels = Rels()
        rel_id = 1
        if lay_part:
            target = posixpath.relpath(lay_part, "ppt/slides")
            srels.add("rId%d" % rel_id, RT_LAYOUT, target)
            rel_id += 1
        srels.add("rId%d" % rel_id, RT_NOTES, "../notesSlides/notesSlide%d.xml" % nn)
        rel_id += 1
        for rid_img, media_part in images:
            srels.add(rid_img, RT_IMAGE, "../media/" + posixpath.basename(media_part))
        pkg.put("ppt/slides/_rels/slide%d.xml.rels" % n, srels.tobytes())
        ct.set_override("/ppt/slides/slide%d.xml" % n, CT_SLIDE)
        ct.set_override("/ppt/notesSlides/notesSlide%d.xml" % nn, CT_NOTES)
        rid = "rId%d" % (pres_rels.max_rid() + 1)
        pres_rels.add(rid, RT_SLIDE, "slides/slide%d.xml" % n)
        e = _el("p:sldId", {"id": str(next_sld_id_holder[0])})
        e.set(qn("r:id"), rid)
        sldlst.append(e)
        next_sld_id_holder[0] += 1
        if lay and lay.get("name") and lay["name"] not in used_layout_names:
            used_layout_names.append(lay["name"])
        return slide_part

    def write_adapt_notes(slide_part, notes):
        if not isinstance(notes, dict) or not any(str(v or "").strip() for v in notes.values()):
            return
        rels_name = "ppt/slides/_rels/" + posixpath.basename(slide_part) + ".rels"
        srels = Rels.parse(pkg.parts.get(rels_name, b""))
        notes_part = None
        for _rid, rtype, target in srels.items:
            if rtype == RT_NOTES:
                notes_part = posixpath.normpath(posixpath.join("ppt/slides", target))
                break
        if notes_part and notes_part in pkg.parts:
            notes_root = pkg.read_xml(notes_part)
            body = None
            if notes_root is not None:
                for sp in notes_root.iter(qn("p:sp")):
                    ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
                    if ph is not None and (ph.get("type") or "body") == "body":
                        body = sp
                        break
            paragraphs = [(str(notes.get(key) or ""), 0, False)
                          for key in ("transition", "talking_points", "emphasis", "qa_backup")
                          if str(notes.get(key) or "").strip()]
            if body is not None:
                _replace_body_text_preserve(body, paragraphs, lang, 1200, latin_font, ea_font)
                pkg.put(notes_part, _xml_bytes(notes_root))
            else:
                pkg.put(notes_part, _xml_bytes(_notes_xml(notes, lang, latin_font, ea_font)))
        else:
            number = state["notes_num"]
            state["notes_num"] += 1
            notes_part = "ppt/notesSlides/notesSlide%d.xml" % number
            pkg.put(notes_part, _xml_bytes(_notes_xml(notes, lang, latin_font, ea_font)))
            nrels = Rels()
            nrels.add("rId1", RT_SLIDE, posixpath.relpath(slide_part, "ppt/notesSlides"))
            nrels.add("rId2", RT_NOTES_MASTER, "../notesMasters/notesMaster1.xml")
            pkg.put("ppt/notesSlides/_rels/notesSlide%d.xml.rels" % number, nrels.tobytes())
            srels.add("rId%d" % (srels.max_rid() + 1), RT_NOTES,
                      "../notesSlides/notesSlide%d.xml" % number)
            ct.set_override("/" + notes_part, CT_NOTES)
        pkg.put(rels_name, srels.tobytes())
        change("edit_notes", slide_part, "four-slot speaker notes updated", "adapt_starting_deck")

    next_sld_id_holder = [next_sld_id]

    def add_picture(plan_slide, tree, images, lay, region=None):
        fig = plan_slide.get("figure") or {}
        asset = fig.get("asset_path")
        if not asset:
            return None
        apath = Path(str(asset))
        if not apath.is_file():
            note("FIGURE_ASSET_MISSING", "figure asset not found: %s" % asset)
            return None
        try:
            data = apath.read_bytes()
        except OSError as exc:
            note("FIGURE_ASSET_UNREADABLE", "%s" % exc)
            return None
        ext = apath.suffix.lower()
        if ext not in _IMG_CT:
            ext = ".png"
        ct.ensure_default(ext.lstrip("."), _IMG_CT[ext])
        if ext == ".jpg":
            ct.ensure_default("jpeg", _IMG_CT[".jpeg"])
        mnum = state["media_num"]
        state["media_num"] += 1
        media_part = "ppt/media/image%d%s" % (mnum, ext)
        pkg.put(media_part, data)
        rid_img = "rIdImg%d" % mnum
        images.append((rid_img, media_part))
        size = image_size(apath) or (4, 3)
        if region is not None:
            # grid path: figure occupies its region, top-aligned, caption below
            cap_h = int(0.62 * EMU)
            fw, fh = _fit_box(size[0], size[1], region[2],
                              max(int(0.9 * EMU), region[3] - cap_h))
            fx = region[0] + max(0, (region[2] - fw) // 2)
            fy = region[1]
        else:
            bx, by, bcx, bcy = content_box(lay)
            max_h = min(int(float(fig.get("max_height_in") or 3.2) * EMU),
                        footer_y - by - int(0.3 * EMU))
            max_h = max(int(1.0 * EMU), max_h)
            if plan_slide.get("bullets"):
                fx = bx + int(bcx * 0.52)
                fw, fh = _fit_box(size[0], size[1], int(bcx * 0.46), max_h)
                fy = by + max(0, (bcy - fh) // 2)
            else:
                fw, fh = _fit_box(size[0], size[1], bcx, max_h)
                fx = bx + max(0, (bcx - fw) // 2)
                fy = by + max(0, (bcy - fh) // 3)
        if fy + fh > footer_y:
            fh = max(int(0.8 * EMU), footer_y - fy - int(0.1 * EMU))
            fw = int(fh * (float(size[0]) / float(size[1])))
            report["warnings"].append(
                "figure on slide %s compressed above footer keepout"
                % plan_slide.get("slide_number"))
        # figure card: light border frame behind the image
        tree.append(_rect_sp(ids.next(), "Figure card",
                             (fx - int(0.06 * EMU), fy - int(0.06 * EMU),
                              fw + int(0.12 * EMU), fh + int(0.12 * EMU)),
                             fill_hex="FFFFFF", line_hex=decor.border))
        tree.append(_pic_sp(ids.next(), "Figure", rid_img, (fx, fy, fw, fh)))
        caption = (fig.get("caption") or "").strip()
        ref = (fig.get("paper_ref") or "").strip()
        if caption or ref:
            cap_paras = []
            if ref:
                cap_paras.append((ref, 0, False,
                                  {"bold": True, "color": decor.accent}))
            if caption:
                cap_paras.append((caption, 0, False, {"color": decor.gray}))
            cap_x = region[0] if region is not None else fx
            cap_w = region[2] if region is not None else fw
            cap_box = (cap_x,
                       min(fy + fh + int(0.10 * EMU), footer_y - int(0.5 * EMU)),
                       cap_w, int(0.5 * EMU))
            tree.append(_textbox_sp(ids.next(), "Figure caption", cap_box,
                                    cap_paras, lang, 1100, latin_font, ea_font))
        return media_part

    def add_table(plan_slide, tree, lay, region=None):
        tbl = plan_slide.get("table") or {}
        headers = tbl.get("headers") or []
        rows = [list(r) for r in (tbl.get("rows") or [])]
        if not headers and not rows:
            return
        truncated = False
        if len(rows) > 12:
            rows = rows[:12]
            truncated = True
            report["warnings"].append(
                "table on slide %s truncated to 12 rows; remainder belongs in notes"
                % plan_slide.get("slide_number"))
        if region is not None:
            bx, ty, bcx, region_h = region
            nrows = (1 if headers else 0) + len(rows)
            th = min(region_h, int(nrows * 0.42 * EMU))
        else:
            bx, by, bcx, bcy = content_box(lay)
            nrows = (1 if headers else 0) + len(rows)
            th = min(bcy, int(nrows * 0.42 * EMU))
            ty = by if not plan_slide.get("bullets") else by + int(bcy * 0.45)
        if ty + th > footer_y:
            th = max(int(0.5 * EMU), footer_y - ty - int(0.1 * EMU))
        tree.append(_table_frame(ids.next(), "Table", (bx, ty, bcx, th),
                                 headers, rows, lang, latin_font, ea_font,
                                 highlight_row=tbl.get("highlight_row"),
                                 decor=decor))
        note_text = (tbl.get("note") or "").strip()
        tail = " (truncated; full table in speaker notes)" if truncated else ""
        if note_text or tail:
            tree.append(_textbox_sp(
                ids.next(), "Table note",
                (bx, ty + th + int(0.04 * EMU), bcx, int(0.28 * EMU)),
                [(note_text + tail, 0, False, {"italic": True,
                                               "color": decor.gray})],
                lang, 1100, latin_font, ea_font))

    # ---- adapt mode: surgical edits on existing slides ---------------------
    adapt_failed = False
    if adapt:
        edited = set()
        for sp_plan in slides:
            if not isinstance(sp_plan, dict):
                continue
            target = sp_plan.get("target_slide_index")
            if target is None:
                continue
            if isinstance(target, bool) or not isinstance(target, int):
                note("ADAPT_TARGET_MISSING", "target_slide_index must be an integer: %r" % target)
                adapt_failed = True
                continue
            ti = target
            if ti < 0 or ti >= len(existing_slide_parts):
                note("ADAPT_TARGET_MISSING",
                     "target_slide_index %s out of range (%d existing)" % (ti, len(existing_slide_parts)))
                adapt_failed = True
                continue
            if ti in edited:
                note("ADAPT_TARGET_DUPLICATE", "target_slide_index %d edited more than once" % ti)
                adapt_failed = True
                continue
            part = existing_slide_parts[ti]
            root = pkg.read_xml(part)
            if root is None:
                note("ADAPT_TARGET_UNREADABLE", "cannot parse %s" % part)
                adapt_failed = True
                continue
            for id_node in root.iter(qn("p:cNvPr")):
                try:
                    ids.n = max(ids.n, int(id_node.get("id") or 0))
                except ValueError:
                    pass
            body_shape = None
            for sp in root.iter(qn("p:sp")):
                ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
                if ph is None:
                    continue
                ptype = ph.get("type") or "body"
                if ptype in ("title", "ctrTitle") and sp_plan.get("headline"):
                    _replace_first_text(sp, str(sp_plan["headline"]), lang, latin_font, ea_font)
                    change("edit_title", "slide:%d" % ti, "title text replaced", "adapt_starting_deck")
                elif ptype in ("body", "obj") and "bullets" in sp_plan:
                    paras = []
                    for b in sp_plan.get("bullets") or []:
                        if isinstance(b, str):
                            paras.append((b, 0, True))
                        elif isinstance(b, dict):
                            paras.append((str(b.get("text", "")), int(b.get("level", 0) or 0), True))
                    _replace_body_text_preserve(sp, paras, lang, 1400, latin_font, ea_font)
                    body_shape = sp
                    change("edit_body", "slide:%d" % ti,
                           "%d bullets replaced with inherited styling" % len(paras), "adapt_starting_deck")
            tree = root.find("p:cSld/p:spTree", NS)
            images = []
            if tree is not None and isinstance(sp_plan.get("figure"), dict):
                if body_shape is not None and sp_plan.get("bullets"):
                    bx, by, bcx, bcy = content_box(None)
                    _set_shape_box(body_shape, (bx, by, int(bcx * 0.50), bcy))
                add_picture(sp_plan, tree, images, None)
                change("edit_figure", "slide:%d" % ti, "canonical paper figure inserted", "adapt_starting_deck")
            if tree is not None and isinstance(sp_plan.get("table"), dict):
                add_table(sp_plan, tree, None)
                change("edit_table", "slide:%d" % ti, "native table inserted", "adapt_starting_deck")
            if images:
                rels_name = "ppt/slides/_rels/" + posixpath.basename(part) + ".rels"
                srels = Rels.parse(pkg.parts.get(rels_name, b""))
                for rid_img, media_part in images:
                    srels.add(rid_img, RT_IMAGE, "../media/" + posixpath.basename(media_part))
                pkg.put(rels_name, srels.tobytes())
            write_adapt_notes(part, sp_plan.get("notes") or {})
            pkg.put(part, _xml_bytes(root))
            edited.add(ti)
        change("adapt_keep", "starting_deck",
               "kept %d existing slides; edited %d" % (len(existing_slide_parts), len(edited)),
               "adapt_starting_deck preserves untouched slides")

    # ---- build new slides --------------------------------------------------
    for sp_plan in slides:
        if not isinstance(sp_plan, dict):
            continue
        if adapt and sp_plan.get("target_slide_index") is not None:
            continue
        try:
            lay, lay_part = layout_part_for(sp_plan)
            root, tree = build_slide_root()
            role = str(sp_plan.get("role") or "").lower()
            headline = str(sp_plan.get("headline") or "").strip()
            slide_index = sp_plan.get("slide_number") or (built + 1)
            slide_top_in = 1.30  # grid top; tab branch recomputes below
            if decor.enabled and role in ("title", "closing", "thanks"):
                # cover / closing: full-width accent band
                tree.append(_rect_sp(ids.next(), "Cover band",
                                     (0, 0, slide_cx, int(3.0 * EMU)),
                                     fill_hex=decor.accent))
                kicker = str(plan.get("deck_title") or "").strip()
                if kicker:
                    tree.append(_textbox_sp(
                        ids.next(), "Kicker",
                        (int(0.9 * EMU), int(0.62 * EMU),
                         slide_cx - int(1.8 * EMU), int(0.42 * EMU)),
                        [(kicker, 0, False,
                          {"color": _blend(decor.accent, "FFFFFF", 0.55)})],
                        lang, 1300, latin_font, ea_font))
                if headline:
                    hsz = 3000
                    if len(headline) > 72:
                        hsz = 2600
                    if len(headline) > 95:
                        hsz = 2200
                    tree.append(_textbox_sp(
                        ids.next(), "Cover headline",
                        (int(0.9 * EMU), int(1.18 * EMU),
                         slide_cx - int(1.8 * EMU), int(1.6 * EMU)),
                        [(headline, 0, False, {"bold": True, "color": "FFFFFF"})],
                        lang, hsz, latin_font, ea_font))
                sub = " · ".join(
                    x for x in (str(plan.get("audience") or "").strip(),
                                ("%g min talk" % plan["duration_minutes"])
                                if plan.get("duration_minutes") else "") if x)
                tree.append(_rect_sp(ids.next(), "Cover rule",
                                     (int(0.9 * EMU), int(3.24 * EMU),
                                      int(1.6 * EMU), int(0.03 * EMU)),
                                     fill_hex=decor.accent))
                if sub:
                    tree.append(_textbox_sp(
                        ids.next(), "Cover sub",
                        (int(0.9 * EMU), int(3.4 * EMU),
                         slide_cx - int(1.8 * EMU), int(0.45 * EMU)),
                        [(sub, 0, False, {"color": decor.gray})],
                        lang, 1400, latin_font, ea_font))
            elif decor.enabled and role == "section":
                # divider: full accent background, large number, white title
                tree.append(_rect_sp(ids.next(), "Divider bg",
                                     (0, 0, slide_cx, slide_cy),
                                     fill_hex=decor.accent))
                section_count[0] += 1
                sec_no = sp_plan.get("section_no") or section_count[0]
                tree.append(_textbox_sp(
                    ids.next(), "Section number",
                    (int(0.9 * EMU), int(1.9 * EMU), int(4.0 * EMU),
                     int(1.5 * EMU)),
                    [("%02d" % int(sec_no), 0, False,
                      {"bold": True, "color": _blend(decor.accent, "FFFFFF", 0.45)})],
                    lang, 6600, latin_font, ea_font))
                if headline:
                    tree.append(_textbox_sp(
                        ids.next(), "Section title",
                        (int(0.95 * EMU), int(3.35 * EMU),
                         slide_cx - int(1.9 * EMU), int(1.2 * EMU)),
                        [(headline, 0, False, {"bold": True, "color": "FFFFFF"})],
                        lang, 3200, latin_font, ea_font))
            elif decor.enabled and headline:
                # content slide: accent title tab (1-2 lines) + rule + page number
                cjk_n = len(CJK_RE.findall(headline))
                est_in = 0.155 * (len(headline) - cjk_n) + 0.30 * cjk_n
                two_line = est_in > 9.4
                tab_h = 1.10 if two_line else 0.62
                tsz = 1700 if two_line else 1900
                text_w_in = 10.3 if two_line else max(1.5, est_in + 0.30)
                tab_w = int((0.18 + text_w_in + 0.25) * EMU)
                tab_w = max(int(2.2 * EMU), min(tab_w, slide_cx - int(0.9 * EMU)))
                tree.append(_rect_sp(ids.next(), "Title tab",
                                     (int(0.55 * EMU), int(0.30 * EMU), tab_w,
                                      int(tab_h * EMU)),
                                     fill_hex=decor.accent, rounded=True))
                tree.append(_textbox_sp(
                    ids.next(), "Tab title",
                    (int(0.73 * EMU), int(0.30 * EMU) + int(0.07 * EMU),
                     int(text_w_in * EMU), int((tab_h - 0.14) * EMU)),
                    [(headline, 0, False, {"bold": True, "color": "FFFFFF"})],
                    lang, tsz, latin_font, ea_font))
                tree.append(_rect_sp(ids.next(), "Title rule",
                                     (int(0.55 * EMU),
                                      int((0.30 + tab_h + 0.12) * EMU),
                                      slide_cx - int(1.1 * EMU), int(0.022 * EMU)),
                                     fill_hex=decor.tint2))
                slide_top_in = tab_h + 0.60  # rule bottom + gap
            if decor.enabled and role not in ("title", "closing", "thanks",
                                              "section"):
                tree.append(_textbox_sp(
                    ids.next(), "Page number",
                    (slide_cx - int(1.40 * EMU), footer_y - int(0.30 * EMU),
                     int(0.85 * EMU), int(0.26 * EMU)),
                    [("%s / %s" % (slide_index, len(slides)), 0, False,
                      {"color": decor.gray, "align": "r"})],
                    lang, 1050, latin_font, ea_font))
            if headline and not decor.enabled:
                title_type = "ctrTitle" if role == "title" else "title"
                tcap = 80
                for ph in (lay.get("placeholders") or []) if lay else []:
                    if ph.get("type") in ("title", "ctrTitle"):
                        tcap = int(ph.get("estimated_max_chars") or tcap)
                        break
                tsz = 2800
                if len(headline) > tcap * 1.2:
                    tsz = 2400
                if len(headline) > tcap * 1.8:
                    tsz = 2000
                if len(headline) > tcap * 2.4:
                    tsz = 1800
                if tsz < 2800:
                    report["warnings"].append(
                        "headline on slide %s reduced to %dpt"
                        % (sp_plan.get("slide_number"), tsz // 100))
                sp_title = _ph_sp(ids.next(), "Title", title_type, 0,
                                  empty_text=False)
                _fill_text_ph(sp_title, [(headline, 0, False)], lang, tsz,
                              latin_font, ea_font)
                tree.append(sp_title)
            paras = []
            for b in (sp_plan.get("bullets") or []):
                if isinstance(b, str):
                    paras.append((b, 0, True))
                elif isinstance(b, dict):
                    paras.append((str(b.get("text", "")),
                                  int(b.get("level", 0) or 0), True))
            has_fig = bool(sp_plan.get("figure")
                           and (sp_plan.get("figure") or {}).get("asset_path"))
            has_tbl = bool(sp_plan.get("table"))
            regs = grid_regions(slide_top_in) if (
                decor.enabled and role not in ("title", "closing", "thanks",
                                               "section")) else None
            if paras:
                if regs is not None:
                    # grid path: the region decides the box and the budget
                    if has_fig and has_tbl:
                        bbox = regs["left_top"]
                    elif has_fig:
                        bbox = regs["left"]
                    elif has_tbl:
                        bbox = regs["text_top"]
                    else:
                        bbox = regs["full"]
                    cap = region_capacity(bbox)
                    bsz_base = 1600
                else:
                    cap = 400
                    for ph in (lay.get("placeholders") or []) if lay else []:
                        if ph.get("type") in ("body", "obj"):
                            cap = int(ph.get("estimated_max_chars") or cap)
                            break
                    bsz_base = 1800
                    bbox = None
                total_chars = sum(len(p[0]) for p in paras)
                eff_cap = cap
                if regs is None:
                    if has_fig:
                        eff_cap = int(cap * 0.5)
                    if has_tbl:
                        eff_cap = int(cap * 0.45)
                bsz = bsz_base
                for limit, size in ((eff_cap, bsz_base),
                                    (int(eff_cap * 1.3), 1400),
                                    (int(eff_cap * 1.7), 1200),
                                    (int(eff_cap * 2.2), 1100)):
                    if total_chars <= limit:
                        bsz = size
                        break
                else:
                    bsz = 1100
                if bsz < bsz_base:
                    report["warnings"].append(
                        "body on slide %s reduced to %dpt (%d chars > capacity %d)"
                        % (sp_plan.get("slide_number"), bsz // 100,
                           total_chars, eff_cap))
                if regs is None:
                    # template path: reserve space for siblings explicitly
                    cbx, cby, cbcx, cbcy = content_box(lay)
                    if has_fig and has_tbl:
                        bbox = (cbx, cby, int(cbcx * 0.50), int(cbcy * 0.55))
                    elif has_fig:
                        bbox = (cbx, cby, int(cbcx * 0.50), cbcy)
                    elif has_tbl:
                        bbox = (cbx, cby, cbcx, int(cbcy * 0.42))
                body_color, body_bullet_color = None, decor.accent
                if decor.enabled and role in ("title", "closing", "thanks"):
                    bbox = (int(0.9 * EMU), int(3.85 * EMU),
                            slide_cx - int(1.8 * EMU),
                            max(int(0.7 * EMU), footer_y - int(4.0 * EMU)))
                elif decor.enabled and role == "section":
                    bbox = (int(0.95 * EMU), int(4.55 * EMU),
                            slide_cx - int(1.9 * EMU),
                            max(int(0.6 * EMU), footer_y - int(4.7 * EMU)))
                    body_color = "FFFFFF"
                    body_bullet_color = _blend(decor.accent, "FFFFFF", 0.6)
                numbered = role in ("conclusion", "toc") and not (has_fig or has_tbl)
                body_sp = _ph_sp(ids.next(), "Content", "body", 1, box=bbox,
                                 empty_text=False)
                if numbered:
                    _fill_numbered_ph(body_sp, paras, lang, bsz, latin_font,
                                      ea_font, decor)
                else:
                    _fill_text_ph(body_sp, paras, lang, bsz, latin_font, ea_font,
                                  bullet_color=body_bullet_color,
                                  color=body_color)
                tree.append(body_sp)
            images = []
            if has_fig:
                add_picture(sp_plan, tree, images, lay,
                            region=regs["right"] if regs is not None else None)
            if has_tbl:
                tbl_region = None
                if regs is not None:
                    tbl_region = regs["left_bot"] if has_fig else regs["table_bot"]
                add_table(sp_plan, tree, lay, region=tbl_region)
            emit_slide(root, lay, lay_part, sp_plan.get("notes") or {}, images)
            built += 1
        except Exception as exc:  # one bad slide must not kill the run
            note("SLIDE_BUILD_ERROR",
                 "slide %s failed: %s: %s"
                 % (sp_plan.get("slide_number"), type(exc).__name__, exc))
            continue

    pkg.put("[Content_Types].xml", ct.tobytes())
    pkg.put("ppt/presentation.xml", _xml_bytes(pres))
    pkg.put("ppt/_rels/presentation.xml.rels", pres_rels.tobytes())

    try:
        pkg.write(out_pptx)
    except Exception as exc:
        report["status"] = "failed"
        note("PACKAGE_WRITE_FAILED", "%s" % exc, "error")
        return report

    report["slide_count"] = built + (len(existing_slide_parts) if adapt else 0)
    report["layouts_used"] = used_layout_names
    report["font_audit"].append({
        "requested": latin_font, "available": None,
        "note": "template font names preserved; renderer-side substitution "
                "(e.g. Calibri->Carlito) is expected under LibreOffice"})
    if ea_font:
        report["font_audit"].append({
            "requested": ea_font, "available": None,
            "note": "a:ea set on CJK runs"})
    expected_new = len([s for s in slides if isinstance(s, dict)
                        and not (adapt and s.get("target_slide_index") is not None)])
    if adapt_failed:
        report["status"] = "partial"
    elif built == 0 and expected_new > 0:
        report["status"] = "failed"
        note("NO_SLIDES_BUILT", "no slide could be generated", "error")
    elif built < expected_new:
        report["status"] = "partial"
        note("SLIDES_SKIPPED", "%d of %d planned new slides failed"
             % (expected_new - built, expected_new), "warning")
    else:
        report["status"] = "completed"
    change("build_deck", out_pptx,
           "built %d new slides%s" % (built, " (adapt mode)" if adapt else ""),
           "deck_plan.json")
    return report


def _replace_first_text(sp, new_text, lang, latin_font, ea_font):
    """Replace a placeholder shape's visible text, preserving the first run's
    properties (used by adapt-mode edits)."""
    tx = sp.find("p:txBody", NS)
    if tx is None:
        return
    paras = tx.findall("a:p", NS)
    if not paras:
        p = _sub(tx, "a:p")
        p.append(_text_run(new_text, lang, None, latin_font, ea_font))
        return
    first = paras[0]
    runs = first.findall("a:r", NS)
    if runs:
        keep = runs[0]
        for r in runs[1:]:
            first.remove(r)
        t = keep.find("a:t", NS)
        if t is None:
            _sub(keep, "a:t", new_text)
        else:
            t.text = new_text
        _ensure_run_font(keep, lang, ea_font)
    else:
        first.append(_text_run(new_text, lang, None, latin_font, ea_font))
    for extra in paras[1:]:
        tx.remove(extra)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="stdlib OOXML deck builder")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--template-spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work-dir", default="/app/work")
    ap.add_argument("--assets-dir", default=None)
    ap.add_argument("--report", default=None)
    args = ap.parse_args()
    rep = build_from_plan(args.plan, args.template_spec, args.out,
                          args.work_dir, args.assets_dir)
    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(
            json.dumps(rep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": rep["status"], "slide_count": rep["slide_count"],
                      "engine": rep["engine"]}, ensure_ascii=False))
    raise SystemExit(0 if rep["status"] in ("completed", "partial") else 1)

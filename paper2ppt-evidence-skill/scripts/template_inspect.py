#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""template_inspect.py -- Stage 2b: inspect a .pptx/.potx template or starting
deck using only the Python standard library (zipfile + xml.etree.ElementTree).

Produces template_spec.json per INTERFACES.md. Never raises on a broken or
missing file: emits present=false plus an uncertainty record and exits 0.
"""
from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import common  # type: ignore
except Exception:  # pragma: no cover - standalone fallback
    common = None

EMU = 914400
NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
}
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


# --------------------------------------------------------------------------
# small local fallbacks (used only when common.py is unavailable)
# --------------------------------------------------------------------------

def _write_json(path, obj):
    if common is not None:
        return common.write_json(path, obj)
    p = Path(str(path))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _add_unc(lst, code, message, severity="warning", scope=None):
    if common is not None:
        return common.add_uncertainty(lst, code, message, severity=severity, scope=scope)
    entry = {"code": str(code), "severity": str(severity), "message": str(message)}
    if scope is not None:
        entry["scope"] = str(scope)
    if not any(isinstance(e, dict) and e.get("code") == entry["code"]
               and e.get("message") == entry["message"] for e in lst):
        lst.append(entry)
    return entry


def _capacity(cx, cy, is_title=False):
    if common is not None:
        return common.estimate_text_capacity(cx, cy, is_title=is_title)
    try:
        cx = max(0.0, float(cx))
        cy = max(0.0, float(cy))
    except (TypeError, ValueError):
        return 20
    if is_title:
        return max(20, int(round((cx / EMU) * 14)))
    return max(20, int(round((cx / EMU) * (cy / EMU) * 14)))


# --------------------------------------------------------------------------
# OOXML helpers
# --------------------------------------------------------------------------

def _qn(tag):
    prefix, local = tag.split(":", 1)
    return "{%s}%s" % (NS[prefix], local)


def _parse_xml(data):
    """Parse bytes -> ElementTree root or None (never raises)."""
    try:
        return ET.fromstring(data)
    except Exception:
        return None


def _rels_for(zf, part):
    """Return {rId: target_part_path} for the rels of a package part."""
    folder = posixpath.dirname(part)
    base = posixpath.basename(part)
    rels_part = posixpath.join(folder, "_rels", base + ".rels")
    out = {}
    try:
        raw = zf.read(rels_part)
    except KeyError:
        return out
    root = _parse_xml(raw)
    if root is None:
        return out
    for rel in root.iter("{%s}Relationship" % REL_NS):
        rid = rel.get("Id")
        target = rel.get("Target") or ""
        mode = rel.get("TargetMode") or ""
        if not rid or mode.lower() == "external":
            continue
        if target.startswith("/"):
            resolved = target.lstrip("/")
        else:
            resolved = posixpath.normpath(posixpath.join(folder, target))
        out[rid] = resolved
    return out


def _xfrm(sp):
    """Extract (x, y, cx, cy) ints from a shape's spPr/a:xfrm, else None."""
    sppr = sp.find("p:spPr", NS)
    if sppr is None:
        return None
    xfrm = sppr.find("a:xfrm", NS)
    if xfrm is None:
        return None
    off = xfrm.find("a:off", NS)
    ext = xfrm.find("a:ext", NS)
    if off is None or ext is None:
        return None
    try:
        return (int(off.get("x", "0")), int(off.get("y", "0")),
                int(ext.get("cx", "0")), int(ext.get("cy", "0")))
    except (TypeError, ValueError):
        return None


def _placeholder_info(sp):
    """Return (ph_type, idx) for a shape, honoring nvPr/p:ph defaults."""
    nv = sp.find("p:nvSpPr/p:nvPr", NS)
    if nv is None:
        return None
    ph = nv.find("p:ph", NS)
    if ph is None:
        return None
    ptype = ph.get("type") or "body"
    try:
        idx = int(ph.get("idx")) if ph.get("idx") is not None else 0
    except (TypeError, ValueError):
        idx = 0
    return ptype, idx


def _shape_text(sp):
    texts = [t.text or "" for t in sp.iter(_qn("a:t"))]
    return "".join(texts).strip()


def _scaled_default(ptype, slide_cx, slide_cy):
    """Type-based default geometry (inches on a 10x7.5in reference canvas,
    scaled to the actual slide size)."""
    ref = {
        "title": (0.5, 0.3, 9.0, 1.2),
        "ctrTitle": (0.5, 1.8, 9.0, 1.5),
        "subTitle": (0.5, 3.4, 9.0, 1.4),
        "body": (0.5, 1.7, 9.0, 4.8),
        "pic": (0.5, 1.7, 9.0, 4.8),
        "tbl": (0.5, 1.7, 9.0, 4.8),
        "ftr": (0.5, 7.05, 6.0, 0.35),
        "dt": (0.5, 7.05, 2.5, 0.35),
        "sldNum": (7.5, 7.05, 2.0, 0.35),
    }
    box = ref.get(ptype, ref["body"])
    sx = slide_cx / (10.0 * EMU)
    sy = slide_cy / (7.5 * EMU)
    return (int(box[0] * EMU * sx), int(box[1] * EMU * sy),
            int(box[2] * EMU * sx), int(box[3] * EMU * sy))


TITLE_TYPES = {"title", "ctrTitle", "subTitle"}
FOOTER_TYPES = {"ftr", "dt", "sldNum", "hdr"}


# --------------------------------------------------------------------------
# package model
# --------------------------------------------------------------------------

class Pkg(object):
    def __init__(self, path):
        self.path = str(path)
        self.zf = zipfile.ZipFile(self.path)
        self.names = set(self.zf.namelist())
        self._xml_cache = {}

    def read_xml(self, part):
        if part in self._xml_cache:
            return self._xml_cache[part]
        root = None
        try:
            root = _parse_xml(self.zf.read(part))
        except KeyError:
            root = None
        self._xml_cache[part] = root
        return root

    def close(self):
        try:
            self.zf.close()
        except Exception:
            pass


def _theme_info(pkg):
    theme = {"major_font": None, "minor_font": None, "ea_major": None,
             "ea_minor": None, "colors": {}}
    parts = sorted(n for n in pkg.names if re.match(r"ppt/theme/theme\d+\.xml$", n))
    if not parts:
        return theme
    root = pkg.read_xml(parts[0])
    if root is None:
        return theme
    scheme = root.find(".//a:themeElements/a:fontScheme", NS)
    if scheme is not None:
        for tag, key in (("a:majorFont", "major"), ("a:minorFont", "minor")):
            node = scheme.find(tag, NS)
            if node is None:
                continue
            latin = node.find("a:latin", NS)
            ea = node.find("a:ea", NS)
            if latin is not None and latin.get("typeface"):
                theme["%s_font" % key] = latin.get("typeface")
            if ea is not None and ea.get("typeface"):
                theme["ea_%s" % key] = ea.get("typeface")
    clr = root.find(".//a:themeElements/a:clrScheme", NS)
    if clr is not None:
        for child in list(clr):
            name = child.tag.split("}", 1)[-1]
            srgb = child.find("a:srgbClr", NS)
            sysc = child.find("a:sysClr", NS)
            if srgb is not None and srgb.get("val"):
                theme["colors"][name] = srgb.get("val")
            elif sysc is not None and sysc.get("lastClr"):
                theme["colors"][name] = sysc.get("lastClr")
    return theme


def _layout_placeholders(pkg, layout_part, master_phs, slide_cx, slide_cy):
    """Placeholder inventory of one layout with geometry resolution chain."""
    root = pkg.read_xml(layout_part)
    out = []
    if root is None:
        return out
    for sp in root.iter(_qn("p:sp")):
        info = _placeholder_info(sp)
        if info is None:
            continue
        ptype, idx = info
        box = _xfrm(sp)
        resolved = "explicit"
        if box is None:
            mbox = master_phs.get((idx, ptype)) or master_phs.get((0, ptype))
            if mbox is not None:
                box = mbox
                resolved = "master"
        if box is None:
            box = _scaled_default(ptype, slide_cx, slide_cy)
            resolved = "default"
        if resolved == "explicit":
            resolved = "layout"
        x, y, cx, cy = box
        out.append({
            "idx": idx,
            "type": ptype,
            "x": x, "y": y, "cx": cx, "cy": cy,
            "resolved": resolved,
            "estimated_max_chars": _capacity(cx, cy, is_title=ptype in TITLE_TYPES),
        })
    return out


def _master_placeholders(pkg, master_part):
    root = pkg.read_xml(master_part)
    out = {}
    if root is None:
        return out
    for sp in root.iter(_qn("p:sp")):
        info = _placeholder_info(sp)
        if info is None:
            continue
        box = _xfrm(sp)
        if box is not None:
            out[info] = box
    return out


def _notes_content(pkg, slide_part):
    rels = _rels_for(pkg.zf, slide_part)
    for target in rels.values():
        if "notesSlide" in target:
            root = pkg.read_xml(target)
            if root is None:
                return ""
            return "\n".join(t.text or "" for t in root.iter(_qn("a:t"))).strip()
    return ""


def _notes_text(pkg, slide_part):
    return bool(_notes_content(pkg, slide_part))


def inspect_pptx(path, kind, uncertainty, warnings):
    """Inspect one .pptx/.potx file -> template_spec dict (present=true) or
    a present=false spec on any failure."""
    spec = {
        "schema_version": "1.0",
        "file": str(path),
        "present": False,
        "kind": kind,
        "slide_size": None,
        "masters": [],
        "layouts": [],
        "theme": {"major_font": None, "minor_font": None,
                  "ea_major": None, "ea_minor": None, "colors": {}},
        "footer_keepout_zones": [],
        "existing_slides": [],
        "recommendations": {"title_layout": None, "content_layout": None,
                            "two_content_layout": None, "blank_layout": None,
                            "figure_layout": None},
        "insufficient_placeholders": False,
        "uncertainty": uncertainty,
        "warnings": warnings,
    }
    if not path or not os.path.isfile(str(path)):
        _add_unc(uncertainty, "TEMPLATE_MISSING",
                 "template/starting deck not found: %s" % path, scope=str(path))
        return spec
    try:
        pkg = Pkg(path)
    except Exception as exc:
        _add_unc(uncertainty, "TEMPLATE_UNREADABLE",
                 "cannot open %s: %s" % (path, exc), severity="error", scope=str(path))
        return spec
    try:
        pres = pkg.read_xml("ppt/presentation.xml")
        if pres is None:
            _add_unc(uncertainty, "TEMPLATE_UNREADABLE",
                     "ppt/presentation.xml missing or unparseable", severity="error",
                     scope=str(path))
            return spec
        # slide size
        sldsz = pres.find("p:sldSz", NS)
        if sldsz is not None:
            try:
                cx = int(sldsz.get("cx", "12192000"))
                cy = int(sldsz.get("cy", "6858000"))
            except (TypeError, ValueError):
                cx, cy = 12192000, 6858000
        else:
            cx, cy = 12192000, 6858000
        ratio = (float(cx) / float(cy)) if cy else 0.0
        aspect = "16:9" if abs(ratio - 16.0 / 9.0) < 0.05 else (
            "4:3" if abs(ratio - 4.0 / 3.0) < 0.05 else "other")
        spec["slide_size"] = {"cx": cx, "cy": cy, "aspect": aspect}

        pres_rels = _rels_for(pkg.zf, "ppt/presentation.xml")

        # masters
        master_parts = []
        for mid in pres.findall("p:sldMasterIdLst/p:sldMasterId", NS):
            part = pres_rels.get(mid.get(_qn("r:id")))
            if part and part in pkg.names:
                master_parts.append(part)
        if not master_parts:
            master_parts = sorted(n for n in pkg.names
                                  if re.match(r"ppt/slideMasters/slideMaster\d+\.xml$", n))
        for i, mp in enumerate(master_parts):
            spec["masters"].append({"index": i, "part": mp,
                                    "name": posixpath.basename(mp)})

        # master placeholder geometry (union of all masters)
        master_phs = {}
        for mp in master_parts:
            for key, box in _master_placeholders(pkg, mp).items():
                master_phs.setdefault(key, box)

        # layouts: collected from master rels first, else glob
        layout_parts = []
        for mp in master_parts:
            for target in _rels_for(pkg.zf, mp).values():
                if "slideLayout" in target and target in pkg.names \
                        and target not in layout_parts:
                    layout_parts.append(target)
        if not layout_parts:
            layout_parts = sorted(
                (n for n in pkg.names
                 if re.match(r"ppt/slideLayouts/slideLayout\d+\.xml$", n)),
                key=lambda n: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", n)])

        footer_candidates = []
        for i, lp in enumerate(layout_parts):
            root = pkg.read_xml(lp)
            name = ""
            type_attr = ""
            if root is not None:
                csld = root.find("p:cSld", NS)
                if csld is not None:
                    name = csld.get("name") or ""
                type_attr = root.get("type") or ""
            phs = _layout_placeholders(pkg, lp, master_phs, cx, cy)
            spec["layouts"].append({
                "index": i, "name": name, "type_attr": type_attr,
                "part": lp, "placeholders": phs,
            })
            for ph in phs:
                if ph["type"] in FOOTER_TYPES:
                    footer_candidates.append((ph["y"], ph["cy"]))
        # footer zones also from masters
        for (ptype, _idx), box in master_phs.items():
            if ptype in FOOTER_TYPES:
                footer_candidates.append((box[1], box[2 + 1]))
        if footer_candidates:
            y_start = min(y for y, _h in footer_candidates)
            spec["footer_keepout_zones"].append(
                {"y_start": y_start, "note": "ftr/dt/sldNum band"})
        else:
            spec["footer_keepout_zones"].append(
                {"y_start": int(cy - 0.5 * EMU), "note": "default bottom 0.5in band"})

        # existing slides (starting deck)
        slide_ids = pres.findall("p:sldIdLst/p:sldId", NS)
        for i, sid in enumerate(slide_ids):
            part = pres_rels.get(sid.get(_qn("r:id")))
            if not part or part not in pkg.names:
                continue
            root = pkg.read_xml(part)
            if root is None:
                continue
            title = ""
            texts = []
            ph_count = 0
            pic_count = 0
            for sp in root.iter(_qn("p:sp")):
                info = _placeholder_info(sp)
                stext = _shape_text(sp)
                if info is not None:
                    ph_count += 1
                    if info[0] in ("title", "ctrTitle") and stext and not title:
                        title = stext
                if stext:
                    texts.append(stext)
            if not title and texts:
                title = texts[0]
            pic_count = sum(1 for _ in root.iter(_qn("p:pic")))
            slide_rels = _rels_for(pkg.zf, part)
            layout_part = next((target for target in slide_rels.values() if "slideLayout" in target), None)
            layout_index = next((lay["index"] for lay in spec["layouts"] if lay.get("part") == layout_part), None)
            notes_content = _notes_content(pkg, part)
            spec["existing_slides"].append({
                "index": i, "part": part, "title": title,
                "texts_preview": texts,
                "placeholder_count": ph_count,
                "picture_count": pic_count,
                "has_notes": bool(notes_content),
                "notes_text": notes_content,
                "layout_part": layout_part,
                "layout_index": layout_index,
            })

        spec["theme"] = _theme_info(pkg)

        # recommendations
        rec = spec["recommendations"]
        for lay in spec["layouts"]:
            lname = (lay["name"] or "").lower()
            ltype = (lay["type_attr"] or "").lower()
            ptypes = [p["type"] for p in lay["placeholders"]]
            body_like = [p for p in lay["placeholders"]
                         if p["type"] in ("body", "obj", "pic", "tbl", "subTitle")]
            if rec["title_layout"] is None and (
                    ltype == "title" or "title slide" in lname):
                rec["title_layout"] = lay["index"]
            if rec["content_layout"] is None and (
                    "content" in lname or ltype in ("tx", "obj", "txbody")
                    or any(p in ("body", "obj") for p in ptypes)):
                rec["content_layout"] = lay["index"]
            if rec["two_content_layout"] is None and (
                    "two content" in lname or len(body_like) >= 2):
                rec["two_content_layout"] = lay["index"]
            if rec["blank_layout"] is None and (
                    ltype == "blank" or "blank" in lname
                    or not lay["placeholders"]):
                rec["blank_layout"] = lay["index"]
            if rec["figure_layout"] is None and "pic" in ptypes:
                rec["figure_layout"] = lay["index"]
        if rec["content_layout"] is None and spec["layouts"]:
            for lay in spec["layouts"]:
                if any(p["type"] in ("body", "obj", "subTitle")
                       for p in lay["placeholders"]):
                    rec["content_layout"] = lay["index"]
                    break
        if rec["title_layout"] is None:
            rec["title_layout"] = 0 if spec["layouts"] else None
        if rec["content_layout"] is None and spec["layouts"]:
            rec["content_layout"] = min(1, len(spec["layouts"]) - 1)

        usable = any(any(p["type"] in TITLE_TYPES or p["type"] in ("body", "obj")
                         for p in lay["placeholders"])
                     for lay in spec["layouts"])
        spec["insufficient_placeholders"] = not usable
        if not usable and spec["layouts"]:
            warnings.append("insufficient_placeholders: no layout exposes a "
                            "title/body placeholder; custom geometry required")
        spec["present"] = True
        return spec
    finally:
        pkg.close()


def empty_spec(uncertainty, warnings, reason):
    spec = {
        "schema_version": "1.0", "file": None, "present": False, "kind": None,
        "slide_size": {"cx": 12192000, "cy": 6858000, "aspect": "16:9"},
        "masters": [], "layouts": [],
        "theme": {"major_font": None, "minor_font": None,
                  "ea_major": None, "ea_minor": None, "colors": {}},
        "footer_keepout_zones": [{"y_start": int(6858000 - 0.5 * EMU),
                                  "note": "default bottom 0.5in band"}],
        "existing_slides": [],
        "recommendations": {"title_layout": None, "content_layout": None,
                            "two_content_layout": None, "blank_layout": None,
                            "figure_layout": None},
        "insufficient_placeholders": True,
        "uncertainty": uncertainty,
        "warnings": warnings,
    }
    if reason:
        _add_unc(uncertainty, "TEMPLATE_ABSENT", reason, severity="info")
    return spec


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Inspect a .pptx/.potx template or starting deck (stdlib only).")
    ap.add_argument("--preflight", help="preflight_report.json to resolve inputs")
    ap.add_argument("--template", help="explicit template .pptx/.potx path")
    ap.add_argument("--starting-deck", help="explicit starting deck .pptx path")
    ap.add_argument("--out", required=True, help="template_spec.json output path")
    args = ap.parse_args(argv)

    uncertainty, warnings = [], []
    template = args.template
    starting = args.starting_deck
    if (not template or not starting) and args.preflight:
        try:
            if common is not None:
                pre = common.load_json(args.preflight)
            else:
                with open(args.preflight, "r", encoding="utf-8-sig") as fh:
                    pre = json.load(fh)
            case = pre.get("case") or {}
            template = template or case.get("template_pptx")
            starting = starting or case.get("starting_deck")
        except Exception as exc:
            _add_unc(uncertainty, "PREFLIGHT_UNREADABLE",
                     "cannot read preflight report: %s" % exc)

    if starting:
        spec = inspect_pptx(starting, "starting_deck", uncertainty, warnings)
    elif template:
        spec = inspect_pptx(template, "template", uncertainty, warnings)
    else:
        spec = empty_spec(uncertainty, warnings,
                          "no template or starting deck among inputs; "
                          "default 16:9 build recommended")
    _write_json(args.out, spec)
    print(json.dumps({
        "status": "ok",
        "present": spec["present"],
        "kind": spec["kind"],
        "layouts": len(spec["layouts"]),
        "existing_slides": len(spec["existing_slides"]),
        "out": str(args.out),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
render_audit.py — paper2ppt skill: static PPTX audit + honest render chain + source-token check.

Implements the render_audit.json contract from INTERFACES.md:

  render_audit.py --pptx OUT.pptx --plan deck_plan.json --paper-evidence paper_evidence.json
                  --preflight preflight_report.json --build-report build_report.json
                  --work-dir /app/work --output-dir /app/output --out render_audit.json

Design rules (per INTERFACES.md):
  * Python 3.8+ stdlib core; optional deps (fitz, PIL) probed at runtime, never assumed.
  * zipfile + ElementTree only for PPTX inspection (python-pptx is NOT required).
  * Never crashes on missing capability: degrade + append to uncertainty[].
  * Never fabricates measurements, render results, PDFs, or PNG previews.

Intentional scope notes:
  * render.clipped_slides is always [] — no edge-clipping detector is implemented
    (a naive edge detector false-positives on legitimate full-bleed artwork).
    Slide-edge clipping risk is already covered by pptx_checks.out_of_bounds.
  * template_spec.json (for footer_keepout_zones) is taken from --template-spec when
    given, else auto-discovered at <work-dir>/template_spec.json; when unavailable the
    footer-collision check is skipped with an uncertainty note (never guessed).
  * Exit codes: 0 = ok/degraded-ok; 1 = fatal input error (--pptx file missing).
"""

import argparse
import glob
import io
import json
import os
import posixpath
import re
import shutil
import struct
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Sibling-module import (common) with built-in fallbacks.
# ---------------------------------------------------------------------------
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

try:
    import common as _common  # type: ignore
except Exception:  # pragma: no cover - common may not exist yet
    _common = None


# ----------------------------- fallbacks -----------------------------------
def _fb_load_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _fb_write_json(path, obj):
    try:
        d = os.path.dirname(os.path.abspath(path))
        if d:
            os.makedirs(d, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
            f.write("\n")
        return True
    except Exception:
        return False


def _fb_sha256_file(path):
    import hashlib

    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return None


_NORM_TRANSLATE = {
    0x00A0: " ", 0x2007: " ", 0x202F: " ", 0x3000: " ",  # unicode spaces
    0x2212: "-", 0x2012: "-", 0x2013: "-", 0x2014: "-", 0x2015: "-",  # minus/dash
    0xFF05: "%", 0x066A: "%",  # percent variants
    0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"',  # curly quotes
}


def _fb_normalize_text(s):
    if s is None:
        return ""
    if not isinstance(s, str):
        s = str(s)
    s = s.translate(_NORM_TRANSLATE)
    return " ".join(s.split())


def _fb_add_uncertainty(lst, code, message):
    if lst is None:
        return
    entry = {"code": str(code), "message": str(message)}
    for e in lst:
        if (
            isinstance(e, dict)
            and e.get("code") == entry["code"]
            and e.get("message") == entry["message"]
        ):
            return
    lst.append(entry)


def _fb_run_cmd(argv, timeout=None):
    """Run a command; returns (returncode, stdout, stderr); never raises."""
    try:
        proc = subprocess.run(
            [str(a) for a in argv],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
        out = proc.stdout.decode("utf-8", errors="replace") if proc.stdout else ""
        err = proc.stderr.decode("utf-8", errors="replace") if proc.stderr else ""
        return proc.returncode, out, err
    except subprocess.TimeoutExpired as te:
        out = (te.stdout or b"").decode("utf-8", errors="replace") if te.stdout else ""
        err = (te.stderr or b"").decode("utf-8", errors="replace") if te.stderr else ""
        err = (err + " [timeout after %ss]" % timeout).strip()
        return 124, out, err
    except FileNotFoundError:
        return 127, "", "executable not found: %s" % argv[0]
    except Exception as e:  # pragma: no cover
        return 1, "", "run_cmd failed: %s: %s" % (type(e).__name__, e)


def _fb_which_any(names):
    for n in names or []:
        if not n:
            continue
        if os.path.isabs(n) and os.path.isfile(n):
            return n
        p = shutil.which(n)
        if p:
            return p
    return None


def _fb_now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ------------------- dispatchers (common -> fallback) ----------------------
def load_json(path):
    fn = getattr(_common, "load_json", None) if _common is not None else None
    if callable(fn):
        try:
            return fn(path)
        except Exception:
            pass
    return _fb_load_json(path)


def write_json(path, obj):
    fn = getattr(_common, "write_json", None) if _common is not None else None
    if callable(fn):
        try:
            r = fn(path, obj)
            if r is not False:
                return True if r is None else bool(r)
        except Exception:
            pass
    return _fb_write_json(path, obj)


def sha256_file(path):
    fn = getattr(_common, "sha256_file", None) if _common is not None else None
    if callable(fn):
        try:
            return fn(path)
        except Exception:
            pass
    return _fb_sha256_file(path)


def normalize_text(s):
    fn = getattr(_common, "normalize_text", None) if _common is not None else None
    if callable(fn):
        try:
            r = fn(s)
            if isinstance(r, str):
                return r
        except Exception:
            pass
    return _fb_normalize_text(s)


def add_uncertainty(lst, code, message):
    fn = getattr(_common, "add_uncertainty", None) if _common is not None else None
    if callable(fn):
        try:
            fn(lst, code, message)
            return
        except Exception:
            pass
    _fb_add_uncertainty(lst, code, message)


def run_cmd(argv, timeout=None):
    """Uniform (returncode, stdout, stderr) adapter.

    common.run_cmd returns {"returncode","stdout","stderr","ok"} (returncode may
    be None on timeout/missing exe); callers treat ``rc != 0`` as failure, so a
    None returncode honestly reads as failed. Falls back to the local subprocess
    implementation whenever common is absent or misbehaves.
    """
    fn = getattr(_common, "run_cmd", None) if _common is not None else None
    if callable(fn):
        try:
            kw = {"timeout": timeout} if timeout is not None else {}
            r = fn(argv, **kw)
            if isinstance(r, dict):
                return (r.get("returncode"),
                        r.get("stdout") or "",
                        r.get("stderr") or "")
            if isinstance(r, (list, tuple)) and len(r) == 3:
                return r[0], r[1], r[2]
        except Exception:
            pass
    return _fb_run_cmd(argv, timeout=timeout)


def which_any(names):
    """Return the first resolvable path for ``names`` or None.

    common.which_any returns a {name: path_or_None} mapping; the local fallback
    returns a plain path. Both are normalised to a single path here.
    """
    fn = getattr(_common, "which_any", None) if _common is not None else None
    if callable(fn):
        try:
            r = fn(names)
            if isinstance(r, dict):
                lowered = {str(k).lower(): v for k, v in r.items()}
                for n in names or []:
                    p = r.get(str(n))
                    if p is None and os.name == "nt":
                        p = lowered.get(str(n).lower())
                    if p:
                        return p
                return None
            if isinstance(r, str):
                return r or None
        except Exception:
            pass
    return _fb_which_any(names)


def now_iso():
    fn = getattr(_common, "now_iso", None) if _common is not None else None
    if callable(fn):
        try:
            r = fn()
            if isinstance(r, str) and r:
                return r
        except Exception:
            pass
    return _fb_now_iso()


# ---------------------------------------------------------------------------
# Optional dependencies (probed, never assumed)
# ---------------------------------------------------------------------------
try:
    from PIL import Image, ImageStat  # type: ignore

    _PIL_OK = True
except Exception:  # pragma: no cover
    Image = None
    ImageStat = None
    _PIL_OK = False


def _import_fitz():
    """Return a usable fitz module or None."""
    try:
        import fitz  # type: ignore

        if hasattr(fitz, "open"):
            return fitz
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# OOXML constants / helpers
# ---------------------------------------------------------------------------
NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
EMU_PER_IN = 914400
BOUNDS_TOL_EMU = 9144  # 0.01 inch tolerance for bounds checks
DEFAULT_SLIDE_CX = 12192000
DEFAULT_SLIDE_CY = 6858000
FOOTER_PH_TYPES = ("ftr", "dt", "sldNum", "hdr")
TITLE_PH_TYPES = ("title", "ctrTitle")
MAX_FINDINGS_PER_KIND = 200

_CJK_RE = re.compile(
    "["
    "\u1100-\u11FF"  # Hangul Jamo
    "\u2E80-\u9FFF"  # CJK radicals, Kana, CJK Unified Ideographs
    "\u3000-\u303F"  # CJK punctuation
    "\u31F0-\u31FF"  # Katakana ext
    "\uA960-\uA97F"  # Hangul Jamo ext-A
    "\uAC00-\uD7AF"  # Hangul syllables
    "\uF900-\uFAFF"  # CJK compat ideographs
    "\uFE30-\uFE4F"  # CJK compat forms
    "\uFF00-\uFFEF"  # fullwidth forms
    "]"
)


def qn(tag):
    pfx, local = tag.split(":", 1)
    return "{%s}%s" % (NS[pfx], local)


def _safe_int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _parse_xml(data):
    try:
        return ET.fromstring(data)
    except Exception:
        return None


def _parse_rels(data):
    """Parse a .rels part -> {rId: (type, target)}. Never raises."""
    out = {}
    root = _parse_xml(data)
    if root is None:
        return out
    for rel in root:
        if not rel.tag.endswith("Relationship"):
            continue
        rid = rel.get("Id")
        if rid:
            out[rid] = (rel.get("Type") or "", rel.get("Target") or "")
    return out


def _resolve_part(part_path, target):
    if target.startswith("/"):
        return posixpath.normpath(target.lstrip("/"))
    return posixpath.normpath(posixpath.join(posixpath.dirname(part_path), target))


def _rels_part_for(part_path):
    return posixpath.join(
        posixpath.dirname(part_path), "_rels", posixpath.basename(part_path) + ".rels"
    )


def _aabb_iou(a, b):
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    iw, ih = ix1 - ix0, iy1 - iy0
    if iw <= 0 or ih <= 0:
        return 0.0
    inter = float(iw) * float(ih)
    area_a = float(ax1 - ax0) * float(ay1 - ay0)
    area_b = float(bx1 - bx0) * float(by1 - by0)
    union = area_a + area_b - inter
    if union <= 0:
        return 0.0
    return inter / union


# ---------------------------------------------------------------------------
# Image dimension probing: PIL -> minimal header parse
# ---------------------------------------------------------------------------
def _img_dims_from_bytes(data):
    """Return (width, height) for PNG/JPEG/GIF/BMP bytes, else None."""
    try:
        if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", data[16:24])
            return int(w), int(h)
        if len(data) >= 10 and data[:6] in (b"GIF87a", b"GIF89a"):
            w, h = struct.unpack("<HH", data[6:10])
            return int(w), int(h)
        if len(data) >= 26 and data[:2] == b"BM":
            w, h = struct.unpack("<ii", data[18:26])
            return abs(int(w)), abs(int(h))
        if len(data) >= 4 and data[:2] == b"\xff\xd8":
            i = 2
            n = len(data)
            while i + 9 < n:
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                              0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return int(w), int(h)
                if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
                if seg_len < 2:
                    return None
                i += 2 + seg_len
            return None
    except Exception:
        return None
    return None


def _media_dims(zf, name):
    try:
        data = zf.read(name)
    except Exception:
        return None
    if _PIL_OK:
        try:
            with Image.open(io.BytesIO(data)) as im:
                return im.size[0], im.size[1]
        except Exception:
            pass
    return _img_dims_from_bytes(data)


# ---------------------------------------------------------------------------
# PPTX static checks
# ---------------------------------------------------------------------------
def _shape_text(el):
    chunks = []
    for t in el.iter(qn("a:t")):
        if t.text:
            chunks.append(t.text)
    return "".join(chunks).strip()


def _shape_meta(kind, el):
    nv_tag = {
        "sp": "p:nvSpPr",
        "pic": "p:nvPicPr",
        "graphicFrame": "p:nvGraphicFramePr",
    }[kind]
    cnv = el.find(nv_tag + "/p:cNvPr", NS)
    ph = el.find(nv_tag + "/p:nvPr/p:ph", NS)
    ph_type = None
    ph_idx = None
    if ph is not None:
        ph_type = ph.get("type") or "obj"
        ph_idx = ph.get("idx")
    return {
        "id": cnv.get("id") if cnv is not None else None,
        "name": cnv.get("name") if cnv is not None else None,
        "ph_type": ph_type,
        "ph_idx": ph_idx,
        "has_ph": ph is not None,
    }


def _read_xfrm_el(xf):
    """xf is an a:xfrm (sp/pic) or p:xfrm (graphicFrame) element. Returns partial dict."""
    res = {}
    if xf is None:
        return res
    off = xf.find("a:off", NS)
    ext = xf.find("a:ext", NS)
    if off is not None:
        x = _safe_int(off.get("x"))
        y = _safe_int(off.get("y"))
        if x is not None and y is not None:
            res["x"], res["y"] = x, y
    if ext is not None:
        cx = _safe_int(ext.get("cx"))
        cy = _safe_int(ext.get("cy"))
        if cx is not None and cy is not None:
            res["cx"], res["cy"] = cx, cy
    return res


def _grp_transform(grp_el):
    """Map group-child coordinates into the group's parent coordinate space."""
    xf = grp_el.find("p:grpSpPr/a:xfrm", NS)
    if xf is None:
        return (0.0, 0.0, 1.0, 1.0)
    off = xf.find("a:off", NS)
    ext = xf.find("a:ext", NS)
    choff = xf.find("a:chOff", NS)
    chext = xf.find("a:chExt", NS)
    ox = _safe_int(off.get("x")) if off is not None else 0
    oy = _safe_int(off.get("y")) if off is not None else 0
    ecx = _safe_int(ext.get("cx")) if ext is not None else 0
    ecy = _safe_int(ext.get("cy")) if ext is not None else 0
    ccx = _safe_int(chext.get("cx")) if chext is not None else 0
    ccy = _safe_int(chext.get("cy")) if chext is not None else 0
    chx = _safe_int(choff.get("x")) if choff is not None else 0
    chy = _safe_int(choff.get("y")) if choff is not None else 0
    ox = ox or 0
    oy = oy or 0
    chx = chx or 0
    chy = chy or 0
    sx = (float(ecx) / float(ccx)) if (ecx and ccx) else 1.0
    sy = (float(ecy) / float(ccy)) if (ecy and ccy) else 1.0
    return (ox - chx * sx, oy - chy * sy, sx, sy)


def _collect_shape(kind, el, transform):
    ox, oy, sx, sy = transform
    meta = _shape_meta(kind, el)
    if kind == "graphicFrame":
        xf = el.find("p:xfrm", NS)
    else:
        xf = el.find("p:spPr/a:xfrm", NS)
    geom = _read_xfrm_el(xf)
    if xf is None or len(geom) < 4:
        status = "inherited" if meta["has_ph"] else "default"
    else:
        status = "explicit"
    x = geom.get("x", 0)
    y = geom.get("y", 0)
    cx = geom.get("cx", 0)
    cy = geom.get("cy", 0)
    return {
        "kind": kind,
        "el": el,
        "id": meta["id"],
        "name": meta["name"],
        "ph_type": meta["ph_type"],
        "ph_idx": meta["ph_idx"],
        "has_ph": meta["has_ph"],
        "geom_status": status,
        "x": ox + sx * x,
        "y": oy + sy * y,
        "cx": sx * cx,
        "cy": sy * cy,
        "explicit_y": (status == "explicit" and "y" in geom),
        "has_text": bool(_shape_text(el)),
    }


def _walk_shapes(parent, transform, out):
    for child in list(parent):
        tag = child.tag
        if tag == qn("p:sp"):
            out.append(_collect_shape("sp", child, transform))
        elif tag == qn("p:pic"):
            out.append(_collect_shape("pic", child, transform))
        elif tag == qn("p:graphicFrame"):
            out.append(_collect_shape("graphicFrame", child, transform))
        elif tag == qn("p:grpSp"):
            g = _grp_transform(child)
            comp = (
                transform[0] + transform[2] * g[0],
                transform[1] + transform[3] * g[1],
                transform[2] * g[2],
                transform[3] * g[3],
            )
            _walk_shapes(child, comp, out)


def _finding_base(shape, slide_no):
    return {
        "slide": slide_no,
        "shape_id": shape.get("id"),
        "shape_name": shape.get("name"),
        "kind": shape.get("kind"),
        "x": int(round(shape["x"])),
        "y": int(round(shape["y"])),
        "cx": int(round(shape["cx"])),
        "cy": int(round(shape["cy"])),
    }


def _analyze_slide(zf, namelist, part, slide_no, slide_cx, slide_cy, keepouts, unc, template_spec=None):
    """Audit one slide part. Returns a dict of findings; never raises out."""
    findings = {
        "negative_coords": [],
        "out_of_bounds": [],
        "footer_collisions": [],
        "text_overlaps_estimated": [],
        "aspect_distortions": [],
        "unused_placeholders": [],
        "font_sizes": {"title": [], "body": []},
        "ea_violations": [],
        "title_ys": [],
        "has_notes": False,
    }
    try:
        root = _parse_xml(zf.read(part))
    except Exception as e:
        add_uncertainty(unc, "SLIDE_READ_ERROR",
                        "slide %d (%s): %s" % (slide_no, part, e))
        return findings
    if root is None:
        add_uncertainty(unc, "SLIDE_PARSE_ERROR",
                        "slide %d (%s): XML parse failed" % (slide_no, part))
        return findings

    rels = {}
    rels_part = _rels_part_for(part)
    if rels_part in namelist:
        rels = _parse_rels(zf.read(rels_part))

    sp_tree = root.find("p:cSld/p:spTree", NS)
    shapes = []
    if sp_tree is not None:
        _walk_shapes(sp_tree, (0.0, 0.0, 1.0, 1.0), shapes)

    # Resolve inherited placeholder geometry from the actual slide layout.
    layout_part = None
    for _rid, (rtype, target) in rels.items():
        if rtype.endswith("/slideLayout"):
            layout_part = _resolve_part(part, target)
            break
    spec_layout = None
    if isinstance(template_spec, dict):
        spec_layout = next((lay for lay in template_spec.get("layouts") or []
                            if isinstance(lay, dict) and lay.get("part") == layout_part), None)
    if spec_layout:
        placeholders = spec_layout.get("placeholders") or []
        for shape in shapes:
            if shape.get("geom_status") != "inherited":
                continue
            candidates = [ph for ph in placeholders
                          if ph.get("idx") == shape.get("ph_idx") and ph.get("type") == shape.get("ph_type")]
            if not candidates:
                candidates = [ph for ph in placeholders if ph.get("type") == shape.get("ph_type")]
            if not candidates:
                continue
            ph = candidates[0]
            if all(isinstance(ph.get(key), (int, float)) for key in ("x", "y", "cx", "cy")):
                shape["x"], shape["y"] = ph["x"], ph["y"]
                shape["cx"], shape["cy"] = ph["cx"], ph["cy"]
                shape["geom_status"] = "inherited_resolved"
                shape["explicit_y"] = True

    # --- geometry checks ----------------------------------------------------
    for sh in shapes:
        if sh["geom_status"] == "inherited":
            continue  # geometry inherited from layout: no bounds judgement
        x, y, cx, cy = sh["x"], sh["y"], sh["cx"], sh["cy"]
        if x < -BOUNDS_TOL_EMU or y < -BOUNDS_TOL_EMU:
            findings["negative_coords"].append(_finding_base(sh, slide_no))
        if x + cx > slide_cx + BOUNDS_TOL_EMU or y + cy > slide_cy + BOUNDS_TOL_EMU:
            findings["out_of_bounds"].append(_finding_base(sh, slide_no))
        # footer keepout zones
        if sh["ph_type"] not in FOOTER_PH_TYPES and (cx > 0 or cy > 0):
            for zi, zone in enumerate(keepouts or []):
                zy0 = _safe_int(zone.get("y_start"))
                zy1 = _safe_int(zone.get("y_end"))
                zx0 = _safe_int(zone.get("x_start"))
                zx1 = _safe_int(zone.get("x_end"))
                if zy0 is None:
                    continue
                zy1 = zy1 if zy1 is not None else slide_cy
                zx0 = zx0 if zx0 is not None else 0
                zx1 = zx1 if zx1 is not None else slide_cx
                hit = (
                    y + cy > zy0 + BOUNDS_TOL_EMU
                    and y < zy1 - BOUNDS_TOL_EMU
                    and x + cx > zx0 + BOUNDS_TOL_EMU
                    and x < zx1 - BOUNDS_TOL_EMU
                )
                if hit:
                    f = _finding_base(sh, slide_no)
                    f["zone_index"] = zi
                    f["zone_y_start"] = zy0
                    findings["footer_collisions"].append(f)
                    break

    # --- text overlap estimate (AABB IoU > 0.25; pictures exempt) -----------
    text_shapes = [
        sh for sh in shapes
        if sh["kind"] == "sp" and sh["has_text"]
        and sh["geom_status"] != "inherited" and sh["cx"] > 0 and sh["cy"] > 0
    ]
    for i in range(len(text_shapes)):
        for j in range(i + 1, len(text_shapes)):
            a, b = text_shapes[i], text_shapes[j]
            iou = _aabb_iou(
                (a["x"], a["y"], a["x"] + a["cx"], a["y"] + a["cy"]),
                (b["x"], b["y"], b["x"] + b["cx"], b["y"] + b["cy"]),
            )
            if iou > 0.25:
                if len(findings["text_overlaps_estimated"]) >= MAX_FINDINGS_PER_KIND:
                    break
                findings["text_overlaps_estimated"].append({
                    "slide": slide_no,
                    "shape_a": a.get("name") or a.get("id"),
                    "shape_b": b.get("name") or b.get("id"),
                    "iou": round(iou, 3),
                })

    # --- aspect distortion for pictures -------------------------------------
    for sh in shapes:
        if sh["kind"] != "pic" or sh["geom_status"] == "inherited":
            continue
        if sh["cx"] <= 0 or sh["cy"] <= 0:
            continue
        el = sh["el"]
        blip = el.find("p:blipFill/a:blip", NS)
        rid = blip.get(qn("r:embed")) if blip is not None else None
        if not rid or rid not in rels:
            continue
        media_part = _resolve_part(part, rels[rid][1])
        if media_part not in namelist:
            continue
        dims = _media_dims(zf, media_part)
        if not dims or not dims[0] or not dims[1]:
            add_uncertainty(unc, "IMAGE_DIMS_UNREADABLE",
                            "slide %d: cannot read pixel size of %s; "
                            "aspect check skipped" % (slide_no, media_part))
            continue
        display_aspect = sh["cx"] / sh["cy"]
        native_aspect = float(dims[0]) / float(dims[1])
        deviation = abs(display_aspect - native_aspect) / native_aspect
        if deviation > 0.02:
            f = _finding_base(sh, slide_no)
            f.update({
                "media": media_part,
                "display_aspect": round(display_aspect, 4),
                "native_aspect": round(native_aspect, 4),
                "deviation_pct": round(deviation * 100.0, 2),
            })
            findings["aspect_distortions"].append(f)

    # --- unused placeholders -------------------------------------------------
    for sh in shapes:
        if sh["kind"] == "sp" and sh["has_ph"] and not sh["has_text"]:
            findings["unused_placeholders"].append({
                "slide": slide_no,
                "shape_id": sh.get("id"),
                "shape_name": sh.get("name"),
                "placeholder_type": sh.get("ph_type"),
                "placeholder_idx": sh.get("ph_idx"),
            })

    # --- font sizes / EA font / title y --------------------------------------
    for sh in shapes:
        el = sh["el"]
        ph_type = sh.get("ph_type")
        cls = "title" if ph_type in TITLE_PH_TYPES else "body"
        is_footer_ph = ph_type in FOOTER_PH_TYPES
        for r in el.iter(qn("a:r")):
            rpr = r.find(qn("a:rPr"))
            if rpr is not None and not is_footer_ph:
                sz = _safe_int(rpr.get("sz"))
                if sz is not None and sz > 0:
                    findings["font_sizes"][cls].append(sz / 100.0)
            t = r.find(qn("a:t"))
            txt = t.text if (t is not None and t.text) else ""
            if txt and _CJK_RE.search(txt):
                ea = rpr.find(qn("a:ea")) if rpr is not None else None
                if ea is None:
                    findings["ea_violations"].append({
                        "slide": slide_no,
                        "shape_name": sh.get("name"),
                        "sample": txt[:24],
                    })
        if ph_type in TITLE_PH_TYPES and sh.get("explicit_y"):
            findings["title_ys"].append(sh["y"])

    # --- notes ---------------------------------------------------------------
    for rid, (typ, tgt) in rels.items():
        if typ.endswith("/notesSlide"):
            notes_part = _resolve_part(part, tgt)
            if notes_part in namelist:
                try:
                    txt = _notes_text(zf.read(notes_part))
                    findings["has_notes"] = bool(txt)
                except Exception as e:
                    add_uncertainty(unc, "NOTES_PARSE_ERROR",
                                    "slide %d: notes part %s: %s"
                                    % (slide_no, notes_part, e))
            else:
                add_uncertainty(unc, "NOTES_PART_MISSING",
                                "slide %d: notes rel target %s absent from archive"
                                % (slide_no, notes_part))
    return findings


def _notes_text(data):
    root = _parse_xml(data)
    if root is None:
        return ""
    chunks = []
    for sp in root.iter(qn("p:sp")):
        ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
        pht = ph.get("type") if ph is not None else None
        if pht in ("sldImg", "sldNum", "ftr", "dt", "hdr"):
            continue
        for r in sp.iter(qn("a:r")):
            t = r.find(qn("a:t"))
            if t is not None and t.text:
                chunks.append(t.text)
    return "".join(chunks).strip()


def _slide_parts(zf, namelist):
    """Return (ordered slide part names, slide_cx, slide_cy) or (None, cx, cy)."""
    pres = "ppt/presentation.xml"
    if pres not in namelist:
        return None, DEFAULT_SLIDE_CX, DEFAULT_SLIDE_CY
    root = _parse_xml(zf.read(pres))
    if root is None:
        return None, DEFAULT_SLIDE_CX, DEFAULT_SLIDE_CY
    cx, cy = DEFAULT_SLIDE_CX, DEFAULT_SLIDE_CY
    sz = root.find("p:sldSz", NS)
    if sz is not None:
        cx = _safe_int(sz.get("cx")) or cx
        cy = _safe_int(sz.get("cy")) or cy
    rels = {}
    pres_rels = "ppt/_rels/presentation.xml.rels"
    if pres_rels in namelist:
        rels = _parse_rels(zf.read(pres_rels))
    parts = []
    for sld_id in root.findall("p:sldIdLst/p:sldId", NS):
        rid = sld_id.get(qn("r:id"))
        if rid and rid in rels:
            parts.append(_resolve_part(pres, rels[rid][1]))
    if not parts:
        names = [n for n in namelist
                 if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        parts = sorted(names, key=lambda n: int(re.search(r"\d+", n).group()))
    return parts, cx, cy


def audit_pptx(pptx_path, keepouts, unc, template_spec=None):
    """Run all stdlib static checks. Returns pptx_checks dict; never raises."""
    checks = {
        "file": pptx_path,
        "file_exists": False,
        "file_size_bytes": None,
        "valid_archive": False,
        "slide_count": 0,
        "slide_size": {"cx": None, "cy": None},
        "unused_placeholders": [],
        "out_of_bounds": [],
        "negative_coords": [],
        "text_overlaps_estimated": [],
        "footer_collisions": [],
        "aspect_distortions": [],
        "min_font_pt": {"body": None, "title": None},
        "ea_font_ok": True,
        "ea_font_violations": [],
        "notes_coverage": 0.0,
        "notes_missing_slides": [],
        "title_vertical_drift_in": 0.0,
    }
    if not pptx_path or not os.path.isfile(pptx_path):
        add_uncertainty(unc, "PPTX_NOT_FOUND",
                        "pptx file not found: %s" % pptx_path)
        return checks
    checks["file_exists"] = True
    try:
        checks["file_size_bytes"] = os.path.getsize(pptx_path)
    except Exception:
        pass
    try:
        zf = zipfile.ZipFile(pptx_path, "r")
    except Exception as e:
        add_uncertainty(unc, "INVALID_ARCHIVE",
                        "cannot open as zip: %s" % e)
        return checks
    with zf:
        try:
            bad = zf.testzip()
        except Exception:
            bad = None
        if bad:
            add_uncertainty(unc, "ARCHIVE_CRC_ERROR",
                            "corrupt member: %s" % bad)
            return checks
        namelist = set(zf.namelist())
        if "[Content_Types].xml" not in namelist:
            add_uncertainty(unc, "INVALID_ARCHIVE",
                            "[Content_Types].xml missing")
            return checks
        if _parse_xml(zf.read("[Content_Types].xml")) is None:
            add_uncertainty(unc, "INVALID_ARCHIVE",
                            "[Content_Types].xml not parseable")
            return checks
        checks["valid_archive"] = True

        parts, slide_cx, slide_cy = _slide_parts(zf, namelist)
        checks["slide_size"] = {"cx": slide_cx, "cy": slide_cy}
        if parts is None:
            add_uncertainty(unc, "PRESENTATION_PARSE_ERROR",
                            "ppt/presentation.xml missing or unparseable; "
                            "per-slide checks skipped")
            return checks
        checks["slide_count"] = len(parts)

        font_sizes = {"title": [], "body": []}
        ea_violations = []
        title_ys = []
        notes_missing = []
        for idx, part in enumerate(parts, start=1):
            try:
                f = _analyze_slide(zf, namelist, part, idx,
                                   slide_cx, slide_cy, keepouts, unc,
                                   template_spec=template_spec)
            except Exception as e:  # defensive: one bad slide must not abort
                add_uncertainty(unc, "SLIDE_AUDIT_ERROR",
                                "slide %d: %s: %s" % (idx, type(e).__name__, e))
                continue
            checks["negative_coords"].extend(f["negative_coords"])
            checks["out_of_bounds"].extend(f["out_of_bounds"])
            checks["footer_collisions"].extend(f["footer_collisions"])
            checks["text_overlaps_estimated"].extend(f["text_overlaps_estimated"])
            checks["aspect_distortions"].extend(f["aspect_distortions"])
            checks["unused_placeholders"].extend(f["unused_placeholders"])
            font_sizes["title"].extend(f["font_sizes"]["title"])
            font_sizes["body"].extend(f["font_sizes"]["body"])
            ea_violations.extend(f["ea_violations"])
            title_ys.extend(f["title_ys"])
            if not f["has_notes"]:
                notes_missing.append(idx)

        checks["min_font_pt"] = {
            "body": round(min(font_sizes["body"]), 2) if font_sizes["body"] else None,
            "title": round(min(font_sizes["title"]), 2) if font_sizes["title"] else None,
        }
        checks["ea_font_ok"] = len(ea_violations) == 0
        checks["ea_font_violations"] = ea_violations[:MAX_FINDINGS_PER_KIND]
        checks["notes_missing_slides"] = notes_missing
        checks["notes_coverage"] = (
            round((len(parts) - len(notes_missing)) / float(len(parts)), 3)
            if parts else 0.0
        )
        if len(title_ys) >= 2:
            drift = (max(title_ys) - min(title_ys)) / float(EMU_PER_IN)
            checks["title_vertical_drift_in"] = round(drift, 3)
        else:
            checks["title_vertical_drift_in"] = 0.0
    return checks


# ---------------------------------------------------------------------------
# Render chain (soffice -> pdf -> png) with honest degradation
# ---------------------------------------------------------------------------
def find_soffice(preflight, unc):
    """Discovery order: $OFFICE_RENDERER -> preflight binaries -> PATH -> common paths."""
    candidates = []
    env = os.environ.get("OFFICE_RENDERER")
    if env:
        if os.path.isfile(env):
            candidates.append(env)
        else:
            w = shutil.which(env)
            if w:
                candidates.append(w)
            else:
                add_uncertainty(unc, "OFFICE_RENDERER_INVALID",
                                "OFFICE_RENDERER=%s is not a usable executable" % env)
    if isinstance(preflight, dict):
        bins = ((preflight.get("capabilities") or {}).get("binaries") or {})
        for key in ("soffice", "libreoffice"):
            v = bins.get(key)
            if v and isinstance(v, str) and os.path.isfile(v):
                candidates.append(v)
    w = which_any(["soffice", "libreoffice"])
    if w:
        candidates.append(w)
    candidates.extend([
        "/usr/bin/soffice",
        "/usr/bin/libreoffice",
        "/usr/local/bin/soffice",
        "/usr/local/bin/libreoffice",
        "/snap/bin/libreoffice",
        "/snap/bin/soffice",
        "C:\\Program Files\\LibreOffice\\program\\soffice.exe",
        "C:\\Program Files (x86)\\LibreOffice\\program\\soffice.exe",
    ])
    candidates.extend(sorted(glob.glob("/opt/libreoffice*/program/soffice")))
    seen = set()
    for c in candidates:
        if c and c not in seen and os.path.isfile(c):
            return c
        seen.add(c)
    return None


def convert_to_pdf(soffice, pptx_path, work_render_dir, unc):
    """soffice --headless --convert-to pdf; accept only this run's product."""
    try:
        os.makedirs(work_render_dir, exist_ok=True)
    except Exception as e:
        add_uncertainty(unc, "RENDER_WORKDIR_ERROR",
                        "cannot create %s: %s" % (work_render_dir, e))
        return None
    base = os.path.splitext(os.path.basename(pptx_path))[0] + ".pdf"
    product = os.path.join(work_render_dir, base)
    try:
        if os.path.isfile(product):
            os.remove(product)
    except OSError as e:
        add_uncertainty(unc, "STALE_RENDER_CLEANUP_FAILED", "%s: %s" % (product, e))
        return None
    rc, out, err = run_cmd(
        [soffice, "--headless", "--convert-to", "pdf",
         "--outdir", work_render_dir, pptx_path], timeout=240)
    if rc != 0:
        add_uncertainty(unc, "RENDER_FAILED",
                        "soffice exited rc=%s: %s" % (rc, (err or out or "").strip()[-400:]))
        return None
    if not os.path.isfile(product):
        add_uncertainty(unc, "RENDER_NO_PRODUCT",
                        "soffice rc=0 but expected product %s was not created" % product)
        return None
    return product


def rasterize_pdf(pdf_path, preview_dir, unc):
    """Rasterize PDF pages to slide_NN.png at 120 dpi. Returns (png_paths, engine)."""
    try:
        os.makedirs(preview_dir, exist_ok=True)
    except Exception as e:
        add_uncertainty(unc, "PREVIEW_DIR_ERROR",
                        "cannot create %s: %s" % (preview_dir, e))
        return [], None

    for stale_pattern in ("slide_*.png", "_slide_raw-*.png"):
        for stale in glob.glob(os.path.join(preview_dir, stale_pattern)):
            try:
                os.remove(stale)
            except OSError as e:
                add_uncertainty(unc, "STALE_PREVIEW_CLEANUP_FAILED", "%s: %s" % (stale, e))

    fitz = _import_fitz()
    if fitz is not None:
        try:
            doc = fitz.open(pdf_path)
            paths = []
            for i in range(doc.page_count):
                page = doc.load_page(i)
                pix = page.get_pixmap(dpi=120)
                p = os.path.join(preview_dir, "slide_%02d.png" % (i + 1))
                pix.save(p)
                paths.append(p)
            try:
                doc.close()
            except Exception:
                pass
            if paths:
                return paths, "fitz"
            add_uncertainty(unc, "RASTERIZE_EMPTY",
                            "fitz produced no page images; trying pdftoppm")
        except Exception as e:
            add_uncertainty(unc, "RASTERIZE_FITZ_FAILED",
                            "fitz rasterization failed: %s; trying pdftoppm" % e)

    exe = which_any(["pdftoppm"])
    if not exe:
        return [], None
    prefix = os.path.join(preview_dir, "_slide_raw")
    rc, out, err = run_cmd([exe, "-png", "-r", "120", pdf_path, prefix], timeout=240)
    raws = glob.glob(prefix + "-*.png")
    if rc != 0 or not raws:
        add_uncertainty(unc, "RASTERIZE_FAILED",
                        "pdftoppm rc=%s: %s" % (rc, (err or out or "").strip()[-300:]))
        return [], "pdftoppm"

    def _num(p):
        m = re.search(r"-(\d+)\.png$", os.path.basename(p))
        return int(m.group(1)) if m else 0

    paths = []
    for rp in sorted(raws, key=_num):
        dst = os.path.join(preview_dir, "slide_%02d.png" % _num(rp))
        try:
            if os.path.exists(dst):
                os.remove(dst)
            os.replace(rp, dst)
        except Exception:
            try:
                shutil.copy2(rp, dst)
                os.remove(rp)
            except Exception as e:
                add_uncertainty(unc, "RASTERIZE_RENAME_FAILED",
                                "%s -> %s: %s" % (rp, dst, e))
                continue
        paths.append(dst)
    return paths, "pdftoppm"


def detect_blank_slides(png_paths, unc):
    """PIL grayscale stdev < 3 -> blank. Returns list of 1-based slide numbers."""
    blanks = []
    if not png_paths:
        return blanks
    if not _PIL_OK:
        add_uncertainty(unc, "BLANK_CHECK_UNAVAILABLE",
                        "PIL not importable; blank-slide detection skipped")
        return blanks
    for p in png_paths:
        m = re.search(r"slide_(\d+)\.png$", os.path.basename(p))
        n = int(m.group(1)) if m else len(blanks) + 1
        try:
            with Image.open(p) as im:
                gray = im.convert("L")
                stdev = ImageStat.Stat(gray).stddev[0]
            if stdev < 3.0:
                blanks.append(n)
        except Exception as e:
            add_uncertainty(unc, "BLANK_CHECK_ERROR", "%s: %s" % (p, e))
    return blanks


def pdf_geometry_checks(pdf_path, unc):
    """fitz-based PDF geometry. Returns dict or None when fitz unavailable/fails."""
    fitz = _import_fitz()
    if fitz is None:
        return None
    try:
        doc = fitz.open(pdf_path)
    except Exception as e:
        add_uncertainty(unc, "PDF_GEOMETRY_FAILED", "fitz cannot open pdf: %s" % e)
        return None
    overlaps = []
    overflows = []
    page_count = 0
    try:
        page_count = doc.page_count
        for pno in range(page_count):
            page = doc.load_page(pno)
            rect = page.rect
            try:
                data = page.get_text("dict")
            except Exception as e:
                add_uncertainty(unc, "PDF_GEOMETRY_PAGE_ERROR",
                                "page %d: %s" % (pno + 1, e))
                continue
            blocks = []
            for bi, b in enumerate(data.get("blocks", []) or []):
                if b.get("type") != 0 or not b.get("bbox"):
                    continue
                preview = []
                for line in b.get("lines", []) or []:
                    for span in line.get("spans", []) or []:
                        if span.get("text"):
                            preview.append(span["text"])
                blocks.append({
                    "index": bi,
                    "bbox": [float(v) for v in b["bbox"]],
                    "text": " ".join(preview).strip()[:80],
                })
            for i in range(len(blocks)):
                for j in range(i + 1, len(blocks)):
                    a, b = blocks[i], blocks[j]
                    iou = _aabb_iou(tuple(a["bbox"]), tuple(b["bbox"]))
                    if iou > 0.15 and len(overlaps) < MAX_FINDINGS_PER_KIND:
                        overlaps.append({
                            "page": pno + 1,
                            "block_a": a["index"],
                            "block_b": b["index"],
                            "iou": round(iou, 3),
                            "text_a": a["text"][:60],
                            "text_b": b["text"][:60],
                        })
            inset = 5.0
            eps = 0.5
            for b in blocks:
                x0, y0, x1, y1 = b["bbox"]
                if (x0 < rect.x0 + inset - eps or y0 < rect.y0 + inset - eps
                        or x1 > rect.x1 - inset + eps or y1 > rect.y1 - inset + eps):
                    if len(overflows) < MAX_FINDINGS_PER_KIND:
                        overflows.append({
                            "page": pno + 1,
                            "block": b["index"],
                            "bbox": [round(v, 1) for v in b["bbox"]],
                            "text": b["text"][:60],
                        })
    finally:
        try:
            doc.close()
        except Exception:
            pass
    return {
        "pdf_page_count": page_count,
        "pdf_text_overlaps": overlaps,
        "pdf_boundary_overflows": overflows,
    }


def pdf_page_count_fallback(pdf_path, png_paths, unc):
    """Page count without fitz: pdfinfo -> number of rasterized pages."""
    exe = which_any(["pdfinfo"])
    if exe:
        rc, out, err = run_cmd([exe, pdf_path], timeout=60)
        if rc == 0 and out:
            m = re.search(r"^Pages:\s*(\d+)", out, re.M)
            if m:
                return int(m.group(1))
    if png_paths:
        return len(png_paths)
    add_uncertainty(unc, "PDF_PAGE_COUNT_UNKNOWN",
                    "no fitz/pdfinfo and no rasterized pages; PDF page count unknown")
    return None


# ---------------------------------------------------------------------------
# source_token_check
# ---------------------------------------------------------------------------
def source_token_check(plan, paper_evidence):
    """Verify every evidence quote / numeric claim text appears on the cited page.

    Findings are listed, never treated as errors.
    """
    result = {"checked_tokens": 0, "missing_source_tokens": []}
    if not isinstance(plan, dict) or not isinstance(paper_evidence, dict):
        return result
    docs = {}
    for d in paper_evidence.get("documents", []) or []:
        if isinstance(d, dict) and d.get("doc_id"):
            docs[d["doc_id"]] = d
    for slide in plan.get("slides", []) or []:
        if not isinstance(slide, dict):
            continue
        sn = slide.get("slide_number")
        for ev in slide.get("evidence", []) or []:
            if not isinstance(ev, dict):
                continue
            doc_id = ev.get("doc_id")
            page = ev.get("page")
            tokens = []
            quote = ev.get("quote")
            if isinstance(quote, str) and quote.strip():
                tokens.append(("quote", quote))
            for nc in ev.get("numeric_claims", []) or []:
                t = nc.get("text") if isinstance(nc, dict) else nc
                if isinstance(t, str) and t.strip():
                    tokens.append(("numeric_claim", t))
            if not tokens:
                continue
            doc = docs.get(doc_id)
            for kind, tok in tokens:
                result["checked_tokens"] += 1
                entry = {
                    "slide_number": sn,
                    "doc_id": doc_id,
                    "page": page,
                    "kind": kind,
                    "token": tok[:120],
                }
                if doc is None:
                    entry["reason"] = "doc_not_found"
                    result["missing_source_tokens"].append(entry)
                    continue
                page_text = None
                if page is not None:
                    for pg in doc.get("pages", []) or []:
                        if isinstance(pg, dict) and pg.get("page") == page:
                            page_text = pg.get("text") or ""
                            break
                    if page_text is None:
                        entry["reason"] = "page_not_found"
                        result["missing_source_tokens"].append(entry)
                        continue
                else:
                    page_text = "\n".join(
                        (pg.get("text") or "")
                        for pg in doc.get("pages", []) or []
                        if isinstance(pg, dict)
                    )
                if normalize_text(tok) not in normalize_text(page_text):
                    entry["reason"] = "not_found"
                    result["missing_source_tokens"].append(entry)
    return result


# ---------------------------------------------------------------------------
# issues assembly
# ---------------------------------------------------------------------------
def _issue(code, severity, slide_number, message, detail=None):
    e = {
        "code": code,
        "severity": severity,
        "slide_number": slide_number,
        "message": message,
    }
    if detail is not None:
        e["detail"] = detail
    return e


def build_issues(checks, render, slide_count):
    issues = []
    for e in checks.get("negative_coords", []):
        issues.append(_issue(
            "OUT_OF_BOUNDS", "error", e.get("slide"),
            "shape '%s' has negative origin (x=%s, y=%s)"
            % (e.get("shape_name"), e.get("x"), e.get("y")),
            detail=e))
    for e in checks.get("out_of_bounds", []):
        issues.append(_issue(
            "OUT_OF_BOUNDS", "error", e.get("slide"),
            "shape '%s' extends beyond slide (x+cx=%s, y+cy=%s, slide=%sx%s EMU)"
            % (e.get("shape_name"), e.get("x", 0) + e.get("cx", 0),
               e.get("y", 0) + e.get("cy", 0),
               (checks.get("slide_size") or {}).get("cx"),
               (checks.get("slide_size") or {}).get("cy")),
            detail=e))
    for e in checks.get("footer_collisions", []):
        issues.append(_issue(
            "FOOTER_COLLISION", "warning", e.get("slide"),
            "shape '%s' intersects footer keepout zone (y_start=%s)"
            % (e.get("shape_name"), e.get("zone_y_start")),
            detail=e))
    for e in checks.get("aspect_distortions", []):
        issues.append(_issue(
            "ASPECT_DISTORTION", "warning", e.get("slide"),
            "picture '%s' stretched: display aspect %.3f vs native %.3f (%.1f%% off)"
            % (e.get("shape_name"), e.get("display_aspect") or 0,
               e.get("native_aspect") or 0, e.get("deviation_pct") or 0),
            detail=e))
    for e in checks.get("unused_placeholders", []):
        issues.append(_issue(
            "UNUSED_PLACEHOLDER", "warning", e.get("slide"),
            "placeholder '%s' (type=%s idx=%s) has no text"
            % (e.get("shape_name"), e.get("placeholder_type"),
               e.get("placeholder_idx")),
            detail=e))
    drift = checks.get("title_vertical_drift_in") or 0.0
    if drift > 0.35:
        issues.append(_issue(
            "TITLE_DRIFT", "warning", None,
            "title placeholder vertical drift %.3f in exceeds 0.35 in" % drift))
    ea_by_slide = {}
    for v in checks.get("ea_font_violations", []):
        ea_by_slide.setdefault(v.get("slide"), []).append(v)
    for sn in sorted(s for s in ea_by_slide if s is not None):
        vs = ea_by_slide[sn]
        sample = vs[0].get("sample") or ""
        issues.append(_issue(
            "EA_FONT_MISSING", "error", sn,
            "%d CJK run(s) lack a:ea font (e.g. '%s')" % (len(vs), sample),
            detail={"count": len(vs), "sample": sample}))
    for sn in checks.get("notes_missing_slides", []):
        issues.append(_issue(
            "NOTES_MISSING", "warning", sn,
            "slide %s has no notes slide or empty notes text" % sn))
    if render.get("render_status") == "failed":
        issues.append(_issue(
            "RENDER_FAILED", "error", None,
            "rendering chain failed; no PDF/PNG preview produced (see uncertainty)"))
    pc = render.get("pdf_page_count")
    if pc is not None and slide_count and pc != slide_count:
        issues.append(_issue(
            "RENDER_PAGE_MISMATCH", "error", None,
            "PDF page count %s != pptx slide count %s" % (pc, slide_count)))
    if render.get("render_status") == "rendered_pdf_and_png" and slide_count and len(render.get("slide_images") or []) != slide_count:
        issues.append(_issue("PNG_PAGE_MISMATCH", "error", None,
                             "PNG count %d != pptx slide count %d" % (len(render.get("slide_images") or []), slide_count)))
    for sn in render.get("blank_slides") or []:
        issues.append(_issue("BLANK_RENDERED_SLIDE", "error", sn, "rendered slide %s appears blank" % sn))
    for finding in (render.get("pdf_text_overlaps") or [])[:20]:
        issues.append(_issue("PDF_TEXT_OVERLAP", "error", finding.get("page") or finding.get("slide"),
                             "rendered PDF text blocks overlap", detail=finding))
    for finding in (render.get("pdf_boundary_overflows") or [])[:20]:
        issues.append(_issue("PDF_BOUNDARY_OVERFLOW", "error", finding.get("page") or finding.get("slide"),
                             "rendered PDF text crosses a page boundary", detail=finding))
    return issues


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Static PPTX audit + honest render chain + source token check.")
    ap.add_argument("--pptx", required=True, help="deck to audit")
    ap.add_argument("--plan", default=None, help="deck_plan.json")
    ap.add_argument("--paper-evidence", default=None, help="paper_evidence.json")
    ap.add_argument("--preflight", default=None, help="preflight_report.json")
    ap.add_argument("--build-report", default=None, help="build_report.json")
    ap.add_argument("--template-spec", default=None,
                    help="template_spec.json (default: <work-dir>/template_spec.json)")
    ap.add_argument("--work-dir", default=os.path.join(os.getcwd(), "work"))
    ap.add_argument("--output-dir", default=os.path.join(os.getcwd(), "output"))
    ap.add_argument("--out", required=True, help="render_audit.json output path")
    args = ap.parse_args(argv)

    unc = []
    preflight = load_json(args.preflight) if args.preflight else None
    if args.preflight and preflight is None:
        add_uncertainty(unc, "PREFLIGHT_UNREADABLE",
                        "cannot read preflight: %s" % args.preflight)
    plan = load_json(args.plan) if args.plan else None
    if args.plan and plan is None:
        add_uncertainty(unc, "PLAN_UNREADABLE", "cannot read plan: %s" % args.plan)
    paper_evidence = (
        load_json(args.paper_evidence) if args.paper_evidence else None)
    if args.paper_evidence and paper_evidence is None:
        add_uncertainty(unc, "PAPER_EVIDENCE_UNREADABLE",
                        "cannot read paper evidence: %s" % args.paper_evidence)
    build_report = (
        load_json(args.build_report) if args.build_report else None)
    if args.build_report and build_report is None:
        add_uncertainty(unc, "BUILD_REPORT_UNREADABLE",
                        "cannot read build report: %s" % args.build_report)

    template_spec = None
    ts_path = args.template_spec
    if not ts_path:
        cand = os.path.join(args.work_dir, "template_spec.json")
        if os.path.isfile(cand):
            ts_path = cand
    if ts_path:
        template_spec = load_json(ts_path)
        if template_spec is None:
            add_uncertainty(unc, "TEMPLATE_SPEC_UNREADABLE",
                            "cannot read template spec: %s" % ts_path)
    keepouts = []
    if isinstance(template_spec, dict):
        kz = template_spec.get("footer_keepout_zones")
        if isinstance(kz, list):
            keepouts = [z for z in kz if isinstance(z, dict)]
    if not keepouts:
        add_uncertainty(unc, "FOOTER_ZONES_UNKNOWN",
                        "no footer_keepout_zones available; footer-collision "
                        "check skipped")

    # 1) static pptx checks --------------------------------------------------
    checks = audit_pptx(args.pptx, keepouts, unc, template_spec=template_spec)
    slide_count = checks.get("slide_count") or 0

    if isinstance(build_report, dict):
        br_count = build_report.get("slide_count")
        if isinstance(br_count, int) and slide_count and br_count != slide_count:
            add_uncertainty(
                unc, "BUILD_REPORT_SLIDE_COUNT_MISMATCH",
                "build_report slide_count=%s but pptx has %s slides"
                % (br_count, slide_count))

    # 2) render chain ---------------------------------------------------------
    render = {
        "render_status": None,
        "soffice_path": None,
        "pdf_path": None,
        "slide_images": [],
        "blank_slides": [],
        "clipped_slides": [],
        "pdf_text_overlaps": [],
        "pdf_boundary_overflows": [],
        "pdf_page_count": None,
    }
    if not checks["file_exists"] or not checks["valid_archive"]:
        render["render_status"] = "failed"
        add_uncertainty(unc, "RENDER_SKIPPED",
                        "no valid pptx archive; rendering not attempted")
    else:
        soffice = find_soffice(preflight, unc)
        render["soffice_path"] = soffice
        if not soffice:
            render["render_status"] = "partial_missing_renderer"
            add_uncertainty(
                unc, "MISSING_RENDERER",
                "no soffice/libreoffice found (env OFFICE_RENDERER, PATH, common "
                "paths); static checks completed, no PDF/PNG previews produced")
        else:
            work_render_dir = os.path.join(args.work_dir, "render")
            pdf_work = convert_to_pdf(soffice, args.pptx, work_render_dir, unc)
            if not pdf_work:
                render["render_status"] = "failed"
            else:
                preview_dir = os.path.join(args.output_dir, "preview")
                try:
                    os.makedirs(preview_dir, exist_ok=True)
                except Exception as e:
                    add_uncertainty(unc, "PREVIEW_DIR_ERROR",
                                    "cannot create %s: %s" % (preview_dir, e))
                final_pdf = os.path.join(preview_dir, "presentation.pdf")
                try:
                    shutil.copy2(pdf_work, final_pdf)
                    render["pdf_path"] = final_pdf
                except Exception as e:
                    add_uncertainty(
                        unc, "PDF_STAGE_COPY_FAILED",
                        "could not copy %s -> %s (%s); using work-dir path"
                        % (pdf_work, final_pdf, e))
                    render["pdf_path"] = pdf_work  # honest, existing path
                pdf_for_checks = render["pdf_path"]

                pngs, engine = rasterize_pdf(pdf_for_checks, preview_dir, unc)
                render["slide_images"] = pngs
                if pngs:
                    render["render_status"] = "rendered_pdf_and_png"
                    render["blank_slides"] = detect_blank_slides(pngs, unc)
                else:
                    render["render_status"] = "pdf_only"
                    if engine is None:
                        add_uncertainty(
                            unc, "NO_RASTERIZER",
                            "neither fitz nor pdftoppm available; PDF produced "
                            "but no PNG previews")

                geo = pdf_geometry_checks(pdf_for_checks, unc)
                if geo is not None:
                    render["pdf_page_count"] = geo["pdf_page_count"]
                    render["pdf_text_overlaps"] = geo["pdf_text_overlaps"]
                    render["pdf_boundary_overflows"] = geo["pdf_boundary_overflows"]
                else:
                    render["pdf_page_count"] = pdf_page_count_fallback(
                        pdf_for_checks, render["slide_images"], unc)
                    add_uncertainty(
                        unc, "PDF_GEOMETRY_SKIPPED",
                        "fitz unavailable; pdf_text_overlaps / "
                        "pdf_boundary_overflows not computed")

    # 3) source token check ----------------------------------------------------
    if plan is None or paper_evidence is None:
        src = {"checked_tokens": 0, "missing_source_tokens": []}
        add_uncertainty(
            unc, "SOURCE_TOKEN_CHECK_SKIPPED",
            "plan or paper_evidence not provided/readable; "
            "source_token_check skipped")
    else:
        try:
            src = source_token_check(plan, paper_evidence)
        except Exception as e:  # defensive
            src = {"checked_tokens": 0, "missing_source_tokens": []}
            add_uncertainty(unc, "SOURCE_TOKEN_CHECK_ERROR",
                            "%s: %s" % (type(e).__name__, e))

    # 4) issues + final document ----------------------------------------------
    issues = build_issues(checks, render, slide_count)

    audit = {
        "schema_version": "1.0",
        "pptx_path": args.pptx,
        "generated_at": now_iso(),
        "pptx_checks": checks,
        "render": render,
        "source_token_check": src,
        "issues": issues,
        "uncertainty": unc,
    }
    ok = write_json(args.out, audit)
    if not ok:
        sys.stderr.write("[render_audit] FATAL: cannot write %s\n" % args.out)
        return 1

    fatal_input = not checks["file_exists"]
    print(
        "[render_audit] slides=%s oob=%d neg=%d footer=%d aspect=%d unused=%d "
        "ea_ok=%s notes_cov=%s drift=%.3fin render=%s missing_tokens=%d "
        "issues=%d -> %s"
        % (
            slide_count,
            len(checks["out_of_bounds"]),
            len(checks["negative_coords"]),
            len(checks["footer_collisions"]),
            len(checks["aspect_distortions"]),
            len(checks["unused_placeholders"]),
            checks["ea_font_ok"],
            checks["notes_coverage"],
            checks["title_vertical_drift_in"] or 0.0,
            render["render_status"],
            len(src.get("missing_source_tokens", [])),
            len(issues),
            args.out,
        )
    )
    return 1 if fatal_input else 0


if __name__ == "__main__":
    sys.exit(main())

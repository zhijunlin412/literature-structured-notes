#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
deck_build.py -- build orchestration: deck_plan.json -> OUT.pptx.

Part of the paper2ppt skill (see INTERFACES.md, section build_report.json).

Engine choice:
  * python-pptx when importable (probed with importlib.util.find_spec);
    ANY exception in that path is caught, recorded as a change_record of
    kind "engine_fallback", and the build is retried with the ooxml-stdlib
    engine.
  * otherwise the ooxml-stdlib engine (sibling module ``ooxml_engine``)
    is used directly.  If that module itself is unavailable, a minimal
    built-in stdlib OOXML writer keeps the pipeline alive (degraded, and
    recorded in uncertainty[]).

CLI:
    deck_build.py --plan deck_plan.json --template-spec template_spec.json
        --preflight preflight_report.json --work-dir /app/work
        --out OUT.pptx --report build_report.json

Exit codes: 0 = ok / degraded-ok, 1 = fatal input error or failed build.
Stdlib-only core; ``pptx`` and ``PIL`` are optional and probed at runtime.
"""

import argparse
import datetime
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from xml.sax.saxutils import escape as _xml_escape

# ---------------------------------------------------------------------------
# scripts-dir import + fallbacks for sibling modules
# ---------------------------------------------------------------------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

try:
    import common  # type: ignore
except Exception:  # noqa: BLE001 - fallback path is intentional
    common = None

try:
    import ooxml_engine  # type: ignore
except Exception:  # noqa: BLE001 - fallback path is intentional
    ooxml_engine = None

try:
    import pptx_version  # type: ignore
except Exception:  # noqa: BLE001
    pptx_version = None


# ---------------------------------------------------------------------------
# small shared helpers (common-first, local fallback)
# ---------------------------------------------------------------------------
def _now_iso():
    if common is not None:
        try:
            v = common.now_iso()
            if isinstance(v, str) and v:
                return v
        except Exception:
            pass
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _load_json_file(path):
    if common is not None:
        try:
            return common.load_json(path)
        except Exception:
            pass
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _write_json_file(path, obj):
    if common is not None:
        for args_ in ((path, obj), (obj, path)):
            try:
                common.write_json(*args_)
                return
            except TypeError:
                continue
            except Exception:
                break
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def _make_change_record(kind, target, detail, reason):
    if common is not None:
        try:
            r = common.make_change_record(kind=kind, target=target, detail=detail, reason=reason)
            if isinstance(r, dict):
                return r
        except Exception:
            pass
        try:
            r = common.make_change_record(kind, target, detail, reason)
            if isinstance(r, dict):
                return r
        except Exception:
            pass
    return {"kind": kind, "target": target, "detail": detail, "reason": reason}


def _add_uncertainty(container, msg):
    msg = str(msg)
    if common is not None:
        for target in (container, container.setdefault("uncertainty", [])):
            try:
                common.add_uncertainty(target, msg)
                return
            except Exception:
                continue
    container.setdefault("uncertainty", []).append(msg)


def _run_cmd(cmd, timeout=30):
    """-> (returncode, stdout, stderr); never raises."""
    if common is not None:
        try:
            r = common.run_cmd(cmd, timeout=timeout)
            if isinstance(r, dict):
                return (
                    int(r.get("returncode", r.get("rc", 1))),
                    str(r.get("stdout", "") or ""),
                    str(r.get("stderr", "") or ""),
                )
            if isinstance(r, (tuple, list)) and len(r) >= 3:
                return int(r[0]), str(r[1]), str(r[2])
            if hasattr(r, "returncode"):
                return (
                    int(r.returncode),
                    (r.stdout.decode("utf-8", "replace") if isinstance(r.stdout, bytes) else str(r.stdout or "")),
                    (r.stderr.decode("utf-8", "replace") if isinstance(r.stderr, bytes) else str(r.stderr or "")),
                )
        except Exception:
            pass
    try:
        p = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return p.returncode, p.stdout or "", p.stderr or ""
    except Exception as exc:  # noqa: BLE001
        return 1, "", str(exc)


_CJK_RE = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")


def _has_cjk(text):
    return bool(_CJK_RE.search(text or ""))


NOTE_SEGMENTS = ["transition", "talking_points", "emphasis", "qa_backup"]
BODY_SIZE_LADDER = [18, 14, 12, 11]   # pt; never below 11 for body
TITLE_SIZE_LADDER = [28, 24, 20, 18]  # pt; never below 18 for title


def _bullet_text(b):
    if isinstance(b, dict):
        return str(b.get("text") or "")
    return str(b or "")


def _bullet_level(b):
    if isinstance(b, dict):
        lvl = b.get("level")
        if isinstance(lvl, int) and not isinstance(lvl, bool) and 0 <= lvl <= 8:
            return lvl
    return 0


def _notes_segments(slide_plan):
    notes = slide_plan.get("notes")
    if not isinstance(notes, dict):
        return []
    return [str(notes.get(k) or "").strip() for k in NOTE_SEGMENTS]


def _notes_block(slide_plan):
    """Four note segments joined with a blank line between them."""
    return "\n\n".join(s for s in _notes_segments(slide_plan) if s)


def _estimate_capacity(placeholder):
    cap = placeholder.get("estimated_max_chars")
    if isinstance(cap, (int, float)) and not isinstance(cap, bool) and cap > 0:
        return int(cap)
    cx, cy = placeholder.get("cx"), placeholder.get("cy")
    if (
        isinstance(cx, (int, float))
        and isinstance(cy, (int, float))
        and cx > 0
        and cy > 0
    ):
        if common is not None:
            for args_ in ((cx, cy), (placeholder,)):
                try:
                    v = int(common.estimate_text_capacity(*args_))
                    if v > 0:
                        return v
                except Exception:
                    continue
        ptype = placeholder.get("type") or ""
        if ptype in ("title", "ctrTitle", "subTitle"):
            return max(20, int((cx / 914400.0) * 14))
        return max(20, int((cx / 914400.0) * (cy / 914400.0) * 14))
    return None


def _choose_font_size(total_chars, capacity, ladder):
    """-> (size_pt|None, shrunk, still_overflow).  None size = leave default."""
    if not capacity or capacity <= 0 or total_chars <= 0:
        return None, False, False
    base = float(ladder[0])
    if total_chars <= capacity:
        return None, False, False
    for size in ladder:
        if total_chars <= capacity * (base / size):
            return size, True, False
    return ladder[-1], True, True


def _spec_layout_by_name(template_spec, name):
    if not isinstance(template_spec, dict) or not name:
        return None
    name_cf = str(name).strip().casefold()
    for lay in template_spec.get("layouts") or []:
        if str(lay.get("name") or "").strip().casefold() == name_cf:
            return lay
    return None


def _spec_placeholder_capacity(spec_layout, ph_types):
    if not spec_layout:
        return None
    for ph in spec_layout.get("placeholders") or []:
        if (ph.get("type") or "") in ph_types:
            return _estimate_capacity(ph)
    return None


def _slide_size(template_spec, default=(12192000, 6858000)):
    if isinstance(template_spec, dict):
        sz = template_spec.get("slide_size") or {}
        cx, cy = sz.get("cx"), sz.get("cy")
        if isinstance(cx, int) and isinstance(cy, int) and cx > 0 and cy > 0:
            return cx, cy
    return default


def _keepout_y(template_spec, slide_h):
    best = None
    if isinstance(template_spec, dict):
        for z in template_spec.get("footer_keepout_zones") or []:
            if isinstance(z, dict):
                ys = z.get("y_start")
                if isinstance(ys, (int, float)) and ys > 0:
                    best = int(ys) if best is None else min(best, int(ys))
    return best if best is not None else int(slide_h * 0.94)


# ---------------------------------------------------------------------------
# font audit (fc-list probing; record only, never substitute)
# ---------------------------------------------------------------------------
def _font_families(preflight, report):
    """-> list[str] of fontconfig families, or None when undeterminable."""
    caps = (preflight or {}).get("capabilities") or {}
    fonts = caps.get("fonts") or {}
    fams = fonts.get("families")
    if isinstance(fams, list) and fams:
        return [str(f) for f in fams]
    fc_list = (caps.get("binaries") or {}).get("fc_list") or shutil.which("fc-list")
    if not fc_list:
        return None
    rc, out, _err = _run_cmd([str(fc_list), ":", "family"], timeout=30)
    if rc != 0 or not out.strip():
        return None
    fams = set()
    for line in out.splitlines():
        for part in line.split(","):
            part = part.strip()
            if part:
                fams.add(part)
    return sorted(fams)


def _font_audit(template_spec, preflight, extra_requested, report):
    theme = (template_spec or {}).get("theme") or {}
    requested = []
    for key in ("major_font", "minor_font", "ea_major", "ea_minor"):
        v = theme.get(key)
        if v and str(v).strip() and str(v) not in requested:
            requested.append(str(v))
    for v in extra_requested:
        if v and str(v).strip() and str(v) not in requested:
            requested.append(str(v))
    fams = _font_families(preflight, report)
    audit = []
    for f in requested:
        if fams is None:
            audit.append(
                {
                    "requested": f,
                    "available": None,
                    "note": "no font inventory (fc-list unavailable); font name "
                    "kept verbatim so PowerPoint can resolve it at render time",
                }
            )
            continue
        f_cf = f.casefold()
        ok = any(f_cf in fam.casefold() or fam.casefold() in f_cf for fam in fams)
        audit.append(
            {
                "requested": f,
                "available": bool(ok),
                "note": "found in fontconfig inventory"
                if ok
                else "not found locally; recorded only, never substituted "
                "(template font name kept for renderer-side resolution)",
            }
        )
    return audit


# ---------------------------------------------------------------------------
# python-pptx engine
# ---------------------------------------------------------------------------
def _build_with_python_pptx(plan, template_spec, preflight, out_pptx, work_dir):
    from pptx import Presentation  # noqa: PLC0415
    from pptx.util import Emu, Inches, Pt  # noqa: PLC0415
    from pptx.oxml.ns import qn  # noqa: PLC0415

    try:
        from pptx.enum.shapes import PP_PLACEHOLDER  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        PP_PLACEHOLDER = None
    try:
        from PIL import Image  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        Image = None

    report = {
        "schema_version": "1.0",
        "status": "failed",
        "engine": "python-pptx",
        "out_pptx": out_pptx,
        "slide_count": 0,
        "template_used": None,
        "layouts_used": [],
        "font_audit": [],
        "change_records": [],
        "uncertainty": [],
        "warnings": [],
    }
    change_records = report["change_records"]
    warnings_ = report["warnings"]

    case = (preflight or {}).get("case") or {}
    mode = str(plan.get("mode") or case.get("mode") or "").strip()
    starting_deck = case.get("starting_deck")
    template_path = None
    if isinstance(template_spec, dict) and template_spec.get("present"):
        template_path = template_spec.get("file")
    if not template_path:
        template_path = case.get("template_pptx")

    slide_w, slide_h = _slide_size(template_spec)

    adapt = False
    template_used = None
    if mode == "adapt_starting_deck":
        if starting_deck and os.path.isfile(str(starting_deck)):
            adapt = True
            template_used = str(starting_deck)
        else:
            _add_uncertainty(
                report,
                "mode=adapt_starting_deck but starting deck %r not found; "
                "building a fresh deck instead" % (starting_deck,),
            )
            warnings_.append(
                "starting deck not found; fell back to creating a new deck"
            )

    if adapt:
        prs = Presentation(template_used)
    elif template_path and os.path.isfile(str(template_path)):
        template_used = str(template_path)
        prs = Presentation(template_used)
    else:
        prs = Presentation()  # default blank 16:9 deck
        prs.slide_width = Emu(int(slide_w))
        prs.slide_height = Emu(int(slide_h))
        if template_path:
            _add_uncertainty(
                report, "template %r not readable; used default 16:9 deck" % template_path
            )
    report["template_used"] = template_used

    # honor template_spec slide size
    try:
        prs.slide_width = Emu(int(slide_w))
        prs.slide_height = Emu(int(slide_h))
    except Exception:  # noqa: BLE001
        pass
    slide_w, slide_h = int(prs.slide_width), int(prs.slide_height)
    keepout = _keepout_y(template_spec, slide_h)

    theme = (template_spec or {}).get("theme") or {}
    ea_font = theme.get("ea_minor") or theme.get("ea_major") or "Noto Sans CJK SC"
    ea_applied = set()

    def apply_ea(run):
        """Ensure a:ea typeface on a run that contains CJK text."""
        try:
            text = run.text or ""
        except Exception:  # noqa: BLE001
            text = ""
        if not text or not _has_cjk(text):
            return
        try:
            rPr = run._r.get_or_add_rPr()
            if rPr.find(qn("a:ea")) is not None:
                return
            ea = rPr.makeelement(qn("a:ea"), {"typeface": str(ea_font)})
            latin = rPr.find(qn("a:latin"))
            if latin is not None:
                latin.addnext(ea)
            else:
                rPr.append(ea)
            ea_applied.add(str(ea_font))
        except Exception:  # noqa: BLE001
            pass

    # ---- layout selection --------------------------------------------------
    try:
        prs_layouts = list(prs.slide_layouts)
    except Exception:  # noqa: BLE001
        prs_layouts = []
        try:
            for master in prs.slide_masters:
                prs_layouts.extend(list(master.slide_layouts))
        except Exception:  # noqa: BLE001
            prs_layouts = []

    def resolve_layout(slide_plan):
        ref = slide_plan.get("layout")
        role = str(slide_plan.get("role") or "")
        sn = slide_plan.get("slide_number")
        chosen = None
        if isinstance(ref, bool):
            ref = None
        if isinstance(ref, int) and prs_layouts:
            if 0 <= ref < len(prs_layouts):
                chosen = prs_layouts[ref]
        elif isinstance(ref, str) and ref.strip():
            ref_cf = ref.strip().casefold()
            for lay in prs_layouts:
                if str(getattr(lay, "name", "") or "").strip().casefold() == ref_cf:
                    chosen = lay
                    break
            if chosen is None:
                spec_lay = _spec_layout_by_name(template_spec, ref)
                if spec_lay is not None:
                    idx = spec_lay.get("index")
                    if isinstance(idx, int) and 0 <= idx < len(prs_layouts):
                        chosen = prs_layouts[idx]
        if chosen is None:
            rec = (template_spec or {}).get("recommendations") or {}
            rec_idx = rec.get("title_layout") if role == "title" else rec.get("content_layout")
            if not isinstance(rec_idx, int) or not (0 <= rec_idx < len(prs_layouts)):
                rec_idx = 1 if len(prs_layouts) > 1 else 0
            if ref is not None:
                change_records.append(
                    _make_change_record(
                        "layout_fallback",
                        "slide_%s" % sn,
                        "layout %r not found in presentation; used recommended "
                        "layout index %s" % (ref, rec_idx),
                        "layout reference unresolved at build time",
                    )
                )
            if prs_layouts:
                chosen = prs_layouts[rec_idx]
        if chosen is None:
            raise RuntimeError("no slide layouts available in presentation")
        return chosen

    # ---- placeholder helpers ------------------------------------------------
    def ph_type(shape):
        try:
            return shape.placeholder_format.type
        except Exception:  # noqa: BLE001
            return None

    def find_placeholder(slide, want_types, exclude_idxs=()):
        for ph in slide.placeholders:
            try:
                idx = ph.placeholder_format.idx
            except Exception:  # noqa: BLE001
                continue
            if idx in exclude_idxs:
                continue
            t = ph_type(ph)
            if PP_PLACEHOLDER is not None and t in want_types:
                return ph
        return None

    def remove_placeholder(ph):
        try:
            el = ph._element
            el.getparent().remove(el)
            return True
        except Exception:  # noqa: BLE001
            return False

    def fill_text_frame(tf, bullets, size):
        tf.clear()
        try:
            tf.word_wrap = True
        except Exception:  # noqa: BLE001
            pass
        for i, b in enumerate(bullets):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            try:
                p.level = _bullet_level(b)
            except Exception:  # noqa: BLE001
                pass
            run = p.add_run()
            run.text = _bullet_text(b)
            if size is not None:
                run.font.size = Pt(size)
            apply_ea(run)

    def set_title(slide, headline, capacity):
        title_shape = slide.shapes.title
        if title_shape is None:
            if not headline:
                return None
            # layout has no title placeholder: fall back to a plain textbox
            tb = slide.shapes.add_textbox(
                int(slide_w * 0.05), int(slide_h * 0.04),
                int(slide_w * 0.90), int(slide_h * 0.14),
            )
            run = tb.text_frame.paragraphs[0].add_run()
            run.text = headline
            run.font.size = Pt(28)
            run.font.bold = True
            apply_ea(run)
            _add_uncertainty(
                report, "a layout had no title placeholder; headline placed in "
                "a plain textbox"
            )
            return None
        tf = title_shape.text_frame
        tf.clear()
        run = tf.paragraphs[0].add_run()
        run.text = headline
        size, shrunk, still = _choose_font_size(len(headline), capacity, TITLE_SIZE_LADDER)
        if size is not None:
            run.font.size = Pt(size)
        apply_ea(run)
        if still:
            warnings_.append(
                "title %r exceeds estimated capacity even at 18pt" % headline[:40]
            )
        return title_shape

    def add_notes(slide, slide_plan):
        block = _notes_block(slide_plan)
        if not block:
            return
        try:
            slide.notes_slide.notes_text_frame.text = block
        except Exception as exc:  # noqa: BLE001
            _add_uncertainty(report, "notes not written for a slide: %s" % exc)

    def figure_box(slide, slide_plan, has_bullets, used_idxs):
        # prefer an unused picture placeholder's geometry
        pic_ph = None
        if PP_PLACEHOLDER is not None:
            pic_ph = find_placeholder(
                slide, (PP_PLACEHOLDER.PICTURE,), exclude_idxs=used_idxs
            )
        if pic_ph is not None:
            try:
                box = (int(pic_ph.left), int(pic_ph.top), int(pic_ph.width), int(pic_ph.height))
                used_idxs.add(pic_ph.placeholder_format.idx)
                remove_placeholder(pic_ph)
                return box
            except Exception:  # noqa: BLE001
                pass
        top = int(slide_h * 0.22)
        bottom = keepout
        if has_bullets:
            left, width = int(slide_w * 0.55), int(slide_w * 0.40)
        else:
            left, width = int(slide_w * 0.15), int(slide_w * 0.70)
        height = max(1, bottom - top)
        fig = slide_plan.get("figure") or {}
        mhi = fig.get("max_height_in")
        if isinstance(mhi, (int, float)) and mhi > 0:
            height = min(height, int(Inches(float(mhi))))
        return left, top, width, height

    def add_figure(slide, slide_plan, has_bullets, used_idxs):
        fig = slide_plan.get("figure")
        if not isinstance(fig, dict):
            return
        path = str(fig.get("asset_path") or "").strip()
        if not path:
            return
        if not os.path.isfile(path):
            _add_uncertainty(report, "figure asset missing at build time: %s" % path)
            warnings_.append("figure asset %r missing; image skipped" % path)
            return
        left, top, width, height = figure_box(slide, slide_plan, has_bullets, used_idxs)
        if top + height > keepout:
            height = max(1, keepout - top)
            warnings_.append("figure compressed to stay above footer keepout zone")
            change_records.append(
                _make_change_record(
                    "keepout_compress",
                    "slide_%s" % slide_plan.get("slide_number"),
                    "figure height reduced so y+cy <= keepout_y (%d EMU)" % keepout,
                    "footer keepout zone must remain uncovered",
                )
            )
        box = (left, top, width, height)
        img_size = None
        if Image is not None:
            try:
                with Image.open(path) as im:
                    img_size = im.size
            except Exception:  # noqa: BLE001
                img_size = None
        if img_size and img_size[0] > 0 and img_size[1] > 0:
            iw, ih = img_size
            scale = min(width / float(iw), height / float(ih))
            pw, ph_ = max(1, int(iw * scale)), max(1, int(ih * scale))
            pl = int(left + (width - pw) / 2)
            pt_ = int(top + (height - ph_) / 2)
            pic = slide.shapes.add_picture(path, pl, pt_, pw, ph_)
        else:
            _add_uncertainty(
                report, "PIL unavailable or unreadable image; aspect fit "
                "computed from the inserted picture shape"
            )
            pic = slide.shapes.add_picture(path, left, top, width=width)
            if pic.height > height:
                new_h = height
                new_w = max(1, int(pic.width * (new_h / float(pic.height))))
                pic.height, pic.width = int(new_h), int(new_w)
            pic.left = int(left + (width - pic.width) / 2)
            pic.top = int(top + (height - pic.height) / 2)
        caption = str(fig.get("caption") or "").strip()
        if caption:
            cap_top = pic.top + pic.height + int(Inches(0.05))
            cap_h = int(Inches(0.35))
            if cap_top + cap_h <= keepout:
                tb = slide.shapes.add_textbox(pic.left, cap_top, pic.width, cap_h)
                tf = tb.text_frame
                tf.word_wrap = True
                run = tf.paragraphs[0].add_run()
                run.text = caption
                run.font.size = Pt(11)
                run.font.italic = True
                apply_ea(run)

    def add_table_shape(slide, slide_plan, has_bullets, used_idxs):
        tbl_plan = slide_plan.get("table")
        if not isinstance(tbl_plan, dict):
            return
        headers = [str(h) for h in (tbl_plan.get("headers") or [])]
        rows = tbl_plan.get("rows") or []
        norm_rows = []
        for r in rows:
            if isinstance(r, (list, tuple)):
                norm_rows.append([str(c) for c in r])
            else:
                norm_rows.append([str(r)])
        n_cols = max([len(headers)] + [len(r) for r in norm_rows] + [1])
        n_rows = 1 + len(norm_rows)
        headers = (headers + [""] * n_cols)[:n_cols]
        norm_rows = [(r + [""] * n_cols)[:n_cols] for r in norm_rows]

        tbl_ph = None
        if PP_PLACEHOLDER is not None:
            tbl_ph = find_placeholder(
                slide, (PP_PLACEHOLDER.TABLE, PP_PLACEHOLDER.OBJECT), exclude_idxs=used_idxs
            )
        if tbl_ph is not None:
            try:
                left, top = int(tbl_ph.left), int(tbl_ph.top)
                width, height = int(tbl_ph.width), int(tbl_ph.height)
                used_idxs.add(tbl_ph.placeholder_format.idx)
                remove_placeholder(tbl_ph)
            except Exception:  # noqa: BLE001
                tbl_ph = None
        if tbl_ph is None:
            left = int(slide_w * 0.05)
            width = int(slide_w * 0.90)
            top = int(slide_h * (0.45 if has_bullets else 0.28))
            height = int(Inches(0.35)) * n_rows
        if top + height > keepout:
            height = max(int(Inches(0.3)), keepout - top)
            warnings_.append("table compressed to stay above footer keepout zone")
            change_records.append(
                _make_change_record(
                    "keepout_compress",
                    "slide_%s" % slide_plan.get("slide_number"),
                    "table height reduced so y+cy <= keepout_y (%d EMU)" % keepout,
                    "footer keepout zone must remain uncovered",
                )
            )
        gf = slide.shapes.add_table(n_rows, n_cols, left, top, width, height)
        table = gf.table
        try:
            for c in range(n_cols):
                table.columns[c].width = Emu(int(width / n_cols))
        except Exception:  # noqa: BLE001
            pass
        highlight = tbl_plan.get("highlight_row")
        for c in range(n_cols):
            cell = table.cell(0, c)
            cell.text = headers[c]
            for p in cell.text_frame.paragraphs:
                for run in p.runs:
                    run.font.bold = True
                    run.font.size = Pt(11)
                    apply_ea(run)
        for ri, row in enumerate(norm_rows, start=1):
            for c in range(n_cols):
                cell = table.cell(ri, c)
                cell.text = row[c]
                for p in cell.text_frame.paragraphs:
                    for run in p.runs:
                        run.font.size = Pt(11)
                        if isinstance(highlight, int) and highlight == ri:
                            run.font.bold = True
                        apply_ea(run)

    def cleanup_unused_placeholders(slide, used_idxs, slide_plan):
        removed = 0
        for ph in list(slide.placeholders):
            try:
                idx = ph.placeholder_format.idx
            except Exception:  # noqa: BLE001
                continue
            if idx in used_idxs:
                continue
            if remove_placeholder(ph):
                removed += 1
        if removed:
            change_records.append(
                _make_change_record(
                    "remove_unused_placeholders",
                    "slide_%s" % slide_plan.get("slide_number"),
                    "removed %d unused layout placeholder(s) from the slide" % removed,
                    "unused layout placeholders must be removed/emptied",
                )
            )

    # ---- adapt_starting_deck text replacement (format-preserving) ----------
    def replace_frame_single(tf, text):
        paras = list(tf.paragraphs)
        if not paras:
            run = tf.add_paragraph().add_run()
            run.text = text
            apply_ea(run)
            return
        for i, p in enumerate(paras):
            if i == 0:
                runs = list(p.runs)
                if runs:
                    runs[0].text = text  # keep run formatting, only change text
                    apply_ea(runs[0])
                    for r in runs[1:]:
                        r.text = ""
                else:
                    run = p.add_run()
                    run.text = text
                    apply_ea(run)
            else:
                try:
                    p._p.getparent().remove(p._p)
                except Exception:  # noqa: BLE001
                    pass

    def replace_frame_bullets(tf, bullets):
        paras = list(tf.paragraphs)
        if not bullets:
            replace_frame_single(tf, "")
            return
        while len(paras) < len(bullets):
            tf.add_paragraph()
            paras = list(tf.paragraphs)
        for i, p in enumerate(paras):
            if i < len(bullets):
                b = bullets[i]
                try:
                    p.level = _bullet_level(b)
                except Exception:  # noqa: BLE001
                    pass
                runs = list(p.runs)
                if runs:
                    runs[0].text = _bullet_text(b)  # keep run formatting
                    apply_ea(runs[0])
                    for r in runs[1:]:
                        r.text = ""
                else:
                    run = p.add_run()
                    run.text = _bullet_text(b)
                    apply_ea(run)
            else:
                try:
                    p._p.getparent().remove(p._p)
                except Exception:  # noqa: BLE001
                    pass

    # ---- main per-slide loop -------------------------------------------------
    slides_plan = plan.get("slides") or []
    built = 0
    for slide_plan in slides_plan:
        sn = slide_plan.get("slide_number")
        try:
            headline = str(slide_plan.get("headline") or "")
            bullets = slide_plan.get("bullets") or []
            tsi = slide_plan.get("target_slide_index")
            existing = list(prs.slides)
            if (
                adapt
                and isinstance(tsi, int)
                and not isinstance(tsi, bool)
                and 0 <= tsi < len(existing)
            ):
                slide = existing[tsi]
                title_shape = slide.shapes.title
                if title_shape is not None and headline:
                    replace_frame_single(title_shape.text_frame, headline)
                body_ph = None
                if PP_PLACEHOLDER is not None:
                    body_ph = find_placeholder(
                        slide, (PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT)
                    )
                if body_ph is None:
                    title_el = title_shape._element if title_shape is not None else None
                    for ph in slide.placeholders:
                        if title_el is not None and ph._element is title_el:
                            continue
                        if getattr(ph, "has_text_frame", False):
                            body_ph = ph
                            break
                used_idxs = set()
                if title_shape is not None:
                    try:
                        used_idxs.add(title_shape.placeholder_format.idx)
                    except Exception:
                        pass
                if body_ph is not None:
                    replace_frame_bullets(body_ph.text_frame, bullets)
                    try:
                        used_idxs.add(body_ph.placeholder_format.idx)
                    except Exception:
                        pass
                    if slide_plan.get("figure") and bullets:
                        body_ph.width = Emu(int(slide_w * 0.50))
                if isinstance(slide_plan.get("figure"), dict):
                    add_figure(slide, slide_plan, bool(bullets), used_idxs)
                if isinstance(slide_plan.get("table"), dict):
                    add_table_shape(slide, slide_plan, bool(bullets), used_idxs)
                add_notes(slide, slide_plan)
                report["layouts_used"].append("existing:%d" % tsi)
                change_records.append(
                    _make_change_record(
                        "adapt_replace",
                        "slide_%s" % tsi,
                        "replaced title/body text of existing slide "
                        "(run formatting preserved)",
                        "adapt_starting_deck mode",
                    )
                )
                built += 1
                continue

            layout = resolve_layout(slide_plan)
            layout_name = str(getattr(layout, "name", "") or "")
            report["layouts_used"].append(layout_name or "?")
            slide = prs.slides.add_slide(layout)
            used_idxs = set()

            spec_lay = _spec_layout_by_name(template_spec, layout_name)
            cap_title = _spec_placeholder_capacity(spec_lay, ("title", "ctrTitle"))
            cap_body = _spec_placeholder_capacity(spec_lay, ("body",))

            title_shape = set_title(slide, headline, cap_title)
            if title_shape is not None:
                used_idxs.add(title_shape.placeholder_format.idx)

            body_ph = None
            if PP_PLACEHOLDER is not None:
                body_ph = find_placeholder(
                    slide,
                    (PP_PLACEHOLDER.BODY, PP_PLACEHOLDER.OBJECT),
                    exclude_idxs=used_idxs,
                )
            if body_ph is None:
                for ph in slide.placeholders:
                    try:
                        idx = ph.placeholder_format.idx
                    except Exception:  # noqa: BLE001
                        continue
                    if idx in used_idxs:
                        continue
                    if getattr(ph, "has_text_frame", False):
                        body_ph = ph
                        break

            total_chars = sum(len(_bullet_text(b)) for b in bullets)
            body_size, shrunk, still = _choose_font_size(total_chars, cap_body, BODY_SIZE_LADDER)
            if bullets:
                if body_ph is not None:
                    used_idxs.add(body_ph.placeholder_format.idx)
                    fill_text_frame(body_ph.text_frame, bullets, body_size)
                else:
                    left = int(slide_w * 0.07)
                    top = int(slide_h * 0.22)
                    width = int(slide_w * 0.86)
                    height = max(1, keepout - top)
                    tb = slide.shapes.add_textbox(left, top, width, height)
                    fill_text_frame(tb.text_frame, bullets, body_size)
                if shrunk:
                    warnings_.append(
                        "slide %s body text shrunk to %dpt to fit estimated "
                        "capacity" % (sn, body_size)
                    )
                    change_records.append(
                        _make_change_record(
                            "font_shrink",
                            "slide_%s" % sn,
                            "body font reduced on the 18/14/12/11 ladder to %dpt "
                            "(%d chars vs capacity %s)" % (body_size, total_chars, cap_body),
                            "estimated overflow; content never dropped",
                        )
                    )
                if still:
                    warnings_.append(
                        "slide %s body text still exceeds capacity at 11pt "
                        "(floor); content kept" % sn
                    )

            has_fig = isinstance(slide_plan.get("figure"), dict) and slide_plan["figure"].get(
                "asset_path"
            )
            if has_fig:
                if body_ph is not None and bullets:
                    try:
                        body_ph.width = Emu(int(slide_w * 0.50))
                    except Exception:  # noqa: BLE001
                        pass
                add_figure(slide, slide_plan, bool(bullets), used_idxs)
            add_table_shape(slide, slide_plan, bool(bullets), used_idxs)
            add_notes(slide, slide_plan)
            cleanup_unused_placeholders(slide, used_idxs, slide_plan)
            built += 1
        except Exception as exc:  # noqa: BLE001 - isolate per-slide failures
            warnings_.append("slide %s failed to build: %s: %s" % (sn, type(exc).__name__, exc))
            change_records.append(
                _make_change_record(
                    "slide_build_error",
                    "slide_%s" % sn,
                    "%s: %s" % (type(exc).__name__, exc),
                    "per-slide failure isolated; build continued",
                )
            )

    out_dir = os.path.dirname(os.path.abspath(out_pptx))
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    prs.save(out_pptx)
    if not os.path.isfile(out_pptx):
        raise RuntimeError("Presentation.save() produced no file at %r" % out_pptx)

    report["slide_count"] = len(prs.slides)
    report["font_audit"] = _font_audit(template_spec, preflight, sorted(ea_applied), report)
    report["status"] = "completed" if built == len(slides_plan) else "partial"
    return report


# ---------------------------------------------------------------------------
# minimal built-in OOXML (stdlib zipfile) fallback engine
# ---------------------------------------------------------------------------
_NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
_REL_DOC = _NS_R + "/officeDocument"
_REL_SLIDE = _NS_R + "/slide"
_REL_LAYOUT = _NS_R + "/slideLayout"
_REL_MASTER = _NS_R + "/slideMaster"
_REL_NOTES_SLIDE = _NS_R + "/notesSlide"
_REL_NOTES_MASTER = _NS_R + "/notesMaster"
_REL_THEME = _NS_R + "/theme"
_REL_IMAGE = _NS_R + "/image"
_CT = "application/vnd.openxmlformats-officedocument"

_THEME_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<a:theme xmlns:a="%(A)s" name="Minimal">
<a:themeElements>
<a:clrScheme name="Minimal">
<a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>
<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>
<a:dk2><a:srgbClr val="1F497D"/></a:dk2>
<a:lt2><a:srgbClr val="EEECE1"/></a:lt2>
<a:accent1><a:srgbClr val="4F81BD"/></a:accent1>
<a:accent2><a:srgbClr val="C0504D"/></a:accent2>
<a:accent3><a:srgbClr val="9BBB59"/></a:accent3>
<a:accent4><a:srgbClr val="8064A2"/></a:accent4>
<a:accent5><a:srgbClr val="4BACC6"/></a:accent5>
<a:accent6><a:srgbClr val="F79646"/></a:accent6>
<a:hlink><a:srgbClr val="0000FF"/></a:hlink>
<a:folHlink><a:srgbClr val="800080"/></a:folHlink>
</a:clrScheme>
<a:fontScheme name="Minimal">
<a:majorFont><a:latin typeface="Calibri Light"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>
<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>
</a:fontScheme>
<a:fmtScheme name="Minimal">
<a:fillStyleLst>
<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
</a:fillStyleLst>
<a:lnStyleLst>
<a:ln w="9525" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>
<a:ln w="25400" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>
<a:ln w="38100" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/></a:ln>
</a:lnStyleLst>
<a:effectStyleLst>
<a:effectStyle><a:effectLst/></a:effectStyle>
<a:effectStyle><a:effectLst/></a:effectStyle>
<a:effectStyle><a:effectLst/></a:effectStyle>
</a:effectStyleLst>
<a:bgFillStyleLst>
<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
</a:bgFillStyleLst>
</a:fmtScheme>
</a:themeElements>
</a:theme>
"""

_MASTER_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldMaster xmlns:a="%(A)s" xmlns:r="%(R)s" xmlns:p="%(P)s">
<p:cSld><p:spTree>
<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
<p:grpSpPr/>
</p:spTree></p:cSld>
<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>
<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>
<p:txStyles>
<p:titleStyle><a:lvl1pPr algn="ctr"><a:defRPr sz="4400" b="1"/></a:lvl1pPr></p:titleStyle>
<p:bodyStyle><a:lvl1pPr><a:defRPr sz="1800"/></a:lvl1pPr></p:bodyStyle>
<p:otherStyle><a:lvl1pPr><a:defRPr sz="1800"/></a:lvl1pPr></p:otherStyle>
</p:txStyles>
</p:sldMaster>
"""

_LAYOUT_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldLayout xmlns:a="%(A)s" xmlns:r="%(R)s" xmlns:p="%(P)s" type="blank" preserve="1">
<p:cSld name="Blank"><p:spTree>
<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
<p:grpSpPr/>
</p:spTree></p:cSld>
<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>
</p:sldLayout>
"""

_NOTES_MASTER_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:notesMaster xmlns:a="%(A)s" xmlns:r="%(R)s" xmlns:p="%(P)s">
<p:cSld><p:spTree>
<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
<p:grpSpPr/>
<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image Placeholder 1"/><p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr><p:nvPr><p:ph type="sldImg" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>
<p:sp><p:nvSpPr><p:cNvPr id="3" name="Notes Placeholder 2"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="body" idx="2"/></p:nvPr></p:nvSpPr><p:spPr/>
<p:txBody><a:bodyPr vert="horz" lIns="91440" tIns="45720" rIns="91440" bIns="45720" rtlCol="1"/><a:lstStyle/><a:p><a:endParaRPr lang="en-US"/></a:p></p:txBody></p:sp>
</p:spTree></p:cSld>
<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>
<p:notesStyle>
<a:lvl1pPr><a:defRPr sz="1200"/></a:lvl1pPr>
<a:lvl2pPr><a:defRPr sz="1200"/></a:lvl2pPr>
<a:lvl3pPr><a:defRPr sz="1200"/></a:lvl3pPr>
<a:lvl4pPr><a:defRPr sz="1200"/></a:lvl4pPr>
<a:lvl5pPr><a:defRPr sz="1200"/></a:lvl5pPr>
<a:lvl6pPr><a:defRPr sz="1200"/></a:lvl6pPr>
<a:lvl7pPr><a:defRPr sz="1200"/></a:lvl7pPr>
<a:lvl8pPr><a:defRPr sz="1200"/></a:lvl8pPr>
<a:lvl9pPr><a:defRPr sz="1200"/></a:lvl9pPr>
</p:notesStyle>
</p:notesMaster>
"""


def _mm_rels(entries):
    """entries: list of (rid, type, target)."""
    parts = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>']
    parts.append('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">')
    for rid, rtype, target in entries:
        parts.append(
            '<Relationship Id="%s" Type="%s" Target="%s"/>' % (rid, rtype, target)
        )
    parts.append("</Relationships>")
    return "\n".join(parts)


def _mm_run(text, sz, bold=False, italic=False, ea_font=None):
    props = ' lang="en-US" sz="%d" dirty="0"' % sz
    if bold:
        props += ' b="1"'
    if italic:
        props += ' i="1"'
    inner = ""
    if ea_font and _has_cjk(text):
        inner = '<a:ea typeface="%s"/>' % _xml_escape(str(ea_font), {'"': "&quot;"})
    return "<a:r><a:rPr%s>%s</a:rPr><a:t>%s</a:t></a:r>" % (props, inner, _xml_escape(text))


def _mm_paragraph(text, sz, level=0, bold=False, bullet=True, ea_font=None):
    if bullet:
        marl = 228600 + 228600 * level
        ppr = '<a:pPr marL="%d" indent="-228600" lvl="%d"><a:buChar char="\u2022"/></a:pPr>' % (
            marl,
            level,
        )
    else:
        ppr = "<a:pPr><a:buNone/></a:pPr>"
    return "<a:p>%s%s</a:p>" % (ppr, _mm_run(text, sz, bold=bold, ea_font=ea_font))


def _mm_text_sp(sp_id, name, x, y, cx, cy, paragraphs_xml, font_sz, bold=False):
    return (
        '<p:sp><p:nvSpPr><p:cNvPr id="%d" name="%s"/>'
        "<p:cNvSpPr><a:spLocks noGrp=\"1\"/></p:cNvSpPr><p:nvPr/></p:nvSpPr>"
        '<p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>'
        '<p:txBody><a:bodyPr wrap="square"/><a:lstStyle/>%s</p:txBody></p:sp>'
        % (sp_id, _xml_escape(name, {'"': "&quot;"}), x, y, cx, cy, paragraphs_xml)
    )


def _mm_table_graphicframe(sp_id, x, y, cx, cy, headers, rows, col_w, ea_font=None):
    grid = "".join('<a:gridCol w="%d"/>' % col_w for _ in headers)
    trs = []
    hdr_cells = "".join(
        "<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p>%s</a:p></a:txBody><a:tcPr/></a:tc>"
        % _mm_run(h, 1100, bold=True, ea_font=ea_font)
        for h in headers
    )
    trs.append('<a:tr h="370840">%s</a:tr>' % hdr_cells)
    for row in rows:
        cells = "".join(
            "<a:tc><a:txBody><a:bodyPr/><a:lstStyle/><a:p>%s</a:p></a:txBody><a:tcPr/></a:tc>"
            % _mm_run(c, 1100, ea_font=ea_font)
            for c in row
        )
        trs.append('<a:tr h="370840">%s</a:tr>' % cells)
    return (
        '<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="%d" name="Table %d"/>'
        '<p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr>'
        "<p:nvPr/></p:nvGraphicFramePr>"
        '<p:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></p:xfrm>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
        '<a:tbl><a:tblPr firstRow="1" bandRow="1"/><a:tblGrid>%s</a:tblGrid>%s</a:tbl>'
        "</a:graphicData></a:graphic></p:graphicFrame>"
        % (sp_id, sp_id, x, y, cx, cy, grid, "".join(trs))
    )


def _mm_picture(sp_id, rid, x, y, cx, cy, name):
    return (
        '<p:pic><p:nvPicPr><p:cNvPr id="%d" name="%s"/>'
        '<p:cNvPicPr><a:picLocks noChangeAspect="1"/></p:cNvPicPr><p:nvPr/></p:nvPicPr>'
        '<p:blipFill><a:blip r:embed="%s"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
        '<p:spPr><a:xfrm><a:off x="%d" y="%d"/><a:ext cx="%d" cy="%d"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
        % (sp_id, _xml_escape(name, {'"': "&quot;"}), rid, x, y, cx, cy)
    )


def _image_ext_ct(path):
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    return {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "gif": "image/gif",
        "bmp": "image/bmp",
        "tif": "image/tiff",
        "tiff": "image/tiff",
    }.get(ext, "image/png"), ext or "png"


def _minimal_ooxml_write(out_pptx, slide_bodies, slide_w, slide_h, keepout, ea_font,
                         report):
    """slide_bodies: list of dicts with keys headline, bullets, notes, figure,
    table.  Writes a valid minimal .pptx package."""
    ns = {"A": _NS_A, "R": _NS_R, "P": _NS_P}
    n = len(slide_bodies)

    content_types = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Default Extension="png" ContentType="image/png"/>',
        '<Default Extension="jpg" ContentType="image/jpeg"/>',
        '<Default Extension="jpeg" ContentType="image/jpeg"/>',
        '<Default Extension="gif" ContentType="image/gif"/>',
        '<Default Extension="bmp" ContentType="image/bmp"/>',
        '<Override PartName="/ppt/presentation.xml" ContentType="%s.presentationml.presentation.main+xml"/>' % _CT,
        '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="%s.presentationml.slideMaster+xml"/>' % _CT,
        '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="%s.presentationml.slideLayout+xml"/>' % _CT,
        '<Override PartName="/ppt/notesMasters/notesMaster1.xml" ContentType="%s.presentationml.notesMaster+xml"/>' % _CT,
        '<Override PartName="/ppt/theme/theme1.xml" ContentType="%s.theme+xml"/>' % _CT,
    ]
    for i in range(1, n + 1):
        content_types.append(
            '<Override PartName="/ppt/slides/slide%d.xml" ContentType="%s.presentationml.slide+xml"/>'
            % (i, _CT)
        )
        content_types.append(
            '<Override PartName="/ppt/notesSlides/notesSlide%d.xml" ContentType="%s.presentationml.notesSlide+xml"/>'
            % (i, _CT)
        )
    content_types.append("</Types>")

    sld_ids = "".join(
        '<p:sldId id="%d" r:id="rId%d"/>' % (255 + i, 2 + i) for i in range(1, n + 1)
    )
    presentation_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<p:presentation xmlns:a="%s" xmlns:r="%s" xmlns:p="%s" saveSubsetFonts="1">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
        '<p:notesMasterIdLst><p:notesMasterId r:id="rId%d"/></p:notesMasterIdLst>'
        "<p:sldIdLst>%s</p:sldIdLst>"
        '<p:sldSz cx="%d" cy="%d" type="screen16x9"/><p:notesSz cx="6858000" cy="9144000"/>'
        "</p:presentation>"
        % (_NS_A, _NS_R, _NS_P, 2 + n, sld_ids, slide_w, slide_h)
    )

    pres_rels = [("rId1", _REL_MASTER, "slideMasters/slideMaster1.xml")]
    for i in range(1, n + 1):
        pres_rels.append(("rId%d" % (1 + i), _REL_SLIDE, "slides/slide%d.xml" % i))
    pres_rels.append(("rId%d" % (2 + n), _REL_NOTES_MASTER, "notesMasters/notesMaster1.xml"))

    media_files = []  # (arcname, src_path)
    slide_parts = []  # (arcname, xml, rels_xml)

    for i, sb in enumerate(slide_bodies, start=1):
        shapes = []
        rels = [("rId1", _REL_LAYOUT, "../slideLayouts/slideLayout1.xml")]
        next_id = 2
        next_rid = 2

        headline = sb.get("headline") or ""
        shapes.append(
            _mm_text_sp(
                next_id, "Title 1", 457200, 274638, slide_w - 914400, 1000000,
                "<a:p><a:pPr><a:buNone/></a:pPr>%s</a:p>"
                % _mm_run(headline, 2800, bold=True, ea_font=ea_font),
                2800,
            )
        )
        next_id += 1

        bullets = sb.get("bullets") or []
        fig = sb.get("figure") if isinstance(sb.get("figure"), dict) else None
        fig_path = str((fig or {}).get("asset_path") or "").strip()
        has_fig = bool(fig_path) and os.path.isfile(fig_path)
        if fig_path and not has_fig:
            report["warnings"].append(
                "figure asset %r missing; image skipped in minimal writer" % fig_path
            )
        total_chars = sum(len(_bullet_text(b)) for b in bullets)
        body_sz = 1800
        if total_chars > 400:
            body_sz = 1400
        if total_chars > 560:
            body_sz = 1200
        if total_chars > 720:
            body_sz = 1100
        if bullets:
            body_cx = int(slide_w * 0.52) if has_fig else slide_w - 914400
            paras = "".join(
                _mm_paragraph(_bullet_text(b), body_sz, level=_bullet_level(b), ea_font=ea_font)
                for b in bullets
            )
            shapes.append(
                _mm_text_sp(
                    next_id, "Content 2", 457200, 1400000, body_cx,
                    max(1, keepout - 1400000), paras, body_sz,
                )
            )
            next_id += 1

        if has_fig:
            box_l = int(slide_w * 0.55) if bullets else int(slide_w * 0.15)
            box_t = 1400000
            box_w = int(slide_w * 0.40) if bullets else int(slide_w * 0.70)
            box_h = max(1, keepout - box_t)
            mhi = fig.get("max_height_in")
            if isinstance(mhi, (int, float)) and mhi > 0:
                box_h = min(box_h, int(mhi * 914400))
            pw, ph_, pl, pt_ = box_w, box_h, box_l, box_t
            try:
                from PIL import Image  # noqa: PLC0415

                with Image.open(fig_path) as im:
                    iw, ih = im.size
                if iw > 0 and ih > 0:
                    scale = min(box_w / float(iw), box_h / float(ih))
                    pw = max(1, int(iw * scale))
                    ph_ = max(1, int(ih * scale))
                    pl = int(box_l + (box_w - pw) / 2)
                    pt_ = int(box_t + (box_h - ph_) / 2)
            except Exception:  # noqa: BLE001
                _add_uncertainty(
                    report,
                    "PIL unavailable in minimal writer; picture placed in a "
                    "fixed box (aspect not verified)",
                )
            rid = "rId%d" % next_rid
            next_rid += 1
            arcname = "ppt/media/image%d.%s" % (i, _image_ext_ct(fig_path)[1])
            rels.append((rid, _REL_IMAGE, "../media/image%d.%s" % (i, _image_ext_ct(fig_path)[1])))
            media_files.append((arcname, fig_path))
            shapes.append(_mm_picture(next_id, rid, pl, pt_, pw, ph_, os.path.basename(fig_path)))
            next_id += 1
            caption = str((fig or {}).get("caption") or "").strip()
            cap_top = pt_ + ph_ + 45720
            cap_h = 320040
            if caption and cap_top + cap_h <= keepout:
                shapes.append(
                    _mm_text_sp(
                        next_id, "Caption %d" % next_id, pl, cap_top, pw, cap_h,
                        "<a:p><a:pPr><a:buNone/></a:pPr>%s</a:p>"
                        % _mm_run(caption, 1100, italic=True, ea_font=ea_font),
                        1100,
                    )
                )
                next_id += 1

        tbl = sb.get("table")
        if isinstance(tbl, dict):
            headers = [str(h) for h in (tbl.get("headers") or [])]
            rows = []
            for r in tbl.get("rows") or []:
                if isinstance(r, (list, tuple)):
                    rows.append([str(c) for c in r])
                else:
                    rows.append([str(r)])
            n_cols = max([len(headers)] + [len(r) for r in rows] + [1])
            headers = (headers + [""] * n_cols)[:n_cols]
            rows = [(r + [""] * n_cols)[:n_cols] for r in rows]
            n_rows = 1 + len(rows)
            t_left = int(slide_w * 0.05)
            t_width = int(slide_w * 0.90)
            t_top = int(slide_h * 0.55)
            t_height = 370840 * n_rows
            if t_top + t_height > keepout:
                t_height = max(370840, keepout - t_top)
                report["warnings"].append(
                    "table compressed to stay above footer keepout (minimal writer)"
                )
            shapes.append(
                _mm_table_graphicframe(
                    next_id, t_left, t_top, t_width, t_height, headers, rows,
                    int(t_width / n_cols), ea_font=ea_font,
                )
            )
            next_id += 1

        slide_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<p:sld xmlns:a="%s" xmlns:r="%s" xmlns:p="%s"><p:cSld><p:spTree>'
            '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            "<p:grpSpPr/>%s</p:spTree></p:cSld>"
            '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'
            % (_NS_A, _NS_R, _NS_P, "".join(shapes))
        )

        notes_block = sb.get("notes") or ""
        notes_paras = []
        for seg in notes_block.split("\n"):
            if seg.strip():
                notes_paras.append(
                    "<a:p>%s</a:p>" % _mm_run(seg.strip(), 1200, ea_font=ea_font)
                )
            else:
                notes_paras.append("<a:p/>")
        if not notes_paras:
            notes_paras = ['<a:p><a:endParaRPr lang="en-US"/></a:p>']
        notes_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<p:notes xmlns:a="%s" xmlns:r="%s" xmlns:p="%s"><p:cSld><p:spTree>'
            '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            "<p:grpSpPr/>"
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Image Placeholder 1"/>'
            '<p:cNvSpPr><a:spLocks noGrp="1" noRot="1" noChangeAspect="1"/></p:cNvSpPr>'
            '<p:nvPr><p:ph type="sldImg" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/></p:sp>'
            '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Notes Placeholder 2"/>'
            '<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            '<p:nvPr><p:ph type="body" idx="2"/></p:nvPr></p:nvSpPr><p:spPr/>'
            "<p:txBody><a:bodyPr/><a:lstStyle/>%s</p:txBody></p:sp>"
            "</p:spTree></p:cSld>"
            '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>'
            % (_NS_A, _NS_R, _NS_P, "".join(notes_paras))
        )
        rels.append(("rId%d" % next_rid, _REL_NOTES_SLIDE, "../notesSlides/notesSlide%d.xml" % i))
        slide_parts.append(
            (
                "ppt/slides/slide%d.xml" % i,
                slide_xml,
                _mm_rels(rels),
                "ppt/slides/_rels/slide%d.xml.rels" % i,
            )
        )
        slide_parts.append(
            (
                "ppt/notesSlides/notesSlide%d.xml" % i,
                notes_xml,
                _mm_rels(
                    [
                        ("rId1", _REL_SLIDE, "../slides/slide%d.xml" % i),
                        ("rId2", _REL_NOTES_MASTER, "../notesMasters/notesMaster1.xml"),
                    ]
                ),
                "ppt/notesSlides/_rels/notesSlide%d.xml.rels" % i,
            )
        )

    out_dir = os.path.dirname(os.path.abspath(out_pptx))
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    with zipfile.ZipFile(out_pptx, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "\n".join(content_types))
        zf.writestr(
            "_rels/.rels", _mm_rels([("rId1", _REL_DOC, "ppt/presentation.xml")])
        )
        zf.writestr("ppt/presentation.xml", presentation_xml)
        zf.writestr(
            "ppt/_rels/presentation.xml.rels", _mm_rels(pres_rels)
        )
        zf.writestr("ppt/slideMasters/slideMaster1.xml", _MASTER_XML % ns)
        zf.writestr(
            "ppt/slideMasters/_rels/slideMaster1.xml.rels",
            _mm_rels(
                [
                    ("rId1", _REL_LAYOUT, "../slideLayouts/slideLayout1.xml"),
                    ("rId2", _REL_THEME, "../theme/theme1.xml"),
                ]
            ),
        )
        zf.writestr("ppt/slideLayouts/slideLayout1.xml", _LAYOUT_XML % ns)
        zf.writestr(
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels",
            _mm_rels([("rId1", _REL_MASTER, "../slideMasters/slideMaster1.xml")]),
        )
        zf.writestr("ppt/notesMasters/notesMaster1.xml", _NOTES_MASTER_XML % ns)
        zf.writestr(
            "ppt/notesMasters/_rels/notesMaster1.xml.rels",
            _mm_rels([("rId1", _REL_THEME, "../theme/theme1.xml")]),
        )
        zf.writestr("ppt/theme/theme1.xml", _THEME_XML % ns)
        for arc_xml_name, xml, rels_xml, arc_rels_name in slide_parts:
            zf.writestr(arc_xml_name, xml)
            zf.writestr(arc_rels_name, rels_xml)
        for arcname, src in media_files:
            try:
                zf.write(src, arcname)
            except Exception as exc:  # noqa: BLE001
                report["warnings"].append("media %r not embedded: %s" % (src, exc))
    return n


def _minimal_ooxml_build(plan, template_spec, out_pptx, work_dir):
    report = {
        "schema_version": "1.0",
        "status": "failed",
        "engine": "ooxml-stdlib",
        "out_pptx": out_pptx,
        "slide_count": 0,
        "template_used": None,
        "layouts_used": [],
        "font_audit": [],
        "change_records": [],
        "uncertainty": [
            "ooxml_engine module not importable; used the built-in minimal "
            "stdlib OOXML writer (degraded layout fidelity)"
        ],
        "warnings": [],
    }
    slide_w, slide_h = _slide_size(template_spec)
    keepout = _keepout_y(template_spec, slide_h)
    theme = (template_spec or {}).get("theme") or {}
    ea_font = theme.get("ea_minor") or theme.get("ea_major") or "Noto Sans CJK SC"

    slide_bodies = []
    for sp in plan.get("slides") or []:
        slide_bodies.append(
            {
                "headline": str(sp.get("headline") or ""),
                "bullets": sp.get("bullets") or [],
                "notes": _notes_block(sp),
                "figure": sp.get("figure"),
                "table": sp.get("table"),
            }
        )
    n = _minimal_ooxml_write(out_pptx, slide_bodies, slide_w, slide_h, keepout, ea_font, report)
    report["slide_count"] = n
    report["layouts_used"] = ["minimal:blank"] * n
    if isinstance(template_spec, dict) and template_spec.get("present"):
        report["template_used"] = template_spec.get("file")
    report["status"] = "completed" if os.path.isfile(out_pptx) else "failed"
    return report


# ---------------------------------------------------------------------------
# ooxml-stdlib engine orchestration
# ---------------------------------------------------------------------------
def _normalize_report(rep, engine, out_pptx, plan):
    rep = dict(rep or {})
    rep.setdefault("schema_version", "1.0")
    if not rep.get("engine"):
        rep["engine"] = engine
    rep.setdefault("out_pptx", out_pptx)
    for key in ("layouts_used", "font_audit", "change_records", "uncertainty", "warnings"):
        if not isinstance(rep.get(key), list):
            rep[key] = []
    rep.setdefault("template_used", None)
    if rep.get("slide_count") is None:
        rep["slide_count"] = len(plan.get("slides") or [])
        _add_uncertainty(
            rep, "engine did not report slide_count; assumed plan slide count"
        )
    if not rep.get("status"):
        rep["status"] = "completed" if os.path.isfile(out_pptx) else "failed"
    return rep


def _build_with_ooxml(args, plan, template_spec, preflight):
    if ooxml_engine is not None and hasattr(ooxml_engine, "build_from_plan"):
        assets_dir = os.path.join(args.work_dir, "assets")
        if not os.path.isdir(assets_dir):
            assets_dir = None
        rep = ooxml_engine.build_from_plan(
            args.plan, args.template_spec, args.out, args.work_dir, assets_dir=assets_dir
        )
        if not isinstance(rep, dict):
            raise TypeError("ooxml_engine.build_from_plan returned non-dict report")
        return _normalize_report(rep, "ooxml-stdlib", args.out, plan)
    return _minimal_ooxml_build(plan, template_spec, args.out, args.work_dir)


# ---------------------------------------------------------------------------
# cross-engine slide contract, template sanitation, and versioning
# ---------------------------------------------------------------------------
def _slide_contract(plan, template_spec, preflight):
    case = (preflight or {}).get("case") or {}
    mode = str(plan.get("mode") or case.get("mode") or "")
    adapt = mode == "adapt_starting_deck"
    errors = []
    if not adapt:
        mapping = [{"plan_slide_number": slide.get("slide_number"),
                    "source_slide_index": None, "final_slide_index": index,
                    "operation": "added"}
                   for index, slide in enumerate(plan.get("slides") or []) if isinstance(slide, dict)]
        return False, 0, [], len(mapping), mapping, errors
    if not isinstance(template_spec, dict) or template_spec.get("kind") != "starting_deck":
        return True, 0, [], 0, [], ["adapt_starting_deck requires an inspected starting deck"]
    existing_count = len(template_spec.get("existing_slides") or [])
    raw_deletes = plan.get("delete_slide_indices") or []
    if not isinstance(raw_deletes, list):
        return True, existing_count, [], existing_count, [], ["delete_slide_indices must be a list"]
    deletes = []
    for value in raw_deletes:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value >= existing_count:
            errors.append("delete_slide_indices entry %r is invalid for %d starting slides" % (value, existing_count))
        elif value not in deletes:
            deletes.append(value)
    retained = [index for index in range(existing_count) if index not in deletes]
    source_to_final = {source: final for final, source in enumerate(retained)}
    mapping = []
    targeted = set()
    new_count = 0
    for slide in plan.get("slides") or []:
        if not isinstance(slide, dict):
            continue
        target = slide.get("target_slide_index")
        if target is not None:
            if isinstance(target, bool) or not isinstance(target, int) or target < 0 or target >= existing_count:
                errors.append("target_slide_index %r is invalid for %d starting slides" % (target, existing_count))
                continue
            if target in targeted:
                errors.append("target_slide_index %d is edited more than once" % target)
                continue
            if target in deletes:
                errors.append("target_slide_index %d is also deleted" % target)
                continue
            targeted.add(target)
            mapping.append({"plan_slide_number": slide.get("slide_number"),
                            "source_slide_index": target,
                            "final_slide_index": source_to_final[target], "operation": "edited"})
        else:
            mapping.append({"plan_slide_number": slide.get("slide_number"),
                            "source_slide_index": None,
                            "final_slide_index": len(retained) + new_count, "operation": "added"})
            new_count += 1
    for source, final in source_to_final.items():
        if source not in targeted:
            mapping.append({"plan_slide_number": None, "source_slide_index": source,
                            "final_slide_index": final, "operation": "inherited"})
    mapping.sort(key=lambda item: (item["final_slide_index"], item.get("plan_slide_number") or 0))
    return True, existing_count, deletes, len(retained) + new_count, mapping, errors


def _prepare_effective_template(args, plan, template_spec, preflight):
    """Remove visible template sample pages before either engine appends slides."""
    if not isinstance(template_spec, dict) or not template_spec.get("present"):
        return template_spec, None
    mode = str(plan.get("mode") or ((preflight or {}).get("case") or {}).get("mode") or "")
    source = template_spec.get("file")
    needs_clean = bool(template_spec.get("existing_slides")) or str(source or "").lower().endswith(".potx")
    if mode == "adapt_starting_deck" or not needs_clean:
        return template_spec, None
    if pptx_version is None:
        raise RuntimeError("pptx_version helper unavailable; cannot sanitize populated template")
    destination = os.path.join(args.work_dir, "template_base.pptx")
    preparation = pptx_version.prepare_template(source, destination)
    effective = json.loads(json.dumps(template_spec))
    effective["file"] = destination
    effective["existing_slides"] = []
    effective["kind"] = "template"
    effective_path = os.path.join(args.work_dir, "template_spec_effective.json")
    _write_json_file(effective_path, effective)
    args.template_spec = effective_path
    preparation["original_template"] = source
    return effective, preparation


def _postprocess_built_deck(args, plan, template_spec_original, preflight, report,
                            adapt, deletes, expected_count, slide_map, source_path, preparation):
    if preparation:
        report["template_preparation"] = preparation
        report["change_records"].append(_make_change_record(
            "template_sanitized", preparation.get("destination"),
            "removed %d visible template sample slide(s); masters/layouts/theme retained"
            % len(preparation.get("removed") or []), "exact page count and no template sample leakage"))
    if adapt and deletes:
        if pptx_version is None:
            raise RuntimeError("pptx_version helper unavailable for requested slide deletion")
        deletion = pptx_version.delete_starting_slides(args.out, deletes)
        report["deletion_record"] = deletion
        report["change_records"].append(_make_change_record(
            "delete_starting_slides", args.out, "deleted starting slide indices %s" % deletes,
            "explicit delete_slide_indices in deck_plan"))
    actual_count = pptx_version.visible_slide_count(args.out) if pptx_version is not None else report.get("slide_count")
    if actual_count is not None:
        report["slide_count"] = actual_count
    report["expected_slide_count"] = expected_count
    report["slide_map"] = slide_map
    if actual_count != expected_count:
        report["status"] = "partial" if os.path.isfile(args.out) else "failed"
        _add_uncertainty(report, "actual visible slide count %s != expected %s" % (actual_count, expected_count))
    constraints = ((preflight or {}).get("case") or {}).get("constraints") or {}
    exact = constraints.get("slide_count")
    minimum = constraints.get("min_slides")
    maximum = constraints.get("max_slides")
    count_ok = True
    if actual_count is not None:
        if exact is not None:
            count_ok = actual_count == exact
        else:
            count_ok = (minimum is None or actual_count >= minimum) and (maximum is None or actual_count <= maximum)
    report["constraint_check"] = {"actual_slide_count": actual_count, "slide_count": exact,
                                  "min_slides": minimum, "max_slides": maximum, "satisfied": count_ok}
    if not count_ok:
        report["status"] = "partial"
        _add_uncertainty(report, "actual slide count violates case constraints")
    if os.path.isfile(args.out) and pptx_version is not None:
        try:
            version_info = pptx_version.write_version_artifacts(
                source_path, args.out, os.path.dirname(os.path.abspath(args.out)), plan, report)
            report["change_records"].append(_make_change_record(
                "version_snapshots", version_info["version_record"],
                "real source/delivery snapshots and slide text/notes diff written",
                "independent review and rollback"))
        except Exception as exc:
            report["status"] = "partial" if report.get("status") == "completed" else report.get("status")
            _add_uncertainty(report, "version/diff artifact generation failed: %s: %s" % (type(exc).__name__, exc))
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Build OUT.pptx from deck_plan.json (paper2ppt skill). "
        "See INTERFACES.md."
    )
    parser.add_argument("--plan", required=True, help="deck_plan.json")
    parser.add_argument("--template-spec", default=None, help="template_spec.json")
    parser.add_argument("--preflight", default=None, help="preflight_report.json")
    parser.add_argument("--work-dir", default="/app/work", help="scratch directory")
    parser.add_argument(
        "--out", default="/app/output/presentation.pptx", help="output .pptx path"
    )
    parser.add_argument(
        "--report", default=None, help="build_report.json path (default: <work-dir>/build_report.json)"
    )
    parser.add_argument("--engine", choices=("auto", "python-pptx", "ooxml"), default="auto",
                        help="engine selection; default auto with honest fallback")
    args = parser.parse_args(argv)

    report_path = args.report or os.path.join(args.work_dir, "build_report.json")

    def write_failed_report(report, extra_note=None):
        if extra_note:
            _add_uncertainty(report, extra_note)
        try:
            _write_json_file(report_path, report)
        except Exception as exc:  # noqa: BLE001
            print("deck_build: cannot write report %r: %s" % (report_path, exc), file=sys.stderr)

    base_failed = {
        "schema_version": "1.0",
        "status": "failed",
        "engine": "ooxml-stdlib",
        "out_pptx": args.out,
        "slide_count": 0,
        "template_used": None,
        "layouts_used": [],
        "font_audit": [],
        "change_records": [],
        "uncertainty": [],
        "warnings": [],
    }

    # ---- fatal inputs --------------------------------------------------------
    try:
        plan = _load_json_file(args.plan)
    except Exception as exc:  # noqa: BLE001
        print("deck_build: cannot read --plan %r: %s" % (args.plan, exc), file=sys.stderr)
        write_failed_report(base_failed, "cannot read plan: %s" % exc)
        return 1
    if not isinstance(plan, dict) or not isinstance(plan.get("slides"), list) or not plan["slides"]:
        print("deck_build: plan has no slides list (or it is empty)", file=sys.stderr)
        write_failed_report(base_failed, "plan.slides missing or empty")
        return 1

    template_spec = None
    if args.template_spec:
        try:
            template_spec = _load_json_file(args.template_spec)
        except Exception as exc:  # noqa: BLE001
            template_spec = None
            print("deck_build: template_spec unreadable (%s); continuing" % exc, file=sys.stderr)
    preflight = None
    if args.preflight:
        try:
            preflight = _load_json_file(args.preflight)
        except Exception as exc:  # noqa: BLE001
            preflight = None
            print("deck_build: preflight unreadable (%s); continuing" % exc, file=sys.stderr)

    try:
        os.makedirs(args.work_dir, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass

    # ---- one slide contract for both engines --------------------------------
    template_spec_original = template_spec
    adapt, existing_count, deletes, expected_count, slide_map, contract_errors = _slide_contract(
        plan, template_spec_original, preflight)
    if contract_errors:
        base_failed["uncertainty"] = [{"code": "ADAPT_CONTRACT_INVALID", "severity": "error",
                                       "message": message} for message in contract_errors]
        write_failed_report(base_failed)
        print("deck_build: invalid slide contract: %s" % "; ".join(contract_errors), file=sys.stderr)
        return 1
    source_path = None
    if isinstance(template_spec_original, dict):
        source_path = template_spec_original.get("file")
    try:
        template_spec, preparation = _prepare_effective_template(
            args, plan, template_spec_original, preflight)
    except Exception as exc:
        write_failed_report(base_failed, "template preparation failed: %s: %s" % (type(exc).__name__, exc))
        return 1

    # ---- engine selection ------------------------------------------------------
    report = None
    fb_record = None
    fb_note = None
    if args.engine == "python-pptx" and importlib.util.find_spec("pptx") is None:
        fb_record = _make_change_record("engine_fallback", args.out,
                                        "python-pptx requested but not importable; used ooxml-stdlib",
                                        "explicit engine request cannot be satisfied")
        fb_note = "python-pptx requested but unavailable; used ooxml-stdlib"
    if args.engine != "ooxml" and importlib.util.find_spec("pptx") is not None:
        try:
            report = _build_with_python_pptx(
                plan, template_spec, preflight, args.out, args.work_dir
            )
            report["engine"] = "python-pptx"
        except Exception as exc:  # noqa: BLE001 - ANY exception -> ooxml retry
            fb_record = _make_change_record(
                "engine_fallback",
                args.out,
                "python-pptx engine raised %s: %s; retried with ooxml-stdlib"
                % (type(exc).__name__, exc),
                "engine exception recovery",
            )
            fb_note = "python-pptx engine raised %s: %s; deck built with ooxml-stdlib" % (
                type(exc).__name__,
                exc,
            )
            report = None
    if report is None:
        try:
            report = _build_with_ooxml(args, plan, template_spec, preflight)
        except Exception as exc:  # noqa: BLE001
            report = dict(base_failed)
            for _k in ("layouts_used", "font_audit", "change_records", "uncertainty", "warnings"):
                report[_k] = list(base_failed[_k])
            _add_uncertainty(report, "ooxml-stdlib engine failed: %s: %s" % (type(exc).__name__, exc))
        report = _normalize_report(report, "ooxml-stdlib", args.out, plan)
        if fb_record is not None:
            report["change_records"].insert(0, fb_record)
        if fb_note is not None:
            _add_uncertainty(report, fb_note)

    # ---- final verification ------------------------------------------------------
    if not (os.path.isfile(args.out) and zipfile.is_zipfile(args.out)):
        if report.get("status") != "failed":
            report["status"] = "failed"
            _add_uncertainty(
                report, "output pptx missing or not a valid zip archive at %r" % args.out
            )

    if os.path.isfile(args.out) and zipfile.is_zipfile(args.out):
        try:
            report = _postprocess_built_deck(
                args, plan, template_spec_original, preflight, report, adapt, deletes,
                expected_count, slide_map, source_path, preparation)
        except Exception as exc:
            report["status"] = "partial"
            _add_uncertainty(report, "post-build verification/versioning failed: %s: %s" % (type(exc).__name__, exc))

    try:
        _write_json_file(report_path, report)
    except Exception as exc:  # noqa: BLE001
        print("deck_build: cannot write report %r: %s" % (report_path, exc), file=sys.stderr)
        return 1

    print(
        "deck_build: engine=%s status=%s slides=%s out=%s"
        % (report.get("engine"), report.get("status"), report.get("slide_count"), args.out)
    )
    return 0 if report.get("status") != "failed" else 1


if __name__ == "__main__":
    sys.exit(main())

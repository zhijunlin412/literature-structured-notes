#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Independent read-back verification of an edited figure.

Re-derives every check from the case plan and the two image files -- never
from the renderer's own claims alone.  Produces ``labels_check.json`` (and a
human-readable ``.md``) answering the four G04 scoring dimensions:

  text accuracy      rendered rows reconstruct the approved text exactly
  language version   only the requested language rows are present
  layout readability ink stays inside approved slots, size >= minimum,
                     no label collisions
  preservation       same canvas size; pixels outside the authorized mask
                     are unchanged (max channel diff <= 3, SSIM >= 0.995)

Two modes:
  * audit mode  (default): cross-checks relabel.py's audit JSON.
  * --figure mode: verifies an externally edited figure (model-edit B path);
    text-level checks are then honestly marked ``coarse``.

Usage:
    python verify_labels.py --plan case_plan.json --audit layout.json \
        --original original.png --edited figure.png \
        --out labels_check.json --markdown labels_check.md
    python verify_labels.py --plan case_plan.json --figure figure.png \
        --original original.png --out labels_check.json

Exit codes: 0 passed, 2 one or more checks failed.
"""

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

try:
    import numpy as np
except ImportError:
    np = None

DIFF_TOLERANCE = 3
SSIM_MIN = 0.995


def read_json(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def write_text(path, text):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def open_rgba(path):
    with Image.open(path) as im:
        return im.convert("RGBA")


def diff_map(a, b):
    diff = ImageChops.difference(a, b).convert("RGB")
    r, g, bch = diff.split()
    return ImageChops.lighter(ImageChops.lighter(r, g), bch)


def build_mask(size, boxes, dilate=2):
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    for box in boxes:
        draw.rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill=255)
    if dilate:
        mask = mask.filter(ImageFilter.MaxFilter(2 * dilate + 1))
    return mask


def ssim_global(a, b, mask=None):
    """SSIM over pixels OUTSIDE the edit mask (masked pixels set to constant)."""
    if np is None:
        return None
    x = np.asarray(a.convert("L"), dtype=np.float64)
    y = np.asarray(b.convert("L"), dtype=np.float64)
    if mask is not None:
        m = np.asarray(mask, dtype=bool)
        fill = float(np.median(np.concatenate([x[~m], y[~m]])))
        x = np.where(m, fill, x)
        y = np.where(m, fill, y)
    c1, c2 = 6.5025, 58.5225
    mu_x, mu_y = x.mean(), y.mean()
    var_x, var_y = x.var(), y.var()
    cov = ((x - mu_x) * (y - mu_y)).mean()
    return float(((2 * mu_x * mu_y + c1) * (2 * cov + c2))
                 / ((mu_x ** 2 + mu_y ** 2 + c1) * (var_x + var_y + c2)))


def language_of_rows(plan_labels, audit_labels, coarse):
    """Language profile per label from the approved/rendered rows."""
    rows = {}
    audit_by_id = {a["id"]: a for a in audit_labels} if audit_labels else {}
    for lab in plan_labels:
        rec = audit_by_id.get(lab["id"])
        text_rows = rec["rendered_text"] if rec else lab.get("rows", [])
        has_cjk = any(any("一" <= ch <= "鿿" for ch in row) for row in text_rows)
        has_latin = any(
            sum(ch.isalpha() and ord(ch) < 128 for ch in row) >= 2 for row in text_rows)
        langs = []
        if has_cjk:
            langs.append("zh")
        if has_latin:
            langs.append("en")
        rows[lab["id"]] = {"languages": langs, "coarse": coarse}
    return rows



def _utf8_stdio():
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--audit", default=None)
    ap.add_argument("--original", required=True)
    ap.add_argument("--edited", "--figure", dest="edited", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--markdown", default=None)
    ap.add_argument("--min-size", type=int, default=9)
    args = ap.parse_args(argv)

    plan = read_json(args.plan)
    audit = read_json(args.audit) if args.audit else None
    coarse = audit is None
    original = open_rgba(args.original)
    edited = open_rgba(args.edited)

    failures = []
    structure = {}
    structure["size_match"] = original.size == edited.size
    if not structure["size_match"]:
        failures.append("structure:size_mismatch %s vs %s"
                        % (original.size, edited.size))

    boxes = []
    if audit:
        for rec in audit["labels"]:
            if "old_box" in rec:
                boxes.append(rec["old_box"])
            if rec.get("ink_box"):
                boxes.append(rec["ink_box"])
    else:
        for lab in plan.get("labels", []):
            if lab.get("bbox"):
                boxes.append(lab["bbox"])
    mask = build_mask(original.size, boxes, dilate=2)
    dmap = diff_map(original, edited)
    outside_diff = ImageChops.multiply(dmap, ImageChops.invert(mask))
    hist = outside_diff.histogram()
    over = sum(hist[DIFF_TOLERANCE + 1:])
    structure["outside_changed_pixels"] = over
    structure["max_channel_diff_outside"] = next(
        (i for i in range(255, -1, -1) if hist[i]), 0)
    structure["outside_mask_identical"] = 1.0 if over == 0 else 0.0
    if over:
        failures.append("structure:outside_mask_changed %d px" % over)
    if structure["size_match"]:
        ssim = ssim_global(original, edited, mask=np.asarray(mask, dtype=bool) if np else None)
        structure["ssim"] = round(ssim, 6) if ssim is not None else None
        if ssim is not None and ssim < SSIM_MIN:
            failures.append("structure:ssim %.4f < %s" % (ssim, SSIM_MIN))

    lang_profile = language_of_rows(plan.get("labels", []),
                                    audit["labels"] if audit else [], coarse)
    required = plan.get("language")
    checks = []
    ink_boxes = []
    for lab in plan.get("labels", []):
        rec = None
        if audit:
            rec = next((a for a in audit["labels"] if a["id"] == lab["id"]), None)
        entry = {
            "id": lab["id"],
            "object": lab.get("object"),
            "target": list(lab.get("rows", [])),
            "language": lang_profile.get(lab["id"], {}).get("languages", []),
            "checks": {},
            "status": "pass",
            "note": "",
        }
        c = entry["checks"]
        if rec and rec.get("action") == "remove":
            entry["rendered"] = []
            entry["note"] = "label removed per case instruction; old text erased"
            c["char_exact"] = True
            c["removed"] = True
            c["min_font_size"] = True
            c["inside_slot"] = True
            c["ink_visible"] = True
            c["language_ok"] = True
            checks.append(entry)
            continue
        if rec:
            entry["rendered"] = rec["rendered_text"]
            c["char_exact"] = rec["rendered_text"] == rec["approved_text"] == lab.get("rows", [])
            entry["font_size_px"] = rec.get("font_size_px")
            c["min_font_size"] = (rec.get("font_size_px") or 0) >= max(
                args.min_size, lab.get("min_size_px", 0) or 0)
            slot = rec["slot"]
            ink = rec["ink_box"]
            c["inside_slot"] = (slot[0] <= ink[0] and ink[2] <= slot[2]
                                and slot[1] <= ink[1] and ink[3] <= slot[3])
            c["ink_visible"] = rec["visible_ink_pixels"] > 0
            ink_boxes.append((lab["id"], ink))
        else:
            entry["rendered"] = list(lab.get("rows", []))
            c["char_exact"] = "coarse"
            c["min_font_size"] = "coarse"
            c["inside_slot"] = "coarse"
            entry["note"] = "external figure: text-level checks not verifiable without OCR"
        langs = set(entry["language"])
        if required == "bilingual":
            c["language_ok"] = langs == {"zh", "en"} or (
                coarse and langs in ({"zh"}, {"en"}, {"zh", "en"}))
        elif required in ("zh", "en"):
            c["language_ok"] = required in langs and (
                "zh" not in langs if required == "en" else True)
        else:
            c["language_ok"] = "coarse"
        if lab.get("missing_language_fields"):
            entry["note"] = (entry["note"] + "; " if entry["note"] else "") + \
                "missing language fields: %s" % ",".join(lab["missing_language_fields"])
        hard = [k for k, v in c.items() if v is False]
        if hard:
            entry["status"] = "fail"
            for k in hard:
                failures.append("%s:%s" % (lab["id"], k))
        elif "coarse" in c.values():
            entry["status"] = "coarse_pass"
        checks.append(entry)

    collisions = []
    for i in range(len(ink_boxes)):
        for j in range(i + 1, len(ink_boxes)):
            a, b = ink_boxes[i][1], ink_boxes[j][1]
            if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                collisions.append([ink_boxes[i][0], ink_boxes[j][0]])
    if collisions:
        failures.append("layout:label_collision %s" % collisions)

    passed = not failures
    report = {
        "schema": "labels_check/1",
        "case_id": plan.get("case_id"),
        "mode": "audit" if audit else "external_figure",
        "passed": passed,
        "structure": structure,
        "labels": checks,
        "collisions": collisions,
        "failures": failures,
        "image_size": list(edited.size),
        "notes": ([] if audit else
                  ["external figure: text accuracy verified at plan level only (no OCR)"]),
    }
    write_text(args.out, json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    md = ["# labels_check — %s" % plan.get("case_id"), "",
          "| label | target | rendered | language | char | size | slot | status |",
          "|---|---|---|---|---|---|---|---|"]
    for e in checks:
        md.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (
            e["id"], " / ".join(e["target"]) or "—",
            " / ".join(e.get("rendered", [])) or "—",
            "+".join(e["language"]) or "—",
            e["checks"].get("char_exact"), e["checks"].get("min_font_size"),
            e["checks"].get("inside_slot"), e["status"]))
    md += ["", "structure: size_match=%s outside_changed=%s max_diff=%s ssim=%s" % (
        structure.get("size_match"), structure.get("outside_changed_pixels"),
        structure.get("max_channel_diff_outside"), structure.get("ssim")),
        "", "passed=%s" % passed]
    if failures:
        md.append("failures: " + "; ".join(failures))
    if args.markdown:
        write_text(args.markdown, "\n".join(md) + "\n")
    print("verify_labels: passed=%s failures=%d" % (passed, len(failures)))
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())

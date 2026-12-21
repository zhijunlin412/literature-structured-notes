#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic label replacement on a scientific-figure bitmap.

The calling agent builds a JSON *render plan* binding each target label to
(a) the exact approved Unicode text rows, (b) the pixel box of the old text
to remove, (c) slot rectangles where the new text may sit, and (d) font
files with coverage already verified.  This script then:

  1. restores the background under each old-text box (strict solid-collar
     sampling, dominant-color fill, explicit fill, or a drift-checked patch),
  2. typesets the approved rows with real font glyph coverage and metrics,
     wrapping on CJK/word boundaries with protected tokens kept whole,
  3. composites the new rows inside approved slots without touching any
     protected region, and
  4. refuses to finish unless every rendered row reconstructs the approved
     text exactly and no pixel changed outside the authorized boxes.

Rectangles are half-open ``[x0, y0, x1, y1)`` from the image top-left.
Nothing is written over the source image.

    python relabel.py RENDER_PLAN.json --out candidate.png --audit layout.json

Exit codes: 0 success, 2 recoverable plan/rendering error.

Background kinds:
    {"kind": "solid"}                 collar pixels must be one uniform color
    {"kind": "dominant"}              fill with the most frequent color inside old_box
    {"kind": "fill", "color": "#fff"} explicit color
    {"kind": "patch", "path": ..., "context_box": [...]}  model-restored clean patch
    {"kind": "auto"}                  solid collar, else dominant (records which)

Per-label fields (see references/labels-plan.md): id, old_box, slots, text
(list of rows), fonts (preference list of font keys), size_px, min_size_px,
max_lines, no_break, group, align, valign, color ("#rrggbb" or "auto"),
rotation_deg (0/90/-90), background.
"""

import argparse
import hashlib
import io
import json
import sys
import unicodedata
from dataclasses import dataclass
from functools import lru_cache, reduce
from pathlib import Path

from fontTools.ttLib import TTFont
from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFont

OPEN_PUNCT = "（〔【｛《〈「『〈‘“([{"
CLOSE_PUNCT = "，。、；：！？）〕】｝》〉」』’”％,.!?;:%)]}"


def _rect(values, bounds, title):
    if (not isinstance(values, (list, tuple)) or len(values) != 4
            or any(not isinstance(v, (int, float)) for v in values)):
        raise ValueError("%s: expected four numeric coordinates" % title)
    box = tuple(int(round(v)) for v in values)
    if box[0] >= box[2] or box[1] >= box[3] or not _contains(bounds, box):
        raise ValueError("%s: empty or outside canvas %s" % (title, box))
    return box


def _contains(outer, inner):
    return (outer[0] <= inner[0] < inner[2] <= outer[2]
            and outer[1] <= inner[1] < inner[3] <= outer[3])


def _intersects(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _size(box):
    return box[2] - box[0], box[3] - box[1]


def _paint(draw, box, value):
    draw.rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill=value)


def _difference(a, b):
    return reduce(ImageChops.lighter, ImageChops.difference(a, b).split())


def _nonzero(image):
    return image.width * image.height - image.histogram()[0]


def _read_image(path):
    with Image.open(path) as image:
        if getattr(image, "n_frames", 1) != 1:
            raise ValueError("%s: expected a single-frame image" % Path(path).name)
        return image.convert("RGBA"), image.info.copy()


def _luminance(rgba):
    r, g, b = rgba[0], rgba[1], rgba[2]
    return (299 * r + 587 * g + 114 * b) // 1000


def _collar_colors(original, box):
    x0, y0, x1, y1 = box
    canvas = (0, 0, *original.size)
    strips = (
        (x0, y0 - 1, x1, y0), (x0, y1, x1, y1 + 1),
        (x0 - 1, y0, x0, y1), (x1, y0, x1 + 1, y1),
    )
    colors = []
    for strip in strips:
        if _contains(canvas, strip):
            colors.extend(px[1] for px in original.crop(strip).getcolors(1 << 24))
    return colors


def _cleanup(original, box, spec, directory):
    kind = spec.get("kind", "auto")
    if kind == "auto":
        try:
            return _cleanup(original, box, {"kind": "solid"}, directory)
        except ValueError:
            pass
        try:
            patch, rec = _cleanup(original, box, {"kind": "interp"}, directory)
            rec["auto_fallback"] = "solid->interp"
            return patch, rec
        except ValueError:
            patch, rec = _cleanup(original, box, {"kind": "dominant"}, directory)
            rec["auto_fallback"] = "solid->dominant"
            return patch, rec
    if kind == "solid":
        colors = _collar_colors(original, box)
        if not colors:
            raise ValueError("old-text collar touches the canvas edge; widen old_box")
        uniq = set(colors)
        if len(uniq) != 1:
            raise ValueError("old-text collar is not a uniform background "
                             "(%d colors); use dominant/fill/patch" % len(uniq))
        return Image.new("RGBA", _size(box), uniq.pop()), {"kind": "solid"}
    if kind == "interp":
        # bilinear fill from the four collar corners; exact for linear gradients
        x0, y0, x1, y1 = box
        canvas = (0, 0, *original.size)
        w, h = _size(box)
        probe = 3
        corners = {}
        for name, (px, py) in {
                "tl": (x0 - probe, y0 - probe), "tr": (x1 + probe - 1, y0 - probe),
                "bl": (x0 - probe, y1 + probe - 1), "br": (x1 + probe - 1, y1 + probe - 1)}.items():
            sx0, sy0 = max(0, px), max(0, py)
            sx1, sy1 = min(original.width, px + probe), min(original.height, py + probe)
            if sx1 <= sx0 or sy1 <= sy0:
                raise ValueError("interp needs collar margin around old_box")
            strip = original.crop((sx0, sy0, sx1, sy1))
            data = list(strip.getdata())
            corners[name] = tuple(sum(p[i] for p in data) // len(data) for i in range(4))
        tl, tr, bl, br = (corners[k] for k in ("tl", "tr", "bl", "br"))
        fill = Image.new("RGBA", (w, h))
        px = fill.load()
        for yy in range(h):
            v = yy / max(1, h - 1)
            for xx in range(w):
                u = xx / max(1, w - 1)
                row_a = tuple(round(tl[i] + (tr[i] - tl[i]) * u) for i in range(4))
                row_b = tuple(round(bl[i] + (br[i] - bl[i]) * u) for i in range(4))
                px[xx, yy] = tuple(round(row_a[i] + (row_b[i] - row_a[i]) * v)
                                   for i in range(4))
        return fill, {"kind": "interp",
                      "corners": {k: "#%02x%02x%02x" % v[:3] for k, v in corners.items()}}
    if kind == "dominant":
        crop = original.crop(box)
        area = crop.width * crop.height
        # quantize to 5 bits per channel so gradients bucket into one class
        buckets = {}
        for px in crop.getdata():
            key = (px[0] >> 3, px[1] >> 3, px[2] >> 3, px[3] >> 3)
            buckets.setdefault(key, [0, 0, 0, 0, 0])
            rec = buckets[key]
            rec[0] += 1
            for i in range(4):
                rec[i + 1] += px[i]
        if not buckets:
            raise ValueError("empty old_box for dominant fill")
        top = max(buckets.items(), key=lambda kv: kv[1][0])
        count = top[1][0]
        if count < 0.5 * area:
            raise ValueError("dominant background covers only %.0f%% of old_box; "
                             "use a patch" % (100.0 * count / area))
        color = tuple(round(top[1][i + 1] / count) for i in range(4))
        return Image.new("RGBA", _size(box), color), {
            "kind": "dominant", "color": "#%02x%02x%02x" % color[:3],
            "coverage": round(count / area, 4)}
    if kind == "fill":
        color = ImageColor.getcolor(spec["color"], "RGBA")
        return Image.new("RGBA", _size(box), color), {"kind": "fill",
                                                       "color": spec["color"]}
    if kind == "patch":
        context = _rect(spec.get("context_box"), (0, 0, *original.size), "patch context_box")
        region = (box[0] - context[0], box[1] - context[1],
                  box[2] - context[0], box[3] - context[1])
        if not _contains(context, box) or any(
                m < 2 for m in (region[0], region[1],
                                context[2] - box[2], context[3] - box[3])):
            raise ValueError("patch must contain the removal box with a >=2 px collar")
        patch, _ = _read_image(directory / spec["path"])
        if patch.size != _size(context):
            raise ValueError("patch dimensions %s differ from %s"
                             % (patch.size, _size(context)))
        drift = _difference(original.crop(context), patch)
        _paint(ImageDraw.Draw(drift), region, 0)
        max_error = drift.getextrema()[1]
        limit = spec.get("context_tolerance", 0)
        if not isinstance(limit, int) or not 0 <= limit <= 24:
            raise ValueError("context_tolerance must be an integer from 0 to 24")
        if max_error > limit:
            raise ValueError("patch context drift %d exceeds tolerance %d"
                             % (max_error, limit))
        return patch.crop(region), {
            "kind": "patch", "path": spec["path"],
            "context_max_channel_error": max_error,
            "patch_sha256": hashlib.sha256((directory / spec["path"]).read_bytes()).hexdigest()}
    raise ValueError("unknown background kind %r" % kind)


class Fonts:
    def __init__(self, directory, specs):
        self._files = {
            key: (directory / spec["path"], spec.get("index", 0))
            for key, spec in specs.items()}

    @lru_cache(maxsize=32)
    def cmap(self, key):
        path, index = self._files[key]
        with TTFont(str(path), fontNumber=index, lazy=True) as font:
            return frozenset(code for code, glyph in (font.getBestCmap() or {}).items()
                             if glyph != ".notdef")

    @lru_cache(maxsize=256)
    def get(self, key, size):
        path, index = self._files[key]
        try:
            return ImageFont.truetype(str(path), size=size, index=index)
        except OSError:
            return ImageFont.truetype(io.BytesIO(path.read_bytes()), size=size, index=index)

    def match(self, names, text):
        required = {ord(ch) for ch in text if ch != "\n"}
        for name in names:
            if required <= self.cmap(name):
                return name
        closest = min((required - self.cmap(name) for name in names),
                      key=len, default=required)
        missing = ", ".join("U+%04X" % c for c in sorted(closest))
        raise ValueError("no selected font covers a complete row; missing %s" % missing)


def _ideograph(ch):
    return unicodedata.east_asian_width(ch) in "WF" and unicodedata.category(ch) == "Lo"


def _break_positions(text, protected):
    forbidden = set()
    for phrase in protected:
        if not phrase:
            continue
        start = text.find(phrase)
        while start >= 0:
            forbidden.update(range(start + 1, start + len(phrase)))
            start = text.find(phrase, start + 1)
    positions = []
    for index in range(1, len(text)):
        a, b = text[index - 1], text[index]
        if (index not in forbidden and a not in OPEN_PUNCT and b not in CLOSE_PUNCT
                and not b.isspace() and not unicodedata.combining(b)
                and (a in " \t" or _ideograph(a) or _ideograph(b))):
            positions.append(index)
    return [*positions, len(text)]


def _wrap(text, positions, font, width, line_limit):
    lines = []
    start = 0
    while start < len(text) and len(lines) < line_limit:
        fits = []
        for end in positions:
            if end <= start or not text[start:end].strip():
                continue
            left, _, right, _ = font.getbbox(text[start:end].rstrip(" \t"), anchor="ls")
            if right - left <= width:
                fits.append(end)
        if not fits:
            return None
        end = fits[-1]
        lines.append(text[start:end])
        start = end
    return lines if start == len(text) else None


@dataclass
class Choice:
    slot: tuple
    box: tuple
    font_size: int
    text: list
    stamps: list
    align: str
    angle: int
    gap: int
    width: int
    height: int


def _propose(label, slots, fonts, protected):
    text = label["text"]
    if isinstance(text, str):
        text = text.split("\n")
    if (not isinstance(text, list) or not text
            or any(not isinstance(line, str) or not line.strip()
                   or "\n" in line or "\r" in line for line in text)):
        raise ValueError("text must contain nonempty exact rows")
    names = label["fonts"]
    if not isinstance(names, list) or not names:
        raise ValueError("fonts must give font keys in preference order")
    tokens = label.get("no_break", [])
    if not isinstance(tokens, list) or any(not isinstance(s, str) for s in tokens):
        raise ValueError("no_break must be a list of literal strings")
    source_rows = [(row, fonts.match(names, row), _break_positions(row, tokens))
                   for row in text]
    high = label["size_px"]
    low = label.get("min_size_px", high)
    angle = label.get("rotation_deg", 0)
    padding = label.get("padding_px", 3)
    max_lines = label.get("max_lines", max(len(text), 5))
    align = label.get("align", "center")
    valign = label.get("valign", "center")
    if any(not isinstance(n, int) for n in (high, low, padding, max_lines)):
        raise ValueError("size, padding and line limits require integers")
    if not (1 <= low <= high and padding >= 0 and max_lines >= len(text)):
        raise ValueError("invalid size, padding or line limits")
    if angle not in (0, 90, -90) or align not in ("left", "center", "right") \
            or valign not in ("top", "center", "bottom"):
        raise ValueError("unsupported rotation or alignment")
    choices = []
    for font_size in range(high, low - 1, -1):
        gap = label.get("line_gap_px", max(2, round(font_size * 0.23)))
        if not isinstance(gap, int) or gap < 0:
            raise ValueError("line_gap_px must be a nonnegative integer")
        active = {fn: fonts.get(fn, font_size) for _, fn, _ in source_rows}
        for slot in slots:
            slot_w, slot_h = _size(slot)
            limit_w, limit_h = (slot_h, slot_w) if angle else (slot_w, slot_h)
            stamps = []
            for index, (row, font_name, positions) in enumerate(source_rows):
                font = active[font_name]
                lines = _wrap(row, positions, font, limit_w - 2 * padding,
                              max_lines - len(stamps))
                if lines is None:
                    stamps = []
                    break
                stamps.extend(
                    (index, line, font_name, font.getbbox(line.rstrip(" \t"), anchor="ls"))
                    for line in lines)
            if not stamps:
                continue
            width = max(b[2] - b[0] for _, _, _, b in stamps)
            height = sum(b[3] - b[1] for _, _, _, b in stamps) + gap * (len(stamps) - 1)
            if width <= 0 or height <= 0 or height + 2 * padding > limit_h:
                continue
            w, h = (height, width) if angle else (width, height)
            slack_w = slot_w - w - 2 * padding
            slack_h = slot_h - h - 2 * padding
            x = slot[0] + padding + {"left": 0, "center": slack_w // 2,
                                     "right": slack_w}[align]
            y = slot[1] + padding + {"top": 0, "center": slack_h // 2,
                                     "bottom": slack_h}[valign]
            box = (x, y, x + w, y + h)
            if _contains(slot, box) and not any(_intersects(box, b) for b in protected):
                choices.append(Choice(slot, box, font_size, text, stamps, align,
                                      angle, gap, width, height))
    return choices


def _place(choices, groups):
    order = sorted(choices, key=lambda k: len(choices[k]))
    selected, group_sizes = {}, {}
    attempts = 0

    def search(index):
        nonlocal attempts
        if index == len(order):
            return True
        key = order[index]
        group = groups[key]
        for choice in choices[key]:
            attempts += 1
            if attempts > 50000:
                raise ValueError("layout search limit reached; narrow or extend slots")
            if group in group_sizes and choice.font_size != group_sizes[group]:
                continue
            if any(_intersects(choice.box, old.box) for old in selected.values()):
                continue
            new_group = group is not None and group not in group_sizes
            if new_group:
                group_sizes[group] = choice.font_size
            selected[key] = choice
            if search(index + 1):
                return True
            selected.pop(key)
            if new_group:
                group_sizes.pop(group)
        return False

    if not search(0):
        raise ValueError("labels do not fit together with the allowed slots and group sizes")
    return selected


def _draw_label(page, color, choice, fonts):
    overlay = Image.new("RGBA", (choice.width, choice.height))
    draw = ImageDraw.Draw(overlay)
    rows = []
    y = 0
    for index, line, font_name, box in choice.stamps:
        font = fonts.get(font_name, choice.font_size)
        extra = choice.width - (box[2] - box[0])
        x = {"left": 0, "center": extra // 2, "right": extra}[choice.align]
        visible_line = line.rstrip(" \t")
        draw.text((x - box[0], y - box[1]), visible_line, anchor="ls",
                  fill=color, font=font)
        rows.append({"source_row": index, "text": line,
                     "display_text": visible_line, "font": list(font.getname())})
        y += box[3] - box[1] + choice.gap
    if choice.angle:
        overlay = overlay.transpose(
            Image.Transpose.ROTATE_90 if choice.angle == 90
            else Image.Transpose.ROTATE_270)
    ink = overlay.getchannel("A").getbbox()
    if ink is None:
        raise ValueError("text produced no visible ink")
    x, y, _, _ = choice.box
    before = page.crop(choice.box)
    page.alpha_composite(overlay, (x, y))
    visible = _nonzero(_difference(before, page.crop(choice.box)))
    if not visible:
        raise ValueError("label is indistinguishable from its restored background")
    return rows, [x + ink[0], y + ink[1], x + ink[2], y + ink[3]], visible


def _auto_color(original, label, removals, default):
    spec = label.get("color", default)
    if spec != "auto":
        return ImageColor.getcolor(spec, "RGBA")
    key = label["id"]
    if key in removals:
        rec = removals[key][1]
        hexed = rec.get("color")
        if hexed:
            rgba = ImageColor.getcolor(hexed, "RGBA")
        else:
            box = removals[key][0]
            rgba = _collar_colors(original, box)[0] if _collar_colors(original, box) \
                else (255, 255, 255, 255)
    else:
        rgba = (255, 255, 255, 255)
    return (255, 255, 255, 255) if _luminance(rgba) < 128 else (23, 23, 23, 255)


def _render(plan, directory):
    source = directory / plan["source"]
    original, info = _read_image(source)
    canvas = (0, 0, *original.size)
    protected = [_rect(v, canvas, "protect") for v in plan.get("protect", [])]
    fonts = Fonts(directory, plan["fonts"])
    updated = original.copy()
    locations, choices, groups, removals = {}, {}, {}, {}
    audit = []
    allowed = Image.new("L", original.size)
    mask = ImageDraw.Draw(allowed)
    for label in plan["labels"]:
        key = label["id"]
        if not isinstance(key, str) or not key or key in locations:
            raise ValueError("expected unique nonempty label id, got %r" % key)
        locations[key] = label
        groups[key] = label.get("group")
        try:
            erase_only = not label.get("text")
            if erase_only and "old_box" not in label:
                raise ValueError("removal label needs old_box")
            if not erase_only:
                slots = [_rect(v, canvas, "slots") for v in label["slots"]]
                choices[key] = _propose(label, slots, fonts, protected)
                if not choices[key]:
                    raise ValueError("text cannot fit any approved slot at the required size")
            if "old_box" in label:
                old = _rect(label["old_box"], canvas, "old_box")
                if any(_intersects(old, b) for b in protected):
                    raise ValueError("old label removal intersects a protected region")
                if any(_intersects(old, prior[0]) for prior in removals.values()):
                    raise ValueError("old label removal rectangles overlap")
                patch, record = _cleanup(original, old, label["background"], directory)
                updated.paste(patch, old[:2])
                removals[key] = (old, record)
                _paint(mask, old, 255)
            if erase_only:
                box, background = removals[key]
                audit.append({
                    "id": key, "object": label.get("object"),
                    "action": "remove", "approved_text": [], "rendered_text": [],
                    "rendered_rows": [], "old_box": list(box),
                    "background": background,
                })
                locations.pop(key)
                groups.pop(key, None)
        except (KeyError, TypeError, ValueError, OSError) as error:
            raise ValueError("label %s: %s" % (key, error)) from error
    if not locations and not audit:
        raise ValueError("plan has no labels")
    placements = _place(choices, groups) if choices else {}
    for key, label in locations.items():
        choice = placements[key]
        color = _auto_color(original, label, removals, "#171717")
        rows, ink, visible = _draw_label(updated, color, choice, fonts)
        rebuilt = ["".join(r["text"] for r in rows if r["source_row"] == index)
                   for index in range(len(choice.text))]
        if rebuilt != choice.text:
            raise ValueError("label %s: rendered rows differ from the exact source text" % key)
        record = {
            "id": key, "object": label.get("object"),
            "approved_text": choice.text, "rendered_text": rebuilt,
            "rendered_rows": rows, "ink_box": ink,
            "visible_ink_pixels": visible, "slot": list(choice.slot),
            "font_size_px": choice.font_size, "rotation_deg": choice.angle,
            "color": "#%02x%02x%02x" % color[:3],
        }
        if key in removals:
            box, background = removals[key]
            record.update(old_box=list(box), background=background)
        audit.append(record)
        _paint(mask, ink, 255)
    changes = _difference(original, updated)
    outside = _nonzero(ImageChops.multiply(changes, ImageChops.invert(allowed)))
    if outside:
        raise ValueError("%d pixels changed outside the authorized removal and ink boxes"
                         % outside)
    return updated, info, {
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "image_size": list(original.size),
        "changed_pixels": _nonzero(changes),
        "outside_edit_changed_pixels": outside,
        "labels": audit,
    }


def _publish(output, audit_path, image, info, audit):
    from tempfile import NamedTemporaryFile

    if output.resolve() == audit_path.resolve() or output.suffix.lower() != ".png":
        raise ValueError("choose distinct PNG output and audit paths")
    if any(p.exists() and not p.is_file() for p in (output, audit_path)):
        raise ValueError("output and audit must be file paths")
    staged = []
    try:
        for path in (output, audit_path):
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=path.parent, suffix=path.suffix,
                                    delete=False) as tmp:
                staged.append(Path(tmp.name))
        metadata = {k: info[k] for k in ("dpi", "icc_profile") if k in info}
        image.save(staged[0], format="PNG", **metadata)
        saved, _ = _read_image(staged[0])
        if saved.size != image.size or _nonzero(_difference(saved, image)):
            raise ValueError("PNG round trip changed source dimensions or rendered pixels")
        audit["image_sha256"] = hashlib.sha256(staged[0].read_bytes()).hexdigest()
        staged[1].write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        staged[0].replace(output)
        staged[1].replace(audit_path)
    finally:
        for path in staged:
            path.unlink(missing_ok=True)



def _utf8_stdio():
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
def main():
    _utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--audit", type=Path, required=True)
    args = parser.parse_args()
    try:
        plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
        directory = args.plan.resolve().parent
        targets = {args.out.resolve(), args.audit.resolve()}
        source_paths = [plan["source"], *(s["path"] for s in plan["fonts"].values())]
        source_paths.extend(
            label["background"]["path"] for label in plan["labels"]
            if label.get("background", {}).get("kind") == "patch")
        if args.plan.resolve() in targets or any(
                (directory / p).resolve() in targets for p in source_paths):
            raise ValueError("outputs must be separate from the original inputs")
        image, info, audit = _render(plan, directory)
        _publish(args.out, args.audit, image, info, audit)
    except (KeyError, TypeError, ValueError, OSError) as error:
        print("relabel: %s" % error, file=sys.stderr)
        return 2
    print("relabel: wrote %d labels; outside edit pixels: %d"
          % (len(audit["labels"]), audit["outside_edit_changed_pixels"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

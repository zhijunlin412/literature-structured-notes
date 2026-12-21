#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Crop helper so a vision-capable agent can locate old text precisely.

Modes:
    --grid N   split the figure into N x N tiles with coordinate labels
    --plan P   for each label in case_plan.json, crop bbox (+pad) into one file
               named after the label id, plus one file per row of the approved
               text burned into a side strip for at-a-glance comparison

Usage:
    python crop_preview.py IMAGE OUTDIR --grid 3
    python crop_preview.py IMAGE OUTDIR --plan case_plan.json --pad 24
"""

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

DEFAULT_FONT = None


def _font(size):
    global DEFAULT_FONT
    if DEFAULT_FONT is None:
        try:
            import os
            for root in ("/usr/share/fonts", "C:/Windows/Fonts"):
                for base, _, files in os.walk(root):
                    for name in ("arial.ttf", "DejaVuSans.ttf", "msyh.ttc"):
                        if name in files:
                            DEFAULT_FONT = ImageFont.truetype(
                                str(Path(base) / name), size)
                            return DEFAULT_FONT
        except Exception:
            pass
        DEFAULT_FONT = ImageFont.load_default()
    return DEFAULT_FONT


def grid_crops(img, outdir, n):
    outdir.mkdir(parents=True, exist_ok=True)
    w, h = img.size
    cw = (w + n - 1) // n
    ch = (h + n - 1) // n
    tiles = []
    for i in range(n):
        for j in range(n):
            box = (j * cw, i * ch, min(w, (j + 1) * cw), min(h, (i + 1) * ch))
            tile = img.crop(box).convert("RGB")
            draw = ImageDraw.Draw(tile)
            label = "x:%d-%d y:%d-%d" % (box[0], box[2], box[1], box[3])
            draw.rectangle((0, 0, tile.width - 1, tile.height - 1), outline=(255, 0, 0))
            draw.text((6, 6), label, fill=(255, 0, 0), font=_font(14))
            path = outdir / "tile_r%d_c%d.png" % (i, j)
            tile.save(path)
            tiles.append(path.name)
    return tiles


def plan_crops(img, plan, outdir, pad):
    outdir.mkdir(parents=True, exist_ok=True)
    w, h = img.size
    made = []
    for lab in plan.get("labels", []):
        box = lab.get("bbox")
        if not box:
            continue
        x0 = max(0, box[0] - pad)
        y0 = max(0, box[1] - pad)
        x1 = min(w, box[2] + pad)
        y1 = min(h, box[3] + pad)
        crop = img.crop((x0, y0, x1, y1)).convert("RGB")
        strip_h = 18 * max(1, len(lab.get("rows", []))) + 8
        strip = Image.new("RGB", (crop.width, crop.height + strip_h), (255, 255, 255))
        strip.paste(crop, (0, strip_h))
        draw = ImageDraw.Draw(strip)
        draw.rectangle((0, 0, strip.width - 1, strip.height - 1), outline=(255, 0, 0))
        header = "%s [%d,%d,%d,%d] target: %s" % (
            lab["id"], box[0], box[1], box[2], box[3],
            " / ".join(lab.get("rows", [])) or lab.get("old") or "?")
        draw.text((4, 4), header[:160], fill=(200, 0, 0), font=_font(13))
        path = outdir / ("crop_%s.png" % lab["id"])
        strip.save(path)
        made.append(path.name)
    return made



def _utf8_stdio():
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("image")
    ap.add_argument("outdir")
    ap.add_argument("--grid", type=int, default=None)
    ap.add_argument("--plan", default=None)
    ap.add_argument("--pad", type=int, default=24)
    args = ap.parse_args(argv)
    try:
        with Image.open(args.image) as im:
            img = im.convert("RGBA")
    except OSError as exc:
        print("crop_preview: %s" % exc, file=sys.stderr)
        return 2
    outdir = Path(args.outdir)
    made = []
    if args.grid:
        made += grid_crops(img, outdir, args.grid)
    if args.plan:
        with open(args.plan, "r", encoding="utf-8-sig") as fh:
            plan = json.load(fh)
        made += plan_crops(img, plan, outdir, args.pad)
    if not made:
        print("crop_preview: nothing to do (pass --grid N and/or --plan P)",
              file=sys.stderr)
        return 2
    print("crop_preview: wrote %d crops to %s" % (len(made), outdir))
    for name in made:
        print("  %s" % name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

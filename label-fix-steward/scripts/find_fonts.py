#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Scan system fonts and pick files that actually cover the target strings.

Prints a JSON ``fonts`` block that drops straight into a relabel render plan.
Latin-preferred and CJK-preferred families are probed in order; the first
file whose cmap covers the whole sample wins.  A font is reported as missing
rather than silently substituted.

Usage:
    python find_fonts.py [--sample "温度 Temperature 37 °C µg/mL ×10⁻⁵"]
                         [--latin "DejaVu Sans,Arial"] [--cjk "Noto Sans CJK SC"]
                         [--dirs /usr/share/fonts,C:/Windows/Fonts] [-o fonts.json]

Exit codes: 0 at least one usable font found, 2 none found.
"""

import argparse
import json
import os
import sys

try:
    from fontTools.ttLib import TTFont, TTCollection
except ImportError:
    TTFont = None
    TTCollection = None

DEFAULT_DIRS = [
    "/usr/share/fonts", "/usr/local/share/fonts", "/root/.fonts",
    "/usr/share/fonts/truetype", "C:/Windows/Fonts",
    os.path.expanduser("~/.fonts"), "/Library/Fonts",
    "/System/Library/Fonts",
]
LATIN_PREFER = ["DejaVu Sans", "Liberation Sans", "Arial", "Helvetica",
                "Noto Sans", "FreeSans"]
CJK_PREFER = ["Noto Sans CJK SC", "Noto Sans CJK", "Source Han Sans SC",
              "Microsoft YaHei", "SimHei", "WenQuanYi Micro Hei", "PingFang SC"]
CJK_HINT = "温度浓度细胞图对照"
SYMBOL_HINT = "°µ×−±·₂⁻⁵αβγΔ"


def iter_font_files(dirs):
    for root in dirs:
        if not root or not os.path.isdir(root):
            continue
        for base, _, files in os.walk(root):
            for name in sorted(files):
                if os.path.splitext(name)[1].lower() in (".ttf", ".otf", ".ttc", ".otc"):
                    yield os.path.join(base, name)


def font_names(path):
    """Yield (family, index) for every face in the file."""
    if TTFont is None:
        return
    try:
        if path.lower().endswith((".ttc", ".otc")):
            coll = TTCollection(path, lazy=True)
            faces = list(enumerate(coll.fonts))
        else:
            faces = [(0, TTFont(path, lazy=True))]
        for index, font in faces:
            try:
                table = font["name"]
                fam = None
                for rec in table.names:
                    if rec.nameID == 1:
                        try:
                            fam = rec.toUnicode()
                            break
                        except Exception:
                            continue
                yield (fam or os.path.basename(path), index)
            finally:
                font.close()
    except Exception:
        return


def cmap_of(path, index):
    with TTFont(path, fontNumber=index, lazy=True) as font:
        return frozenset(c for c, g in (font.getBestCmap() or {}).items()
                         if g != ".notdef")


def coverage(path, index, sample):
    need = {ord(ch) for ch in sample if not ch.isspace()}
    try:
        have = cmap_of(path, index)
    except Exception:
        return need, 0.0
    missing = need - have
    return missing, (1.0 - len(missing) / max(1, len(need)))



def _utf8_stdio():
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sample", default=CJK_HINT + " Temperature (K) " + SYMBOL_HINT)
    ap.add_argument("--latin", default=",".join(LATIN_PREFER))
    ap.add_argument("--cjk", default=",".join(CJK_PREFER))
    ap.add_argument("--dirs", default=",".join(DEFAULT_DIRS))
    ap.add_argument("--any-latin", action="store_true",
                    help="accept any latin-capable font when preferred ones miss")
    ap.add_argument("-o", "--out", default=None)
    args = ap.parse_args(argv)
    if TTFont is None:
        print("find_fonts: fontTools is required (pip install fonttools)", file=sys.stderr)
        return 2
    dirs = [d.strip() for d in args.dirs.split(",") if d.strip()]
    latin_pref = [s.strip() for s in args.latin.split(",") if s.strip()]
    cjk_pref = [s.strip() for s in args.cjk.split(",") if s.strip()]
    sample = args.sample

    faces = []  # (family_lower, family, path, index)
    for path in iter_font_files(dirs):
        for fam, index in font_names(path):
            faces.append((fam.lower(), fam, path, index))
    report = {"scanned_faces": len(faces), "sample": sample, "picked": {}, "notes": []}

    def pick(prefer, role, must_cover):
        for want in prefer:
            for fam_lower, fam, path, index in faces:
                if want.lower() in fam_lower:
                    missing, cov = coverage(path, index, must_cover)
                    if not missing:
                        return {"path": path, "index": index, "family": fam,
                                "coverage": 1.0}
        best = None
        for fam_lower, fam, path, index in faces:
            missing, cov = coverage(path, index, must_cover)
            if best is None or len(missing) < len(best[0]):
                best = (missing, fam, path, index, cov)
            if not missing:
                break
        if best and not best[0]:
            return {"path": best[2], "index": best[3], "family": best[1],
                    "coverage": 1.0}
        if best and best[4] >= 0.999 and role == "latin" and args.any_latin:
            return {"path": best[2], "index": best[3], "family": best[1],
                    "coverage": best[4]}
        if best:
            report["notes"].append(
                "%s: best candidate %s misses %s"
                % (role, best[1], " ".join("U+%04X" % c for c in sorted(best[0])[:12])))
        return None

    latin = pick(latin_pref, "latin", sample)
    if latin:
        report["picked"]["latin"] = latin
    cjk = pick(cjk_pref, "cjk", CJK_HINT + sample)
    if cjk and (not latin or cjk["path"] != latin["path"] or cjk["index"] != latin["index"]):
        report["picked"]["cjk"] = cjk
    elif cjk:
        report["notes"].append("cjk: same face as latin")
    if not cjk:
        report["notes"].append("cjk_font_missing: no face covers the CJK sample")
    if not latin:
        report["notes"].append("latin_font_missing: no face covers the latin sample")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["picked"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

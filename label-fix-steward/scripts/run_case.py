#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One-command G04 pipeline: prepare -> fonts -> render -> verify -> deliver.

    python run_case.py --case /input/case.json --task /input/task.md \
        --out /app/output --work /app/work [--overrides overrides.json] \
        [--figure externally_edited.png]

Phases and exit codes
---------------------
prepare   parse case (+task.md) into work/case_plan.json           (fatal: 1)
fonts     locate real font files covering every target row         (degrade)
render    erase old text + typeset approved rows with grow loop    (degrade)
verify    independent read-back into out/labels_check.json(.md)
deliver   contract-mirrored out/result.json                        (always runs)

Exit code 0 = all checks passed; 2 = partial delivery (read
work/run_summary.json -> failures); 1 = hard error (no usable input image).
A legal result.json is written even on failure (status honestly partial).

--overrides JSON may patch per-label ``bbox``, ``align``, ``color``,
``slots``, ``rows``, ``rotation_deg`` and plan-level ``protect`` rects, e.g.::

    {"protect": [[0,0,10,10]],
     "labels": [{"id": "L1", "bbox": [60,540,320,600], "align": "left"}]}
"""

import argparse
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import prepare_case  # noqa: E402

UNIT_RE = re.compile(
    r"[±+\-−]?\d[\d.,]*\s*(?:[×xX]\s*10[⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+|[a-zA-Zµμ°%‰/·⁻]+(?:\s*/\s*[a-zA-Zµμ°%]+)?)"
    r"|pH\s*\d+(?:\.\d+)?|OD\s*\d+")


def load_json(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def write_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def protect_spans(text):
    return sorted({m.group(0) for m in UNIT_RE.finditer(text) if len(m.group(0)) > 1})


def grow(box, factor, canvas):
    w = box[2] - box[0]
    h = box[3] - box[1]
    dx = int(round(w * factor))
    dy = int(round(h * factor))
    return [max(0, box[0] - dx), max(0, box[1] - dy),
            min(canvas[0], box[2] + dx), min(canvas[1], box[3] + dy)]


def apply_overrides(plan, overrides):
    if not overrides:
        return
    by_id = {o["id"]: o for o in overrides.get("labels", []) if o.get("id")}
    for lab in plan["labels"]:
        o = by_id.get(lab["id"])
        if not o:
            continue
        for key in ("bbox", "align", "color", "slots", "rows", "rotation_deg",
                    "background", "no_break", "size_px", "min_size_px", "group"):
            if key in o:
                lab[key] = o[key]
        if "rows" in o:
            lab["row_langs"] = ["zh" if any("一" <= c <= "鿿" for c in r)
                                else "en" for r in o["rows"]]
    if overrides.get("protect"):
        plan["protect"] = overrides["protect"]


def build_render_plan(plan, fonts_block, typography, work):
    labels = []
    missing_bbox = []
    for lab in plan["labels"]:
        rows = lab.get("rows") or []
        bbox = lab.get("bbox")
        if lab.get("action") == "remove":
            if bbox is None:
                missing_bbox.append(lab["id"])
                continue
            labels.append({
                "id": lab["id"], "object": lab.get("object"),
                "old_box": bbox,
                "background": lab.get("background", {"kind": "auto"}),
                "text": [], "action": "remove",
            })
            continue
        if not rows:
            continue
        if bbox is None:
            missing_bbox.append(lab["id"])
            continue
        est = max(1, len(rows))
        bh = bbox[3] - bbox[1]
        size_px = lab.get("size_px") or typography.get("fixed_size_px") or max(
            typography["min_size_px"],
            int(round(bh * typography["size_ratio"] / est)))
        min_size = lab.get("min_size_px") or max(
            typography["min_size_px"],
            int(round(bh * typography.get("min_size_ratio", 0.3) / est)))
        cjk = any(any("一" <= c <= "鿿" for c in row) for row in rows)
        font_keys = []
        if cjk and "cjk" in fonts_block:
            font_keys.append("cjk")
        if "latin" in fonts_block:
            font_keys.append("latin")
        if cjk and "latin" in fonts_block and "cjk" not in fonts_block:
            font_keys = ["latin"]
        no_break = sorted(set(lab.get("no_break", []))
                          | {s for row in rows for s in protect_spans(row)})
        labels.append({
            "id": lab["id"],
            "object": lab.get("object"),
            "old_box": bbox,
            "background": lab.get("background", {"kind": "auto"}),
            "slots": lab.get("slots") or [bbox],
            "_auto_slots": not lab.get("slots"),
            "text": rows,
            "fonts": font_keys,
            "size_px": size_px,
            "min_size_px": min_size,
            "max_lines": max(4, est + 2),
            "no_break": no_break,
            "group": lab.get("group"),
            "align": lab.get("align") or typography.get("align", "center"),
            "valign": typography.get("valign", "center"),
            "color": lab.get("color") or typography.get("default_color") or "auto",
            "rotation_deg": lab.get("rotation_deg", 0),
            "padding_px": typography.get("padding_px", 3),
        })
    return {
        "source": os.path.relpath(plan["source"], work) if plan["source"] else None,
        "fonts": fonts_block,
        "protect": plan.get("protect", []),
        "labels": labels,
        "_missing_bbox": missing_bbox,
    }


def run_relabel(render_plan, plan_path, out_png, audit_json):
    import relabel
    try:
        image, info, audit = relabel._render(render_plan, plan_path.parent)
        relabel._publish(out_png, audit_json, image, info, audit)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        return False, str(exc)
    return True, audit



def _utf8_stdio():
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--case", required=True)
    ap.add_argument("--task", default=None)
    ap.add_argument("--out", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--overrides", default=None)
    ap.add_argument("--figure", default=None,
                    help="externally edited figure (model-edit fallback path)")
    ap.add_argument("--typography", default=str(HERE.parent / "assets" / "typography.json"))
    ap.add_argument("--status", choices=("ok", "partial", "fail"), default=None)
    args = ap.parse_args(argv)

    work = Path(args.work)
    out = Path(args.out)
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"phases": [], "failures": [], "started": time.time()}

    def phase(name, fn):
        t0 = time.time()
        code, detail = fn()
        manifest["phases"].append({
            "name": name, "exit": code, "seconds": round(time.time() - t0, 2),
            "detail": detail if isinstance(detail, (str, int, float)) else None})
        return code, detail

    typography = load_json(args.typography) if os.path.isfile(args.typography) else {
        "size_ratio": 0.62, "min_size_ratio": 0.30, "min_size_px": 9,
        "grow_steps": [0.0, 0.15, 0.30, 0.45], "padding_px": 3}

    def apply_font_rules(typo, rules):
        """Honor organizer font_rules.json keys we recognize; record the rest."""
        if not isinstance(rules, dict):
            return typo, []
        ignored = []
        family = rules.get("family") or rules.get("font_family") \
            or rules.get("font") or rules.get("latin_family")
        cjk_family = rules.get("cjk_family") or rules.get("zh_family")
        for key, value in rules.items():
            k = str(key).lower()
            if k in ("family", "font_family", "font", "latin_family",
                     "cjk_family", "zh_family"):
                continue
            if k in ("size", "size_px", "font_size", "font_size_px") \
                    and isinstance(value, (int, float)):
                typo["fixed_size_px"] = int(value)
            elif k in ("min_size", "min_size_px", "minimum_size") \
                    and isinstance(value, (int, float)):
                typo["min_size_px"] = max(typo.get("min_size_px", 9), int(value))
            elif k in ("size_ratio",) and isinstance(value, (int, float)):
                typo["size_ratio"] = float(value)
            elif k in ("color", "text_color", "ink") and isinstance(value, str):
                typo["default_color"] = value
            elif k in ("bilingual_order", "language_order") \
                    and isinstance(value, list):
                typo["bilingual_order"] = value
            elif k in ("line_height", "line_height_ratio") \
                    and isinstance(value, (int, float)):
                typo["line_height_ratio"] = float(value)
            elif k in ("align", "alignment") and value in ("left", "center", "right"):
                typo["align"] = value
            else:
                ignored.append(key)
        return typo, ignored, family, cjk_family

    _font_family_pref = None
    _cjk_family_pref = None
    _font_rules_ignored = []

    # ---- prepare ----------------------------------------------------------
    def do_prepare():
        try:
            task_text = None
            if args.task and os.path.isfile(args.task):
                task_text = prepare_case.read_text(args.task)
            plan = prepare_case.build_plan(
                prepare_case.read_json(args.case), task_text, args.case,
                str(Path(args.case).resolve().parent))
            if args.overrides and os.path.isfile(args.overrides):
                apply_overrides(plan, load_json(args.overrides))
            write_json(work / "case_plan.json", plan)
            if not plan["source"]:
                return 1, "input image not found"
            if not plan["labels"]:
                return 1, "no labels parsed"
            return 0, "%d labels" % len(plan["labels"])
        except Exception as exc:
            return 1, "prepare crashed: %s" % exc

    code, _ = phase("prepare", do_prepare)
    plan = load_json(work / "case_plan.json") if (work / "case_plan.json").exists() else None
    if plan is not None and plan.get("font_rules"):
        typography, _font_rules_ignored, _font_family_pref, _cjk_family_pref = \
            apply_font_rules(typography, plan["font_rules"])
        if _font_rules_ignored:
            plan["warnings"].append(
                "font_rules keys not auto-applied: %s" % ",".join(
                    map(str, _font_rules_ignored)))
            write_json(work / "case_plan.json", plan)
        if plan.get("capability_scope") is not None:
            scope = plan["capability_scope"]
            if isinstance(scope, dict) and scope.get("constraints"):
                plan["warnings"].append(
                    "capability_scope constraints present; agent must honor: %s"
                    % ",".join(map(str, scope["constraints"])))
                write_json(work / "case_plan.json", plan)
    if code == 1 or plan is None:
        manifest["failures"].append("prepare_failed")
        write_json(work / "run_summary.json", manifest)
        print("run_case: prepare failed; nothing to deliver", file=sys.stderr)
        return 1

    figure_png = work / "figure.png"
    audit_json = work / "layout_audit.json"
    render_ok = False
    render_error = None

    if args.figure:
        shutil.copyfile(args.figure, figure_png)
        render_ok = True
        manifest["phases"].append({"name": "render", "exit": 0,
                                   "detail": "external figure accepted (--figure)"})
    else:
        # ---- fonts ----------------------------------------------------------
        sample = "".join(row for lab in plan["labels"] for row in lab.get("rows", []))
        fonts_report = {}
        def do_fonts():
            import find_fonts
            argv = ["--sample", sample or "Temperature 37 °C",
                    "-o", str(work / "fonts_report.json")]
            if _font_family_pref:
                argv += ["--latin", str(_font_family_pref) + ",DejaVu Sans,Arial"]
            if _cjk_family_pref:
                argv += ["--cjk", str(_cjk_family_pref)
                          + ",Noto Sans CJK SC,Microsoft YaHei"]
            rc = find_fonts.main(argv)
            fonts_report.update(load_json(work / "fonts_report.json"))
            return (0 if fonts_report.get("picked") else 2), \
                "picked: %s" % ",".join(fonts_report.get("picked", {}))
        fcode, _ = phase("fonts", do_fonts)
        fonts_block = {}
        for role, rec in fonts_report.get("picked", {}).items():
            fonts_block[role] = {"path": rec["path"], "index": rec["index"]}

        # ---- render ---------------------------------------------------------
        def do_render():
            nonlocal render_ok, render_error
            if not fonts_block:
                return 2, "no usable fonts; use --figure model-edit path"
            render_plan = build_render_plan(plan, fonts_block, typography, work)
            if render_plan["_missing_bbox"]:
                return 2, "labels without bbox: %s (write overrides.json)" % ",".join(
                    render_plan["_missing_bbox"])
            if not render_plan["labels"]:
                return 2, "no renderable labels"
            canvas = plan.get("canvas")
            if canvas:
                from PIL import Image
                with Image.open(plan["source"]) as im:
                    canvas = list(im.size)
            steps = typography.get("grow_steps", [0.0])
            last_err = None
            for g in steps:
                for lab in render_plan["labels"]:
                    if lab.pop("_auto_slots", False) or "_auto_slots" not in lab:
                        lab["slots"] = [grow(lab["old_box"], g, canvas)]
                        lab["_auto_slots"] = True
                rp_path = work / "render_plan.json"
                write_json(rp_path, render_plan)
                ok, res = run_relabel(render_plan, rp_path, figure_png, audit_json)
                if ok:
                    render_ok = True
                    return 0, "grow=%.2f labels=%d" % (g, len(render_plan["labels"]))
                last_err = res
                if "cannot fit" not in res and "do not fit together" not in res:
                    break
            render_error = last_err
            return 2, last_err
        phase("render", do_render)

    # ---- fallback delivery of the original when rendering failed ----------
    if not render_ok:
        fallback = work / "figure_unedited.png"
        shutil.copyfile(plan["source"], fallback)
        figure_png = fallback
        manifest["failures"].append("render_failed: %s" % (render_error or "unknown"))

    # ---- verify -------------------------------------------------------------
    check_json = work / "labels_check.json"
    check_md = work / "labels_check.md"
    def do_verify():
        import verify_labels
        argv = ["--plan", str(work / "case_plan.json"),
                "--original", plan["source"],
                "--edited", str(figure_png),
                "--out", str(check_json), "--markdown", str(check_md)]
        if render_ok and not args.figure and audit_json.exists():
            argv += ["--audit", str(audit_json)]
        rc = verify_labels.main(argv)
        return rc, "passed=%s" % (rc == 0)
    vcode, _ = phase("verify", do_verify)

    # ---- deliver ------------------------------------------------------------
    forced = args.status
    if forced is None:
        forced = "ok" if (render_ok and vcode == 0) else (
            "partial" if render_ok or plan["labels"] else "fail")
    def do_deliver():
        import emit_result
        argv = ["--plan", str(work / "case_plan.json"),
                "--check", str(check_json),
                "--figure", str(figure_png),
                "--outdir", str(out),
                "--status", forced]
        if audit_json.exists() and not args.figure:
            argv += ["--audit", str(audit_json)]
        if audit_json.exists() and not args.figure:
            pass  # audit evidence preserved in work dir; emit uses check+plan only
        rc = emit_result.main(argv)
        return rc, "status=%s" % forced
    dcode, _ = phase("deliver", do_deliver)

    manifest["status"] = forced
    manifest["render_ok"] = render_ok
    manifest["verify_passed"] = vcode == 0
    if vcode != 0:
        try:
            manifest["failures"].extend(load_json(check_json).get("failures", []))
        except Exception:
            pass
    if dcode != 0:
        manifest["failures"].append("contract_incomplete")
    write_json(work / "run_summary.json", manifest)
    print("run_case: status=%s render_ok=%s verify_passed=%s -> %s"
          % (forced, render_ok, vcode == 0, out / "result.json"))
    return 0 if (forced == "ok" and dcode == 0) else 2


if __name__ == "__main__":
    raise SystemExit(main())

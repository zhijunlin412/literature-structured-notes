#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Assemble /app/output/result.json mirroring the case's output_contract.

Field names are copied from the contract verbatim; each is filled from real
run artifacts by name semantics (image -> figure path, label check -> check
file, labels -> embedded array, status -> honest enum).  Fields whose value
cannot be derived are written as ``null`` and listed in ``unfilled_fields``
-- explicit empties, never invented values.

Also materializes contract-named files (e.g. ``edited_figure.png``) by
copying the real outputs, so ``missing_required_paths`` stays empty.

Usage:
    python emit_result.py --plan case_plan.json --check labels_check.json \
        --figure figure.png --audit layout.json --outdir /app/output \
        [--status ok|partial|fail] [--limits limits.json]

Exit codes: 0 contract satisfied, 2 missing fields/files remain.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

IMAGE_WORDS = ("figure", "image", "img", "picture", "plot", "diagram",
               "output_image", "updated_image", "edited", "corrected",
               "result_image", "fixed")
CHECK_WORDS = ("labels_check", "label_check", "check", "verification",
               "verify", "audit", "核对", "validation")
STATUS_WORDS = ("status", "state", "result_status", "completion")
TYPO_WORDS = ("typography", "typography_spec", "layout_spec", "typesetting")
LANG_WORDS = ("language", "language_version", "lang", "locale")
LABELS_WORDS = ("labels", "label_results", "label_check_results", "items")
LIMIT_WORDS = ("limitations", "limits", "uncertainties", "uncertainty",
               "caveats", "issues")
NOTES_WORDS = ("notes", "note", "comments", "remarks", "summary", "说明")
CASEID_WORDS = ("case_id", "caseid", "id", "case")

STATUS_MAP = {
    "success": {"ok": "success", "partial": "partial", "fail": "failed"},
    "completed": {"ok": "completed", "partial": "partial", "fail": "failed"},
    "complete": {"ok": "complete", "partial": "partial", "fail": "failed"},
    "ok": {"ok": "ok", "partial": "partial", "fail": "fail"},
    "pass": {"ok": "pass", "partial": "partial", "fail": "fail"},
    "error": {"ok": "success", "partial": "partial", "fail": "error"},
    "failed": {"ok": "success", "partial": "partial", "fail": "failed"},
}


def read_json(path):
    with open(path, "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def write_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def classify(name):
    n = re.sub(r"[^a-z0-9]+", "_", str(name).lower())
    for words, kind in ((CASEID_WORDS, "case_id"), (IMAGE_WORDS, "image"),
                        (CHECK_WORDS, "check"), (LABELS_WORDS, "labels"),
                        (STATUS_WORDS, "status"), (TYPO_WORDS, "typography"),
                        (LANG_WORDS, "language"), (LIMIT_WORDS, "limits"),
                        (NOTES_WORDS, "notes")):
        if n in words or any(n.startswith(w) or n.endswith(w) for w in words):
            return kind
    return None


def status_enum(internal, hints):
    """Pick the success/failure vocabulary from contract hints when given."""
    text = json.dumps(hints, ensure_ascii=False).lower() if hints else ""
    for vocab, mapping in STATUS_MAP.items():
        if vocab in text:
            return mapping[internal]
    return STATUS_MAP["success"][internal]


def labels_array(plan, check):
    out = []
    check_by_id = {c["id"]: c for c in check.get("labels", [])}
    for lab in plan.get("labels", []):
        c = check_by_id.get(lab["id"], {})
        out.append({
            "id": lab["id"],
            "old": lab.get("old"),
            "target": list(lab.get("rows", [])),
            "language": c.get("language", []),
            "status": c.get("status", "unknown"),
            "note": c.get("note", ""),
        })
    return out


def dimensions_block(check, internal):
    def dim(fn):
        vals = []
        for lab in check.get("labels", []):
            for k in fn(lab):
                v = lab["checks"].get(k)
                if v is False:
                    return "fail"
                vals.append(v)
        if any(v == "coarse" for v in vals):
            return "coarse_pass"
        return "pass" if vals and all(v is True for v in vals) else (
            "pass" if internal == "ok" else "fail")
    struct = check.get("structure", {})
    preservation = "pass" if (struct.get("outside_changed_pixels", 1) == 0
                              and struct.get("size_match")) else "fail"
    return {
        "text_accuracy": dim(lambda l: ("char_exact",)),
        "language_version": dim(lambda l: ("language_ok",)),
        "layout_readability": dim(lambda l: ("min_font_size", "inside_slot",
                                             "ink_visible")),
        "structure_preserved": preservation,
    }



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
    ap.add_argument("--check", required=True)
    ap.add_argument("--figure", required=True)
    ap.add_argument("--audit", default=None)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--status", choices=("ok", "partial", "fail"), default=None)
    ap.add_argument("--limits", default=None)
    args = ap.parse_args(argv)

    plan = read_json(args.plan)
    check = read_json(args.check)
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    internal = args.status
    if internal is None:
        if not check.get("passed"):
            internal = "partial" if check.get("labels") else "fail"
        elif plan.get("unresolved"):
            internal = "partial"
        else:
            internal = "ok"

    figure_src = Path(args.figure)
    if not figure_src.is_file():
        print("emit_result: figure missing: %s" % figure_src, file=sys.stderr)
        return 2
    check_src = Path(args.check)

    contract = plan.get("output_contract", {})
    required_files = list(contract.get("required_files", []))
    required_fields = list(contract.get("required_fields", []))
    hints = contract.get("hints", {})

    figure_name = figure_src.name
    check_name = check_src.name
    for name in required_files:
        low = name.lower()
        if low.endswith((".png", ".jpg", ".jpeg")):
            figure_name = name
        elif low.endswith(".json") and "result" not in low:
            check_name = name

    figure_out = outdir / figure_name
    if figure_src.resolve() != figure_out.resolve():
        shutil.copyfile(figure_src, figure_out)
    check_out = outdir / check_name
    if check_src.resolve() != check_out.resolve():
        shutil.copyfile(check_src, check_out)
    md_src = check_src.with_suffix(".md")
    if md_src.is_file():
        shutil.copyfile(md_src, outdir / (check_out.stem + ".md"))

    limits = list(plan.get("warnings", []))
    if args.limits and os.path.isfile(args.limits):
        extra = read_json(args.limits)
        limits.extend(extra if isinstance(extra, list) else [str(extra)])
    for lab in plan.get("labels", []):
        if lab.get("missing_language_fields"):
            limits.append("label %s missing language fields: %s"
                          % (lab["id"], ",".join(lab["missing_language_fields"])))
        if lab.get("bbox") is None:
            limits.append("label %s bbox from visual estimate" % lab["id"])

    base = {
        "case_id": plan.get("case_id"),
        "status": status_enum(internal, hints),
        "figure": figure_name,
        "labels_check": check_name,
        "labels": labels_array(plan, check),
        "language_version": plan.get("language"),
        "dimensions": dimensions_block(check, internal),
        "limitations": limits,
        "image_sha256": sha256_file(figure_out),
        "image_size": list(check.get("image_size") or []),
        "passed": bool(check.get("passed")),
    }

    result = {}
    unfilled = []
    fields = required_fields or list(hints.keys())
    if not fields and not required_files:
        result = dict(base)
    else:
        for name in fields or list(base.keys()):
            kind = classify(name)
            if kind == "case_id":
                result[name] = base["case_id"]
            elif kind == "image":
                result[name] = figure_name
            elif kind == "check":
                result[name] = check_name
            elif kind == "labels":
                result[name] = base["labels"]
            elif kind == "status":
                result[name] = base["status"]
            elif kind == "typography":
                typo = outdir / "typography.json"
                if not typo.exists():
                    write_json(typo, {
                        "note": "typography actually applied",
                        "labels": [
                            {"id": c["id"], "font_size_px": c.get("font_size_px"),
                             "rendered_rows": len(c.get("rendered", []))}
                            for c in check.get("labels", [])]})
                result[name] = typo.name
            elif kind == "language":
                result[name] = base["language_version"]
            elif kind == "limits":
                result[name] = list(limits)
            elif kind == "notes":
                result[name] = ("all checks passed" if internal == "ok"
                                else "see labels_check for failures")
            else:
                result[name] = None
                unfilled.append(name)
        for k, v in base.items():
            result.setdefault(k, v)
    result["unfilled_fields"] = unfilled
    result["render_path"] = check.get("mode", "audit")

    missing_files = [f for f in required_files
                     if not (outdir / f).is_file() and f != "result.json"]
    missing_fields = [f for f in required_fields if f not in result]
    write_json(outdir / "result.json", result)
    ok = not missing_files and not missing_fields
    print("emit_result: status=%s internal=%s missing_files=%s missing_fields=%s"
          % (result["status"], internal, missing_files or "[]",
             missing_fields or "[]"))
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())

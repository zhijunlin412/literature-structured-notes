#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline end-to-end suite for the label-fix skill (synthetic probes only).

Builds four synthetic figures with Pillow, runs the full pipeline on each,
and asserts on exit codes, contract satisfaction, pixel preservation and
exact text reconstruction.  No official platform data is used; every probe
carries ``official=false`` in its case_id.

    python selftest.py [--keep] [--work DIR]

Exit codes: 0 all assertions passed, 1 at least one failed, 2 missing deps.
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", name,
                          (" -- " + detail) if detail else ""))


def make_original(path, size, labels, bg=(255, 255, 255, 255), gradient=False,
                  draw_axes=True):
    """Render a synthetic 'original' figure with old (defective) text burned in."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", size, bg)
    if gradient:
        px = img.load()
        for y in range(size[1]):
            for x in range(size[0]):
                v = int(255 - 60 * (x + y) / (size[0] + size[1]))
                px[x, y] = (v, v, v, 255)
    draw = ImageDraw.Draw(img)
    if draw_axes:
        draw.line((60, size[1] - 60, size[0] - 40, size[1] - 60), fill=(0, 0, 0), width=2)
        draw.line((60, 40, 60, size[1] - 60), fill=(0, 0, 0), width=2)
        draw.line((80, 100, size[0] - 80, size[1] - 120), fill=(31, 92, 139), width=2)
        for i in range(4):
            x = 100 + i * 120
            draw.ellipse((x, size[1] - 80 - i * 30, x + 6, size[1] - 74 - i * 30),
                         fill=(200, 60, 60))
    try:
        font = ImageFont.truetype("arial.ttf", 18)
    except Exception:
        font = ImageFont.load_default()
    for text, xy in labels:
        draw.text(xy, text, fill=(10, 10, 10), font=font)
    img.save(path)
    return path


def run_pipeline(case, work_root, out_root, extra=None):
    import run_case as rc
    argv = ["--case", str(case["case_path"]),
            "--out", str(out_root),
            "--work", str(work_root)]
    if case.get("task_path"):
        argv += ["--task", str(case["task_path"])]
    if extra:
        argv += extra
    return rc.main(argv)


def write_case(root, case_id, language, labels, contract, size=(800, 520),
               old_text=None, bg=(255, 255, 255, 255), gradient=False,
               font_hint=None, draw_axes=True):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    old_specs = old_text or [(lab.get("old") or "?", (lab["bbox"][0], lab["bbox"][1]))
                             for lab in labels]
    img = root / "original.png"
    make_original(img, size, old_specs, bg=bg, gradient=gradient,
                  draw_axes=draw_axes)
    case = {
        "case_id": case_id,
        "language": language,
        "image": "original.png",
        "labels": labels,
        "output_contract": contract,
    }
    if font_hint:
        case["font"] = font_hint
    case_path = root / "case.json"
    case_path.write_text(json.dumps(case, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    return {"case_path": case_path, "img": img, "size": size}


def have_fonts():
    try:
        import fontTools  # noqa
        import PIL  # noqa
    except ImportError:
        return False
    return True


def have_cjk():
    import find_fonts
    import io
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    try:
        rc = find_fonts.main(["--sample", "温度浓度", "-o", os.devnull])
    finally:
        sys.stdout = old
    return rc == 0 and "cjk" in buf.getvalue()



def _utf8_stdio():
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--work", default=None)
    args = ap.parse_args(argv)
    if not have_fonts():
        print("selftest: Pillow and fontTools are required", file=sys.stderr)
        return 2
    import run_case  # noqa: F401  (early import check)
    import verify_labels  # noqa: F401
    import emit_result  # noqa: F401

    root = Path(args.work) if args.work else Path(tempfile.mkdtemp(prefix="g04_selftest_"))
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    print("selftest workspace: %s" % root)

    # ---------------- case A: en-only, three defects, plain contract --------
    labels_a = [
        {"id": "L1", "old": "Temprature (K)", "new": "Temperature (K)",
         "bbox": [300, 470, 480, 500]},
        {"id": "L2", "old": "k (s-1)", "new": "k (s⁻¹)", "bbox": [14, 200, 56, 224]},
        {"id": "L3", "old": "CO2 conversion", "new": "CO₂ conversion",
         "bbox": [620, 60, 780, 84]},
    ]
    case_a = write_case(
        root / "caseA", "selftest-A-en", "en", labels_a,
        {"figure": "figure.png", "labels_check": "labels_check.json"})
    rc_a = run_pipeline(case_a, root / "workA", root / "outA")
    record("A: exit 0", rc_a == 0, "rc=%d" % rc_a)
    res_a = json.loads((root / "outA" / "result.json").read_text(encoding="utf-8"))
    record("A: status ok", res_a.get("status") in ("ok", "success"), res_a.get("status"))
    record("A: contract fields", res_a.get("figure") == "figure.png"
           and res_a.get("labels_check") == "labels_check.json")
    check_a = json.loads((root / "outA" / "labels_check.json").read_text(encoding="utf-8"))
    record("A: checks passed", check_a.get("passed") is True,
           ";".join(check_a.get("failures", [])))
    record("A: outside unchanged",
           check_a["structure"]["outside_changed_pixels"] == 0)
    record("A: exact symbols",
           check_a["labels"][1]["rendered"] == ["k (s⁻¹)"]
           and check_a["labels"][2]["rendered"] == ["CO₂ conversion"])
    from PIL import Image
    with Image.open(root / "outA" / "figure.png") as im:
        record("A: size preserved", list(im.size) == list(case_a["size"]))

    # ---------------- case B: bilingual, long zh label, grow needed ---------
    labels_b = [
        {"id": "L1", "old": "浓度", "zh": "葡萄糖浓度 (mg/dL)",
         "en": "Glucose concentration (mg/dL)", "bbox": [240, 470, 380, 500]},
        {"id": "L2", "old": "时间", "zh": "孵育时间", "en": "Incubation time",
         "bbox": [620, 60, 720, 84]},
    ]
    case_b = write_case(
        root / "caseB", "selftest-B-bilingual", "bilingual", labels_b,
        {"required_files": ["figure.png", "labels_check.json"],
         "fields": {"figure": "edited figure png", "labels_check": "per-label checks",
                    "case_id": "id", "status": "success|partial|failed"}})
    if have_cjk():
        rc_b = run_pipeline(case_b, root / "workB", root / "outB")
        record("B: exit 0", rc_b == 0, "rc=%d" % rc_b)
        check_b = json.loads((root / "outB" / "labels_check.json").read_text(encoding="utf-8"))
        record("B: checks passed", check_b.get("passed") is True,
               ";".join(check_b.get("failures", [])))
        l1 = check_b["labels"][0]
        record("B: bilingual rows", l1["language"] == ["zh", "en"], str(l1["language"]))
        record("B: exact zh", "葡萄糖浓度 (mg/dL)" in "".join(l1["rendered"]))
        res_b = json.loads((root / "outB" / "result.json").read_text(encoding="utf-8"))
        record("B: contract files", (root / "outB" / "figure.png").exists()
               and (root / "outB" / "labels_check.json").exists())
        record("B: unfilled none", res_b.get("unfilled_fields") == [],
               str(res_b.get("unfilled_fields")))
    else:
        record("B: SKIP (no CJK font on this machine)", True)

    # ---------------- case C: gradient bg, dominant fill, dark text ---------
    labels_c = [
        {"id": "L1", "old": "1.23e-5 s-1", "new": "k = 1.23 × 10⁻⁵ s⁻¹",
         "bbox": [300, 240, 500, 268]},
    ]
    case_c = write_case(
        root / "caseC", "selftest-C-gradient", "en", labels_c,
        {"figure": "figure.png", "labels_check": "labels_check.json"},
        old_text=[("1.23e-5 s-1", (300, 240))], gradient=True, draw_axes=False)
    rc_c = run_pipeline(case_c, root / "workC", root / "outC")
    record("C: exit 0", rc_c == 0, "rc=%d" % rc_c)
    check_c = json.loads((root / "outC" / "labels_check.json").read_text(encoding="utf-8"))
    record("C: checks passed", check_c.get("passed") is True,
           ";".join(check_c.get("failures", [])))
    if (root / "workC" / "layout_audit.json").exists():
        audit_c = json.loads((root / "workC" / "layout_audit.json").read_text(encoding="utf-8"))
        record("C: gradient fill used",
               audit_c["labels"][0]["background"]["kind"] in ("interp", "dominant"),
               str(audit_c["labels"][0]["background"]))
    else:
        record("C: dominant fill used", False, "no layout_audit.json")
    record("C: superscript exact", check_c["labels"][0]["rendered"]
           == ["k = 1.23 × 10⁻⁵ s⁻¹"])

    # ---------------- case D: negative probes --------------------------------
    labels_d1 = [
        {"id": "L1", "old": "WT", "zh": "野生型", "bbox": [620, 60, 700, 84]},
    ]
    case_d1 = write_case(
        root / "caseD1", "selftest-D1-missing-en", "bilingual", labels_d1,
        {"figure": "figure.png", "labels_check": "labels_check.json"})
    if have_cjk():
        rc_d1 = run_pipeline(case_d1, root / "workD1", root / "outD1")
        res_d1 = json.loads((root / "outD1" / "result.json").read_text(encoding="utf-8"))
        record("D1: partial on missing en", rc_d1 == 2
               and res_d1.get("status") in ("partial",), "rc=%d status=%s" % (rc_d1, res_d1.get("status")))
        record("D1: limitation recorded",
               any("missing language" in str(l) for l in res_d1.get("limitations", [])))
    else:
        record("D1: SKIP (no CJK font)", True)

    labels_d2 = [
        {"id": "L1", "old": "WT", "new": "wild type", "bbox": [620, 60, 700, 84]},
        {"id": "L1", "old": "KO", "new": "knockout", "bbox": [620, 100, 700, 124]},
    ]
    case_d2 = write_case(
        root / "caseD2", "selftest-D2-dup-id", "en", labels_d2,
        {"figure": "figure.png", "labels_check": "labels_check.json"})
    rc_d2 = run_pipeline(case_d2, root / "workD2", root / "outD2")
    record("D2: duplicate id surfaces", rc_d2 != 0, "rc=%d" % rc_d2)

    labels_d3 = [
        {"id": "L1", "old": "x", "new": "Absorbance at 450 nm (OD450)",
         "bbox": [400, 250, 412, 258]},
    ]
    case_d3 = write_case(
        root / "caseD3", "selftest-D3-tiny-box", "en", labels_d3,
        {"figure": "figure.png", "labels_check": "labels_check.json"})
    rc_d3 = run_pipeline(case_d3, root / "workD3", root / "outD3")
    res_d3 = json.loads((root / "outD3" / "result.json").read_text(encoding="utf-8"))
    record("D3: tiny box degrades honestly", rc_d3 == 2
           and res_d3.get("status") in ("partial", "failed"),
           "rc=%d status=%s" % (rc_d3, res_d3.get("status")))
    record("D3: result.json still legal", "case_id" in res_d3
           and "figure" in res_d3)

    # ---------------- case E: labels only in task.md markdown table ----------
    root_e = root / "caseE"
    root_e.mkdir(parents=True, exist_ok=True)
    make_original(root_e / "original.png", (700, 460),
                  [("TNF-a level", (300, 420)), ("IL6 (pg/ml)", (20, 200))])
    (root_e / "case.json").write_text(json.dumps({
        "caseId": "selftest-E-tasktable",
        "target_language": "en",
        "figure": "original.png",
        "output_contract": {"figure": "figure.png", "labels_check": "checks.json"},
    }, ensure_ascii=False), encoding="utf-8")
    (root_e / "task.md").write_text(
        "# case\n\n| 标签 | 原文 | 正确文字 | bbox |\n"
        "|---|---|---|---|\n"
        "| L1 | TNF-a level | TNF-α level | [300,420,470,448] |\n"
        "| L2 | IL6 (pg/ml) | IL-6 (pg/mL) | [16,196,150,224] |\n",
        encoding="utf-8")
    rc_e = run_pipeline({"case_path": root_e / "case.json",
                         "task_path": root_e / "task.md"},
                        root / "workE", root / "outE")
    record("E: exit 0", rc_e == 0, "rc=%d" % rc_e)
    res_e = json.loads((root / "outE" / "result.json").read_text(encoding="utf-8"))
    check_e = json.loads((root / "outE" / res_e["labels_check"]).read_text(encoding="utf-8"))
    record("E: table labels rendered",
           check_e["labels"][0]["rendered"] == ["TNF-α level"]
           and check_e["labels"][1]["rendered"] == ["IL-6 (pg/mL)"],
           str([l["rendered"] for l in check_e["labels"]]))
    record("E: alias contract file",
           (root / "outE" / "checks.json").is_file())

    # ---------------- case F: bbox via overrides ------------------------------
    root_f = root / "caseF"
    root_f.mkdir(parents=True, exist_ok=True)
    make_original(root_f / "original.png", (700, 460), [("Sress", (300, 420))])
    (root_f / "case.json").write_text(json.dumps({
        "case_id": "selftest-F-overrides",
        "language": "en",
        "image": "original.png",
        "labels": [{"id": "L1", "old": "Sress", "new": "Stress (MPa)",
                    "object": "x axis label"}],
        "output_contract": {"figure": "figure.png", "labels_check": "labels_check.json"},
    }, ensure_ascii=False), encoding="utf-8")
    (root / "overridesF.json").write_text(json.dumps(
        {"labels": [{"id": "L1", "bbox": [290, 416, 480, 448]}]}), encoding="utf-8")
    rc_f = run_pipeline({"case_path": root_f / "case.json"}, root / "workF",
                        root / "outF", extra=["--overrides", str(root / "overridesF.json")])
    record("F: exit 0 via overrides", rc_f == 0, "rc=%d" % rc_f)

    # ---------------- case G: real organizer-local-v1 shape + side files ------
    root_g = root / "caseG"
    root_g.mkdir(parents=True, exist_ok=True)
    make_original(root_g / "original.png", (760, 500),
                  [("Temprature", (300, 450)), ("5 uM threshold", (540, 90)),
                   ("Wild type", (60, 90))])
    (root_g / "case.json").write_text(json.dumps({
        "case_id": "selftest-G-organizer",
        "topic_id": "G04",
        "title": "organizer-local-v1 shape probe",
        "task_file": "/input/task.md",
        "input_files": [
            {"path": "/input/capability_scope.json", "bytes": 60},
            {"path": "/input/font_rules.json", "bytes": 90},
            {"path": "/input/original.png", "bytes": 100},
            {"path": "/input/task.md", "bytes": 200},
        ],
        "output_contract": {
            "figure": {"type": "path", "required": True, "value": "figure.png"},
            "labels_check": {"type": "path", "required": True,
                             "value": "labels_check.json"},
        },
        "output_root": "/app/output",
        "case_schema": "organizer-local-v1",
        "capability_scope": "/input/capability_scope.json",
    }, ensure_ascii=False), encoding="utf-8")
    (root_g / "capability_scope.json").write_text(
        json.dumps({"constraints": ["label_fix", "no_redraw"],
                    "allowed_tools": ["local_python"]}), encoding="utf-8")
    (root_g / "font_rules.json").write_text(json.dumps(
        {"family": "DejaVu Sans", "min_size_px": 10, "weight": "bold"}),
        encoding="utf-8")
    (root_g / "terms.json").write_text(json.dumps(
        {"Wild type": "野生型", "Knockout": "敲除型"}), encoding="utf-8")
    (root_g / "task.md").write_text(
        "按词表修正标签；删除右上角的阈值标注 \"5 uM threshold\"。\n",
        encoding="utf-8")
    labels_g = [
        {"id": "L1", "old": "Temprature", "new": "温度 (K)",
         "bbox": [290, 446, 470, 476]},
        {"id": "L2", "old": "5 uM threshold", "bbox": [536, 86, 690, 112]},
        {"id": "L3", "old": "Wild type", "bbox": [56, 86, 190, 112]},
    ]
    case_g_path = root_g / "case.json"
    case_g = json.loads(case_g_path.read_text(encoding="utf-8"))
    case_g["labels"] = labels_g
    case_g["language"] = "zh"
    case_g_path.write_text(json.dumps(case_g, ensure_ascii=False), encoding="utf-8")
    rc_g = run_pipeline({"case_path": case_g_path, "task_path": root_g / "task.md"},
                        root / "workG", root / "outG")
    record("G: exit 0", rc_g == 0, "rc=%d" % rc_g)
    res_g = json.loads((root / "outG" / "result.json").read_text(encoding="utf-8"))
    record("G: contract value fields", res_g.get("figure") == "figure.png"
           and res_g.get("labels_check") == "labels_check.json",
           str({k: res_g.get(k) for k in ("figure", "labels_check")}))
    check_g = json.loads((root / "outG" / "labels_check.json").read_text(encoding="utf-8"))
    by_id = {c["id"]: c for c in check_g["labels"]}
    record("G: remove label erased", by_id["L2"]["checks"].get("removed") is True,
           str(by_id["L2"]["checks"]))
    if have_cjk():
        record("G: glossary zh resolved",
               by_id["L3"]["rendered"] == ["野生型"], str(by_id["L3"]["rendered"]))
    else:
        record("G: glossary zh resolved (SKIP no CJK)", True)
    plan_g = json.loads((root / "workG" / "case_plan.json").read_text(encoding="utf-8"))
    record("G: font_rules honored+logged",
           any("font_rules keys not auto-applied: weight" in w
               for w in plan_g.get("warnings", [])),
           str(plan_g.get("warnings", [])))

    # ---------------- summary --------------------------------------------------
    failed = [r for r in RESULTS if not r[1]]
    print("\nselftest: %d/%d passed" % (len(RESULTS) - len(failed), len(RESULTS)))
    if not args.keep:
        shutil.rmtree(root, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Synthetic regression tests for slide-count, adapt, evidence, and versioning.

No organizer case or prepared answer is used. Runtime Office/PDF files are
created only under --root and are not submission resources.
"""
from __future__ import annotations

import argparse
import base64
import copy
import json
import os
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))
import ooxml_engine  # noqa: E402
import pptx_version  # noqa: E402

FAILURES = []
COUNT = 0


def check(name, condition, detail=""):
    global COUNT
    COUNT += 1
    print("%s %s%s" % ("PASS" if condition else "FAIL", name, "" if condition else " | %s" % detail))
    if not condition:
        FAILURES.append(name)


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def run_script(script, *args, timeout=180):
    proc = subprocess.run([sys.executable, "-B", "-X", "utf8", str(SCRIPTS / script)] + [str(a) for a in args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def notes(label):
    return {"transition": "Move from the prior context to %s." % label,
            "talking_points": "Explain the evidence relationship rather than reading the page.",
            "emphasis": "Keep the conditions and comparison group explicit.",
            "qa_backup": "Use the cited source page for definitions and follow-up values."}


def slide(number, headline, role="results", target=None):
    return {"slide_number": number, "role": role, "layout": 0 if role == "title" else 1,
            "headline": headline, "bullets": ["Synthetic supporting point"], "notes": notes(headline),
            "evidence": [], "duration_sec": 60, "target_slide_index": target}


def make_starting_deck(root):
    fixture = root / "fixture"
    fixture.mkdir(parents=True, exist_ok=True)
    default = fixture / "default.pptx"
    ooxml_engine.make_default_template(str(default))
    spec = fixture / "default_spec.json"
    rc, log = run_script("template_inspect.py", "--template", default, "--out", spec)
    assert rc == 0, log
    plan = {"schema_version": "1.0", "case_id": "synthetic-start", "mode": "create_from_template",
            "language": "en", "slides": [slide(1, "SAMPLE zero source"), slide(2, "SAMPLE one source", "method"),
                                           slide(3, "SAMPLE two source", "conclusion")]}
    plan_path = write_json(fixture / "start_plan.json", plan)
    starting = fixture / "starting.pptx"
    report = ooxml_engine.build_from_plan(str(plan_path), str(spec), str(starting), str(fixture / "build"))
    assert report["status"] == "completed", report
    return starting


def make_case(root, name, source, field, exact=3):
    case_dir = root / name
    input_dir = case_dir / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    case = {"case_id": "synthetic-" + name, field: str(source),
            "constraints": {"audience": "review panel", "duration_minutes": 3,
                            "slide_count": exact, "min_slides": 1, "max_slides": 8,
                            "language": "en", "mode": "adapt_starting_deck" if field == "starting_deck" else "create_from_template"},
            "output_contract": {"required": ["case_id", "status", "pptx_path", "deliverables", "sources",
                                               "evidence_map", "speaker_notes_summary", "uncertainty", "change_records"]}}
    write_json(input_dir / "case.json", case)
    (input_dir / "task.md").write_text("Synthetic regression task; no organizer material.\n", encoding="utf-8")
    preflight = case_dir / "work" / "preflight_report.json"
    rc, log = run_script("env_probe.py", "--input-dir", input_dir, "--work-dir", case_dir / "work",
                         "--output-dir", case_dir / "output", "--out", preflight)
    assert rc == 0, log
    spec = case_dir / "work" / "template_spec.json"
    rc, log = run_script("template_inspect.py", "--preflight", preflight, "--out", spec)
    assert rc == 0, log
    return case_dir, case, preflight, spec


def build(case_dir, plan, preflight, spec, name="presentation.pptx"):
    plan_path = write_json(case_dir / "work" / "deck_plan.json", plan)
    out = case_dir / "output" / name
    report_path = case_dir / "work" / (Path(name).stem + "_build_report.json")
    rc, log = run_script("deck_build.py", "--plan", plan_path, "--template-spec", spec,
                         "--preflight", preflight, "--work-dir", case_dir / "work",
                         "--out", out, "--report", report_path, "--engine", "ooxml")
    return rc, log, out, report_path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(HERE / "run_regression"))
    args = parser.parse_args()
    root = Path(args.root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    starting = make_starting_deck(root)
    check("fixture has three visible slides", pptx_version.visible_slide_count(starting) == 3)

    # Populated template: sample slides must not survive a create-from-template build.
    case_dir, case, preflight, spec = make_case(root, "populated", starting, "template_pptx")
    pre = json.loads(preflight.read_text(encoding="utf-8"))
    constraints = pre["case"]["constraints"]
    check("exact slide_count overrides conflicting range",
          constraints["slide_count"] == 3 and constraints["min_slides"] == 3 and constraints["max_slides"] == 3,
          constraints)
    fresh_plan = {"schema_version": "1.0", "case_id": case["case_id"], "mode": "create_from_template",
                  "language": "en", "slides": [slide(1, "Fresh title", "title"), slide(2, "Fresh method", "method"),
                                                slide(3, "Fresh conclusion", "conclusion")]}
    rc, log, out, report_path = build(case_dir, fresh_plan, preflight, spec)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    check("populated template build succeeds", rc == 0 and report["status"] == "completed", log[-500:])
    check("populated template exact visible count", pptx_version.visible_slide_count(out) == 3 and report["slide_count"] == 3,
          report)
    check("template sample pages removed", len((report.get("template_preparation") or {}).get("removed") or []) == 3)
    final_text = "\n".join(s["text"] for s in pptx_version.slide_states(out))
    check("template sample text absent", "SAMPLE" not in final_text and "Fresh method" in final_text, final_text)
    with zipfile.ZipFile(starting) as za, zipfile.ZipFile(out) as zb:
        preserved = all(za.read(name) == zb.read(name) for name in za.namelist()
                        if name.startswith(("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")) and name.endswith(".xml"))
    check("masters layouts theme bytes preserved", preserved)
    check("version record and diff written", Path(report["version_record_path"]).is_file() and Path(report["slide_diff_path"]).is_file())

    # Adapt operations: delete source 0, edit source 1, inherit source 2, append one.
    adapt_dir, adapt_case, adapt_pre, adapt_spec = make_case(root, "adapt", starting, "starting_deck")
    source_txt = adapt_dir / "input" / "source.txt"
    source_txt.write_text("Method reaches 82.6% at 130 ms.\n", encoding="utf-8")
    asset = adapt_dir / "work" / "assets" / "figure1.png"
    asset.parent.mkdir(parents=True, exist_ok=True)
    asset.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ZqS8AAAAASUVORK5CYII="))
    evidence = {"documents": [{"doc_id": "doc0", "path": str(source_txt), "sha256": "synthetic",
                               "format": "txt", "status": "ok", "extractor_used": "direct_text", "page_count": 1,
                               "title": "Synthetic", "authors": "", "sections": [],
                               "pages": [{"page": 1, "char_count": 31, "text": source_txt.read_text(encoding="utf-8")}],
                               "figures": [{"figure_id": "fig:1", "label": "Figure 1", "caption": "Synthetic result",
                                            "page": 1, "kind": "experimental_data", "asset_path": str(asset)}],
                               "tables": [], "numeric_claims": [], "uncertainty": []}], "uncertainty": []}
    evidence_path = write_json(adapt_dir / "work" / "paper_evidence.json", evidence)
    edited = slide(1, "修改后达到 82.6%", "results", target=1)
    edited["bullets"] = ["Latency remains 130 ms"]
    edited["figure"] = {"asset_path": str(asset), "paper_ref": "Figure 1", "caption": "Synthetic result",
                        "kind": "experimental_data"}
    edited["evidence"] = [{"doc_id": "doc0", "section": "1", "page": 1, "figure_id": "fig:1",
                            "usage": "quantitative_result", "quote": "Method reaches 82.6% at 130 ms.",
                            "numeric_claims": [{"text": "82.6%", "unit": "%"}, {"text": "130 ms", "unit": "ms"}]}]
    edited["notes"]["talking_points"] = "Explain the edited evidence and its original comparison context."
    added = slide(2, "Independent result at 130 ms", "analysis", target=None)
    added["bullets"] = ["Observed 82.6% under the synthetic condition"]
    added["evidence"] = [{"doc_id": "doc0", "section": "1", "page": 1, "usage": "supporting_text",
                           "quote": "130 ms", "numeric_claims": [{"text": "130 ms", "unit": "ms"}]}]
    adapt_plan = {"schema_version": "1.0", "case_id": adapt_case["case_id"], "mode": "adapt_starting_deck",
                  "language": "zh", "delete_slide_indices": [0], "slides": [edited, added]}
    adapt_plan_path = write_json(adapt_dir / "work" / "deck_plan.json", adapt_plan)
    validation_path = adapt_dir / "work" / "plan_validation.json"
    rc, log = run_script("plan_validate.py", "--plan", adapt_plan_path, "--template-spec", adapt_spec,
                         "--paper-evidence", evidence_path, "--preflight", adapt_pre, "--out", validation_path)
    validation = json.loads(validation_path.read_text(encoding="utf-8"))
    check("adapt plan validates final count and canonical figure", rc == 0 and validation["final_slide_count"] == 3,
          validation.get("issues"))
    rc, log, adapt_out, adapt_report_path = build(adapt_dir, adapt_plan, adapt_pre, adapt_spec)
    adapt_report = json.loads(adapt_report_path.read_text(encoding="utf-8"))
    check("adapt build succeeds with deletion and append", rc == 0 and adapt_report["status"] == "completed", log[-600:])
    check("adapt actual count is three", pptx_version.visible_slide_count(adapt_out) == 3, adapt_report)
    states = pptx_version.slide_states(adapt_out)
    check("edited source slide maps to final zero", "修改后达到" in states[0]["text"], states[0]["text"])
    check("untouched source two inherited at final one", "SAMPLE two source" in states[1]["text"], states[1]["text"])
    check("new slide appended at final two", "Independent result" in states[2]["text"], states[2]["text"])
    check("deleted source zero absent", all("SAMPLE zero" not in state["text"] for state in states))
    with zipfile.ZipFile(adapt_out) as archive:
        edited_xml = archive.read(states[0]["part"]).decode("utf-8")
    check("adapt stdlib inserts picture", "<p:pic>" in edited_xml)
    check("adapt CJK run gains EA font", "<a:ea" in edited_xml)
    check("adapt existing slide notes updated", "Explain the edited evidence" in states[0]["notes_text"], states[0]["notes_text"])
    diff = json.loads(Path(adapt_report["slide_diff_path"]).read_text(encoding="utf-8"))
    check("slide diff statuses are accurate", [s["status"] for s in diff["slides"]] == ["edited", "unchanged", "added"],
          diff)
    check("deleted slide recorded", [d["source_slide_index"] for d in diff["deleted_slides"]] == [0])
    version = json.loads(Path(adapt_report["version_record_path"]).read_text(encoding="utf-8"))
    check("rollback snapshot real and hashed", version["rollback"]["available"] and len(version["versions"][0]["sha256"]) == 64)

    audit_path = adapt_dir / "work" / "render_audit.json"
    rc, log = run_script("render_audit.py", "--pptx", adapt_out, "--plan", adapt_plan_path,
                         "--paper-evidence", evidence_path, "--preflight", adapt_pre,
                         "--build-report", adapt_report_path, "--template-spec", adapt_spec,
                         "--work-dir", adapt_dir / "work", "--output-dir", adapt_dir / "output", "--out", audit_path)
    check("adapt render audit runs honestly", rc == 0, log[-400:])
    result_path = adapt_dir / "output" / "result.json"
    rc, log = run_script("result_finalize.py", "--case", adapt_dir / "input" / "case.json",
                         "--task", adapt_dir / "input" / "task.md", "--preflight", adapt_pre,
                         "--plan", adapt_plan_path, "--validation", validation_path, "--audit", audit_path,
                         "--build-report", adapt_report_path, "--paper-evidence", evidence_path,
                         "--template-spec", adapt_spec, "--output-dir", adapt_dir / "output", "--out", result_path)
    result = json.loads(result_path.read_text(encoding="utf-8"))
    check("adapt finalizer runs", rc == 0, log[-500:])
    check("evidence map covers actual three slides", len(result["evidence_map"]) == 3,
          result["evidence_map"])
    check("edited evidence attached to final zero", result["evidence_map"][0]["evidence"] and result["evidence_map"][0]["slide_index"] == 0)
    check("inherited evidence state explicit", result["evidence_map"][1].get("evidence_status") == "inherited_starting_deck_not_reverified")
    check("added evidence attached to final two", result["evidence_map"][2]["operation"] == "added" and result["evidence_map"][2]["slide_index"] == 2)
    check("audit copies and run log delivered", Path(result["deliverables"]["build_report_path"]).is_file() and Path(result["deliverables"]["run_log_path"]).is_file())
    check("missing renderer gives honest partial", result["status"] == "partial" and result["contract_coverage"]["missing"] == [])

    # Final-status gates: an audit error must survive even when the audit claims
    # full rendering; absence of an editable deck must remain failed.
    forced_audit = json.loads(audit_path.read_text(encoding="utf-8"))
    forced_audit["render"]["render_status"] = "rendered_pdf_and_png"
    forced_audit["issues"] = [{"code": "SYNTHETIC_AUDIT_ERROR", "severity": "error",
                               "message": "synthetic final-status gate fixture", "slide": 1}]
    forced_audit_path = write_json(adapt_dir / "work" / "forced_error_audit.json", forced_audit)
    forced_result_path = adapt_dir / "output" / "result_forced_error.json"
    rc, log = run_script("result_finalize.py", "--case", adapt_dir / "input" / "case.json",
                         "--task", adapt_dir / "input" / "task.md", "--preflight", adapt_pre,
                         "--plan", adapt_plan_path, "--validation", validation_path, "--audit", forced_audit_path,
                         "--build-report", adapt_report_path, "--paper-evidence", evidence_path,
                         "--template-spec", adapt_spec, "--output-dir", adapt_dir / "output", "--out", forced_result_path)
    forced_result = json.loads(forced_result_path.read_text(encoding="utf-8"))
    check("audit error prevents completed status", rc == 0 and forced_result["status"] == "partial"
          and "audit contains" in forced_result["status_reason"], forced_result["status_reason"])

    failed_output = adapt_dir / "failed_output"
    failed_output.mkdir()
    failed_report = copy.deepcopy(adapt_report)
    failed_report["status"] = "failed"
    failed_report["out_pptx"] = str(failed_output / "absent.pptx")
    failed_report_path = write_json(adapt_dir / "work" / "failed_build_report.json", failed_report)
    failed_result_path = failed_output / "result.json"
    rc, log = run_script("result_finalize.py", "--case", adapt_dir / "input" / "case.json",
                         "--task", adapt_dir / "input" / "task.md", "--preflight", adapt_pre,
                         "--plan", adapt_plan_path, "--validation", validation_path, "--audit", audit_path,
                         "--build-report", failed_report_path, "--paper-evidence", evidence_path,
                         "--template-spec", adapt_spec, "--output-dir", failed_output, "--out", failed_result_path)
    failed_result = json.loads(failed_result_path.read_text(encoding="utf-8"))
    check("missing editable deck gives failed status", rc == 0 and failed_result["status"] == "failed",
          failed_result["status_reason"])

    # Negative gates: duplicate target and unsupported visible measurement.
    duplicate = copy.deepcopy(adapt_plan)
    duplicate_edit = copy.deepcopy(edited)
    duplicate_edit["slide_number"] = 3
    duplicate["slides"].append(duplicate_edit)
    duplicate_path = write_json(adapt_dir / "work" / "duplicate_plan.json", duplicate)
    duplicate_out = adapt_dir / "work" / "duplicate_validation.json"
    rc, _ = run_script("plan_validate.py", "--plan", duplicate_path, "--template-spec", adapt_spec,
                       "--paper-evidence", evidence_path, "--preflight", adapt_pre, "--out", duplicate_out)
    duplicate_val = json.loads(duplicate_out.read_text(encoding="utf-8"))
    check("duplicate target rejected", rc == 2 and any(i["code"] == "ADAPT_TARGET_DUPLICATE" for i in duplicate_val["issues"]))
    rc, _, bad_out, _ = build(adapt_dir, duplicate, adapt_pre, adapt_spec, "duplicate_should_fail.pptx")
    check("builder rejects duplicate target before engine divergence", rc == 1 and not bad_out.exists())
    unsupported = copy.deepcopy(adapt_plan)
    unsupported["slides"][0]["headline"] = "Unsupported 99.9% claim"
    unsupported_path = write_json(adapt_dir / "work" / "unsupported_plan.json", unsupported)
    unsupported_out = adapt_dir / "work" / "unsupported_validation.json"
    rc, _ = run_script("plan_validate.py", "--plan", unsupported_path, "--template-spec", adapt_spec,
                       "--paper-evidence", evidence_path, "--preflight", adapt_pre, "--out", unsupported_out)
    unsupported_val = json.loads(unsupported_out.read_text(encoding="utf-8"))
    check("ungrounded visible measurement rejected", rc == 2 and any(i["code"] == "UNGROUNDED_VISIBLE_NUMBER" for i in unsupported_val["issues"]),
          unsupported_val["issues"])

    # POTX normalization through the stdlib engine.
    potx = root / "fixture" / "template.potx"
    with zipfile.ZipFile(root / "fixture" / "default.pptx") as source, zipfile.ZipFile(potx, "w", zipfile.ZIP_DEFLATED) as dest:
        for name in source.namelist():
            data = source.read(name)
            if name == "[Content_Types].xml":
                data = data.replace(b"presentationml.presentation.main+xml", b"presentationml.template.main+xml")
            dest.writestr(name, data)
    potx_dir, potx_case, potx_pre, potx_spec = make_case(root, "potx", potx, "template_pptx", exact=1)
    one_plan = {"schema_version": "1.0", "case_id": potx_case["case_id"], "mode": "create_from_template",
                "language": "en", "slides": [slide(1, "One fresh slide", "title")]}
    rc, log, potx_out, _ = build(potx_dir, one_plan, potx_pre, potx_spec)
    with zipfile.ZipFile(potx_out) as archive:
        root = ET.fromstring(archive.read("[Content_Types].xml"))
        types = [n.get("ContentType") for n in root if n.get("PartName") == "/ppt/presentation.xml"]
    check("potx becomes real pptx content type", rc == 0 and types == [ooxml_engine.CT_PRES], types)

    print("\nREGRESSION: %d checks, %d failures" % (COUNT, len(FAILURES)))
    if FAILURES:
        print("Failed: " + ", ".join(FAILURES))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

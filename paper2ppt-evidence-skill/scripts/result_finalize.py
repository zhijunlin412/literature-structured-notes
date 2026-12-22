#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""result_finalize.py -- final result.json assembly for the
paper2ppt-evidence-skill skill.

Reads case.json, task.md, preflight_report.json and (all optionally)
deck_plan.json, plan_validation.json, render_audit.json, build_report.json
(+ opportunistic template_spec.json / paper_evidence.json from the work
dir), then assembles result.json per INTERFACES.md:

- case_id must equal case.json's; a mismatch prints an error and exits 1.
- binds every output_contract field from a derived map; unbound fields stay
  null, are listed in contract_coverage.missing, force status <= partial and
  raise an uncertainty entry.
- status semantics: no pptx built -> failed; an editable pptx with missing/failed
  rendering, incomplete contract, audit/constraint errors, partial build or failed
  validation -> partial; full PDF+PNG verification and clean gates -> completed.
- artifacts lists every file under the output dir except result.json, with
  bytes + sha256. Never fabricates paths, hashes or render results.

Exit codes: 0 = ok / degraded-ok, 1 = fatal (case_id mismatch or the result
file itself cannot be written).
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import sys
import traceback
from pathlib import Path

try:
    import common
except ImportError:  # script dir not on sys.path (e.g. imported as module)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import common

from common import (
    add_uncertainty,
    contract_fields,
    find_skill_dir,
    jaccard_similarity,
    load_json,
    make_change_record,
    ngram_overlap,
    now_iso,
    sha256_file,
    write_json,
)

SCHEMA_VERSION = "1.0"
SKILL_NAME = "paper2ppt-evidence-skill"
SKILL_VERSION = "2.0.0"

RENDER_OK_STATUSES = ("rendered_pdf_and_png",)
NOTES_KEYS = ("transition", "talking_points", "emphasis", "qa_backup")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _file_exists(path):
    if not path:
        return False
    try:
        return Path(str(path)).is_file()
    except OSError:
        return False


def _file_size(path):
    try:
        return Path(str(path)).stat().st_size
    except OSError:
        return None


def load_optional_json(path, label, uncertainty, explicit=False):
    """Load a stage artifact JSON; missing/unparseable -> None + uncertainty."""
    if not path:
        add_uncertainty(uncertainty, "STAGE_ARTIFACT_MISSING",
                        "no path given for %s; continuing without it" % label,
                        scope=label)
        return None
    p = Path(str(path))
    if not p.is_file():
        severity = "warning" if explicit else "info"
        add_uncertainty(uncertainty, "STAGE_ARTIFACT_MISSING",
                        "%s not found at %s; continuing without it" % (label, p),
                        severity=severity, scope=label)
        return None
    try:
        return load_json(p)
    except Exception as exc:  # noqa: BLE001
        add_uncertainty(uncertainty, "STAGE_ARTIFACT_PARSE_ERROR",
                        "%s at %s could not be parsed: %s: %s"
                        % (label, p, type(exc).__name__, exc),
                        severity="error", scope=label)
        return None


def merge_uncertainty(stage_lists, local):
    """Merge uncertainty entries from all stages + finalize's own list,
    de-duplicated on (code, message), preserving the first occurrence and
    tagging each entry with its originating stage when absent."""
    merged = []

    def absorb(entry, stage):
        if isinstance(entry, dict):
            code = str(entry.get("code", "UNSPECIFIED"))
            message = str(entry.get("message", ""))
            for existing in merged:
                if existing.get("code") == code and existing.get("message") == message:
                    return
            copied = dict(entry)
            copied["code"] = code
            copied["message"] = message
            copied.setdefault("severity", "warning")
            copied.setdefault("stage", stage)
            merged.append(copied)
        elif entry is not None:
            text = str(entry)
            for existing in merged:
                if existing.get("code") == "UNSTRUCTURED" and existing.get("message") == text:
                    return
            merged.append({"code": "UNSTRUCTURED", "severity": "warning",
                           "message": text, "stage": stage})

    for entries, stage in stage_lists:
        for entry in entries or []:
            absorb(entry, stage)
    for entry in local:
        absorb(entry, "finalize")
    return merged


def _bullet_text(bullet):
    if isinstance(bullet, str):
        return bullet
    if isinstance(bullet, dict):
        return str(bullet.get("text") or "")
    return str(bullet)


def _slide_visible_text(slide):
    parts = [str(slide.get("headline") or "")]
    bullets = slide.get("bullets")
    if isinstance(bullets, list):
        parts.extend(_bullet_text(b) for b in bullets)
    table = slide.get("table")
    if isinstance(table, dict):
        headers = table.get("headers") or []
        parts.extend(str(h) for h in headers)
        for row in table.get("rows") or []:
            if isinstance(row, list):
                parts.extend(str(c) for c in row)
    figure = slide.get("figure")
    if isinstance(figure, dict):
        parts.append(str(figure.get("caption") or ""))
    return " ".join(p for p in parts if p)


def _slide_notes_text(slide):
    notes = slide.get("notes")
    if isinstance(notes, str):
        return notes
    if isinstance(notes, dict):
        return " ".join(str(notes.get(k) or "") for k in NOTES_KEYS)
    return ""


# ---------------------------------------------------------------------------
# assembly
# ---------------------------------------------------------------------------

def assemble(args, uncertainty):
    """Assemble the result object. Returns (result_dict, exit_code_or_None).
    exit_code 1 is returned only for the case_id mismatch fatal check."""
    output_dir = str(args.output_dir)
    out_path = args.out or str(Path(output_dir) / "result.json")

    # ---- case.json (source of truth for case_id) ---------------------------
    case_raw = None
    if _file_exists(args.case):
        try:
            case_raw = load_json(args.case)
        except Exception as exc:  # noqa: BLE001
            add_uncertainty(uncertainty, "CASE_PARSE_ERROR",
                            "case.json at %s could not be parsed: %s: %s"
                            % (args.case, type(exc).__name__, exc),
                            severity="error", scope="case")
    else:
        add_uncertainty(uncertainty, "CASE_MISSING",
                        "case.json not found at %s; case_id cannot be verified" % args.case,
                        severity="error", scope="case")
    case_obj = case_raw if isinstance(case_raw, dict) else {}

    # ---- stage artifacts -----------------------------------------------------
    preflight = load_optional_json(args.preflight, "preflight_report", uncertainty,
                                   explicit=bool(args.preflight))
    plan = load_optional_json(args.plan, "deck_plan", uncertainty, explicit=bool(args.plan))
    validation = load_optional_json(args.validation, "plan_validation", uncertainty,
                                    explicit=bool(args.validation))
    audit = load_optional_json(args.audit, "render_audit", uncertainty, explicit=bool(args.audit))
    build_report = load_optional_json(args.build_report, "build_report", uncertainty,
                                      explicit=bool(args.build_report))

    # opportunistic artifacts living next to the preflight report (work dir)
    work_dir = None
    if args.preflight:
        try:
            work_dir = Path(str(args.preflight)).resolve().parent
        except OSError:
            work_dir = None
    paper_evidence_path = args.paper_evidence or (
        str(work_dir / "paper_evidence.json") if work_dir else None)
    template_spec_path = args.template_spec or (
        str(work_dir / "template_spec.json") if work_dir else None)
    paper_evidence = load_optional_json(paper_evidence_path, "paper_evidence", uncertainty)
    template_spec = load_optional_json(template_spec_path, "template_spec", uncertainty)

    # ---- case_id verification (fatal) ----------------------------------------
    preflight_case = preflight.get("case", {}) if isinstance(preflight, dict) else {}
    preflight_case_id = preflight_case.get("case_id")
    plan_case_id = plan.get("case_id") if isinstance(plan, dict) else None
    expected_case_id = case_obj.get("case_id") or case_obj.get("id")
    if expected_case_id is not None:
        expected_case_id = str(expected_case_id)
        for source, candidate in (("preflight_report", preflight_case_id),
                                  ("deck_plan", plan_case_id)):
            if candidate is not None and str(candidate) != expected_case_id:
                print("ERROR: case_id mismatch: %s reports %r but case.json reports %r"
                      % (source, candidate, expected_case_id), file=sys.stderr)
                return None, 1
        case_id = expected_case_id
    else:
        case_id = str(preflight_case_id or plan_case_id or "unknown-case")
        add_uncertainty(uncertainty, "CASE_ID_UNVERIFIED",
                        "case.json has no case_id; using %r from earlier stages" % case_id,
                        severity="error", scope="case")

    # ---- deliverables ---------------------------------------------------------
    pptx_path = None
    if isinstance(build_report, dict):
        claimed = build_report.get("out_pptx")
        if claimed and _file_exists(claimed):
            pptx_path = str(claimed)
        elif claimed:
            add_uncertainty(uncertainty, "PPTX_CLAIMED_MISSING",
                            "build_report.out_pptx %s does not exist on disk" % claimed,
                            severity="error", scope="deliverables")
    render = audit.get("render", {}) if isinstance(audit, dict) else {}
    if not isinstance(render, dict):
        render = {}
    render_status = render.get("render_status")
    pdf_path = None
    claimed_pdf = render.get("pdf_path")
    if claimed_pdf and _file_exists(claimed_pdf):
        pdf_path = str(claimed_pdf)
    elif claimed_pdf:
        add_uncertainty(uncertainty, "PDF_CLAIMED_MISSING",
                        "render_audit pdf_path %s does not exist on disk" % claimed_pdf,
                        scope="deliverables")
    slide_images = []
    dropped_images = 0
    for image in render.get("slide_images") or []:
        if isinstance(image, str) and _file_exists(image):
            slide_images.append(image)
        else:
            dropped_images += 1
    if dropped_images:
        add_uncertainty(uncertainty, "SLIDE_IMAGES_MISSING",
                        "%d slide image(s) listed by render_audit do not exist on disk"
                        % dropped_images, scope="deliverables")

    # ---- evidence map / notes summary bound to actual final slide indices ----
    slides = plan.get("slides") if isinstance(plan, dict) else None
    if not isinstance(slides, list):
        slides = []
    plan_by_number = {s.get("slide_number"): s for s in slides if isinstance(s, dict)}
    slide_map = build_report.get("slide_map") if isinstance(build_report, dict) else []
    ordered = []
    if isinstance(slide_map, list) and slide_map:
        existing = template_spec.get("existing_slides") if isinstance(template_spec, dict) else []
        existing = existing if isinstance(existing, list) else []
        for item in sorted((x for x in slide_map if isinstance(x, dict) and isinstance(x.get("final_slide_index"), int)),
                           key=lambda x: x["final_slide_index"]):
            plan_number = item.get("plan_slide_number")
            if plan_number in plan_by_number:
                ordered.append((item["final_slide_index"], plan_number, plan_by_number[plan_number], item))
            elif item.get("operation") == "inherited":
                source_index = item.get("source_slide_index")
                source = existing[source_index] if isinstance(source_index, int) and 0 <= source_index < len(existing) else {}
                inherited = {"slide_number": plan_number, "role": "inherited",
                             "headline": source.get("title"), "evidence": [], "notes": None}
                ordered.append((item["final_slide_index"], None, inherited, item))
    else:
        for index, slide in enumerate(slides):
            if isinstance(slide, dict):
                ordered.append((index, slide.get("slide_number", index + 1), slide,
                                {"operation": "added", "source_slide_index": None}))
    evidence_map = []
    val_metrics = {}
    if isinstance(validation, dict):
        for metric in validation.get("per_slide_metrics") or []:
            if isinstance(metric, dict) and metric.get("slide_number") is not None:
                val_metrics[metric.get("slide_number")] = metric
    speaker_notes_summary = []
    for final_index, plan_number, slide, map_entry in ordered:
        evidence = slide.get("evidence")
        if not isinstance(evidence, list):
            evidence = []
        cited_figures = [e.get("figure_id") for e in evidence
                         if isinstance(e, dict) and e.get("figure_id")]
        cited_tables = [e.get("table_id") for e in evidence
                        if isinstance(e, dict) and e.get("table_id")]
        operation = map_entry.get("operation")
        entry = {
            "slide_index": final_index,
            "slide_number": final_index + 1,
            "plan_slide_number": plan_number,
            "source_slide_index": map_entry.get("source_slide_index"),
            "operation": operation,
            "role": slide.get("role"),
            "headline": slide.get("headline"),
            "evidence": evidence,
            "cited_figures": cited_figures,
            "cited_tables": cited_tables,
        }
        if operation == "inherited":
            entry["evidence_status"] = "inherited_starting_deck_not_reverified"
        evidence_map.append(entry)
        if operation == "inherited":
            source_index = map_entry.get("source_slide_index")
            existing = template_spec.get("existing_slides") if isinstance(template_spec, dict) else []
            has_notes = bool(existing[source_index].get("has_notes")) if isinstance(source_index, int) and 0 <= source_index < len(existing) else False
            speaker_notes_summary.append({"slide_index": final_index, "slide_number": final_index + 1,
                                          "has_notes": has_notes, "jaccard_with_slide": None,
                                          "ngram4_overlap_with_slide": None, "scope": "inherited_notes_not_recomputed"})
            continue
        notes_text = _slide_notes_text(slide)
        visible_text = _slide_visible_text(slide)
        metric = val_metrics.get(plan_number, {})
        jaccard = metric.get("notes_jaccard")
        ngram4 = metric.get("notes_4gram")
        if not isinstance(jaccard, (int, float)):
            jaccard = jaccard_similarity(notes_text, visible_text)
        if not isinstance(ngram4, (int, float)):
            ngram4 = ngram_overlap(notes_text, visible_text, n=4)
        speaker_notes_summary.append({
            "slide_index": final_index,
            "slide_number": final_index + 1,
            "plan_slide_number": plan_number,
            "has_notes": bool(notes_text.strip()),
            "jaccard_with_slide": round(float(jaccard), 4),
            "ngram4_overlap_with_slide": round(float(ngram4), 4),
        })

    # ---- sources ----------------------------------------------------------------
    sources = []
    documents = paper_evidence.get("documents") if isinstance(paper_evidence, dict) else None
    if isinstance(documents, list) and documents:
        for doc in documents:
            if not isinstance(doc, dict):
                continue
            sources.append({
                "doc_id": doc.get("doc_id"),
                "path": doc.get("path"),
                "format": doc.get("format"),
                "sha256": doc.get("sha256"),
                "status": doc.get("status"),
                "extractor_used": doc.get("extractor_used"),
            })
    else:
        inventory = preflight.get("inputs_inventory") if isinstance(preflight, dict) else None
        for entry in inventory or []:
            if not isinstance(entry, dict):
                continue
            path = entry.get("path") or ""
            suffix = Path(path).suffix.lower().lstrip(".") or None
            sources.append({
                "doc_id": None,
                "path": path,
                "relative_path": entry.get("relative_path"),
                "format": suffix,
                "bytes": entry.get("bytes"),
                "sha256": entry.get("sha256"),
                "status": "inventoried",
                "extractor_used": None,
            })

    # ---- stage summaries ---------------------------------------------------------
    validation_summary = None
    if isinstance(validation, dict):
        validation_summary = {
            "valid": validation.get("valid"),
            "error_count": validation.get("error_count"),
            "warning_count": validation.get("warning_count"),
            "issues": validation.get("issues") or [],
        }

    pptx_checks = audit.get("pptx_checks") if isinstance(audit, dict) else None
    if not isinstance(pptx_checks, dict):
        pptx_checks = {}
    slide_count = pptx_checks.get("slide_count")
    if slide_count is None and isinstance(build_report, dict):
        slide_count = build_report.get("slide_count")
    audit_metrics = None
    if isinstance(audit, dict) or pptx_path:
        audit_metrics = {
            "pptx_checks": pptx_checks or None,
            "render_status": render_status,
            "pdf_page_count": render.get("pdf_page_count"),
            "file_size_bytes": _file_size(pptx_path) if pptx_path else None,
            "slide_count": slide_count,
        }

    rendered_previews = None
    if isinstance(audit, dict):
        rendered_previews = {
            "render_status": render_status,
            "pdf_path": pdf_path,
            "slide_images": slide_images,
            "blank_slides": render.get("blank_slides") or [],
            "clipped_slides": render.get("clipped_slides") or [],
            "pdf_page_count": render.get("pdf_page_count"),
        }

    template_inheritance = None
    if isinstance(template_spec, dict) and template_spec.get("present"):
        theme = template_spec.get("theme")
        if not isinstance(theme, dict):
            theme = {}
        template_inheritance = {
            "template_used": template_spec.get("file"),
            "kind": template_spec.get("kind"),
            "layouts_used": (build_report or {}).get("layouts_used")
            if isinstance(build_report, dict) else None,
            "theme_fonts": {
                "major": theme.get("major_font"),
                "minor": theme.get("minor_font"),
                "ea_major": theme.get("ea_major"),
                "ea_minor": theme.get("ea_minor"),
            },
            "slide_size": template_spec.get("slide_size"),
        }
    elif isinstance(build_report, dict) and (build_report.get("template_used")
                                             or build_report.get("layouts_used")):
        template_inheritance = {
            "template_used": build_report.get("template_used"),
            "kind": None,
            "layouts_used": build_report.get("layouts_used"),
            "theme_fonts": None,
            "slide_size": None,
        }

    # ---- change records ------------------------------------------------------------
    change_records = []
    if isinstance(build_report, dict):
        change_records.extend(build_report.get("change_records") or [])
    if isinstance(audit, dict):
        change_records.extend(audit.get("change_records") or [])

    # ---- deliverables + standalone evidence_map.json --------------------------------
    evidence_map_path = None
    if evidence_map:
        candidate = str(Path(output_dir) / "evidence_map.json")
        try:
            write_json(candidate, {
                "schema_version": SCHEMA_VERSION,
                "case_id": case_id,
                "final_slide_count": len(evidence_map),
                "evidence_map": evidence_map,
            })
            evidence_map_path = candidate
            change_records.append(make_change_record(
                "deliverable_written", candidate,
                "standalone evidence_map.json derived from deck_plan",
                "contract/deliverable completeness"))
        except Exception as exc:  # noqa: BLE001
            add_uncertainty(uncertainty, "EVIDENCE_MAP_WRITE_FAILED",
                            "could not write %s: %s: %s" % (candidate, type(exc).__name__, exc),
                            severity="error", scope="deliverables")

    # Copy auditable source-of-truth reports into the delivery tree.
    audit_copies = {}
    for key, source, filename in (
        ("deck_plan_path", args.plan, "deck_plan.json"),
        ("plan_validation_path", args.validation, "plan_validation.json"),
        ("build_report_path", args.build_report, "build_report.json"),
        ("render_audit_path", args.audit, "render_audit.json"),
        ("template_spec_path", template_spec_path, "template_spec.json"),
    ):
        if not _file_exists(source):
            audit_copies[key] = None
            continue
        destination = str(Path(output_dir) / "audit" / filename)
        try:
            Path(destination).parent.mkdir(parents=True, exist_ok=True)
            if os.path.normcase(os.path.abspath(str(source))) != os.path.normcase(os.path.abspath(destination)):
                shutil.copy2(str(source), destination)
            audit_copies[key] = destination
        except Exception as exc:
            audit_copies[key] = str(source)
            add_uncertainty(uncertainty, "AUDIT_COPY_FAILED", "%s -> %s: %s" % (source, destination, exc))

    deliverables = {
        "pptx_path": pptx_path,
        "pdf_path": pdf_path,
        "slide_images": slide_images,
        "evidence_map_path": evidence_map_path,
        "deck_plan_path": audit_copies.get("deck_plan_path"),
        "plan_validation_path": audit_copies.get("plan_validation_path"),
        "build_report_path": audit_copies.get("build_report_path"),
        "render_audit_path": audit_copies.get("render_audit_path"),
        "template_spec_path": audit_copies.get("template_spec_path"),
        "version_record_path": (build_report or {}).get("version_record_path") if isinstance(build_report, dict) else None,
        "slide_diff_path": (build_report or {}).get("slide_diff_path") if isinstance(build_report, dict) else None,
        "source_snapshot_path": (build_report or {}).get("source_snapshot_path") if isinstance(build_report, dict) else None,
        "delivery_snapshot_path": (build_report or {}).get("delivery_snapshot_path") if isinstance(build_report, dict) else None,
    }

    # ---- input provenance -------------------------------------------------------------
    def provenance_entry(path):
        if path and _file_exists(path):
            return {"path": str(path), "sha256": sha256_file(path), "present": True}
        return {"path": str(path) if path else None, "sha256": None, "present": False}

    input_provenance = {
        "case": provenance_entry(args.case),
        "task": provenance_entry(args.task),
        "inputs_inventory": preflight.get("inputs_inventory")
        if isinstance(preflight, dict) else None,
    }

    run_log_path = str(Path(output_dir) / "run_log.json")
    try:
        write_json(run_log_path, {
            "schema_version": "1.0",
            "generated_at": now_iso(),
            "case_id": case_id,
            "stages": {
                "preflight": {"present": isinstance(preflight, dict), "warning_count": len((preflight or {}).get("warnings") or []) if isinstance(preflight, dict) else None},
                "paper_extract": {"document_count": len(documents or []) if isinstance(documents, list) else 0},
                "plan_validate": {"valid": validation.get("valid"), "error_count": validation.get("error_count"), "warning_count": validation.get("warning_count")} if isinstance(validation, dict) else None,
                "deck_build": {"status": build_report.get("status"), "engine": build_report.get("engine"), "slide_count": build_report.get("slide_count")} if isinstance(build_report, dict) else None,
                "render_audit": {"render_status": render_status, "issue_count": len(audit.get("issues") or [])} if isinstance(audit, dict) else None,
            },
            "deliverables": deliverables,
            "note": "Structured execution summary; platform native traces are authoritative for requests and timings.",
        })
        deliverables["run_log_path"] = run_log_path
    except Exception as exc:
        add_uncertainty(uncertainty, "RUN_LOG_WRITE_FAILED", str(exc))

    # ---- artifacts (every output-dir file except result.json) ---------------------------
    artifacts = []
    out_dir_path = Path(output_dir)
    excluded = set()
    for p in (out_path, str(out_dir_path / "result.json")):
        try:
            excluded.add(os.path.normcase(os.path.abspath(p)))
        except OSError:
            pass
    if out_dir_path.is_dir():
        try:
            candidates = sorted(out_dir_path.rglob("*"))
        except Exception as exc:  # noqa: BLE001
            candidates = []
            add_uncertainty(uncertainty, "ARTIFACT_WALK_ERROR",
                            "could not walk output dir %s: %s" % (output_dir, exc),
                            scope="artifacts")
        for path in candidates:
            try:
                if not path.is_file():
                    continue
                if os.path.normcase(os.path.abspath(str(path))) in excluded:
                    continue
                artifacts.append({
                    "path": str(path),
                    "bytes": path.stat().st_size,
                    "sha256": sha256_file(path),
                })
            except OSError as exc:
                add_uncertainty(uncertainty, "ARTIFACT_ENTRY_ERROR",
                                "%s: %s" % (path, exc), scope="artifacts")

    # ---- merge uncertainty from all stages (deduped) ----------------------------------------
    def _stage_unc(obj):
        return obj.get("uncertainty") if isinstance(obj, dict) else None

    uncertainty = merge_uncertainty([
        (_stage_unc(preflight), "preflight"),
        (_stage_unc(paper_evidence), "paper_extract"),
        (_stage_unc(plan), "deck_plan"),
        (_stage_unc(validation), "plan_validate"),
        (_stage_unc(build_report), "deck_build"),
        (_stage_unc(audit), "render_audit"),
    ], uncertainty)

    # ---- base status ---------------------------------------------------------------------
    reasons = []
    build_status = build_report.get("status") if isinstance(build_report, dict) else None
    if not pptx_path:
        status = "failed"
        reasons.append("no pptx deliverable was built")
    elif render_status == "failed":
        status = "partial"
        reasons.append("editable pptx exists but rendering failed; PDF/PNG verification is incomplete")
    elif render_status not in RENDER_OK_STATUSES:
        status = "partial"
        if render_status is None:
            reasons.append("pptx built but render_audit is unavailable (no render verification)")
        else:
            reasons.append("pptx built but render_status=%r" % render_status)
    else:
        status = "completed"
    if pptx_path and build_status == "partial" and status == "completed":
        status = "partial"
        reasons.append("build_report status=partial")
    if pptx_path and build_status == "failed":
        if status == "completed":
            status = "partial"
        reasons.append("build_report status=failed although a pptx file exists")
        add_uncertainty(uncertainty, "BUILD_STATUS_INCONSISTENT",
                        "build_report status=failed but out_pptx exists on disk",
                        scope="build")
    if isinstance(validation, dict) and validation.get("valid") is False and status == "completed":
        status = "partial"
        reasons.append("plan_validation reports errors (valid=false)")

    def downgrade(condition, reason, code=None):
        nonlocal status
        if not condition:
            return
        if status == "completed":
            status = "partial"
        reasons.append(reason)
        if code:
            add_uncertainty(uncertainty, code, reason, severity="error", scope="final_gate")

    audit_errors = [i for i in (audit.get("issues") or []) if isinstance(i, dict) and i.get("severity") == "error"] if isinstance(audit, dict) else []
    downgrade(bool(audit_errors), "render/static audit contains %d error issue(s)" % len(audit_errors), "FINAL_AUDIT_ERRORS")
    missing_tokens = (audit.get("source_token_check") or {}).get("missing_source_tokens") if isinstance(audit, dict) else []
    downgrade(bool(missing_tokens), "%d evidence token(s) failed source verification" % len(missing_tokens or []), "FINAL_SOURCE_TOKENS_MISSING")
    downgrade(bool(render.get("blank_slides")), "rendered blank slides: %s" % (render.get("blank_slides") or []), "FINAL_BLANK_SLIDES")
    downgrade(bool(render.get("pdf_text_overlaps")), "PDF text overlap findings require repair", "FINAL_PDF_TEXT_OVERLAP")
    downgrade(bool(render.get("pdf_boundary_overflows")), "PDF boundary overflow findings require repair", "FINAL_PDF_BOUNDARY_OVERFLOW")
    if render_status == "rendered_pdf_and_png" and slide_count:
        downgrade(len(slide_images) != slide_count,
                  "PNG preview count %d != PPTX slide count %d" % (len(slide_images), slide_count), "FINAL_PREVIEW_COUNT_MISMATCH")
    notes_coverage = pptx_checks.get("notes_coverage")
    downgrade(isinstance(notes_coverage, (int, float)) and notes_coverage < 1.0,
              "speaker notes coverage is %s" % notes_coverage, "FINAL_NOTES_INCOMPLETE")
    if isinstance(build_report, dict) and isinstance(build_report.get("constraint_check"), dict):
        downgrade(build_report["constraint_check"].get("satisfied") is False,
                  "build_report constraint_check failed", "FINAL_CONSTRAINT_CHECK_FAILED")
    constraints = preflight_case.get("constraints") or {}
    exact_count = constraints.get("slide_count")
    min_count = constraints.get("min_slides")
    max_count = constraints.get("max_slides")
    if isinstance(slide_count, int):
        count_ok = slide_count == exact_count if exact_count is not None else ((min_count is None or slide_count >= min_count) and (max_count is None or slide_count <= max_count))
        downgrade(not count_ok, "actual slide count %d violates case constraints" % slide_count, "FINAL_SLIDE_COUNT_CONSTRAINT")
        downgrade(len(evidence_map) != slide_count,
                  "evidence map covers %d slides but PPTX has %d" % (len(evidence_map), slide_count), "FINAL_EVIDENCE_COVERAGE")

    # ---- contract fields -------------------------------------------------------------------
    contract_meta = preflight_case.get("output_contract_meta") if isinstance(preflight_case, dict) else None
    fields = None
    if isinstance(contract_meta, dict) and isinstance(contract_meta.get("fields"), list):
        fields = [f for f in contract_meta["fields"] if isinstance(f, str)]
    if fields is None:
        fields = contract_fields(case_obj.get("output_contract"))

    raw_contract = case_obj.get("output_contract") if case_obj.get("output_contract") is not None else case_obj.get("contract")
    expected_types = {}

    def collect_types(node, depth=0):
        if not isinstance(node, dict) or depth > 4:
            return
        for container in ("properties", "outputs"):
            child = node.get(container)
            if isinstance(child, dict):
                for name, spec in child.items():
                    if isinstance(spec, dict) and spec.get("type"):
                        expected_types[name] = spec.get("type")
                    collect_types(spec, depth + 1)
        for name, spec in node.items():
            if name in ("properties", "outputs"):
                continue
            if isinstance(spec, dict):
                if spec.get("type") and name not in ("type",):
                    expected_types[name] = spec.get("type")
                collect_types(spec, depth + 1)

    collect_types(raw_contract)

    # ---- run meta ----------------------------------------------------------------------------
    run_meta = {
        "skill_name": SKILL_NAME,
        "skill_version": SKILL_VERSION,
        "python": platform.python_version(),
        "engine": build_report.get("engine") if isinstance(build_report, dict) else None,
        "renderer": render.get("soffice_path"),
        "timings": {"finalized_at": now_iso()},
        "skill_dir": str(find_skill_dir()),
    }

    # ---- derived map for contract binding ------------------------------------------------------
    def build_derived(current_status, current_reason, current_uncertainty, current_changes):
        deck_summary = {
            "pptx_path": pptx_path,
            "pdf_path": pdf_path,
            "slide_images": slide_images,
            "slide_count": slide_count,
            "status": current_status,
        }
        slides_summary = [{
            "slide_index": entry["slide_index"],
            "slide_number": entry["slide_number"],
            "role": entry["role"],
            "headline": entry["headline"],
            "evidence_count": len(entry["evidence"]),
        } for entry in evidence_map]
        return {
            "schema_version": SCHEMA_VERSION,
            "case_id": case_id,
            "status": current_status,
            "status_reason": current_reason,
            "deck": deck_summary if expected_types.get("deck") == "object" else pptx_path,
            "presentation": deck_summary if expected_types.get("presentation") == "object" else pptx_path,
            "deck_summary": deck_summary,
            "slides": slides_summary,
            "evidence_map": evidence_map,
            "pptx_path": pptx_path,
            "pdf_path": pdf_path,
            "speaker_notes": speaker_notes_summary,
            "speaker_notes_summary": speaker_notes_summary,
            "deliverables": deliverables,
            "sources": sources,
            "validation_summary": validation_summary,
            "audit_metrics": audit_metrics,
            "rendered_previews": rendered_previews,
            "template_inheritance": template_inheritance,
            "change_records": current_changes,
            "uncertainty": current_uncertainty,
            "artifacts": artifacts,
            "input_provenance": input_provenance,
            "version_record": deliverables.get("version_record_path"),
            "slide_diff": deliverables.get("slide_diff_path"),
            "run_log": deliverables.get("run_log_path"),
            "run_meta": run_meta,
        }

    def bind_fields(derived):
        """Bind every contract field top-level. Field names containing
        'pptx'/'deck' bind to the actual pptx path when the file exists;
        anything unmapped stays null and lands in coverage.missing."""
        bound = {}
        present, missing = [], []
        for field in fields:
            if field in derived:
                value = derived[field]
            else:
                lowered = field.lower()
                if "pptx" in lowered or "deck" in lowered:
                    value = pptx_path if (pptx_path and _file_exists(pptx_path)) else None
                else:
                    value = None
            bound[field] = value
            if value is not None:
                present.append(field)
            else:
                missing.append(field)
        coverage = {"fields": list(fields), "present": present, "missing": missing}
        return bound, coverage

    # pass 1: bind with base status to learn coverage
    status_reason = "; ".join(reasons) if reasons else (
        "contract complete; pptx built; render_status=%s" % render_status)
    derived = build_derived(status, status_reason, uncertainty, change_records)
    _, coverage = bind_fields(derived)

    # contract incomplete -> never completed
    if coverage["missing"] and status == "completed":
        status = "partial"
        reasons.append("contract fields missing: %s" % ", ".join(coverage["missing"]))
    if coverage["missing"]:
        add_uncertainty(uncertainty, "CONTRACT_INCOMPLETE",
                        "output_contract fields could not be bound and remain null: %s"
                        % ", ".join(coverage["missing"]),
                        severity="error", scope="contract")
        change_records.append(make_change_record(
            "status_downgrade", "result.status",
            "status forced to %s because contract fields are missing" % status,
            "missing: %s" % ", ".join(coverage["missing"])))
    status_reason = "; ".join(reasons) if reasons else (
        "contract complete; pptx built; render_status=%s" % render_status)

    # pass 2: rebind with final status/reason/uncertainty
    derived = build_derived(status, status_reason, uncertainty, change_records)
    bound, coverage = bind_fields(derived)

    change_records.append(make_change_record(
        "result_finalized", out_path,
        "final result.json assembled (status=%s)" % status,
        "pipeline finalization"))

    result = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "status": status,
        "status_reason": status_reason,
        "deliverables": deliverables,
        "sources": sources,
        "evidence_map": evidence_map,
        "speaker_notes_summary": speaker_notes_summary,
        "validation_summary": validation_summary,
        "audit_metrics": audit_metrics,
        "rendered_previews": rendered_previews,
        "template_inheritance": template_inheritance,
        "change_records": change_records,
        "uncertainty": uncertainty,
        "artifacts": artifacts,
        "input_provenance": input_provenance,
        "version_record": deliverables.get("version_record_path"),
        "slide_diff": deliverables.get("slide_diff_path"),
        "run_log": deliverables.get("run_log_path"),
        "contract_coverage": coverage,
        "run_meta": run_meta,
    }
    for field, value in bound.items():
        result[field] = value
    return result, None


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def build_arg_parser():
    parser = argparse.ArgumentParser(
        description="Final result.json assembly: binds the output_contract, computes "
                    "status, lists artifacts, merges uncertainty from all stages.")
    parser.add_argument("--case", default="/input/case.json", help="case.json path")
    parser.add_argument("--task", default="/input/task.md", help="task.md path")
    parser.add_argument("--preflight", default="/app/work/preflight_report.json",
                        help="preflight_report.json path")
    parser.add_argument("--plan", default=None, help="deck_plan.json path (optional, tolerated)")
    parser.add_argument("--validation", default=None,
                        help="plan_validation.json path (optional, tolerated)")
    parser.add_argument("--audit", default=None, help="render_audit.json path (optional, tolerated)")
    parser.add_argument("--build-report", default=None,
                        help="build_report.json path (optional, tolerated)")
    parser.add_argument("--paper-evidence", default=None,
                        help="paper_evidence.json path (default: sibling of preflight report)")
    parser.add_argument("--template-spec", default=None,
                        help="template_spec.json path (default: sibling of preflight report)")
    parser.add_argument("--output-dir", default="/app/output", help="output directory")
    parser.add_argument("--out", default=None,
                        help="result.json output path (default <output-dir>/result.json)")
    return parser


def main(argv=None):
    args = build_arg_parser().parse_args(argv)
    out_path = args.out or str(Path(str(args.output_dir)) / "result.json")
    uncertainty = []
    try:
        result, fatal = assemble(args, uncertainty)
        if fatal is not None:
            return fatal
    except Exception as exc:  # noqa: BLE001 - last-resort guard
        traceback.print_exc()
        result = {
            "schema_version": SCHEMA_VERSION,
            "case_id": "unknown-case",
            "status": "failed",
            "status_reason": "result_finalize crashed: %s: %s" % (type(exc).__name__, exc),
            "deliverables": {"pptx_path": None, "pdf_path": None, "slide_images": [],
                             "evidence_map_path": None, "deck_plan_path": None,
                             "build_report_path": None, "render_audit_path": None},
            "uncertainty": uncertainty + [{
                "code": "FINALIZE_FATAL",
                "severity": "error",
                "message": "result_finalize failed unexpectedly: %s: %s"
                           % (type(exc).__name__, exc),
            }],
        }
    try:
        write_json(out_path, result)
    except Exception as exc:  # noqa: BLE001
        print("ERROR: cannot write result.json to %s: %s: %s"
              % (out_path, type(exc).__name__, exc), file=sys.stderr)
        return 1
    print("[result_finalize] result: %s" % out_path)
    print("[result_finalize] case_id=%s status=%s reason=%s" % (
        result.get("case_id"), result.get("status"), result.get("status_reason")))
    coverage = result.get("contract_coverage") or {}
    print("[result_finalize] contract present=%d missing=%d artifacts=%d uncertainty=%d" % (
        len(coverage.get("present", [])), len(coverage.get("missing", [])),
        len(result.get("artifacts", [])), len(result.get("uncertainty", []))))
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""env_probe.py -- Stage 1 preflight probe for the paper2ppt-evidence-skill skill.

Probes python modules, system binaries, fonts (fc-list), resources.yaml,
normalizes case.json (aliases, constraints, output_contract), inventories
/input recursively, classifies template vs starting deck, infers mode, then
writes preflight_report.json plus an early-partial result.json so that a
later crash still leaves a valid deliverable.

Exit codes: 0 = ok / degraded-ok, 1 = fatal (report itself unwritable).

Python 3.8+ stdlib-only. Never crashes on missing optional capability.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import platform
import re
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
    load_json,
    now_iso,
    read_text,
    run_cmd,
    sha256_file,
    which_any,
    write_json,
)

SCHEMA_VERSION = "1.0"
SKILL_NAME = "paper2ppt-evidence-skill"
SKILL_VERSION = "2.0.0"

PY_MODULES = ["pptx", "fitz", "PIL", "pdfplumber", "pypdf", "numpy"]
BINARY_NAMES = ["soffice", "libreoffice", "pdftoppm", "pdftotext", "tesseract", "fc-list"]

PAPER_ALIASES = ["paper", "paper_pdf", "paper_path", "source_pdf", "pdf"]
TEMPLATE_ALIASES = ["template", "template_pptx", "template_path", "template_file"]
DECK_ALIASES = ["starting_deck", "start_deck", "existing_deck", "deck_path"]
MODE_ALIASES = ["mode"]
MATERIAL_ALIASES = ["materials", "other_materials", "attachments"]

VALID_MODES = ("create_from_template", "adapt_starting_deck", "create_default", "unspecified")
PPT_SUFFIXES = (".pptx", ".potx")


# ---------------------------------------------------------------------------
# Capability probes
# ---------------------------------------------------------------------------

def probe_python_modules(uncertainty):
    """Probe importable python modules via find_spec only (never imports the
    heavy module itself, so a broken install cannot crash us)."""
    caps = {}
    for name in PY_MODULES:
        try:
            caps[name] = importlib.util.find_spec(name) is not None
        except Exception as exc:  # noqa: BLE001
            caps[name] = False
            add_uncertainty(
                uncertainty, "MODULE_PROBE_ERROR",
                "find_spec(%r) raised %s: %s" % (name, type(exc).__name__, exc),
                severity="info", scope="capabilities.python")
    return caps


def probe_binaries():
    """Locate system binaries; returns dict keyed per INTERFACES (fc_list)."""
    found = which_any(BINARY_NAMES)
    return {
        "soffice": found.get("soffice"),
        "libreoffice": found.get("libreoffice"),
        "pdftoppm": found.get("pdftoppm"),
        "pdftotext": found.get("pdftotext"),
        "tesseract": found.get("tesseract"),
        "fc_list": found.get("fc-list"),
    }


def _parse_fc_list_families(text):
    families = set()
    for line in (text or "").splitlines():
        for part in line.split(","):
            name = part.strip()
            if name:
                families.add(name)
    return sorted(families)


def probe_fonts(fc_list_path, uncertainty):
    """Enumerate font families via fc-list (latin + :lang=zh), 8 s timeouts.
    Missing/broken fc-list degrades to fc_list_available=false."""
    fonts = {"fc_list_available": False, "families": [], "cjk": []}
    if not fc_list_path:
        add_uncertainty(
            uncertainty, "FC_LIST_UNAVAILABLE",
            "fc-list binary not found; font enumeration skipped",
            severity="info", scope="capabilities.fonts")
        return fonts
    latin = run_cmd([fc_list_path, ":", "family"], timeout=8)
    zh = run_cmd([fc_list_path, ":lang=zh", "family"], timeout=8)
    if not latin["ok"] and not zh["ok"]:
        add_uncertainty(
            uncertainty, "FC_LIST_FAILED",
            "fc-list invocation failed: %s" % (latin["stderr"] or zh["stderr"] or "unknown error"),
            scope="capabilities.fonts")
        return fonts
    fonts["fc_list_available"] = True
    if latin["ok"]:
        fonts["families"] = _parse_fc_list_families(latin["stdout"])
    else:
        add_uncertainty(uncertainty, "FC_LIST_LATIN_FAILED",
                        "fc-list ':' failed: %s" % latin["stderr"],
                        scope="capabilities.fonts")
    if zh["ok"]:
        fonts["cjk"] = _parse_fc_list_families(zh["stdout"])
    else:
        add_uncertainty(uncertainty, "FC_LIST_ZH_FAILED",
                        "fc-list ':lang=zh' failed: %s" % zh["stderr"],
                        scope="capabilities.fonts")
    return fonts


# ---------------------------------------------------------------------------
# resources.yaml minimal parsing (no PyYAML dependency)
# ---------------------------------------------------------------------------

_RES_KV_RE = re.compile(r"^\s*-?\s*(kind|name)\s*:\s*(.+?)\s*$")


def parse_resources_yaml(path, uncertainty):
    """Line-oriented regex extraction of kind/name pairs. No YAML parser."""
    info = {"found": False, "path": None, "tools": {}, "entries": []}
    p = Path(str(path)) if path else None
    if p is None or not p.is_file():
        return info
    info["found"] = True
    info["path"] = str(p)
    try:
        text = read_text(p)
    except Exception as exc:  # noqa: BLE001
        add_uncertainty(uncertainty, "RESOURCES_READ_ERROR",
                        "could not read resources.yaml at %s: %s" % (p, exc),
                        scope="resources_yaml")
        return info
    entries = []
    current = {}
    for line in text.splitlines():
        match = _RES_KV_RE.match(line)
        if not match:
            continue
        key, value = match.group(1), match.group(2)
        if " #" in value:  # strip trivial trailing comments
            value = value.split(" #", 1)[0]
        value = value.strip().strip("'\"")
        if not value:
            continue
        if key in current:  # repeated key -> a new entry begins
            entries.append(current)
            current = {}
        current[key] = value
    if current:
        entries.append(current)
    tools = {}
    for entry in entries:
        name = entry.get("name")
        if not name:
            continue
        kind = entry.get("kind", "unknown")
        bucket = tools.setdefault(kind, [])
        if name not in bucket:
            bucket.append(name)
    info["tools"] = tools
    info["entries"] = entries
    return info


# ---------------------------------------------------------------------------
# /input inventory
# ---------------------------------------------------------------------------

def build_inputs_inventory(input_dir, uncertainty):
    """Recursive file inventory of the input dir: path/relative_path/bytes/sha256."""
    inventory = []
    root = Path(str(input_dir))
    if not root.is_dir():
        add_uncertainty(uncertainty, "INPUT_DIR_MISSING",
                        "input directory %s does not exist; inventory is empty" % root,
                        severity="error", scope="inputs_inventory")
        return inventory
    try:
        candidates = sorted(root.rglob("*"))
    except Exception as exc:  # noqa: BLE001
        add_uncertainty(uncertainty, "INVENTORY_WALK_ERROR",
                        "could not walk %s: %s" % (root, exc),
                        severity="error", scope="inputs_inventory")
        return inventory
    for path in candidates:
        try:
            if not path.is_file():
                continue
            stat = path.stat()
            inventory.append({
                "path": str(path),
                "relative_path": str(path.relative_to(root)).replace(os.sep, "/"),
                "bytes": stat.st_size,
                "sha256": sha256_file(path),
            })
        except OSError as exc:
            add_uncertainty(uncertainty, "INVENTORY_ENTRY_ERROR",
                            "%s: %s" % (path, exc), scope="inputs_inventory")
    return inventory


# ---------------------------------------------------------------------------
# case.json normalization
# ---------------------------------------------------------------------------

def _first(mapping, keys):
    if isinstance(mapping, dict):
        for key in keys:
            value = mapping.get(key)
            if value is not None and value != "":
                return value
    return None


def _as_int(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str) and value.strip():
        try:
            return int(float(value.strip()))
        except ValueError:
            return None
    return None


def _norm_path(path):
    try:
        return os.path.normcase(os.path.abspath(str(path)))
    except OSError:
        return str(path)


def normalize_case(case_raw, case_path, task_path, input_dir, inventory, uncertainty,
                   warnings, resources_path=None):
    """Normalize case.json per INTERFACES alias/constraint/contract rules and
    classify paper / template / starting deck / other materials."""
    case = case_raw if isinstance(case_raw, dict) else {}
    if case_raw is not None and not isinstance(case_raw, dict):
        add_uncertainty(uncertainty, "CASE_SHAPE_UNEXPECTED",
                        "case.json top level is %s, expected object; all keys ignored"
                        % type(case_raw).__name__, scope="case")
    case_dir = Path(str(case_path)).parent if case_path else Path(str(input_dir))

    def resolve(value):
        """Resolve a case-declared path: as given, then relative to the case
        file dir, then relative to the input dir. Returns an absolute string
        of the first existing candidate, else the input-dir-joined guess."""
        if value is None:
            return None
        raw = str(value)
        candidate = Path(raw)
        candidates = [candidate] if candidate.is_absolute() else [
            case_dir / raw, Path(str(input_dir)) / raw, candidate]
        for cand in candidates:
            try:
                if cand.is_file():
                    return str(cand.resolve())
            except OSError:
                continue
        guess = candidate if candidate.is_absolute() else Path(str(input_dir)) / raw
        return str(guess)

    # --- declared aliases -------------------------------------------------
    inputs_obj = case.get("inputs") if isinstance(case.get("inputs"), dict) else {}
    paper = resolve(_first(case, PAPER_ALIASES) or _first(inputs_obj, PAPER_ALIASES))
    template = resolve(_first(case, TEMPLATE_ALIASES))
    starting_deck = resolve(_first(case, DECK_ALIASES))

    # --- inventory-based fallback search ----------------------------------
    inv_paths = [entry["path"] for entry in inventory]
    pdfs = [p for p in inv_paths if p.lower().endswith(".pdf")]
    ppts = [p for p in inv_paths if p.lower().endswith(PPT_SUFFIXES)]

    def exists(path):
        if not path:
            return False
        try:
            return Path(path).is_file()
        except OSError:
            return False

    if paper and not exists(paper):
        add_uncertainty(uncertainty, "PAPER_PATH_NOT_FOUND",
                        "case-declared paper %s not found on disk; falling back to input search"
                        % paper, severity="error", scope="case")
        paper = None
    if not paper and pdfs:
        paper = str(Path(pdfs[0]).resolve())
    if not paper:
        add_uncertainty(uncertainty, "PAPER_MISSING",
                        "no paper PDF declared and none found under the input directory",
                        severity="error", scope="case")

    if starting_deck and not exists(starting_deck):
        add_uncertainty(uncertainty, "STARTING_DECK_NOT_FOUND",
                        "case-declared starting deck %s not found on disk" % starting_deck,
                        severity="error", scope="case")
        starting_deck = None
    deck_norm = _norm_path(starting_deck) if starting_deck else None

    template_declared_missing = template and not exists(template)
    if template_declared_missing:
        add_uncertainty(uncertainty, "TEMPLATE_PATH_NOT_FOUND",
                        "case-declared template %s not found on disk; falling back to input search"
                        % template, scope="case")
        template = None
    if template and deck_norm and _norm_path(template) == deck_norm:
        warnings.append(
            "TEMPLATE_DECK_COLLISION: the same file is referenced as both template "
            "and starting deck (%s); keeping it as starting_deck only" % template)
        template = None
    if not template:
        for cand in ppts:
            if deck_norm and _norm_path(cand) == deck_norm:
                continue  # pptx/potx referenced as deck stays the starting deck
            template = str(Path(cand).resolve())
            break

    # --- mode ---------------------------------------------------------------
    constraints_obj = case.get("constraints") if isinstance(case.get("constraints"), dict) else {}
    if starting_deck:
        inferred_mode = "adapt_starting_deck"
    elif template:
        inferred_mode = "create_from_template"
    else:
        inferred_mode = "create_default"
    explicit_mode = _first(case, MODE_ALIASES) or _first(constraints_obj, MODE_ALIASES)
    if explicit_mode is None:
        mode = inferred_mode
    else:
        normalized = str(explicit_mode).strip().lower().replace("-", "_").replace(" ", "_")
        if normalized == "unspecified":
            mode = inferred_mode
        elif normalized in VALID_MODES:
            mode = normalized
            if mode != inferred_mode:
                warnings.append(
                    "MODE_CONFLICT: case.mode=%r conflicts with inferred mode %r from "
                    "available files; the explicit case value is kept" % (mode, inferred_mode))
        else:
            warnings.append(
                "MODE_UNKNOWN: case.mode=%r is not a recognized mode %s; using inferred "
                "mode %r" % (explicit_mode, list(VALID_MODES), inferred_mode))
            mode = inferred_mode

    # --- constraints (constraints sub-object merged over top-level keys) ----
    def pick(aliases):
        value = _first(constraints_obj, aliases)
        return value if value is not None else _first(case, aliases)

    dropped = []
    duration = _as_int(pick(["duration_minutes", "time_minutes", "duration"]))
    if duration is None and pick(["duration_minutes", "time_minutes", "duration"]) is not None:
        dropped.append("duration_minutes")
    min_slides = _as_int(pick(["min_slides"]))
    if min_slides is None and pick(["min_slides"]) is not None:
        dropped.append("min_slides")
    max_slides = _as_int(pick(["max_slides"]))
    if max_slides is None and pick(["max_slides"]) is not None:
        dropped.append("max_slides")
    slide_count = _as_int(pick(["slide_count"]))
    if slide_count is not None:  # exact count always takes precedence over a range
        if min_slides is not None and min_slides != slide_count:
            warnings.append("SLIDE_COUNT_CONFLICT: exact slide_count=%d overrides min_slides=%d" % (slide_count, min_slides))
        if max_slides is not None and max_slides != slide_count:
            warnings.append("SLIDE_COUNT_CONFLICT: exact slide_count=%d overrides max_slides=%d" % (slide_count, max_slides))
        min_slides = slide_count
        max_slides = slide_count
    if dropped:
        add_uncertainty(uncertainty, "CONSTRAINT_VALUE_IGNORED",
                        "non-numeric constraint values ignored for: %s" % ", ".join(dropped),
                        severity="info", scope="case.constraints")
    constraints = {
        "audience": pick(["audience", "target_audience"]),
        "duration_minutes": duration,
        "min_slides": min_slides,
        "max_slides": max_slides,
        "slide_count": slide_count,
        "language": pick(["language", "lang"]),
        "output_format": pick(["output_format", "format"]),
    }
    unspecified = [k for k in ("duration_minutes", "min_slides", "max_slides", "language")
                   if constraints[k] is None]
    if unspecified:
        add_uncertainty(uncertainty, "CONSTRAINTS_UNSPECIFIED",
                        "constraints not specified in case.json: %s" % ", ".join(unspecified),
                        severity="info", scope="case.constraints")

    # --- output contract ----------------------------------------------------
    raw_contract = case.get("output_contract")
    if raw_contract is None and "contract" in case:
        raw_contract = case.get("contract")
    fields = contract_fields(raw_contract)
    output_contract_meta = {"fields": fields, "raw": raw_contract if raw_contract is not None else {}}

    # --- other materials ------------------------------------------------------
    known = {p for p in (paper, template, starting_deck) if p}
    known_norm = {_norm_path(p) for p in known}
    special = {p for p in (case_path, task_path, resources_path) if p}
    materials = []
    declared = _first(case, MATERIAL_ALIASES)
    if isinstance(declared, (str, os.PathLike)):
        declared = [declared]
    if isinstance(declared, list):
        for item in declared:
            resolved = resolve(item)
            if resolved and _norm_path(resolved) not in {_norm_path(m) for m in materials}:
                materials.append(resolved)
    for entry in inventory:
        path = entry["path"]
        if _norm_path(path) in known_norm:
            continue
        if any(sp and _norm_path(path) == _norm_path(sp) for sp in special):
            continue
        if _norm_path(path) in {_norm_path(m) for m in materials}:
            continue
        materials.append(str(Path(path).resolve()))

    # --- case id --------------------------------------------------------------
    case_id = _first(case, ["case_id", "id"])
    if case_id is None:
        case_id = "unknown-case"
        if case_raw is not None:
            add_uncertainty(uncertainty, "CASE_ID_MISSING",
                            "case.json has no case_id; using placeholder 'unknown-case'",
                            scope="case")
    case_id = str(case_id)

    # --- task -----------------------------------------------------------------
    task_excerpt = None
    task_path_out = None
    if task_path:
        tp = Path(str(task_path))
        if tp.is_file():
            task_path_out = str(tp)
            try:
                task_excerpt = read_text(tp, limit=2000)
            except Exception as exc:  # noqa: BLE001
                add_uncertainty(uncertainty, "TASK_READ_ERROR",
                                "could not read task file %s: %s" % (tp, exc), scope="case")
        else:
            add_uncertainty(uncertainty, "TASK_MISSING",
                            "task file not found at %s" % tp, severity="info", scope="case")

    return {
        "case_id": case_id,
        "case_path": str(case_path) if case_path else None,
        "task_path": task_path_out,
        "task_excerpt": task_excerpt,
        "paper_pdf": paper,
        "template_pptx": template,
        "starting_deck": starting_deck,
        "other_materials": materials,
        "mode": mode,
        "constraints": constraints,
        "output_contract_meta": output_contract_meta,
    }


# ---------------------------------------------------------------------------
# Early partial result.json
# ---------------------------------------------------------------------------

# keys of the early-partial result that keep their real value even when a
# contract field has the same name (everything else is forced to null)
EARLY_PROTECTED_KEYS = frozenset({
    "schema_version", "case_id", "status", "status_reason", "deliverables",
    "sources", "uncertainty", "contract_coverage", "run_meta",
})


def build_early_partial(case_id, fields, inventory, uncertainty):
    """Minimal but valid result.json: status 'partial', all deliverables null,
    every contract field null (unless it collides with a protected key such
    as 'status'/'deliverables'/'sources'), sources = inputs inventory."""
    deliverables = {
        "pptx_path": None,
        "pdf_path": None,
        "slide_images": [],
        "evidence_map_path": None,
        "deck_plan_path": None,
        "build_report_path": None,
        "render_audit_path": None,
    }
    result = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "status": "partial",
        "status_reason": ("early partial result written by env_probe; pipeline stages "
                          "have not completed"),
        "deliverables": deliverables,
        "sources": inventory,
        "evidence_map": [],
        "speaker_notes_summary": [],
        "uncertainty": uncertainty,
        "artifacts": [],
        "run_meta": {
            "skill_name": SKILL_NAME,
            "skill_version": SKILL_VERSION,
            "python": platform.python_version(),
            "engine": None,
            "renderer": None,
            "timings": {"preflight_at": now_iso()},
        },
    }
    for field in fields:
        if field in EARLY_PROTECTED_KEYS:
            continue
        result[field] = None
    present = [f for f in fields if result.get(f) is not None]
    result["contract_coverage"] = {
        "fields": list(fields),
        "present": present,
        "missing": [f for f in fields if f not in present],
    }
    return result


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def build_arg_parser():
    parser = argparse.ArgumentParser(
        description="Stage 1 preflight probe: capabilities, fonts, resources.yaml, "
                    "case.json normalization, /input inventory, template/starting-deck "
                    "classification; writes preflight_report.json and an early partial "
                    "result.json.")
    parser.add_argument("--input-dir", default="/input", help="input directory (default /input)")
    parser.add_argument("--work-dir", default="/app/work", help="work directory (default /app/work)")
    parser.add_argument("--output-dir", default="/app/output", help="output directory (default /app/output)")
    parser.add_argument("--case", default=None, help="case.json path (default <input-dir>/case.json)")
    parser.add_argument("--task", default=None, help="task.md path (default <input-dir>/task.md)")
    parser.add_argument("--resources", default=None,
                        help="resources.yaml path (default <input-dir>/resources.yaml)")
    parser.add_argument("--out", default=None,
                        help="preflight report output path (default <work-dir>/preflight_report.json)")
    return parser


def run(args):
    uncertainty = []
    warnings = []

    input_dir = args.input_dir
    case_path = args.case or str(Path(str(input_dir)) / "case.json")
    task_path = args.task or str(Path(str(input_dir)) / "task.md")
    resources_path = args.resources or str(Path(str(input_dir)) / "resources.yaml")
    out_path = args.out or str(Path(str(args.work_dir)) / "preflight_report.json")
    output_dir = args.output_dir

    platform_info = {
        "python": platform.python_version(),
        "system": platform.system(),
        "cwd": os.getcwd(),
    }
    caps_python = probe_python_modules(uncertainty)
    caps_binaries = probe_binaries()
    caps_fonts = probe_fonts(caps_binaries.get("fc_list"), uncertainty)
    resources_info = parse_resources_yaml(resources_path, uncertainty)

    # case.json (missing/invalid -> degraded, never fatal)
    case_raw = None
    if Path(str(case_path)).is_file():
        try:
            case_raw = load_json(case_path)
        except Exception as exc:  # noqa: BLE001
            add_uncertainty(uncertainty, "CASE_PARSE_ERROR",
                            "case.json at %s could not be parsed: %s: %s"
                            % (case_path, type(exc).__name__, exc),
                            severity="error", scope="case")
    else:
        add_uncertainty(uncertainty, "CASE_MISSING",
                        "case.json not found at %s; continuing with defaults" % case_path,
                        severity="error", scope="case")

    inventory = build_inputs_inventory(input_dir, uncertainty)
    case_info = normalize_case(case_raw, case_path, task_path, input_dir,
                               inventory, uncertainty, warnings,
                               resources_path=resources_path)

    # early partial result.json (must exist even if later stages never run)
    early_partial = build_early_partial(
        case_info["case_id"],
        case_info["output_contract_meta"]["fields"],
        inventory,
        uncertainty,
    )
    early_partial_path = str(Path(str(output_dir)) / "result.json")
    early_written = None
    try:
        write_json(early_partial_path, early_partial)
        early_written = early_partial_path
    except Exception as exc:  # noqa: BLE001
        add_uncertainty(uncertainty, "EARLY_PARTIAL_WRITE_FAILED",
                        "could not write early partial result.json to %s: %s: %s"
                        % (early_partial_path, type(exc).__name__, exc),
                        severity="error", scope="output")

    report = {
        "schema_version": SCHEMA_VERSION,
        "platform": platform_info,
        "capabilities": {
            "python": caps_python,
            "binaries": caps_binaries,
            "fonts": caps_fonts,
        },
        "resources_yaml": resources_info,
        "case": case_info,
        "inputs_inventory": inventory,
        "early_partial_result_written": early_written,
        "skill_dir": str(find_skill_dir()),
        "uncertainty": uncertainty,
        "warnings": warnings,
    }
    write_json(out_path, report)
    return report, out_path


def main(argv=None):
    args = build_arg_parser().parse_args(argv)
    try:
        report, out_path = run(args)
    except Exception as exc:  # noqa: BLE001 - last-resort guard, must not crash silently
        traceback.print_exc()
        out_path = args.out or str(Path(str(args.work_dir)) / "preflight_report.json")
        try:
            write_json(out_path, {
                "schema_version": SCHEMA_VERSION,
                "platform": {"python": platform.python_version(),
                             "system": platform.system(), "cwd": os.getcwd()},
                "uncertainty": [{
                    "code": "ENV_PROBE_FATAL",
                    "severity": "error",
                    "message": "env_probe failed unexpectedly: %s: %s" % (type(exc).__name__, exc),
                }],
                "warnings": [],
            })
        except Exception:  # noqa: BLE001
            pass
        print("env_probe: FATAL %s: %s" % (type(exc).__name__, exc), file=sys.stderr)
        return 1
    case_info = report.get("case", {})
    print("[env_probe] preflight report: %s" % out_path)
    print("[env_probe] early partial result: %s" % report.get("early_partial_result_written"))
    print("[env_probe] case_id=%s mode=%s paper=%s template=%s starting_deck=%s" % (
        case_info.get("case_id"), case_info.get("mode"),
        case_info.get("paper_pdf"), case_info.get("template_pptx"),
        case_info.get("starting_deck")))
    print("[env_probe] uncertainty=%d warnings=%d" % (
        len(report.get("uncertainty", [])), len(report.get("warnings", []))))
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Create a bounded Markdown authoring brief from extracted run artifacts.

The brief deliberately contains source anchors, not proposed slide content.  Full
page text is written separately under ``<work-dir>/pages`` so an authoring agent
can read only the pages it needs.  Python 3.8+ standard library only.

Exit status is 0 for readable but incomplete/degraded JSON inputs.  Status 1 is
reserved for a required JSON that cannot be read/parsed or an output that cannot
be written.  Page-text write failures are disclosed in the brief and also make
the run an output-write failure.
"""

import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import common  # type: ignore
except Exception:  # pragma: no cover - permits stand-alone use
    common = None


MAX_BRIEF_BYTES = 40 * 1024
MAX_CLAIMS_PER_DOC = 120


def load_json(path):
    if common is not None:
        return common.load_json(path)
    with open(str(path), "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def as_dict(value):
    return value if isinstance(value, dict) else {}


def as_list(value):
    return value if isinstance(value, list) else []


def json_text(value):
    """JSON quoting keeps extracted newlines and Markdown punctuation literal."""
    return json.dumps(value, ensure_ascii=False, default=str)


def clipped_json(value, limit):
    """Quote a value, clipping only long string payloads with an explicit mark."""
    if not isinstance(value, str):
        return json_text(value)
    if limit is None or len(value) <= limit:
        return json_text(value)
    if limit <= 0:
        return json_text("[truncated for brief budget; consult the source page]")
    return json_text(value[:limit] + "… [truncated]")


def add_note(notes, message):
    message = str(message)
    if message not in notes:
        notes.append(message)


def collect_input_notes(label, obj, notes):
    if not isinstance(obj, dict):
        add_note(notes, "%s: readable JSON root is not an object; fields are unavailable." % label)
        return
    for key in ("uncertainty", "warnings"):
        value = obj.get(key)
        if value is None:
            continue
        if not isinstance(value, list):
            add_note(notes, "%s.%s is not a list: %s" % (label, key, json_text(value)))
            continue
        for entry in value:
            if isinstance(entry, dict):
                code = entry.get("code")
                severity = entry.get("severity")
                message = entry.get("message", entry.get("warning", json_text(entry)))
                prefix = "%s %s" % (label, key[:-1])
                if code is not None:
                    prefix += " %s" % code
                if severity is not None:
                    prefix += " (%s)" % severity
                add_note(notes, "%s: %s" % (prefix, message))
            else:
                add_note(notes, "%s %s: %s" % (label, key[:-1], entry))


def page_token(value):
    """Stable grouping token without treating 1 and '1' as different pages."""
    if isinstance(value, bool):
        return json_text(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, str):
        stripped = value.strip()
        if re.match(r"^[+-]?\d+$", stripped):
            try:
                return str(int(stripped))
            except ValueError:
                pass
        return stripped
    return json_text(value)


def page_sort_key(value):
    token = page_token(value)
    if re.match(r"^-?\d+$", token):
        try:
            return (0, int(token), "")
        except ValueError:
            pass
    return (1, 0, token)


def safe_doc_id(value, ordinal, used, notes):
    original = value if isinstance(value, str) and value.strip() else "doc_%d" % ordinal
    # Keep normal IDs (including Unicode) intact; replace only path-unsafe chars.
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", original).strip()
    safe = safe.strip(".").rstrip(" .")
    if not safe or safe in (".", ".."):
        safe = "doc_%d" % ordinal
    if safe.upper() in {
            "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4",
            "COM5", "COM6", "COM7", "COM8", "COM9", "LPT1", "LPT2",
            "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"}:
        safe = "_" + safe
    candidate = safe
    suffix = 2
    while candidate.lower() in used:
        candidate = "%s_%d" % (safe, suffix)
        suffix += 1
    used.add(candidate.lower())
    if candidate != value:
        add_note(notes, "Document %d: page-file doc_id component %s sanitized/uniquified to %s."
                 % (ordinal, json_text(value), json_text(candidate)))
    return candidate


def document_view(doc, ordinal, pages_dir, used_ids):
    """Normalize one document and write all of its full page texts."""
    view_notes = []
    if not isinstance(doc, dict):
        add_note(view_notes, "Document entry is not an object; no extracted fields are available.")
        doc = {}
    doc_id = doc.get("doc_id")
    for key in ("doc_id", "title", "status", "path"):
        if key not in doc:
            add_note(view_notes, "Document field %s is missing; shown as null." % key)
    status = doc.get("status")
    if status not in (None, "ok"):
        add_note(view_notes, "Document %s has status %s; use only the available verified extraction."
                 % (json_text(doc_id), json_text(status)))

    file_id = safe_doc_id(doc_id, ordinal, used_ids, view_notes)
    sections = [x for x in as_list(doc.get("sections")) if isinstance(x, dict)]
    figures = [x for x in as_list(doc.get("figures")) if isinstance(x, dict)]
    tables = [x for x in as_list(doc.get("tables")) if isinstance(x, dict)]
    for key, original, filtered in (("sections", doc.get("sections"), sections),
                                    ("figures", doc.get("figures"), figures),
                                    ("tables", doc.get("tables"), tables)):
        if original is not None and not isinstance(original, list):
            add_note(view_notes, "%s is not a list; no %s entries can be inventoried." % (key, key))
        elif isinstance(original, list) and len(filtered) != len(original):
            add_note(view_notes, "%d non-object %s entries were not interpretable."
                     % (len(original) - len(filtered), key))

    anchor_kinds = {}
    for kind, entries in (("section", sections), ("figure", figures), ("table", tables)):
        for entry in entries:
            anchor_kinds.setdefault(page_token(entry.get("page")), set()).add(kind)

    raw_pages = doc.get("pages")
    if raw_pages is not None and not isinstance(raw_pages, list):
        add_note(view_notes, "pages is not a list; no page-text files can be derived.")
    page_views = []
    used_page_numbers = set()
    for position, page in enumerate(as_list(raw_pages), 1):
        if not isinstance(page, dict):
            add_note(view_notes, "Page entry %d is not an object; no text file was written." % position)
            continue
        source_page = page.get("page", position)
        token = page_token(source_page)
        try:
            page_number = int(token)
            if page_number < 0:
                raise ValueError("negative page")
        except (TypeError, ValueError):
            page_number = position
            add_note(view_notes, "Page entry %d has non-numeric page %s; filename uses ordinal %d."
                     % (position, json_text(source_page), position))
        if page_number in used_page_numbers:
            alternate = position
            while alternate in used_page_numbers:
                alternate += 1
            add_note(view_notes, "Duplicate page filename number %d; entry %d uses %d instead."
                     % (page_number, position, alternate))
            page_number = alternate
        used_page_numbers.add(page_number)
        path = pages_dir / ("%s_page_%03d.txt" % (file_id, page_number))
        text = page.get("text")
        if not isinstance(text, str):
            add_note(view_notes, "Page %s text is missing or non-string; an empty UTF-8 file was written."
                     % json_text(source_page))
            text = ""
        page_view = {
            "source_page": source_page,
            "path": str(path.absolute()),
            "text": text,
            "char_count": len(text),
            "written": False,
            "error": None,
            "anchors": sorted(anchor_kinds.get(token, set())),
        }
        try:
            # newline="" and no appended newline preserve the extracted string.
            with open(str(path), "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
            page_view["written"] = True
        except Exception as exc:  # disclosed; main returns output-write status 1
            page_view["error"] = "%s: %s" % (type(exc).__name__, exc)
            add_note(view_notes, "Could not write page text %s: %s"
                     % (page_view["path"], page_view["error"]))
        page_views.append(page_view)

    raw_claims = doc.get("numeric_claims")
    if raw_claims is not None and not isinstance(raw_claims, list):
        add_note(view_notes, "numeric_claims is not a list; no claims can be shown.")
    claims = []
    for index, claim in enumerate(as_list(raw_claims)):
        if isinstance(claim, dict):
            claims.append((index, claim))
        else:
            add_note(view_notes, "Ignoring non-object numeric_claims entry at zero-based index %d." % index)

    def claim_priority(item):
        index, claim = item
        token = page_token(claim.get("page"))
        return (0 if token in anchor_kinds else 1, page_sort_key(claim.get("page")), index)

    # Sorting before applying the cap prevents early low-value pages from
    # crowding out claims on figure/table/section pages.
    selected = sorted(claims, key=claim_priority)[:MAX_CLAIMS_PER_DOC]
    selected.sort(key=lambda item: (page_sort_key(item[1].get("page")), item[0]))
    groups = []
    group_by_token = {}
    for index, claim in selected:
        token = page_token(claim.get("page"))
        if token not in group_by_token:
            group = {
                "page": claim.get("page"),
                "claims": [],
                "anchors": sorted(anchor_kinds.get(token, set())),
            }
            group_by_token[token] = group
            groups.append(group)
        group_by_token[token]["claims"].append(claim)

    for entry in as_list(doc.get("uncertainty")):
        if isinstance(entry, dict):
            add_note(view_notes, "Document uncertainty %s (%s): %s" % (
                entry.get("code"), entry.get("severity"),
                entry.get("message", json_text(entry))))
        else:
            add_note(view_notes, "Document uncertainty: %s" % entry)

    return {
        "doc": doc,
        "doc_id": doc_id,
        "sections": sections,
        "figures": figures,
        "tables": tables,
        "pages": page_views,
        "claims_total": len(claims),
        "claim_groups": groups,
        "claims_selected": len(selected),
        "notes": view_notes,
    }


def contract_fields(case):
    meta = as_dict(case.get("output_contract_meta"))
    fields = meta.get("fields")
    if isinstance(fields, list):
        result = []
        for field in fields:
            name = field.get("name") if isinstance(field, dict) else field
            if isinstance(name, str) and name.strip() and name not in result:
                result.append(name)
        return result
    raw = meta.get("raw", case.get("output_contract"))
    if common is not None:
        return common.contract_fields(raw)
    result = []
    if isinstance(raw, dict):
        source = raw.get("fields", raw.get("required"))
        if isinstance(source, list):
            result = [x for x in source if isinstance(x, str)]
        else:
            metadata = {"title", "description", "type", "version", "$schema",
                        "additionalProperties", "required", "fields"}
            result = [x for x in raw if x not in metadata]
    elif isinstance(raw, list):
        result = [x for x in raw if isinstance(x, str)]
    return result


def render_brief(preflight, evidence, template, paths, documents, notes,
                 context_limit, caption_limit, table_limit, preview_limit,
                 note_limit, budget_notice=False):
    case = as_dict(preflight.get("case")) if isinstance(preflight, dict) else {}
    constraints = as_dict(case.get("constraints"))
    mode = case.get("mode") if "mode" in case else constraints.get("mode")
    slide_count = (constraints.get("slide_count") if "slide_count" in constraints
                   else case.get("slide_count"))
    fields = contract_fields(case)

    lines = [
        "# Authoring Brief",
        "",
        "**These are extracted source anchors, not a prewritten deck.** Do not treat the inventories "
        "as slide copy or infer missing science. Before authoring, choose relevant sections, figures, "
        "tables, and claims, then **read selected page files before authoring** to verify their full "
        "context. Page files contain the full available extracted text; captions and claim contexts "
        "in this brief may be explicitly truncated for size.",
        "",
        "## Case and output contract",
        "",
        "- case_id: %s" % json_text(case.get("case_id")),
        "- audience: %s" % json_text(constraints.get("audience")),
        "- duration_minutes: %s" % json_text(constraints.get("duration_minutes")),
        "- language: %s" % json_text(constraints.get("language")),
        "- mode: %s" % json_text(mode),
        "- min_slides: %s" % json_text(constraints.get("min_slides")),
        "- max_slides: %s" % json_text(constraints.get("max_slides")),
        "- slide_count: %s" % json_text(slide_count),
        "- output_format: %s" % json_text(constraints.get("output_format")),
        "- output_contract fields (%d): %s" % (
            len(fields), ", ".join(json_text(field) for field in fields) if fields
            else "none recorded in preflight"),
        "",
        "## Readable input artifacts",
        "",
        "- preflight: %s" % json_text(paths["preflight"]),
        "- paper_evidence: %s" % json_text(paths["paper_evidence"]),
        "- template_spec: %s" % json_text(paths["template_spec"]),
        "",
        "## Input status and limitations",
        "",
    ]
    if budget_notice:
        lines.append("- Budget notice: mandatory identifiers and page-file listings alone exceed "
                     "approximately 40 KiB; no figure/table IDs were dropped.")
    if notes:
        for note in notes:
            lines.append("- %s" % clipped_json(note, note_limit))
    else:
        lines.append("- No preflight/template/paper uncertainties or warnings were recorded.")
    lines.extend(["", "## Template and starting slides", ""])

    spec = template if isinstance(template, dict) else {}
    lines.extend([
        "- path: %s" % json_text(spec.get("file")),
        "- present: %s" % json_text(spec.get("present")),
        "- kind: %s" % json_text(spec.get("kind")),
        "- slide_size: %s" % json_text(spec.get("slide_size")),
        "- insufficient_placeholders: %s" % json_text(spec.get("insufficient_placeholders")),
        "- recommendations: %s" % json_text(spec.get("recommendations")),
    ])
    theme = as_dict(spec.get("theme"))
    lines.extend([
        "- theme.major_font: %s" % json_text(theme.get("major_font")),
        "- theme.minor_font: %s" % json_text(theme.get("minor_font")),
        "- theme.ea_major: %s" % json_text(theme.get("ea_major")),
        "- theme.ea_minor: %s" % json_text(theme.get("ea_minor")),
        "- footer_keepout_zones: %s" % json_text(spec.get("footer_keepout_zones")),
        "",
        "### Layouts and placeholder geometry/capacities",
        "",
    ])
    layouts = as_list(spec.get("layouts"))
    if not layouts:
        lines.append("- No layouts available in template_spec.")
    for layout in layouts:
        if not isinstance(layout, dict):
            lines.append("- Uninterpretable layout entry: %s" % clipped_json(layout, note_limit))
            continue
        lines.append("- Layout index=%s; name=%s; type_attr=%s; part=%s" % (
            json_text(layout.get("index")), clipped_json(layout.get("name"), caption_limit),
            json_text(layout.get("type_attr")), json_text(layout.get("part"))))
        placeholders = as_list(layout.get("placeholders"))
        if not placeholders:
            lines.append("  - placeholders: none recorded")
        for placeholder in placeholders:
            if not isinstance(placeholder, dict):
                lines.append("  - Uninterpretable placeholder: %s" % clipped_json(placeholder, note_limit))
                continue
            geometry = {key: placeholder.get(key) for key in ("x", "y", "cx", "cy")}
            lines.append("  - placeholder idx=%s; type=%s; geometry_emu=%s; resolved=%s; "
                         "estimated_max_chars=%s" % (
                             json_text(placeholder.get("idx")), json_text(placeholder.get("type")),
                             json_text(geometry), json_text(placeholder.get("resolved")),
                             json_text(placeholder.get("estimated_max_chars"))))

    lines.extend(["", "### Existing starting slides", ""])
    existing = as_list(spec.get("existing_slides"))
    if not existing:
        lines.append("- No existing slides available in template_spec.")
    for slide in existing:
        if not isinstance(slide, dict):
            lines.append("- Uninterpretable existing slide: %s" % clipped_json(slide, note_limit))
            continue
        lines.append("- Slide index=%s; title=%s; part=%s; placeholder_count=%s; picture_count=%s; "
                     "has_notes=%s" % (
                         json_text(slide.get("index")), clipped_json(slide.get("title"), caption_limit),
                         json_text(slide.get("part")), json_text(slide.get("placeholder_count")),
                         json_text(slide.get("picture_count")), json_text(slide.get("has_notes"))))
        preview = slide.get("texts_preview")
        if isinstance(preview, str):
            preview = [preview]
        if isinstance(preview, list) and preview:
            lines.append("  - Full available texts_preview (all supplied entries):")
            for preview_index, text in enumerate(preview):
                lines.append("    - preview[%d]=%s" % (preview_index,
                                                       clipped_json(text, preview_limit)))
        else:
            lines.append("  - Full available texts_preview: %s" % json_text(preview))

    lines.extend(["", "## Document evidence inventories", ""])
    if not documents:
        lines.append("No readable document entries were supplied in paper_evidence.")
    for number, view in enumerate(documents, 1):
        doc = view["doc"]
        lines.extend([
            "### Document %d: doc_id=%s" % (number, json_text(view["doc_id"])),
            "",
            "- title: %s" % clipped_json(doc.get("title"), caption_limit),
            "- status: %s" % json_text(doc.get("status")),
            "- path: %s" % json_text(doc.get("path")),
            "- format: %s; extractor_used: %s; page_count: %s" % (
                json_text(doc.get("format")), json_text(doc.get("extractor_used")),
                json_text(doc.get("page_count"))),
            "",
            "#### Sections",
            "",
        ])
        if not view["sections"]:
            lines.append("- None recorded.")
        for section in view["sections"]:
            lines.append("- id=%s; page=%s; level=%s; title=%s" % (
                json_text(section.get("id")), json_text(section.get("page")),
                json_text(section.get("level")), clipped_json(section.get("title"), caption_limit)))

        lines.extend(["", "#### Figure inventory (all IDs retained)", ""])
        if not view["figures"]:
            lines.append("- None recorded.")
        for figure in view["figures"]:
            lines.append("- figure_id=%s; page=%s; kind=%s; label=%s; caption=%s; asset_path=%s" % (
                json_text(figure.get("figure_id")), json_text(figure.get("page")),
                json_text(figure.get("kind")), clipped_json(figure.get("label"), caption_limit),
                clipped_json(figure.get("caption"), caption_limit),
                json_text(figure.get("asset_path"))))

        lines.extend(["", "#### Table inventory (all IDs retained)", ""])
        if not view["tables"]:
            lines.append("- None recorded.")
        for table in view["tables"]:
            lines.append("- table_id=%s; page=%s; caption=%s; text_block=%s" % (
                json_text(table.get("table_id")), json_text(table.get("page")),
                clipped_json(table.get("caption"), caption_limit),
                clipped_json(table.get("text_block"), table_limit)))

        lines.extend([
            "",
            "#### Numeric claims grouped by page",
            "",
            "Showing %d of %d interpretable claims (per-document cap %d). Claims on pages with "
            "figures, tables, or sections were prioritized before the cap was applied. `text` is "
            "exact; contexts may be marked as truncated." % (
                view["claims_selected"], view["claims_total"], MAX_CLAIMS_PER_DOC),
            "",
        ])
        if not view["claim_groups"]:
            lines.append("- None recorded.")
        for group in view["claim_groups"]:
            anchor_text = ", ".join(group["anchors"]) if group["anchors"] else "no extracted anchor"
            lines.append("- Page %s (%s):" % (json_text(group["page"]), anchor_text))
            for claim in group["claims"]:
                lines.append("  - text=%s; unit=%s; context=%s" % (
                    json_text(claim.get("text")), json_text(claim.get("unit")),
                    clipped_json(claim.get("context"), context_limit)))

        lines.extend(["", "#### Full extracted source page files", ""])
        if not view["pages"]:
            lines.append("- No source page entries available; no page files written.")
        for page in view["pages"]:
            anchors = ", ".join(page["anchors"]) if page["anchors"] else "none"
            if page["written"]:
                lines.append("- source_page=%s; anchors=%s; chars=%d; status=written; path=%s" % (
                    json_text(page["source_page"]), anchors, page["char_count"],
                    json_text(page["path"])))
            else:
                lines.append("- source_page=%s; anchors=%s; status=WRITE_FAILED; intended_path=%s; "
                             "error=%s" % (
                                 json_text(page["source_page"]), anchors, json_text(page["path"]),
                                 clipped_json(page["error"], note_limit)))
        if view["notes"]:
            lines.extend(["", "#### Document-specific limitations", ""])
            for note in view["notes"]:
                lines.append("- %s" % clipped_json(note, note_limit))
        lines.append("")

    lines.extend([
        "## Authoring use",
        "",
        "1. Respect the case constraints and output-contract fields exactly as recorded above; null "
        "or missing values are limitations, not permission to invent requirements.",
        "2. Select evidence by doc_id/page/figure_id/table_id, read the corresponding full page text "
        "files, and only then author the deck plan. Re-read adjacent pages when context crosses a boundary.",
        "3. Use only real listed figure assets and exact verified numeric text. A truncated brief "
        "context is a pointer for further reading, never a verbatim quotation.",
        "4. For adapt_starting_deck mode, use the existing slide indices and complete supplied preview "
        "entries above as anchors; do not assume unlisted starting-slide content.",
        "",
    ])
    return "\n".join(lines)


def bounded_brief(preflight, evidence, template, paths, documents, notes):
    # The first pass preserves every supplied preview in full.  Successive
    # passes shorten contexts/captions/previews only; IDs and page-file lists
    # are never removed to meet the byte target.
    configurations = [
        (220, 700, 400, None, 500),
        (160, 450, 260, 2000, 300),
        (120, 280, 180, 1000, 200),
        (80, 160, 100, 600, 140),
        (40, 80, 60, 300, 100),
        (0, 30, 20, 100, 60),
    ]
    text = ""
    for config in configurations:
        text = render_brief(preflight, evidence, template, paths, documents, notes,
                            *config, budget_notice=False)
        if len(text.encode("utf-8")) <= MAX_BRIEF_BYTES:
            return text
    # With unbounded numbers of mandatory IDs/paths, both requirements cannot
    # always hold simultaneously.  Preserve the complete identifier inventory
    # and disclose the exceptional overage rather than silently dropping IDs.
    return render_brief(preflight, evidence, template, paths, documents, notes,
                        *configurations[-1], budget_notice=True)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Write a bounded Markdown source-anchor brief and full per-page text files.",
        epilog="exit 0: ok/degraded-ok; exit 1: unreadable required JSON or output write failure")
    parser.add_argument("--preflight", required=True, help="preflight_report.json")
    parser.add_argument("--paper-evidence", required=True, help="paper_evidence.json")
    parser.add_argument("--template-spec", required=True, help="template_spec.json")
    parser.add_argument("--work-dir", required=True, help="work directory for pages/")
    parser.add_argument("--out", required=True, help="output Markdown brief path")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    paths = {
        "preflight": args.preflight,
        "paper_evidence": args.paper_evidence,
        "template_spec": args.template_spec,
    }
    loaded = {}
    for key in ("preflight", "paper_evidence", "template_spec"):
        try:
            loaded[key] = load_json(paths[key])
        except Exception as exc:
            print("authoring_brief.py: cannot read required JSON %s: %s: %s"
                  % (paths[key], type(exc).__name__, exc), file=sys.stderr)
            return 1

    preflight = loaded["preflight"]
    evidence = loaded["paper_evidence"]
    template = loaded["template_spec"]
    notes = []
    collect_input_notes("preflight", preflight, notes)
    collect_input_notes("paper_evidence", evidence, notes)
    collect_input_notes("template_spec", template, notes)

    case = as_dict(preflight.get("case")) if isinstance(preflight, dict) else {}
    if "case_id" not in case:
        add_note(notes, "preflight case.case_id is missing; shown as null.")
    constraints = as_dict(case.get("constraints"))
    for key in ("audience", "duration_minutes", "language", "min_slides", "max_slides", "slide_count"):
        if key not in constraints:
            add_note(notes, "preflight case.constraints.%s is missing; shown as null." % key)
    if "mode" not in case and "mode" not in constraints:
        add_note(notes, "preflight case mode is missing; shown as null.")
    if not contract_fields(case):
        add_note(notes, "No output_contract fields were recorded in preflight.")
    if not isinstance(template, dict) or not template.get("layouts"):
        add_note(notes, "template_spec has no layouts; default/custom geometry may be required.")
    if isinstance(template, dict) and not template.get("present", False):
        add_note(notes, "template_spec.present is false or missing; template path/layout data may be unavailable.")

    pages_dir = Path(args.work_dir).absolute() / "pages"
    page_output_failed = False
    try:
        pages_dir.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        # Individual opens below will report each intended path honestly.
        page_output_failed = True
        add_note(notes, "Could not create pages directory %s: %s: %s"
                 % (str(pages_dir), type(exc).__name__, exc))

    raw_documents = evidence.get("documents") if isinstance(evidence, dict) else None
    if not isinstance(raw_documents, list):
        add_note(notes, "paper_evidence.documents is missing or not a list; no document inventories available.")
        raw_documents = []
    used_ids = set()
    documents = [document_view(doc, ordinal, pages_dir, used_ids)
                 for ordinal, doc in enumerate(raw_documents)]
    for view in documents:
        if view["doc"].get("status") == "ok" and not view["pages"]:
            add_note(view["notes"], "Document status is ok but no page text entries were supplied.")

    brief = bounded_brief(preflight, evidence, template, paths, documents, notes)
    try:
        out_path = Path(args.out).absolute()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(str(out_path), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(brief)
    except Exception as exc:
        print("authoring_brief.py: cannot write output %s: %s: %s"
              % (args.out, type(exc).__name__, exc), file=sys.stderr)
        return 1

    page_write_failures = sum(1 for doc in documents for page in doc["pages"]
                              if not page["written"])
    run_status = ("output-write-failed" if page_output_failed or page_write_failures else
                  ("degraded-ok" if notes or any(v["notes"] for v in documents) else "ok"))
    print(json.dumps({
        "status": run_status,
        "out": str(out_path),
        "bytes": len(brief.encode("utf-8")),
        "documents": len(documents),
        "pages_written": sum(1 for doc in documents for page in doc["pages"] if page["written"]),
        "page_write_failures": page_write_failures,
    }, ensure_ascii=False))
    if page_output_failed or page_write_failures:
        print("authoring_brief.py: one or more page-text outputs could not be written",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

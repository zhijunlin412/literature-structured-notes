# Paper-to-Academic-PPT Skill — Module Interface Specification (dev)

All scripts: Python 3.8+ **stdlib-only core**; optional deps (`pptx`, `fitz`, `PIL`, `pdfplumber`, `pypdf`, `numpy`) used when importable, probed at runtime, never assumed. Every script:
- accepts `--help`;
- reads/writes UTF-8 JSON with `ensure_ascii=False, indent=2` + trailing newline;
- never crashes on missing optional capability: degrade + append an entry to that script's `uncertainty[]` output;
- never fabricates measurements, hashes, render results, or paper content;
- exit code 0 = ok/degraded-ok, 1 = fatal input error, 2 = validation errors found (plan_validate only).

Runtime layout (Harbor): skill at `/skills/weekly-skill`, inputs `/input/case.json` + `/input/task.md` (+ paper PDF, optional `.pptx`/`.potx` template or starting deck, optional other materials), work `/app/work`, final `/app/output`. Local runs override paths via flags. `SKILL_DIR` resolution: `/skills/weekly-skill` if it contains `scripts/`, else the parent dir of the running script's `scripts/`.

## CLI surface (uniform)

```
env_probe.py        --input-dir /input --work-dir /app/work --output-dir /app/output
                    [--case FILE] [--task FILE] [--resources FILE] --out /app/work/preflight_report.json
paper_extract.py    --preflight preflight_report.json --work-dir /app/work --out /app/work/paper_evidence.json
                    [--pdf FILE] [--material FILE]... [--ocr-auto] [--render-pages]
template_inspect.py --preflight preflight_report.json --out /app/work/template_spec.json
                    [--template FILE] [--starting-deck FILE]
authoring_brief.py  --preflight preflight_report.json --paper-evidence paper_evidence.json
                    --template-spec template_spec.json --work-dir /app/work --out authoring_brief.md
plan_validate.py    --plan deck_plan.json --template-spec template_spec.json --paper-evidence paper_evidence.json
                    --preflight preflight_report.json --out plan_validation.json [--strict]
deck_build.py       --plan deck_plan.json --template-spec template_spec.json --preflight preflight_report.json
                    --work-dir /app/work --out OUT.pptx --report build_report.json [--engine auto|python-pptx|ooxml]
render_audit.py     --pptx OUT.pptx --plan deck_plan.json --paper-evidence paper_evidence.json
                    --preflight preflight_report.json --build-report build_report.json
                    --work-dir /app/work --output-dir /app/output --out render_audit.json
result_finalize.py  --case /input/case.json --task /input/task.md --preflight preflight_report.json
                    --plan deck_plan.json --validation plan_validation.json --audit render_audit.json
                    --build-report build_report.json --output-dir /app/output --out /app/output/result.json
```

## preflight_report.json (env_probe.py)

```jsonc
{
  "schema_version": "1.0",
  "platform": {"python": "3.11.x", "system": "Linux", "cwd": "..."},
  "capabilities": {
    "python": {"pptx": true, "fitz": true, "PIL": true, "pdfplumber": false, "pypdf": false, "numpy": true},
    "binaries": {"soffice": "/usr/bin/soffice"|null, "libreoffice": null, "pdftoppm": null, "pdftotext": null, "tesseract": null, "fc_list": null},
    "fonts": {"fc_list_available": true, "families": ["..."], "cjk": ["..."]}
  },
  "resources_yaml": {"found": false, "path": null, "tools": {}},
  "case": {
    "case_id": "string",
    "case_path": "/input/case.json",
    "task_path": "/input/task.md"|null,
    "task_excerpt": "first 2000 chars",
    "paper_pdf": "/input/paper.pdf"|null,
    "template_pptx": "/input/template.pptx"|null,
    "starting_deck": null,
    "other_materials": ["..."],
    "mode": "create_from_template"|"adapt_starting_deck"|"create_default"|"unspecified",
    "constraints": {"audience": "...", "duration_minutes": 8, "min_slides": 6, "max_slides": 8,
                    "slide_count": null, "language": "en", "output_format": "pptx"},
    "output_contract_meta": {"fields": ["deck", "slides", "evidence_map"], "raw": {}}
  },
  "inputs_inventory": [{"path": "...", "relative_path": "paper.pdf", "bytes": 0, "sha256": "..."}],
  "early_partial_result_written": "/app/output/result.json",
  "uncertainty": [],
  "warnings": []
}
```

Case-key aliases: paper ← paper|paper_pdf|paper_path|source_pdf|pdf|inputs.paper; template ← template|template_pptx|template_path|template_file; starting deck ← starting_deck|start_deck|existing_deck|deck_path; mode key `mode`/`constraints.mode`; constraints from `constraints` sub-object merged over top-level keys; duration ← duration_minutes|time_minutes|duration; slides ← min_slides/max_slides|slide_count (exact count is preserved and overrides conflicting min/max). Missing paper/template → search /input recursively (first *.pdf; *.pptx|*.potx not matching deck keys).
`output_contract` shapes: dict (non-metadata keys = fields; metadata = title/description/type/version/$schema/additionalProperties/required→fields), list (str items or {"name": ...}), {"fields": [...]}, {"required": [...]}.
env_probe also writes an **early partial** `/app/output/result.json` (status "partial", case_id, contract fields null, sources=inputs_inventory) so a later crash leaves a valid deliverable; result_finalize overwrites it.

## paper_evidence.json (paper_extract.py)

```jsonc
{
  "schema_version": "1.0",
  "documents": [{
    "doc_id": "doc_0", "path": "...", "sha256": "...", "format": "pdf|tex|md|txt|csv",
    "status": "ok|partial|encrypted|scanned|error", "extractor_used": "fitz|pdfplumber|pypdf|pdftotext|stdlib_zlib|direct_text|ocr",
    "page_count": 0, "title": "...", "authors": "...",
    "mean_chars_per_page": 0,
    "sections": [{"id": "1", "title": "Introduction", "page": 1, "level": 1}],
    "pages": [{"page": 1, "char_count": 0, "text": "..."}],
    "figures": [{"figure_id": "fig:1", "label": "Figure 1", "caption": "full caption text",
                 "page": 3, "kind": "experimental_data|schematic_diagram|unknown",
                 "asset_path": "assets/doc_0_fig_1.png"|null, "asset_note": "..."}],
    "tables": [{"table_id": "table:1", "label": "Table 1", "caption": "...", "page": 4, "text_block": "nearby text"}],
    "numeric_claims": [{"text": "38%", "unit": "%", "page": 1, "context": "±80 chars"}],
    "uncertainty": []
  }],
  "assets_dir": "/app/work/assets",
  "uncertainty": []
}
```

Extraction cascade for text: fitz → pdfplumber → pypdf → `pdftotext -layout` → stdlib zlib stream scan. Encrypted: status encrypted, no fabrication. Scanned heuristic: mean chars/page < 80 && page_count>0 → if `--ocr-auto` and tesseract+renderer present: OCR (mark extractor_used ocr, ocr_used true) else status scanned + uncertainty.
Figure captions: regex `^\s*(Figure|Fig\.?|FIGURE|图)\s*([0-9]+|[A-Z]?[0-9]+)` multiline; capture until blank line or ~600 chars. kind heuristic: caption contains schematic|architecture|pipeline|framework|overview|diagram|workflow|示意|框架|流程 → schematic_diagram; contains result|performance|accuracy|comparison|evaluation|curve|ablation|benchmark|实验|结果|对比 → experimental_data; else unknown.
Figure assets (fitz path): embedded bitmaps via page.get_images + doc.extract_image; else vector-region render: locate caption y via page.search_for(label), clip = page rect above caption (same column heuristic) → get_pixmap(dpi>=200, clip) → PNG. pdftoppm fallback: render page at 200dpi, crop upper 2/3 above caption line position from `pdftotext -bbox`. Asset dimension sanity: skip < 40px either side. All asset claims must be real files; failures → asset_path null + uncertainty FIGURE_ASSET_UNEXTRACTED.
numeric_claims: regex for numbers with units (% , ms, s, min, GB, MB, TB, K, M, ×, x, F1, BLEU, accuracy, accuracy-like tokens, p<0.05, ±) with page + ±80-char context; cap ~400 entries, dedupe.
Non-PDF materials (.tex/.md/.txt/.csv/.json/.bib): direct text read, same schema, page=1 pages list single entry, format set by suffix.

## authoring_brief.md + pages/ (authoring_brief.py)

Bounded (normally ≤40 KiB) Markdown index of constraints, contract fields, layouts, existing-slide
full available text, sections, every figure/table ID, and prioritized numeric-claim contexts. Every
extracted page is separately written to `/app/work/pages/<doc>_page_NNN.txt`; the agent reads only
relevant full pages before authoring. The brief contains source anchors, never prewritten slides.

## template_spec.json (template_inspect.py, stdlib zipfile+ElementTree only)

```jsonc
{
  "schema_version": "1.0", "file": "...", "present": true, "kind": "template|starting_deck",
  "slide_size": {"cx": 12192000, "cy": 6858000, "aspect": "16:9"},
  "masters": [{"index": 0, "name": "..."}],
  "layouts": [{"index": 0, "name": "Title Slide", "type_attr": "title",
    "placeholders": [{"idx": 0, "type": "title|body|pic|tbl|ftr|dt|sldNum|ctrTitle|subTitle",
                      "x": 0, "y": 0, "cx": 0, "cy": 0, "resolved": "explicit|layout|master|default",
                      "estimated_max_chars": 80}]}],
  "theme": {"major_font": "...", "minor_font": "...", "ea_major": "...", "ea_minor": "...",
            "colors": {"dk1": "...", "lt1": "...", "accent1": "..."}},
  "footer_keepout_zones": [{"y_start": 6500000, "note": "ftr/dt/sldNum band"}],
  "existing_slides": [{"index": 0, "part": "ppt/slides/slide1.xml", "title": "...", "texts_preview": ["all available full shape texts"],
                        "placeholder_count": 0, "picture_count": 0, "has_notes": true, "notes_text": "...",
                        "layout_part": "ppt/slideLayouts/slideLayout1.xml", "layout_index": 0}],
  "recommendations": {"title_layout": 0, "content_layout": 1, "two_content_layout": null, "blank_layout": null, "figure_layout": null},
  "insufficient_placeholders": false,
  "uncertainty": [], "warnings": []
}
```

Placeholder geometry resolution: explicit a:xfrm in layout sp → layout inherits from matching master placeholder (same idx/type) → type-based defaults (title 0.5in/0.3in/9in/1.2in; body 0.5in/1.7in/9in/4.8in on 10x7.5in scaled to actual slide size). estimated_max_chars ≈ (cx/914400) * (cy/914400) * 14 (chars per sq in at ~18pt), min 20; title-type ≈ (cx/914400) * 14.
No template/starting deck → present=false, recommendations for default 16:9 blank build.

## deck_plan.json (agent-authored; schema in references/deck_plan_schema.json)

```jsonc
{
  "schema_version": "1.0", "case_id": "...", "language": "en", "audience": "...",
  "duration_minutes": 8, "deck_title": "...", "mode": "create_from_template",
  "delete_slide_indices": [0],
  "slides": [{
    "slide_number": 1, "role": "title|background|problem|method|results|analysis|limitations|conclusion|references",
    "layout": 1,                       // integer index into template_spec.layouts, or layout name string, or null → recommender
    "headline": "Concrete declarative assertion, ≤ ~14 words",
    "bullets": ["concise phrase ≤ ~25 words", ...],   // ≤5 preferred, 7 hard max; strings or {"text":..., "level":0|1}
    "figure": {"asset_path": "/app/work/assets/doc_0_fig_1.png", "paper_ref": "Figure 1",
               "caption": "short caption", "kind": "schematic_diagram", "max_height_in": 3.2} | null,
    "table": {"headers": [...], "rows": [[...]], "note": "slice note", "highlight_row": 1} | null,
    "derived_claims": [{"text": "62%", "expression": "130 / 210 * 100", "source_values": ["130 ms", "210 ms"]}],
    "notes": {"transition": "...", "talking_points": "...", "emphasis": "...", "qa_backup": "..."},
    "evidence": [{"doc_id": "doc_0", "section": "4", "page": 4, "figure_id": "fig:1"|null, "table_id": null,
                  "usage": "quantitative_result|context_diagram|supporting_text",
                  "quote": "verbatim ≤ 300 chars", "numeric_claims": [{"text": "82.6%", "unit": "%"}]}],
    "duration_sec": 60,
    "target_slide_index": null         // adapt: zero-based source index edits; null appends
  }]
}
```

Create mode: `slides` is the complete final deck. Adapt mode: `slides` contains only edit/append
operations; unique in-range targets are edited, null targets append, untargeted pages remain, and
only explicit `delete_slide_indices` are removed. Final count = existing − deleted + appended.

## plan_validation.json (plan_validate.py)

```jsonc
{"schema_version": "1.0", "valid": true, "error_count": 0, "warning_count": 0,
 "issues": [{"code": "GENERIC_HEADLINE|MISSING_EVIDENCE|HALLUCINATED_REF|UNGROUNDED_NUMBER|SCHEMATIC_AS_DATA|OVERFLOW|NOTES_MISSING|NOTES_PARROTING|DURATION_BUDGET_MISMATCH|SLIDE_COUNT_OUT_OF_RANGE|ROLE_COVERAGE|ASSET_MISSING|HEADLINE_TOO_LONG|BULLET_DENSITY|PLACEHOLDER_UNKNOWN",
             "severity": "error|warning", "slide_number": 3, "message": "...", "detail": {}}],
 "per_slide_metrics": [{"slide_number": 1, "bullet_count": 4, "estimated_overflow": false,
                        "notes_jaccard": 0.11, "notes_4gram": 0.0, "evidence_count": 1}]}
```

Rules: exact/range slide count applies to the final visible deck (adapt: existing − deleted + appended); adapt targets/deletes must be unique, in range, and mutually exclusive. Standard create decks check role arc/order; headlines reject generic section labels; bullets ≤7 hard (>5 warning); create-mode duration within ±20%. Every substantive operation requires an existing doc/page and verbatim quote; figure/table IDs must match that page. Explicit and automatically extracted visible measurement numbers must occur on cited pages or have a valid `derived_claims` arithmetic record with grounded operands. Schematics cannot be quantitative results. Notes require four slots and respect Jaccard/4-gram limits. Placeholder capacity flags overflow. Displayed images must exist, be canonical extracted assets, and bind to a same-slide evidence figure ID with matching kind/label. `--strict`: warnings also produce exit 2.

## build_report.json (deck_build.py)

```jsonc
{"schema_version": "1.0", "status": "completed|partial|failed", "engine": "python-pptx|ooxml-stdlib",
 "out_pptx": "...", "slide_count": 0, "expected_slide_count": 0, "template_used": "...",
 "slide_map": [{"plan_slide_number": 1, "source_slide_index": 0, "final_slide_index": 0, "operation": "edited|inherited|added"}],
 "constraint_check": {"satisfied": true}, "version_record_path": "...", "slide_diff_path": "...", "layouts_used": [...],
 "font_audit": [{"requested": "...", "available": true, "note": "..."}],
 "change_records": [{"kind": "...", "target": "...", "detail": "...", "reason": "..."}],
 "uncertainty": [], "warnings": []}
```

Engine choice: python-pptx if importable; on ANY exception retry once with ooxml-stdlib and record `engine_fallback`. Before non-adapt builds, visible template sample slides are removed while masters/layouts/theme/footers remain; POTX content type is normalized. Both engines enforce one adapt-target contract. Decks preserve template parts, keep content above footer zones, aspect-fit images, use native tables/notes, and set CJK `a:ea`; targeted edits preserve existing body/list/run styling. Actual visible slide count and case constraints are checked after building. Source/delivery snapshots, final-index slide map, per-slide text/notes diff, and rollback record are written under `/app/output`. Overflow uses the font ladder and records warnings; content is not silently dropped.

## render_audit.json (render_audit.py)

```jsonc
{"schema_version": "1.0",
 "pptx_checks": {"valid_archive": true, "slide_count": 8, "unused_placeholders": [],
   "out_of_bounds": [], "negative_coords": [], "text_overlaps_estimated": [],
   "footer_collisions": [], "aspect_distortions": [], "min_font_pt": {"body": 11.0, "title": 18.0},
   "ea_font_ok": true, "notes_coverage": 1.0, "notes_missing_slides": [], "title_vertical_drift_in": 0.0},
 "render": {"render_status": "rendered_pdf_and_png|pdf_only|partial_missing_renderer|failed",
   "soffice_path": "...", "pdf_path": "/app/output/preview/presentation.pdf"|null,
   "slide_images": ["..."], "blank_slides": [], "clipped_slides": [],
   "pdf_text_overlaps": [], "pdf_boundary_overflows": [], "pdf_page_count": 0},
 "source_token_check": {"missing_source_tokens": []},
 "issues": [], "uncertainty": []}
```

soffice discovery: `$OFFICE_RENDERER` → preflight/PATH → common paths. Conversion accepts only the expected newly produced PDF, never a stale arbitrary PDF. Rasterize: fitz at 120 dpi preferred, else `pdftoppm`; stale PNGs are removed and PPTX/PDF/PNG counts must agree. PNG blank detection uses PIL. PDF geometry uses fitz text blocks for overlap/boundary findings. Static geometry resolves inherited placeholders through the actual layout before checks. Missing renderer → `partial_missing_renderer`; never fabricate previews. `source_token_check` verifies evidence quotes/numeric text against cited pages.

## result.json (result_finalize.py; full contract in references/result_contract.md)

Top-level: schema_version; exact case_id; status/status_reason; deliverables (deck, previews, evidence map, copied plan/validation/build/render/template reports, run log, version/diff/snapshot paths); sources; actual-final-index evidence_map including inherited/edit/added operations; speaker_notes_summary; validation_summary; audit_metrics; rendered_previews; template_inheritance; change_records; merged uncertainty; SHA-256 artifacts; input_provenance; version_record/slide_diff/run_log; contract_coverage; run_meta.
Then bind every original `output_contract` field. `deck`/`presentation` bind to the real PPTX path unless the declared schema explicitly says `object`, in which case a deck summary is used. Unfillable fields remain null and force partial. `completed` additionally requires full PDF+PNG rendering, actual count/contract/evidence coverage, and no error-severity audit, source-token, blank/overlap/overflow, or notes-coverage failure. An editable deck with any residual limitation is partial; no editable deck is failed.
```

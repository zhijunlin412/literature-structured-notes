# Result contract (`/app/output/result.json`)

`result_finalize.py` assembles this file. It always preserves `case_id` and **every
field declared in the case's `output_contract`**; fields it cannot derive are set to
`null`, listed in `contract_coverage.missing`, and force `status` to at most `partial`.
Never hand-edit values to look complete.

## Status semantics

| status | When |
|---|---|
| `completed` | Deck built, plan validation clean, contract complete, actual page count compliant, full PDF+one-PNG-per-slide render, and no error-severity audit/source-token/geometry findings |
| `partial` | An editable deck exists but rendering is missing/failed/incomplete, contract fields are unresolved, or validation/audit/constraint issues remain — each is named in `status_reason` |
| `failed` | No editable deck could be produced |

## Top-level fields

| Field | Content |
|---|---|
| `schema_version` | `1.0` |
| `case_id` | Exact `case_id` from `case.json` (mismatch aborts with exit 1) |
| `status` / `status_reason` | See table above |
| `deliverables` | PPTX/PDF/PNG paths, evidence map, copied plan/validation/build/render/template reports, run log, version record, slide diff, and source/delivery snapshots (null when not produced) |
| `sources[]` | Per document: `doc_id`, `path`, `format`, `sha256`, `status`, `extractor_used` |
| `evidence_map[]` | Per slide: `slide_index`, `role`, `headline`, `evidence[]` (doc/section/page/figure/table/usage/quote/numeric_claims), `cited_figures[]`, `cited_tables[]` |
| `speaker_notes_summary[]` | Per slide: `has_notes`, `jaccard_with_slide`, `ngram4_overlap_with_slide` |
| `validation_summary` | `valid`, `error_count`, `warning_count`, `issues[]` from Stage 4 |
| `audit_metrics` | Static pptx checks (bounds, footer, aspect, `a:ea`, notes coverage, title drift, min font), `render_status`, sizes |
| `rendered_previews` | `render_status`, `pdf_path`, `slide_images[]`, `blank_slides[]`, `clipped_slides[]`, `pdf_page_count` |
| `template_inheritance` | `template_used`, `kind`, `layouts_used[]`, `theme_fonts`, `slide_size` |
| `change_records[]` | `kind`/`target`/`detail`/`reason` across build, audit, finalize |
| `uncertainty[]` | Every degradation with `code`, `severity`, `message`, optional `scope`/`slide_index` |
| `artifacts[]` | Every file under `/app/output` (except result.json): `path`, `bytes`, `sha256` |
| `input_provenance` | SHA-256 of `case.json`/`task.md` and the full inputs inventory |
| `contract_coverage` | `fields[]`, `present[]`, `missing[]` |
| `run_meta` | Skill name/version, python, build engine, renderer, timestamps |
| `version_record` / `slide_diff` / `run_log` | Real output paths for rollback lineage, per-final-slide source mapping with text/notes changes, and structured execution summary |

In adapt mode `evidence_map[]` follows `build_report.slide_map`: edited, inherited, and appended pages
carry their actual final index. Inherited pages are explicitly marked
`inherited_starting_deck_not_reverified`; their content is not silently attributed to the paper.

## `output_contract` binding

Shapes accepted (from `case.json`): plain dict, list of names, `{"fields": [...]}`,
`{"required": [...]}`, JSON-Schema-like (`properties`/`outputs`). Derived bindings:
`pptx`/`deck`/`presentation`-named fields → the real deck path when the file exists (or a deck
summary only when the declared type is `object`); `slides` → the
page-level outline; `evidence_map` → the evidence array; `deliverables`/`sources`/
`status`/`speaker_notes_summary` → the same-named sections above. Anything else stays
`null` and is reported, not faked.

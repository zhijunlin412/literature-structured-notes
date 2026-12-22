---
name: paper2ppt-evidence-skill
description: >-
  Create or surgically edit an editable academic PowerPoint from real research
  materials and an organizer PPTX/POTX template or starting deck. Use for paper-to-PPT,
  slide revision, figure/table insertion, speaker notes, template-preserving page
  edits, page-level evidence maps, version diff/rollback, and PDF/PNG render audit.
  Designed for Harbor (/skills/weekly-skill, /input, /app/work, /app/output).
  Do not trigger for manuscript writing or review without a slide-deck deliverable.
---

# Evidence-mapped academic slides

Create a speakable assertion–evidence deck while preserving the real master/layouts.
The model authors the science and narrative in `deck_plan.json`; scripts handle parsing,
grounding, OOXML construction, rendering, provenance, and contract coverage. Never invent
research content, tool state, previews, hashes, or benchmark results.

## Required rules

1. Read `/input/case.json`, `/input/task.md`, the actual source files, and the generated
   preflight/evidence/template artifacts. Filenames and domain labels are not evidence.
2. Use one concrete claim per slide, not section labels such as “Results”. Keep 3–5 short
   supporting bullets where useful; respect exact audience, language, time, and page count.
3. Every substantive planned slide needs a real `doc_id`, existing page, and verbatim `quote`.
   Figure/table IDs and their pages must match `paper_evidence.json`. A displayed image must
   be a canonical extracted `asset_path`, bound to an evidence `figure_id`; never substitute
   a generated chart for a source figure. Schematics are context, not quantitative results.
4. Measurement-like numbers visible in headlines, bullets, captions, and tables are checked
   against cited pages. Direct values must occur there. A calculated value needs:
   ```json
   "derived_claims": [{"text":"62%", "expression":"130 / 210 * 100",
                        "source_values":["130 ms","210 ms"]}]
   ```
   The expression may use numeric literals and `+ - * /`; source operands must occur on the
   cited pages and the arithmetic must reproduce the displayed rounding.
5. Write four speaker-note slots: `transition`, `talking_points`, `emphasis`, `qa_backup`.
   Notes must add spoken explanation, caveats, and Q&A value rather than repeat visible text.
6. Save early, keep at most two plan repair cycles and two build/render repair cycles. Missing
   software or source content yields an honest limitation, never a fabricated success.

## Plan semantics

- **Create mode** (`create_from_template` / `create_default`): `slides` is the complete final
  deck in order. Template sample slides are removed automatically; masters, layouts, themes,
  notes masters, and footers remain. Required arc: title → problem → method → results →
  conclusion (including limitations), shortened appropriately for very small decks.
- **Adapt mode** (`adapt_starting_deck`): `slides` is an edit/append operation list, not a full
  replacement manifest. `target_slide_index` is a unique, valid zero-based starting-slide index;
  `null` appends a new slide. Untargeted starting slides remain unchanged. Optional top-level
  `delete_slide_indices` removes only those explicit starting pages. Thus final count is
  `starting - deleted + appended`. Do not target a deleted page or reorder pages implicitly.
- Targeted edits may change title/body, add a canonical figure or native table, and replace notes.
  Footers, dates, slide numbers, masters, and unrelated shapes must remain untouched.

Read `references/deck_plan_schema.json` and `references/slide_grammar.md` before authoring.
Use `references/error_playbook.md` only when a corresponding failure occurs.

## Commands

Set an absolute skill path; do not assume the working directory:

```bash
if [ -d /skills/weekly-skill/scripts ]; then S=/skills/weekly-skill; else S="<LOCAL_SKILL_ROOT>"; fi
```

### 1. Preflight and early partial result

```bash
python3 "$S/scripts/env_probe.py" --input-dir /input --work-dir /app/work \
  --output-dir /app/output --out /app/work/preflight_report.json
```

Read the report. Lock `case_id`, constraints, input paths, mode, output-contract fields, and
available capabilities. A partial `/app/output/result.json` now exists.

### 2. Extract sources and inspect the real deck/template

```bash
python3 "$S/scripts/paper_extract.py" --preflight /app/work/preflight_report.json \
  --work-dir /app/work --out /app/work/paper_evidence.json --ocr-auto
python3 "$S/scripts/template_inspect.py" --preflight /app/work/preflight_report.json \
  --out /app/work/template_spec.json
python3 "$S/scripts/authoring_brief.py" --preflight /app/work/preflight_report.json \
  --paper-evidence /app/work/paper_evidence.json --template-spec /app/work/template_spec.json \
  --work-dir /app/work --out /app/work/authoring_brief.md
```

Read `authoring_brief.md`, then selectively read relevant `/app/work/pages/*_page_*.txt`.
Check extraction status and figure/table/asset inventories. Encrypted/scanned/missing sources
permit only verified content and an explicit limitation. OCR is capped to preserve the runtime
budget; later unverified pages must not be treated as read.

### 3. Author and validate the plan

Write `/app/work/deck_plan.json` following the schema and narrative grammar. Use layout indices
or names from `template_spec.json`; allocate `duration_sec` to the stated talk length in create mode.

```bash
python3 "$S/scripts/plan_validate.py" --plan /app/work/deck_plan.json \
  --template-spec /app/work/template_spec.json --paper-evidence /app/work/paper_evidence.json \
  --preflight /app/work/preflight_report.json --out /app/work/plan_validation.json --strict
```

Exit 0: build. Exit 2: repair only `issues[]` (for example `MISSING_QUOTE`,
`UNGROUNDED_VISIBLE_NUMBER`, `EVIDENCE_PAGE_MISMATCH`, `NONCANONICAL_ASSET`,
`ADAPT_TARGET_INVALID`, `NOTES_PARROTING`, `OVERFLOW`). Do not weaken the gate. After two cycles,
continue with residual limitations recorded rather than losing the editable deliverable.

### 4. Build the editable deck

```bash
python3 "$S/scripts/deck_build.py" --plan /app/work/deck_plan.json \
  --template-spec /app/work/template_spec.json --preflight /app/work/preflight_report.json \
  --work-dir /app/work --out /app/output/presentation.pptx \
  --report /app/work/build_report.json
```

Read `status`, `engine`, actual/expected slide counts, `constraint_check`, `slide_map`, warnings,
and version/diff paths. `--engine ooxml` is for deterministic testing; normal runs use automatic
selection with a stdlib OOXML fallback.

### 5. Render, audit, and visually inspect

```bash
python3 "$S/scripts/render_audit.py" --pptx /app/output/presentation.pptx \
  --plan /app/work/deck_plan.json --paper-evidence /app/work/paper_evidence.json \
  --preflight /app/work/preflight_report.json --build-report /app/work/build_report.json \
  --template-spec /app/work/template_spec.json --work-dir /app/work \
  --output-dir /app/output --out /app/work/render_audit.json
```

Check static geometry, inherited placeholders, footer collisions, image aspect, CJK fonts,
notes, source tokens, PDF/PNG page agreement, blank pages, overlap, and clipping. Actually open
representative rendered PNGs (title, figure, table, and edited pages). Fix real defects and rerun
build+audit within the repair budget. `partial_missing_renderer` means no preview was produced.

### 6. Finalize the original result contract

```bash
python3 "$S/scripts/result_finalize.py" --case /input/case.json --task /input/task.md \
  --preflight /app/work/preflight_report.json --plan /app/work/deck_plan.json \
  --validation /app/work/plan_validation.json --audit /app/work/render_audit.json \
  --build-report /app/work/build_report.json --output-dir /app/output \
  --out /app/output/result.json
```

Verify `case_id`, every original `output_contract` field, honest `status`/`status_reason`, sources,
uncertainty, final-page evidence coverage, artifact hashes, and copied audit files. `completed`
requires a built deck, complete contract, full PDF+PNG render, and no final evidence/geometry/
constraint gate failure. An editable deck with missing/failed rendering or residual issues is
`partial`; no editable deck is `failed`.

## Deliverables

- `/app/output/presentation.pptx` and real `preview/presentation.pdf`, `preview/slide_*.png` when available.
- `evidence_map.json`, `result.json`, `run_log.json`, `slide_diff.json`, `version_record.json`.
- `audit/` copies of plan, validation, build, render, and template reports.
- `versions/v00_source.pptx` when a source deck/template exists, plus `v01_delivery.pptx` for rollback.

## Self-check

```bash
python3 "$S/tests/selftest.py" --root /tmp/paper2ppt-selftest
python3 "$S/tests/regression.py" --root /tmp/paper2ppt-regression
```

Both suites use synthetic fixtures only; they are not organizer answers or benchmark results.

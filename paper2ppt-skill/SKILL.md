---
name: paper-to-academic-ppt
description: >-
  Convert a research paper (PDF/text materials) into an editable, template-faithful,
  evidence-traceable academic PowerPoint deck: assertion-evidence storyline, real cropped
  paper figures, page-level evidence map, non-duplicative 4-slot speaker notes, and
  LibreOffice PDF/PNG render verification. Covers create-from-template and
  adapt-starting-deck modes. Built for the Harbor runtime (/skills/weekly-skill,
  /input/case.json, /app/work, /app/output) within the 64-request / 900s budget;
  every script degrades honestly (stdlib core, optional deps probed) and never
  fabricates content, hashes, or render results.
---

# Paper to Academic PPT

Turn a real paper into a **speakable, editable, auditable** slide deck: one claim per
slide, every claim pinned to a paper page/figure/table, template masters and footers
preserved, rendered previews actually inspected. Six machine gates do the mechanical
checking so the model budget is spent on the storyline.

## Non-negotiable rules

1. **Read real files, never fabricate.** Always read `/input/case.json`, `/input/task.md`,
   `paper_evidence.json`, and `template_spec.json` before designing slides. Never invent
   figure numbers, values, units, authors, or quotes. Never infer science from filenames
   or domain labels.
2. **Assertion–evidence, not paragraph chunks.** Headlines are concrete declarative
   claims (≤ ~14 words), never section labels ("Introduction", "Method", "结果").
   Bullets are short speakable phrases, not copied sentences.
3. **Schematic ≠ data.** A `schematic_diagram` figure (framework/pipeline/overview) is
   cited with `usage: "context_diagram"`, never as `quantitative_result`. Prior-work
   numbers are never attributed to the paper's own method.
4. **Exact provenance.** Every content slide cites verified `doc_id`, `section`, `page`,
   canonical `fig:N` / `table:N`, and numeric claims with exact values and units that
   appear on the cited page. `plan_validate.py` machine-checks each one against the
   extracted page text.
5. **Honest degradation.** Missing renderer, OCR, fonts, or unreadable/encrypted inputs
   are recorded in `uncertainty` with an honest `status` (`completed`/`partial`/`failed`).
   Never claim a render, OCR result, or compatibility that was not actually produced.
6. **Budget discipline.** Budget is 64 requests / 900 s. Stage 1 already writes a valid
   partial `result.json`; keep repair loops ≤ 2 cycles; finalize early rather than
   perfectly.

## Skill layout

```bash
if [ -d "/skills/weekly-skill/scripts" ]; then SKILL_DIR="/skills/weekly-skill";
else SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." && pwd)"; fi
```

- `scripts/env_probe.py` — Stage 1: environment, inputs, output_contract, early partial result.
- `scripts/paper_extract.py` — Stage 2a: paper → sections, page texts, figure/table
  captions with canonical IDs, numeric claims, real figure crops (≥200 dpi), OCR fallback.
- `scripts/template_inspect.py` — Stage 2b: template/starting-deck masters, layouts,
  placeholders, theme fonts, footer keep-out zones, existing slides (stdlib OOXML reader).
- `scripts/plan_validate.py` — Stage 4: 16-check pre-render machine gate.
- `scripts/deck_build.py` — Stage 5: python-pptx engine with automatic ooxml-stdlib
  fallback; preserves template masters/layouts/theme/footers; aspect-safe figures;
  native tables; CJK `a:ea` fonts; in-place adapt mode. On the built-in default
  template it renders a single-accent academic design system (cover band, title tab,
  numbered conclusions, styled tables, figure cards, page numbers — see
  `references/slide_grammar.md` §1b).
- `scripts/render_audit.py` — Stage 6: 12-point static audit + soffice PDF render +
  PNG rasterization + PDF geometry checks.
- `scripts/result_finalize.py` — Stage 7: contract-preserving `result.json` assembly.
- `references/` — plan schema, slide grammar, result contract, error playbook, rubric map.
- `examples/` — one labeled synthetic walkthrough (not a formal case result).
- `tests/selftest.py` — synthetic end-to-end self-check; never contains case answers.

## Execution protocol

### Stage 1 — Preflight & contract lock (1 turn)

```bash
python3 "$SKILL_DIR/scripts/env_probe.py" \
  --input-dir /input --work-dir /app/work --output-dir /app/output \
  --out /app/work/preflight_report.json
```

Read `preflight_report.json` directly. Lock in: `case.case_id`,
`case.output_contract_meta.fields`, `case.constraints` (audience, duration_minutes,
min/max slides, language, output_format, mode), `case.paper_pdf`,
`case.template_pptx` / `case.starting_deck`, and capability gaps
(`capabilities.python.fitz`, `capabilities.binaries.soffice`, …). An early partial
`/app/output/result.json` now exists; every later stage only improves it. If
`environment/resources.yaml` exists it is summarized under `resources_yaml`.

### Stage 2 — Dual extraction (1–2 turns)

```bash
python3 "$SKILL_DIR/scripts/paper_extract.py" \
  --preflight /app/work/preflight_report.json \
  --work-dir /app/work --out /app/work/paper_evidence.json --ocr-auto
python3 "$SKILL_DIR/scripts/template_inspect.py" \
  --preflight /app/work/preflight_report.json --out /app/work/template_spec.json
```

Read both outputs directly:

- Verify each document `status` (`ok`/`partial`/`encrypted`/`scanned`/`error`). Encrypted
  or OCR-less scanned sources: only use verified text; follow
  `references/error_playbook.md` and record the limitation.
- Inventory every figure's canonical `figure_id`, `kind`
  (`experimental_data`/`schematic_diagram`/`unknown`), `page`, caption, and real cropped
  `asset_path`; every `table_id` with page; `numeric_claims` with exact text/unit/page.
- Note template `layouts[]` (name/index/placeholders/`estimated_max_chars`),
  `recommendations`, `footer_keepout_zones`, `theme` fonts, and `existing_slides`
  (adapt mode). A missing template is not an error: the builder generates a clean
  default 16:9 template and records the fallback.

### Stage 3 — Author `deck_plan.json` (1–2 turns, the creative step)

Read `references/slide_grammar.md` and `references/deck_plan_schema.json`, then write
`/app/work/deck_plan.json`. Hard requirements (machine-checked in Stage 4):

- Slide count within `[min_slides, max_slides]` (exact if `slide_count`); standard decks
  cover `title → problem → method → results → conclusion` in order; fit
  `Σ duration_sec` within ±20% of `duration_minutes × 60`.
- Every non-title slide carries ≥ 1 `evidence` item with `doc_id`, `section`, `page`,
  optional `figure_id`/`table_id` (must exist in `paper_evidence.json`), `usage`, a
  verbatim `quote`, and `numeric_claims` whose `text` literally occurs on the cited page.
- Figures displayed on slides come only from real extracted `asset_path` files, with
  their true number and short caption; kind respected (`schematic` → `context_diagram`).
- Bullets ≤ 5 (7 hard max); estimated overflow is flagged, not silently shrunk away.
- `notes` has 4 slots (`transition`, `talking_points`, `emphasis`, `qa_backup`) written
  as spoken guidance that does **not** parrot the slide text
  (Jaccard ≤ 0.55, 4-gram ≤ 0.40 — measured).
- Adapt mode (`adapt_starting_deck`): reference existing slides with
  `target_slide_index` for in-place text edits; never touch footer/slide-number/date
  metadata; new slides are appended.

### Stage 4 — Pre-render gate (≤ 2 repair cycles)

```bash
python3 "$SKILL_DIR/scripts/plan_validate.py" \
  --plan /app/work/deck_plan.json \
  --template-spec /app/work/template_spec.json \
  --paper-evidence /app/work/paper_evidence.json \
  --preflight /app/work/preflight_report.json \
  --out /app/work/plan_validation.json --strict
```

Exit 0 → build. Exit 2 → read `issues[]` and repair exactly what is flagged
(`GENERIC_HEADLINE`, `MISSING_EVIDENCE`, `HALLUCINATED_REF`, `UNGROUNDED_NUMBER`,
`SCHEMATIC_AS_DATA`, `NOTES_PARROTING`, `OVERFLOW`, `SLIDE_COUNT_OUT_OF_RANGE`, …).
After 2 cycles, proceed with residual issues recorded in `uncertainty` — a complete
deck with honest notes beats an empty output.

### Stage 5 — Build the deck (1 turn)

```bash
python3 "$SKILL_DIR/scripts/deck_build.py" \
  --plan /app/work/deck_plan.json \
  --template-spec /app/work/template_spec.json \
  --preflight /app/work/preflight_report.json \
  --work-dir /app/work \
  --out /app/output/presentation.pptx --report /app/work/build_report.json
```

Check `build_report.json`: `status`, `engine`, `slide_count`, `layouts_used`,
`font_audit`, `warnings`. A `python-pptx` failure is automatically retried with the
stdlib engine (`change_records[].kind == "engine_fallback"`); both preserve masters,
layouts, theme, and footers.

### Stage 6 — Audit, render, look (1–2 turns)

```bash
python3 "$SKILL_DIR/scripts/render_audit.py" \
  --pptx /app/output/presentation.pptx \
  --plan /app/work/deck_plan.json \
  --paper-evidence /app/work/paper_evidence.json \
  --preflight /app/work/preflight_report.json \
  --build-report /app/work/build_report.json \
  --work-dir /app/work --output-dir /app/output --out /app/work/render_audit.json
```

- Read `render_audit.json`: static checks (bounds, footer collisions, aspect
  distortion, unused placeholders, `a:ea`, notes coverage, title drift, min font) and
  `render.render_status`. `rendered_pdf_and_png` is the goal; `partial_missing_renderer`
  is an honest partial state, never patched over with fake previews.
- **Actually open the rendered PNGs** under `/app/output/preview/` (at least title,
  figure, and table slides). Look for clipping, overlap, garbled glyphs, wrong figure,
  unreadable caption. Fix the plan and rerun Stages 5–6 if needed and budget allows.

### Stage 7 — Finalize the contract (1 turn)

```bash
python3 "$SKILL_DIR/scripts/result_finalize.py" \
  --case /input/case.json --task /input/task.md \
  --preflight /app/work/preflight_report.json \
  --plan /app/work/deck_plan.json \
  --validation /app/work/plan_validation.json \
  --audit /app/work/render_audit.json \
  --build-report /app/work/build_report.json \
  --output-dir /app/output --out /app/output/result.json
```

Verify `result.json`: `case_id` matches, every original `output_contract` field is
present (`contract_coverage.missing == []` is the goal), `status` is honest,
`evidence_map` covers all slides, `uncertainty` lists every limitation, and
`artifacts` carries real SHA-256 hashes of everything under `/app/output`.

## Failure triage

| Signal | Action |
|---|---|
| `HALLUCINATED_REF` / `UNGROUNDED_NUMBER` | Fix the evidence to the real ID/page text — never weaken the check. |
| `NOTES_PARROTING` | Rewrite notes as spoken guidance (transition/emphasis/Q&A), not slide text. |
| `OVERFLOW` | Condense bullets or move detail into `qa_backup`; builder's font ladder is the last resort, not the plan. |
| `FIGURE_ASSET_MISSING` | Keep the caption-level citation (`asset unavailable`), record `uncertainty`; never draw a replacement "result" figure. |
| Encrypted/scanned PDF | Use verified text only; honest partial deck; see `references/error_playbook.md`. |
| `partial_missing_renderer` | Keep the editable deck + static audits; status `partial`; do not fabricate PDF/PNG. |
| Damaged template | Record the open error; builder falls back to the default template and logs `template_fallback`. |
| Contract field unfillable | Leave `null`, listed in `contract_coverage.missing`, status ≤ `partial`. Never invent a value. |

## Output checklist (`/app/output/`)

- `presentation.pptx` — exact page count, real template layouts, editable native text,
  aspect-preserved figures, native tables, separated notes.
- `preview/presentation.pdf` + `preview/slide_*.png` — when a renderer exists.
- `evidence_map.json`, `result.json` — page-level provenance, contract coverage,
  honest status, sources with SHA-256, change records, uncertainty.

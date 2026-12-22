# Rubric map — what each machine gate covers

The challenge scores six rubric families (storyline, page structure, figure/table
evidence, notes logic, template compliance, export rendering) across 16 concrete
checks. This map shows where each is handled in the pipeline, so a reviewer can audit
coverage without reading source.

| # | Rubric point | Where it is enforced |
|---|---|---|
| 1 | Assertion–evidence storyline, not paragraph chunks | `slide_grammar.md` §1–2; `GENERIC_HEADLINE` gate |
| 2 | Exact audience / duration / slide count | Stage 1 constraints lock; `SLIDE_COUNT_OUT_OF_RANGE`, `DURATION_BUDGET_MISMATCH` |
| 3 | Prior work vs. own contribution; schematic vs. data | `usage` taxonomy; `SCHEMATIC_AS_DATA` gate; notes rules |
| 4 | Real paper figures, no fake placeholder art | Stage 2 spatial asset association/crops ≥ 200 dpi; `ASSET_MISSING`, `NONCANONICAL_ASSET`, `FIGURE_EVIDENCE_MISMATCH` |
| 5 | Real SlideMaster/SlideLayout inheritance; exact final pages | Builder removes only template sample pages; actual visible-count/constraint gate; `template_inheritance` |
| 6 | No unused empty placeholders | Slides create only filled placeholders; audit `unused_placeholders` |
| 7 | Master decoration / footer keep-out respected | `footer_keepout_zones`; builder clamps; audit `footer_collisions` |
| 8 | Zero rendered text overlap | Audit `text_overlaps_estimated` + PDF `pdf_text_overlaps` (fitz) |
| 9 | Zero boundary overflow; non-blank renders | Audit `out_of_bounds` / `negative_coords`; PDF `pdf_boundary_overflows`; `blank_slides` |
| 10 | CJK runs carry explicit `a:ea` fonts | Builder sets `a:ea`; audit `ea_font_ok` |
| 11 | Figures keep aspect ratio | Builder fits within box (`noChangeAspect`); audit `aspect_distortions` |
| 12 | Numbers, units, figure numbers match the paper | `UNGROUNDED_NUMBER`, `UNGROUNDED_VISIBLE_NUMBER`, checked `derived_claims`, `EVIDENCE_PAGE_MISMATCH`; render-stage `source_token_check` |
| 13 | Consistent title position, captions, page refs | Audit `title_vertical_drift_in`; caption text boxes carry true refs |
| 14 | Complementary, non-duplicative speaker notes | 4-slot notes; `NOTES_MISSING` / `NOTES_PARROTING`; `speaker_notes_summary` metrics |
| 15 | result.json: case_id, contract fields, evidence mapping, fidelity/version report | Stage 7 `result_finalize.py`; final-index `slide_map`; `contract_coverage`, `slide_diff.json`, `version_record.json`, `run_log.json` |
| 16 | Honest partials: missing figures/renderer recorded, status degraded | Whole-chain `uncertainty[]`; status semantics in `result_contract.md` |

Rubric families ↔ stages: storyline & page structure are decided in Stage 3 and gated in
Stage 4; figure/table evidence is extracted in Stage 2 and verified in Stages 4/6;
notes logic is authored in Stage 3 and measured in Stages 4/7; template compliance and
export rendering are built in Stage 5 and audited in Stage 6. Checks 8–9 additionally
depend on the runtime renderer (soffice + fitz/pdftoppm) and degrade honestly when it
is absent (check 16).

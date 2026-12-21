# paper-to-academic-ppt

A Skill that turns a research paper (PDF / text materials) into an **editable,
template-faithful, evidence-traceable academic PowerPoint deck** — built for the
Harbor-style skill runtime (`/skills/weekly-skill`, `/input/case.json`,
`/app/work`, `/app/output`) with a 64-request / 900-second agent budget.

## What it guarantees

- **Assertion–evidence storyline** — one claim per slide; section labels never pass
  as headlines; standard role arc (title → problem → method → results → conclusion).
- **Real evidence only** — every figure shown is the paper's own bitmap, cropped from
  the real PDF at ≥ 200 dpi with its true number and caption; every number on a slide
  must literally occur on the cited page; schematics are never cited as data.
- **Template fidelity** — decks are built *inside* the organizer's `.pptx` package
  (masters, layouts, theme fonts, footers preserved); footer keep-out zones are
  machine-audited; adapt mode edits existing slides in place.
- **Editable output** — native text, native tables, real speaker notes (4-slot:
  transition / talking points / emphasis / Q&A backup, machine-checked to not parrot
  the slide).
- **Verified rendering** — LibreOffice PDF + PNG previews, boundary/overlap/blank
  checks with fitz/pdftoppm; a missing renderer degrades to an honest `partial`,
  never to a fake preview.
- **Honest contracts** — `result.json` preserves `case_id` and every original
  `output_contract` field; unfillable fields are `null` and reported, never invented.

## Pipeline (7 stages, 6 machine gates)

| Stage | Script | Gate |
|---|---|---|
| 1 Preflight | `scripts/env_probe.py` | capability probe, contract lock, **early partial result.json** |
| 2a Extraction | `scripts/paper_extract.py` | fitz→pdfplumber→pypdf→pdftotext→stdlib cascade, figure crops, OCR fallback |
| 2b Template | `scripts/template_inspect.py` | stdlib OOXML reader: layouts, placeholders, theme, keep-outs |
| 3 Plan | *(agent authors `deck_plan.json`)* | creative step — the model budget goes here |
| 4 Validate | `scripts/plan_validate.py` | 16 checks: evidence, numbers, quotes, roles, density, notes parroting |
| 5 Build | `scripts/deck_build.py` | python-pptx engine, automatic ooxml-stdlib fallback |
| 6 Audit | `scripts/render_audit.py` | 12 static checks + soffice render + PDF geometry |
| 7 Finalize | `scripts/result_finalize.py` | contract coverage, status semantics, SHA-256 artifacts |

## Layout

```
SKILL.md                  entry point read by the runtime agent
INTERFACES.md             module interface contracts (design doc)
scripts/                  8 runnable stages + shared helpers (pure stdlib core)
references/               plan schema, slide grammar, result contract,
                          error playbook, rubric map
examples/                 one labeled synthetic walkthrough (not case answers)
tests/selftest.py         synthetic end-to-end self-check (29 assertions)
SUBMISSION.md             challenge write-up (好任务 / 好作品 / 好效果)
GITHUB_URL.txt            public mirror of this package
```

## Quick check

```bash
python3 tests/selftest.py          # generates a synthetic paper+case, runs all stages
```

Expected: `SELFTEST: ALL PASS`. With no LibreOffice installed the render stage
honestly reports `partial_missing_renderer`; with soffice present it also verifies
PDF/PNG previews.

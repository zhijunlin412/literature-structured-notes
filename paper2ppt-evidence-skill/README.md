# Evidence-mapped academic slides

An Agent Skill for creating or surgically editing academic PowerPoint decks from real research
materials and organizer PPTX/POTX templates or starting decks. The model owns the scientific
storyline; deterministic scripts own extraction, evidence checks, OOXML editing, rendering,
version lineage, and result-contract assembly.

## Capabilities

- Assertion–evidence page planning with audience, language, duration, and exact slide-count gates.
- Page-anchored source extraction, canonical figure/table inventories, selective per-page text files,
  spatial figure association, and bounded OCR for scanned PDFs.
- Direct visible-number grounding plus checked arithmetic provenance for derived measurements.
- Template sample-page removal without changing masters/layouts/themes; `.potx` normalized to PPTX.
- Surgical starting-deck edits, explicit deletion, append operations, canonical figure insertion,
  native tables, four-slot notes, and CJK font preservation.
- Actual final-slide mapping, source/delivery snapshots, per-slide text/notes diff, and rollback record.
- Static inherited-placeholder geometry checks and honest LibreOffice PDF/PNG audit.
- `result.json` mirrors the original `output_contract`; partial and failed states identify their limits.

The core runs on Python 3.8+ standard-library modules. PyMuPDF, pdfplumber, pypdf, Pillow,
python-pptx, Poppler, Tesseract, and LibreOffice are optional capabilities probed at runtime.
No dependency is silently assumed and no preview is fabricated when a renderer is absent.

## Use

Read [SKILL.md](SKILL.md) for the exact seven-stage runtime protocol. The pipeline is:

1. `env_probe.py` — inputs, constraints, capabilities, early partial result.
2. `paper_extract.py` and `template_inspect.py` — real source and OOXML evidence.
3. `authoring_brief.py` — bounded authoring brief plus full per-page text files.
4. Agent authors `deck_plan.json`; `plan_validate.py` checks it.
5. `deck_build.py` — automatic python-pptx/stdlib OOXML engine with final slide mapping and versions.
6. `render_audit.py` — static and actual export inspection.
7. `result_finalize.py` — contract coverage, copied audit records, status, and artifact hashes.

### Adapt-mode plan contract

`slides` contains edit/append operations. A unique zero-based `target_slide_index` edits an existing
page; `null` appends. Untargeted pages stay unchanged. Optional top-level `delete_slide_indices`
deletes only listed source pages. Final count = starting pages − deleted pages + appended pages.
This is deliberately different from create mode, where `slides` is the complete final deck.

## Reproducible synthetic checks

```bash
python3 tests/selftest.py --root /tmp/paper2ppt-selftest
python3 tests/regression.py --root /tmp/paper2ppt-regression
```

The end-to-end suite has 29 checks; the regression suite has 35 checks covering populated templates,
exact-count precedence, edit/delete/append mapping, canonical figure insertion, notes, CJK fonts,
diff/rollback, invalid targets, unsupported visible numbers, result finalization, and POTX output.
Fixtures are synthetic and are not organizer cases, whiteboards, or precomputed answers.

See `SUBMISSION.md` for the challenge-facing method and verified-scope statement, and
`references/result_contract.md` for status semantics.

# Minimal example — one synthetic input, one full run

> **Illustrative example only.** The "paper", "template", and outputs below are small
> synthetic fixtures generated for documentation. They are **not** formal test cases,
> **not** run on organizer materials, and **not** precomputed answers. The evaluation
> runtime provides the real paper and template.

## Input (synthetic)

`examples/sample_case.json` — a `case.json` in one of the accepted shapes:

- a paper PDF and a template `.pptx` in the input directory,
- constraints: 5-minute group-meeting talk, 4–6 slides, English,
- an `output_contract` declaring nine required result fields.

## Invocation (exactly what the skill does at runtime)

```bash
SKILL_DIR=/skills/weekly-skill   # or the local skill root
python3 "$SKILL_DIR/scripts/env_probe.py" --input-dir /input \
  --work-dir /app/work --output-dir /app/output --out /app/work/preflight_report.json
python3 "$SKILL_DIR/scripts/paper_extract.py" --preflight /app/work/preflight_report.json \
  --work-dir /app/work --out /app/work/paper_evidence.json --ocr-auto
python3 "$SKILL_DIR/scripts/template_inspect.py" --preflight /app/work/preflight_report.json \
  --out /app/work/template_spec.json
python3 "$SKILL_DIR/scripts/authoring_brief.py" --preflight /app/work/preflight_report.json \
  --paper-evidence /app/work/paper_evidence.json --template-spec /app/work/template_spec.json \
  --work-dir /app/work --out /app/work/authoring_brief.md
# -> read the brief and selected /app/work/pages/*_page_*.txt, then author deck_plan.json
python3 "$SKILL_DIR/scripts/plan_validate.py" --plan /app/work/deck_plan.json \
  --template-spec /app/work/template_spec.json \
  --paper-evidence /app/work/paper_evidence.json \
  --preflight /app/work/preflight_report.json --out /app/work/plan_validation.json --strict
python3 "$SKILL_DIR/scripts/deck_build.py" --plan /app/work/deck_plan.json \
  --template-spec /app/work/template_spec.json --preflight /app/work/preflight_report.json \
  --work-dir /app/work --out /app/output/presentation.pptx --report /app/work/build_report.json
python3 "$SKILL_DIR/scripts/render_audit.py" --pptx /app/output/presentation.pptx \
  --plan /app/work/deck_plan.json --paper-evidence /app/work/paper_evidence.json \
  --preflight /app/work/preflight_report.json --build-report /app/work/build_report.json \
  --template-spec /app/work/template_spec.json --work-dir /app/work \
  --output-dir /app/output --out /app/work/render_audit.json
python3 "$SKILL_DIR/scripts/result_finalize.py" --case /input/case.json --task /input/task.md \
  --preflight /app/work/preflight_report.json --plan /app/work/deck_plan.json \
  --validation /app/work/plan_validation.json --audit /app/work/render_audit.json \
  --build-report /app/work/build_report.json --paper-evidence /app/work/paper_evidence.json \
  --template-spec /app/work/template_spec.json --output-dir /app/output --out /app/output/result.json
```

## Illustrative output

`examples/sample_result.json` shows the shape of a finished `result.json` from such a
synthetic run: contract fields all present, per-slide evidence map with verbatim
anchors, notes-separation metrics, audit metrics, honest `partial` status (this run
had no LibreOffice renderer), and SHA-256 artifact hashes. Current runs additionally
copy audit reports into `/app/output/audit/` and write `run_log.json`, `slide_diff.json`,
`version_record.json`, and source/delivery snapshots.

The same synthetic flow runs as an automated check in `tests/selftest.py`
(`python3 tests/selftest.py`), with 29 end-to-end checks. `tests/regression.py` adds
35 checks for populated templates, adapt-mode edit/delete/append, versioning, invalid
targets, visible-number grounding, and POTX normalization.

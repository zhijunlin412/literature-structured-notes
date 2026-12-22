# Error playbook — detection, recovery, uncertainty codes

Deterministic handling for the failure modes of paper-to-PPT conversion. Every entry
ends in a written `uncertainty` record and an honest status; none ends in a fabricated
artifact.

## 1. Encrypted / password-protected PDF

- **Detect**: `/Encrypt` marker in header/trailer; library-level `is_encrypted`.
- **Recover**: `status: "encrypted"` in `paper_evidence.json`; look for parallel
  materials (`.tex`/`.md`/`.txt`/`.csv`) in the inputs. If none, deliver a partial
  deck/report stating the source is encrypted and unverifiable. Never invent content
  from the filename.
- **Codes**: `ENCRYPTED_PDF`.

## 2. Scanned / image-only PDF

- **Detect**: mean extracted chars/page < 80 with page_count > 0, not encrypted.
- **Recover**: with `--ocr-auto` and tesseract + a page renderer, OCR up to the first 12
  pages (45 s/page cap) and mark `extractor_used: "ocr"`; `OCR_PAGE_LIMIT` discloses any
  unprocessed later pages. Otherwise `SCANNED_PDF_OCR_UNAVAILABLE`, keep page-level
  figure crops if possible, and treat all text-dependent claims as unverified.
- **Codes**: `SCANNED_PDF_OCR_UNAVAILABLE`, `OCR_EXTRACTED_TEXT` (info), `OCR_PAGE_LIMIT`.

## 3. Image-only or garbled formulas

- **Detect**: replacement chars (`\ufffd`), `(cid:…)` glyphs, or raster-only equation
  regions near "Eq." markers.
- **Recover**: crop the equation region as an image if extraction allows; otherwise
  describe the equation's role qualitatively in words without guessing symbols.
- **Codes**: `IMAGE_ONLY_FORMULA`.

## 4. Figure asset could not be extracted

- **Detect**: no usable embedded bitmap and no renderer for region crops; or the crop
  came out degenerate (< 40 px).
- **Recover**: keep the citation at caption level — "Figure N (asset unavailable),
  source p. X" — as a text callout on the slide. Never synthesize a replacement chart
  from table values and present it as the paper's figure.
- **Codes**: `FIGURE_ASSET_UNEXTRACTED`, `FIGURE_ASSET_MISSING`.

## 5. Missing template fonts / `fc-list`

- **Detect**: `fc-list` absent, or theme fonts not in the enumerated families.
- **Recover**: preserve the template's font names untouched (PowerPoint resolves them
  on the user's machine); record the unverified fonts in `font_audit`; expect
  LibreOffice-side metric substitution (Calibri→Carlito, SimSun→Noto Sans CJK SC) in
  rendered previews and check PNGs for wrap overflow.
- **Codes**: `FC_LIST_UNAVAILABLE` (info), font notes in `build_report.font_audit`.

## 6. Sparse template / insufficient placeholders

- **Detect**: `template_spec.insufficient_placeholders` (no layout exposes title/body).
- **Recover**: build on the `Blank` layout with safe default geometry strictly inside
  the content area and above the footer band; record the layout fallback. If the
  template is unreadable, the builder generates a default 16:9 template and logs
  `template_fallback` — the deck remains editable and honest.
- **Codes**: `TEMPLATE_UNREADABLE`, `TEMPLATE_ABSENT` (info), `template_fallback` change record.

## 7. Slide-count / duration / density conflicts

- **Detect**: `SLIDE_COUNT_OUT_OF_RANGE`, `DURATION_BUDGET_MISMATCH`, `OVERFLOW`,
  `BULLET_DENSITY` from Stage 4.
- **Recover** (≤ 2 repair cycles): merge low-priority slides; move secondary content to
  `qa_backup`; condense bullets; re-split dense slides when count allows. If the
  organizer's exact slide count cannot carry the required arc, say so in `uncertainty`
  instead of silently dropping or adding slides.

## 8. Missing `soffice` / rasterizer / `python-pptx`

- **Detect**: capability probe shows no renderer, or conversion fails.
- **Recover**: static audits still run in full; no fake PDF/PNG is ever produced;
  `render_status: "partial_missing_renderer"` (or `"failed"`), status ≤ `partial`.
  Without `python-pptx`, the stdlib OOXML engine builds the deck; an engine exception
  triggers one automatic fallback recorded as `engine_fallback`.
- **Codes**: `MISSING_RENDERER`, `engine_fallback` change record.

## 9. Missing / invalid `case.json` or budget exhaustion

- **Detect**: Stage 1 cannot parse `case.json`; or time/request pressure mid-run.
- **Recover**: Stage 1 already wrote a valid partial `result.json` (case_id, contract
  fields, sources). Finalize whatever exists with `result_finalize.py` rather than
  leaving the output directory half-written; partial beats empty.
- **Codes**: `CASE_MISSING`, `CASE_INVALID`.

## 10. Contract field cannot be derived

- **Recover**: bind it to `null`, list it in `contract_coverage.missing`, record an
  uncertainty note, force status ≤ `partial`. A missing value is information; a faked
  value is fraud.

## 11. Adapt target conflict, visible-number failure, or render/audit finding

- **Adapt indices**: `ADAPT_TARGET_INVALID`, `ADAPT_TARGET_DUPLICATE`, and
  `ADAPT_TARGET_DELETED` require changing the operation list; no engine may silently
  convert an invalid edit into an append or omission. Keep untouched pages out of the
  operation list and use only explicit `delete_slide_indices` for deletion.
- **Visible numbers**: `UNGROUNDED_VISIBLE_NUMBER` means the displayed value is absent
  from cited pages. Correct the value/citation, or add a valid `derived_claims` record
  whose source operands occur on those pages and whose arithmetic reproduces the shown
  rounding. Never move an unsupported visible number into notes to conceal it.
- **Audit/final gate**: error-severity geometry/source-token findings, blank renders,
  PDF overlap/overflow, count mismatch, or incomplete notes force partial until repaired.
  Use `slide_diff.json` to localize edits and `versions/v00_source.pptx` for rollback.


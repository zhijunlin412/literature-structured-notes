# Slide Grammar — authoring rules for `deck_plan.json`

These are the rules `plan_validate.py` enforces mechanically, plus the craft rules the
checks cannot see. Read before writing `/app/work/deck_plan.json`.

## 1. Storyline (rewrite, do not partition)

A talk is a re-organization of the paper around its contribution, not the section list
compressed. Standard arc for a full deck (max_slides > 5):

1. **title** — paper + the one-sentence claim you will defend.
2. **problem** — the gap, in the audience's terms; why existing answers fall short.
3. **method** — the core idea and why it is the right idea; schematic figures live here.
4. **results** — the decisive quantitative evidence; data figures and sliced tables.
5. **conclusion / limitations** — what is now true, and what the paper itself does not claim.

Short decks (≤ 5 slides) still need `title` + at least two substantive roles. Adapt-mode
decks keep the existing arc and edit surgically.

**Structural roles** (no paper evidence required): `toc` (only for decks > 8 slides),
`section` (divider with large numeral, for decks > 10 slides), `closing`/`thanks`
(final slide), `references`. Every deck should end with `conclusion` or `closing`.

## 1b. Design system (what the builder renders)

**Layout-first grid.** Before any content is placed, each slide is partitioned into
aligned regions on a shared grid: 0.55 in side margins; a header zone (title tab +
rule); a content zone from rule-bottom + 0.16 in down to the footer strip; a
page-number strip at the right margin. Content archetypes pick regions from the grid,
never ad-hoc coordinates:

- `full` — single text region (text-only slides);
- `left` | `right` — two columns with a 0.45 in gutter (text + figure; the figure is
  top-aligned with the bullets, its caption grid-aligned under the image);
- `text_top` + `table_bot` — 40/60 split with a fixed gap (text + table);
- `left_top` + `left_bot` | `right` — text + table stacked left, figure right.

**Type scale** (fixed, not per-slide improvisation): cover headline 30/26/22 pt by
length; tab title 19 pt (17 pt two-line); body 16 pt with dense fallback 14/12/11 pt
driven by the *region's* character budget, never by silent shrink; table cells 12 pt;
captions and table notes 11 pt; page numbers 10.5 pt. Bullet paragraphs carry 6 pt
space-after; text boxes carry `normAutofit` as a last-resort safety.

- **Cover/closing**: full-width accent band, kicker (paper citation), white bold
  assertion headline, thin accent rule, audience · duration line.
- **Content slides**: accent title tab (rounded, auto-sized; two-line at 17 pt for
  long headlines) + thin tint rule + gray page number `n / N`.
- **Body**: accent bullet markers; level-2 dashes; conclusions and TOCs render as
  numbered items (`01`–`NN`) with accent numerals.
- **Tables**: accent header row with white bold text, alternating tint bands,
  highlight row in stronger tint, thin tint borders. Always mark the excerpt source
  in `note`.
- **Figures**: white card with light border behind the image; `paper_ref` in accent
  bold above a gray caption line, aligned to the figure region.
- **Palette**: single accent taken from the template theme's `accent1` (default
  institutional blue `#1F4E79`), tints derived by blending; dark `#1A1A1A` body text,
  `#595959` captions. Full slide furniture (band/tab/dividers/grid) applies only when
  the builder generated the default template; on an organizer template the master
  look is preserved and only content-level styling (tables, captions, bullets,
  numbering, explicit sibling-safe text boxes) applies.

## 2. One slide, one claim

- `headline` states the slide's claim as a sentence with content: "Block pruning matches
  dense accuracy at 62% of its latency" — not "Results". Generic labels are rejected.
- Bullets support the claim: 3–5 short phrases (7 hard max), each ≤ ~25 words / ~60 CJK
  chars. Move derivations, full tables, and secondary ablations into `notes.qa_backup`.
- Density is checked against the capacity of the grid region the slide's archetype
  assigns (two-column slides halve the text budget); the builder's font ladder
  (16 → 14 → 12 → 11 pt floor) is a safety net, not a layout strategy.

## 3. Pacing

| Talk length | 5 min | 8–10 min | 15 min | 25–30 min |
|---|---|---|---|---|
| Slides | 4–6 | 6–10 | 10–14 | 18–28 |
| Sec/slide | 45–70 | 60–90 | 60–100 | 70–110 |

`Σ duration_sec` must land within ±20% of `duration_minutes × 60`.

## 4. Evidence rules (machine-checked)

- Every substantive slide: ≥ 1 `evidence` entry with an existing `doc_id`/page and a verbatim
  `quote`. `figure_id`/`table_id` must exist in `paper_evidence.json` on the cited page
  (`HALLUCINATED_REF`, `EVIDENCE_PAGE_MISMATCH`, `SOURCE_PAGE_MISSING`).
- Measurement-like numbers in the actual visible headline/bullets/caption/table are extracted and
  checked against all cited pages (`UNGROUNDED_VISIBLE_NUMBER`). A calculated value must appear in
  `derived_claims` with `text`, a numeric `expression` using `+ - * /`, and `source_values` found on
  the cited pages; the script evaluates the expression and checks the displayed rounding.
- `usage`: `quantitative_result` only for real data figures/tables; `context_diagram` for
  schematics; `prior_work` for others' numbers; `limitation` for the paper's own limits.
- `quote` is verbatim from the cited page (whitespace/unicode-dash flexible). Keep it ≤ 300 chars.
- Displayed figures must be canonical Stage-2 `asset_path` values bound to a same-slide evidence
  `figure_id`, with the true number, kind, and a short caption. Arbitrary local images and redrawn
  "matching" charts are rejected; never present a schematic as data.
- Tables on slides are slices: proposed method + top 2–3 baselines, 3–5 key metrics.
  Note the slice ("Table 1, excerpt"); full table goes to `qa_backup`.

## 5. Speaker notes (separated, 4 slots)

Notes are what the speaker needs beyond the slide:

- `transition` — how you arrive from the previous slide.
- `talking_points` — the spoken explanation; conversational, not the bullets repeated.
- `emphasis` — what to stress, conditions, caveats, attribution boundaries.
- `qa_backup` — likely questions and the evidence to answer with (full-table numbers,
  ablations, definitions).

Parroting is measured: notes vs. visible slide text must keep Jaccard ≤ 0.55 and 4-gram
overlap ≤ 0.40. Every slide needs notes; a title slide may skip `transition`.

## 6. Template and layout

- Choose `layout` by index or name from `template_spec.json`; `null` lets the builder
  use its recommendations. Title slide → title layout; figure/table slides → content /
  two-content; dense custom slides → blank only when necessary.
- Content must stay above the footer keep-out band; the builder clamps and warns rather
  than covering the footer.
- Keep the template's fonts. Missing-font situations are recorded in `font_audit`;
  PowerPoint on the user's machine resolves the template fonts. CJK runs always carry an
  explicit `a:ea` typeface.
- Adapt mode is an operation list: edit a unique in-range existing slide via `target_slide_index`;
  `null` appends. Untargeted slides remain. Delete only via top-level `delete_slide_indices`; final
  count is starting minus deleted plus appended. Targeted edits may replace title/body, insert a
  canonical figure/native table, and update notes. Footers, slide numbers, dates, masters, and
  unrelated shapes are never touched. Build reports map every operation to the actual final index.

## 7. What gets flagged (issue codes)

`SCHEMA` · `SLIDE_COUNT_OUT_OF_RANGE` · `ROLE_COVERAGE` · `GENERIC_HEADLINE` ·
`HEADLINE_TOO_LONG` · `BULLET_DENSITY` · `DURATION_BUDGET_MISMATCH` ·
`MISSING_EVIDENCE` · `MISSING_QUOTE` · `SOURCE_PAGE_MISSING` · `HALLUCINATED_REF` ·
`EVIDENCE_PAGE_MISMATCH` · `QUOTE_NOT_FOUND` · `UNGROUNDED_NUMBER` · `UNGROUNDED_VISIBLE_NUMBER` ·
`SCHEMATIC_AS_DATA` · `NOTES_MISSING` · `NOTES_PARROTING` · `OVERFLOW` ·
`ASSET_MISSING` · `NONCANONICAL_ASSET` · `FIGURE_EVIDENCE_MISMATCH` ·
`ADAPT_TARGET_INVALID` · `ADAPT_TARGET_DUPLICATE` · `DELETE_INDEX_INVALID` · `PLACEHOLDER_UNKNOWN`

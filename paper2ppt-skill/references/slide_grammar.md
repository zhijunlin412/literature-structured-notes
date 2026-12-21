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

- **Cover/closing**: full-width accent band, kicker (paper citation), white bold
  assertion headline, thin accent rule, audience · duration line. Headline font drops
  30 → 26 → 22 pt with length; `normAutofit` is set as a safety net.
- **Content slides**: accent title tab (rounded, auto-sized; two-line at 17 pt for long
  headlines) + thin tint rule + gray page number `n / N`. Content starts below the rule.
- **Body**: accent bullet markers; level-2 dashes; conclusions and TOCs render as
  numbered items (`01`–`NN`) with accent numerals.
- **Tables**: accent header row with white bold text, alternating tint bands, highlight
  row in stronger tint, thin tint borders. Always mark the excerpt source in `note`.
- **Figures**: white card with light border behind the image; `paper_ref` in accent
  bold above a gray caption line.
- **Palette**: single accent taken from the template theme's `accent1` (default
  institutional blue `#1F4E79`), tints derived by blending; dark `#1A1A1A` body text,
  `#595959` captions. Full slide furniture (band/tab/dividers) applies only when the
  builder generated the default template; on an organizer template the master look is
  preserved and only content-level styling (tables, captions, bullets, numbering)
  applies.

## 2. One slide, one claim

- `headline` states the slide's claim as a sentence with content: "Block pruning matches
  dense accuracy at 62% of its latency" — not "Results". Generic labels are rejected.
- Bullets support the claim: 3–5 short phrases (7 hard max), each ≤ ~25 words / ~60 CJK
  chars. Move derivations, full tables, and secondary ablations into `notes.qa_backup`.
- Density is checked against the real placeholder capacity of the chosen layout
  (`estimated_max_chars`); the builder's font ladder (18 → 14 → 12 → 11 pt floor) is a
  safety net, not a layout strategy.

## 3. Pacing

| Talk length | 5 min | 8–10 min | 15 min | 25–30 min |
|---|---|---|---|---|
| Slides | 4–6 | 6–10 | 10–14 | 18–28 |
| Sec/slide | 45–70 | 60–90 | 60–100 | 70–110 |

`Σ duration_sec` must land within ±20% of `duration_minutes × 60`.

## 4. Evidence rules (machine-checked)

- Every non-title slide: ≥ 1 `evidence` entry. `figure_id`/`table_id` must exist in
  `paper_evidence.json` (`HALLUCINATED_REF`). Numeric claims must literally appear on the
  cited page after normalization (`UNGROUNDED_NUMBER`).
- `usage`: `quantitative_result` only for real data figures/tables; `context_diagram` for
  schematics; `prior_work` for others' numbers; `limitation` for the paper's own limits.
- `quote` is verbatim from the cited page (whitespace/unicode-dash flexible). It anchors
  review; keep it ≤ 300 chars.
- Displayed figures must be real extracted assets (`asset_path` from Stage 2) with their
  true number and a short caption. Never redraw a "matching" chart; never present a
  schematic as data.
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
- Adapt mode: edit existing slides in place via `target_slide_index` (title/body text);
  footers, slide numbers, dates, and masters are never touched; new content is appended.

## 7. What gets flagged (issue codes)

`SCHEMA` · `SLIDE_COUNT_OUT_OF_RANGE` · `ROLE_COVERAGE` · `GENERIC_HEADLINE` ·
`HEADLINE_TOO_LONG` · `BULLET_DENSITY` · `DURATION_BUDGET_MISMATCH` ·
`MISSING_EVIDENCE` · `HALLUCINATED_REF` · `QUOTE_NOT_FOUND` · `UNGROUNDED_NUMBER` ·
`SCHEMATIC_AS_DATA` · `NOTES_MISSING` · `NOTES_PARROTING` · `OVERFLOW` ·
`ASSET_MISSING` · `PLACEHOLDER_UNKNOWN`

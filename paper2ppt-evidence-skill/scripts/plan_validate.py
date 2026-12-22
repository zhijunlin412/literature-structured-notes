#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
plan_validate.py -- pre-render machine gate for deck_plan.json.

Part of the paper2ppt skill (see INTERFACES.md, section plan_validation.json).
Validates an agent-authored deck plan against the paper evidence, the
template spec and the preflight constraints *before* any rendering happens.

CLI:
    plan_validate.py --plan deck_plan.json --template-spec template_spec.json
        --paper-evidence paper_evidence.json --preflight preflight_report.json
        --out plan_validation.json [--strict]

Exit codes:
    0 = plan passed (warnings allowed)
    1 = fatal input error (unreadable / structurally malformed inputs)
    2 = validation errors found (with --strict, warnings also trigger this)

Stdlib-only.  Sibling helpers (``common``) are imported with the scripts
directory injected into sys.path; if that import fails, minimal built-in
fallbacks are used instead.  This script never crashes on degraded input:
anything that cannot be checked is recorded in ``uncertainty[]`` and the
corresponding check is skipped, never faked.
"""

import argparse
import ast
import datetime
import json
import operator
import os
import re
import sys
import unicodedata

# ---------------------------------------------------------------------------
# scripts-dir import + fallbacks for the shared "common" module
# ---------------------------------------------------------------------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

try:
    import common  # type: ignore
except Exception:  # noqa: BLE001 - fallback path is intentional
    common = None


def _now_iso():
    if common is not None:
        try:
            v = common.now_iso()
            if isinstance(v, str) and v:
                return v
        except Exception:
            pass
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _write_json_file(path, obj):
    """Write UTF-8 JSON, ensure_ascii=False, indent=2, trailing newline."""
    if common is not None:
        for args in ((path, obj), (obj, path)):
            try:
                common.write_json(*args)
                return
            except TypeError:
                continue
            except Exception:
                break
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def _load_json_file(path):
    if common is not None:
        try:
            return common.load_json(path)
        except Exception:
            pass
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


_MINUS_VARIANTS = ["\u2212", "\u2013", "\u2014", "\u2015", "\u2012", "\ufe63", "\uff0d", "\u2052"]
_PCT_VARIANTS = ["\uff05", "\u066a"]
_WS_CHARS = ["\u00a0", "\u2007", "\u202f", "\u2009", "\u2006", "\u2004", "\u2005", "\u2008", "\u200b", "\u3000"]


def _normalize_text(s, casefold=False):
    """Whitespace collapse + unicode minus/percent variant folding.

    Uses common.normalize_text when importable, then applies the canonical
    normalizations required by INTERFACES.md on top (idempotent).
    """
    s = "" if s is None else str(s)
    if common is not None:
        try:
            v = common.normalize_text(s)
            if isinstance(v, str):
                s = v
        except Exception:
            pass
    for ch in _MINUS_VARIANTS:
        s = s.replace(ch, "-")
    for ch in _PCT_VARIANTS:
        s = s.replace(ch, "%")
    for ch in _WS_CHARS:
        s = s.replace(ch, " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s.casefold() if casefold else s


_TOKEN_RE = re.compile(
    r"[0-9a-zA-Z]+(?:[.'\-][0-9a-zA-Z]+)*|[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]"
)


def _tokens(text):
    return [t.casefold() for t in _TOKEN_RE.findall(text or "")]


def _local_jaccard(a, b):
    A, B = set(_tokens(a)), set(_tokens(b))
    if not A or not B:
        return 0.0
    return len(A & B) / float(len(A | B))


def _local_ngram_overlap(a, b, n=4):
    def shingles(t):
        toks = _tokens(t)
        if not toks:
            return set()
        if len(toks) < n:
            return {tuple(toks)}
        return {tuple(toks[i:i + n]) for i in range(len(toks) - n + 1)}

    A, B = shingles(a), shingles(b)
    if not A or not B:
        return 0.0
    return len(A & B) / float(max(1, min(len(A), len(B))))


def _jaccard(a, b):
    if common is not None:
        for args in ((a, b), (_tokens(a), _tokens(b))):
            try:
                v = float(common.jaccard_similarity(*args))
                if 0.0 <= v <= 1.0:
                    return v
            except Exception:
                continue
    return _local_jaccard(a, b)


def _ngram_overlap(a, b, n=4):
    if common is not None:
        for args in ((a, b, n), (_tokens(a), _tokens(b), n)):
            try:
                v = float(common.ngram_overlap(*args))
                if 0.0 <= v <= 1.0:
                    return v
            except TypeError:
                try:
                    v = float(common.ngram_overlap(args[0], args[1], n=n))
                    if 0.0 <= v <= 1.0:
                        return v
                except Exception:
                    continue
            except Exception:
                continue
    return _local_ngram_overlap(a, b, n)


def _estimate_capacity(placeholder):
    """estimated_max_chars for a placeholder; None when not determinable."""
    cap = placeholder.get("estimated_max_chars")
    if isinstance(cap, (int, float)) and not isinstance(cap, bool) and cap > 0:
        return int(cap)
    cx, cy = placeholder.get("cx"), placeholder.get("cy")
    if (
        isinstance(cx, (int, float))
        and isinstance(cy, (int, float))
        and cx > 0
        and cy > 0
    ):
        if common is not None:
            for args in ((cx, cy), (placeholder,)):
                try:
                    v = int(common.estimate_text_capacity(*args))
                    if v > 0:
                        return v
                except Exception:
                    continue
        ptype = placeholder.get("type") or ""
        if ptype in ("title", "ctrTitle", "subTitle"):
            return max(20, int((cx / 914400.0) * 14))
        return max(20, int((cx / 914400.0) * (cy / 914400.0) * 14))
    return None


# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------
GENERIC_HEADLINE_BASE = [
    "introduction", "method", "methods", "results", "conclusion",
    "background", "overview", "summary",
    "引言", "方法", "结果", "结论", "背景", "概述", "总结",
]
GENERIC_HEADLINES = set(GENERIC_HEADLINE_BASE)
for _w in list(GENERIC_HEADLINE_BASE):
    if re.fullmatch(r"[a-z]+", _w):
        GENERIC_HEADLINES.add(_w + "s")
        if _w.endswith("y"):
            GENERIC_HEADLINES.add(_w[:-1] + "ies")

REQUIRED_ROLE_ORDER = ["title", "problem", "method", "results", "conclusion"]
SUBSTANTIVE_ROLES = {
    "background", "problem", "method", "results", "analysis",
    "limitations", "conclusion",
}
# Structural slides carry no paper evidence and only light notes requirements.
STRUCTURAL_ROLES = {"title", "toc", "section", "closing", "thanks", "references"}
NOTE_SEGMENTS = ["transition", "talking_points", "emphasis", "qa_backup"]

_CJK_RE = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")

BODY_LADDER = [18, 14, 12, 11]  # informational; plan_validate only estimates

JACCARD_LIMIT = 0.55
NGRAM4_LIMIT = 0.40


def _cjk_count(s):
    return len(_CJK_RE.findall(s or ""))


def _strip_punct_casefold(s):
    chars = []
    for ch in str(s or ""):
        cat = unicodedata.category(ch)
        if cat.startswith("P") or cat.startswith("S"):
            chars.append(" ")
        else:
            chars.append(ch)
    return re.sub(r"\s+", " ", "".join(chars)).strip().casefold()


def _as_int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, str):
        try:
            return int(v.strip())
        except ValueError:
            return None
    return None


def _bullet_text(b):
    if isinstance(b, dict):
        return str(b.get("text") or "")
    return str(b or "")


def _visible_text(slide):
    """Headline + bullets + figure caption + table text (notes excluded)."""
    parts = [str(slide.get("headline") or "")]
    for b in slide.get("bullets") or []:
        parts.append(_bullet_text(b))
    fig = slide.get("figure")
    if isinstance(fig, dict):
        parts.append(str(fig.get("caption") or ""))
    tbl = slide.get("table")
    if isinstance(tbl, dict):
        for h in tbl.get("headers") or []:
            parts.append(str(h))
        for row in tbl.get("rows") or []:
            if isinstance(row, (list, tuple)):
                parts.extend(str(c) for c in row)
            else:
                parts.append(str(row))
        parts.append(str(tbl.get("note") or ""))
    return " ".join(p for p in parts if p)


def _notes_text(slide):
    notes = slide.get("notes")
    if not isinstance(notes, dict):
        return ""
    return " ".join(str(notes.get(k) or "") for k in NOTE_SEGMENTS).strip()


# Measurement-like visible numbers. Bare years, page numbers, figure numbers,
# and enumeration are intentionally excluded; derived measurements need an
# explicit arithmetic provenance record rather than being silently accepted.
_VISIBLE_NUMBER_PATTERNS = [
    re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s*(?:%|ms|milliseconds?|s|seconds?|min|minutes?|h|hours?|KB|MB|GB|TB|KiB|MiB|GiB|TiB)(?![\w])", re.I),
    re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s*[×xX](?!\w)"),
    re.compile(r"(?i)\bp\s*<\s*0?\.\d+"),
    re.compile(r"(?i)\b(?:F1(?:-?score)?|BLEU-?\d?|ROUGE(?:-[A-Za-z0-9]+)?|AUC|accuracy|precision|recall)\b\s*(?:of|=|:|is|to|at)?\s*\d+(?:\.\d+)?\s*%?"),
    re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s*(?:F1|BLEU|AUC)\b", re.I),
]


def _visible_measurements(slide):
    text = _visible_text(slide)
    found = []
    for pattern in _VISIBLE_NUMBER_PATTERNS:
        for match in pattern.finditer(text):
            value = _normalize_text(match.group(0))
            if value and value not in found:
                found.append(value)
    return found


def _safe_arithmetic(expression):
    """Evaluate +, -, *, / and parentheses over numeric literals only."""
    operators = {ast.Add: operator.add, ast.Sub: operator.sub,
                 ast.Mult: operator.mul, ast.Div: operator.truediv}

    def evaluate(node):
        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = evaluate(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and type(node.op) in operators:
            return operators[type(node.op)](evaluate(node.left), evaluate(node.right))
        raise ValueError("only numeric literals and + - * / are allowed")

    tree = ast.parse(str(expression), mode="eval")
    result = evaluate(tree)
    if not (-1e15 < result < 1e15):
        raise ValueError("arithmetic result is not finite")
    return result


def _measurement_anchor(measurement):
    """Numeric value plus an adjacent measurement unit, ignoring metric names."""
    values = re.findall(r"\d+(?:\.\d+)?\s*(?:%|ms|milliseconds?|s|seconds?|min|minutes?|h|hours?|KB|MB|GB|TB|KiB|MiB|GiB|TiB|[×xX])?", str(measurement), re.I)
    return values[-1].strip() if values else str(measurement).strip()


def _derived_claim_valid(claim, measurement, cited_page_texts):
    anchor = _measurement_anchor(measurement)
    claim_text = _normalize_text(claim.get("text"), casefold=True) if isinstance(claim, dict) else ""
    if not isinstance(claim, dict) or claim_text not in (_normalize_text(measurement, casefold=True), _normalize_text(anchor, casefold=True)):
        return False, "derived claim text does not match"
    source_values = claim.get("source_values") or []
    if not source_values:
        return False, "derived claim has no source_values"
    combined = "\n".join(cited_page_texts)
    for value in source_values:
        if _normalize_text(value, casefold=True) not in _normalize_text(combined, casefold=True):
            return False, "source value %r is absent from cited pages" % value
    try:
        computed = _safe_arithmetic(claim.get("expression") or "")
    except Exception as exc:
        return False, "invalid derivation expression: %s" % exc
    match = re.search(r"\d+(?:\.\d+)?", measurement)
    if not match:
        return False, "derived measurement has no numeric value"
    shown_text = match.group(0)
    shown = float(shown_text)
    decimals = len(shown_text.split(".", 1)[1]) if "." in shown_text else 0
    tolerance = 0.5 * (10 ** (-decimals)) + 1e-9
    if abs(shown - computed) > tolerance:
        return False, "shown value %s is inconsistent with expression result %.12g" % (shown, computed)
    return True, "arithmetic and source operands verified"


# ---------------------------------------------------------------------------
# structural gate (fatal input errors -> exit 1)
# ---------------------------------------------------------------------------
def structural_errors(plan):
    if not isinstance(plan, dict):
        return ["plan root is not a JSON object"]
    slides = plan.get("slides")
    if not isinstance(slides, list):
        return ["plan.slides is missing or not a list"]
    if not slides:
        return ["plan.slides is empty"]
    errs = []
    seen = set()
    prev = None
    for i, s in enumerate(slides):
        if not isinstance(s, dict):
            errs.append("slides[%d] is not an object" % i)
            continue
        sn = s.get("slide_number")
        if not isinstance(sn, int) or isinstance(sn, bool):
            errs.append("slides[%d].slide_number is missing or not an integer" % i)
            continue
        if sn in seen:
            errs.append("duplicate slide_number %s" % sn)
        if prev is not None and sn <= prev:
            errs.append(
                "slide_number %s is not strictly increasing (previous %s)" % (sn, prev)
            )
        seen.add(sn)
        prev = sn
    return errs


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------
def validate(plan, template_spec, paper_evidence, preflight, plan_dir=None):
    issues = []
    metrics = []
    uncertainty = []

    def issue(code, severity, slide_number, message, detail=None):
        issues.append(
            {
                "code": code,
                "severity": severity,
                "slide_number": slide_number,
                "message": message,
                "detail": detail or {},
            }
        )

    slides = plan.get("slides") or []
    n_slides = len(slides)

    case = (preflight or {}).get("case") or {}
    constraints = case.get("constraints") or {}
    min_slides = _as_int(constraints.get("min_slides"))
    max_slides = _as_int(constraints.get("max_slides"))
    exact_slides = _as_int(constraints.get("slide_count"))
    if exact_slides is not None:
        min_slides = max_slides = exact_slides
    mode = (
        plan.get("mode")
        or case.get("mode")
        or (preflight or {}).get("mode")
        or ""
    )
    mode = str(mode).strip()

    # Adapt mode is an edit-operation list, not a full replacement manifest.
    # Untargeted starting slides remain; explicit deletions are removed and
    # target=null entries are appended. Validate targets identically for both
    # build engines and validate the resulting visible deck size.
    if mode == "adapt_starting_deck":
        existing_count = len((template_spec or {}).get("existing_slides") or []) if isinstance(template_spec, dict) else 0
        raw_deletes = plan.get("delete_slide_indices") or []
        if not isinstance(raw_deletes, list):
            raw_deletes = []
            issue("DELETE_INDEX_INVALID", "error", None, "delete_slide_indices must be a list")
        deletes = []
        for value in raw_deletes:
            index = _as_int(value)
            if index is None or index < 0 or index >= existing_count:
                issue("DELETE_INDEX_INVALID", "error", None,
                      "delete_slide_indices entry %r is outside 0..%d" % (value, max(0, existing_count - 1)))
            elif index not in deletes:
                deletes.append(index)
        targets = []
        new_count = 0
        for slide in slides:
            if not isinstance(slide, dict):
                continue
            target = slide.get("target_slide_index")
            if target is None:
                new_count += 1
                continue
            index = _as_int(target)
            if index is None or isinstance(target, bool) or index < 0 or index >= existing_count:
                issue("ADAPT_TARGET_INVALID", "error", slide.get("slide_number"),
                      "target_slide_index %r is invalid for %d starting slides" % (target, existing_count))
                continue
            if index in targets:
                issue("ADAPT_TARGET_DUPLICATE", "error", slide.get("slide_number"),
                      "target_slide_index %d is edited more than once" % index)
            targets.append(index)
            if index in deletes:
                issue("ADAPT_TARGET_DELETED", "error", slide.get("slide_number"),
                      "target_slide_index %d is also listed for deletion" % index)
        n_slides = existing_count - len(deletes) + new_count
    duration_minutes = plan.get("duration_minutes")
    if not isinstance(duration_minutes, (int, float)) or isinstance(
        duration_minutes, bool
    ):
        duration_minutes = constraints.get("duration_minutes")
    if isinstance(duration_minutes, str):
        try:
            duration_minutes = float(duration_minutes)
        except ValueError:
            duration_minutes = None

    # ---- SLIDE_COUNT_OUT_OF_RANGE --------------------------------------
    if min_slides is None and max_slides is None:
        uncertainty.append(
            "no slide-count constraints in preflight; SLIDE_COUNT_OUT_OF_RANGE skipped"
        )
    else:
        lo = min_slides if min_slides is not None else 1
        hi = max_slides if max_slides is not None else 10 ** 9
        if not (lo <= n_slides <= hi):
            if exact_slides is not None:
                msg = "slide count %d != required exact count %d" % (
                    n_slides,
                    exact_slides,
                )
            else:
                msg = "slide count %d outside allowed range [%s, %s]" % (
                    n_slides,
                    lo,
                    hi,
                )
            issue(
                "SLIDE_COUNT_OUT_OF_RANGE",
                "error",
                None,
                msg,
                {"slide_count": n_slides, "min": min_slides, "max": max_slides},
            )

    # ---- ROLE_COVERAGE ---------------------------------------------------
    if mode == "adapt_starting_deck":
        pass  # adapting an existing deck: role template does not apply
    else:
        roles = [str(s.get("role") or "").strip() for s in slides]
        eff_max = max_slides if max_slides is not None else n_slides
        if eff_max > 5:
            missing = [r for r in REQUIRED_ROLE_ORDER if r not in roles]
            if missing:
                issue(
                    "ROLE_COVERAGE",
                    "warning",
                    None,
                    "standard deck (max_slides>5) is missing required roles: "
                    + ", ".join(missing),
                    {"missing": missing, "required_order": REQUIRED_ROLE_ORDER},
                )
            else:
                first_idx = [roles.index(r) for r in REQUIRED_ROLE_ORDER]
                if first_idx != sorted(first_idx):
                    issue(
                        "ROLE_COVERAGE",
                        "warning",
                        None,
                        "required roles present but out of order (expected "
                        + " -> ".join(REQUIRED_ROLE_ORDER)
                        + ")",
                        {"first_occurrence_index": first_idx},
                    )
        else:
            has_title = "title" in roles
            n_substantive = len(set(roles) & SUBSTANTIVE_ROLES)
            if not has_title or n_substantive < 2:
                issue(
                    "ROLE_COVERAGE",
                    "warning",
                    None,
                    "short deck (max_slides<=5) must contain a title role and at "
                    "least 2 substantive roles (found title=%s, substantive=%d)"
                    % (has_title, n_substantive),
                    {"has_title": has_title, "substantive_roles": n_substantive},
                )

    # ---- DURATION_BUDGET_MISMATCH ----------------------------------------
    durations = [
        s.get("duration_sec")
        for s in slides
        if isinstance(s.get("duration_sec"), (int, float))
        and not isinstance(s.get("duration_sec"), bool)
    ]
    if mode == "adapt_starting_deck":
        pass  # operation lists do not describe timings of untouched slides
    elif duration_minutes and durations:
        budget = float(duration_minutes) * 60.0
        total = float(sum(durations))
        if budget > 0 and abs(total - budget) > 0.20 * budget:
            issue(
                "DURATION_BUDGET_MISMATCH",
                "warning",
                None,
                "sum(duration_sec)=%.0fs is outside +/-20%% of the %.0fs budget"
                % (total, budget),
                {
                    "total_sec": total,
                    "budget_sec": budget,
                    "slides_with_duration": len(durations),
                    "slide_count": n_slides,
                },
            )
    else:
        uncertainty.append(
            "no duration budget or per-slide duration_sec; "
            "DURATION_BUDGET_MISMATCH skipped"
        )

    # ---- paper evidence indexes ------------------------------------------
    docs = {}
    if isinstance(paper_evidence, dict):
        for d in paper_evidence.get("documents") or []:
            if isinstance(d, dict) and d.get("doc_id"):
                docs[d["doc_id"]] = d
    else:
        uncertainty.append(
            "paper_evidence unavailable; evidence grounding checks skipped"
        )

    def doc_page_text(doc, page):
        if page is None:
            return None
        for p in doc.get("pages") or []:
            if isinstance(p, dict) and p.get("page") == page:
                return str(p.get("text") or "")
        return None

    # ---- template spec / layout helpers -----------------------------------
    layouts = []
    recommendations = {}
    if isinstance(template_spec, dict):
        layouts = template_spec.get("layouts") or []
        recommendations = template_spec.get("recommendations") or {}
    else:
        uncertainty.append(
            "template_spec unavailable; OVERFLOW/PLACEHOLDER_UNKNOWN checks skipped"
        )

    def find_layout(ref):
        """-> (layout_dict|None, found_bool) for an explicit layout ref."""
        if isinstance(ref, bool) or ref is None:
            return None, False
        if isinstance(ref, int):
            for L in layouts:
                if L.get("index") == ref:
                    return L, True
            if 0 <= ref < len(layouts):
                return layouts[ref], True
            return None, False
        if isinstance(ref, str) and ref.strip():
            ref_cf = ref.strip().casefold()
            for L in layouts:
                if str(L.get("name") or "").strip().casefold() == ref_cf:
                    return L, True
            return None, False
        return None, False

    def body_capacity_for_slide(slide):
        ref = slide.get("layout")
        lay = None
        if ref is not None and not isinstance(ref, bool):
            lay, found = find_layout(ref)
            if not found:
                return None
        else:
            rec = recommendations.get("content_layout")
            if isinstance(rec, int):
                lay, _ = find_layout(rec)
        if not lay:
            return None
        for ph in lay.get("placeholders") or []:
            if (ph.get("type") or "") == "body":
                return _estimate_capacity(ph)
        return None

    # ---- per-slide checks --------------------------------------------------
    for slide in slides:
        sn = slide.get("slide_number")
        role = str(slide.get("role") or "").strip()
        headline = str(slide.get("headline") or "")
        bullets = slide.get("bullets") or []
        bullet_texts = [_bullet_text(b) for b in bullets]
        evidence = slide.get("evidence")
        evidence = evidence if isinstance(evidence, list) else []

        # GENERIC_HEADLINE
        norm_head = _strip_punct_casefold(headline)
        if norm_head and norm_head in GENERIC_HEADLINES:
            issue(
                "GENERIC_HEADLINE",
                "error",
                sn,
                "headline %r is a generic section name; use a concrete "
                "declarative assertion instead" % headline,
                {"headline": headline},
            )

        # HEADLINE_TOO_LONG
        head_words = len(headline.split())
        head_cjk = _cjk_count(headline)
        if head_words > 16 or head_cjk > 40:
            issue(
                "HEADLINE_TOO_LONG",
                "warning",
                sn,
                "headline too long (%d words, %d CJK chars; limits 16 words / "
                "40 CJK chars)" % (head_words, head_cjk),
                {"words": head_words, "cjk_chars": head_cjk},
            )

        # BULLET_DENSITY
        n_bullets = len(bullets)
        if n_bullets > 7:
            issue(
                "BULLET_DENSITY",
                "error",
                sn,
                "%d bullets on one slide (hard max 7)" % n_bullets,
                {"bullet_count": n_bullets},
            )
        elif n_bullets > 5:
            issue(
                "BULLET_DENSITY",
                "warning",
                sn,
                "%d bullets on one slide (>5 preferred max)" % n_bullets,
                {"bullet_count": n_bullets},
            )
        for bi, bt in enumerate(bullet_texts):
            w = len(bt.split())
            c = _cjk_count(bt)
            if w > 30 or c > 60:
                issue(
                    "BULLET_DENSITY",
                    "warning",
                    sn,
                    "bullet %d too long (%d words, %d CJK chars; limits 30 "
                    "words / 60 CJK chars)" % (bi, w, c),
                    {"bullet_index": bi, "words": w, "cjk_chars": c},
                )

        # MISSING_EVIDENCE (structural slides are exempt by design)
        if role not in STRUCTURAL_ROLES and not evidence:
            issue(
                "MISSING_EVIDENCE",
                "error",
                sn,
                "non-title slide (role=%r) has no evidence entries" % role,
                {"role": role},
            )

        # evidence grounding
        for ei, ev in enumerate(evidence):
            if not isinstance(ev, dict):
                continue
            doc_id = ev.get("doc_id")
            doc = docs.get(doc_id)
            if not isinstance(paper_evidence, dict):
                break  # grounding checks unavailable (already noted)
            if doc is None:
                issue(
                    "HALLUCINATED_REF",
                    "error",
                    sn,
                    "evidence[%d] cites unknown doc_id %r" % (ei, doc_id),
                    {"evidence_index": ei, "doc_id": doc_id},
                )
                continue
            figs_by_id = {
                f.get("figure_id"): f
                for f in doc.get("figures") or []
                if isinstance(f, dict) and f.get("figure_id")
            }
            tbls_by_id = {
                t.get("table_id"): t
                for t in doc.get("tables") or []
                if isinstance(t, dict) and t.get("table_id")
            }
            fig_ids = set(figs_by_id)
            tbl_ids = set(tbls_by_id)
            fid = ev.get("figure_id")
            tid = ev.get("table_id")
            fig_kind = None
            if fid:
                if fid not in fig_ids:
                    issue(
                        "HALLUCINATED_REF",
                        "error",
                        sn,
                        "evidence[%d] cites figure %r which does not exist in "
                        "doc %r" % (ei, fid, doc_id),
                        {"evidence_index": ei, "figure_id": fid, "doc_id": doc_id},
                    )
                else:
                    fig_record = figs_by_id[fid]
                    fig_kind = fig_record.get("kind")
                    if ev.get("page") != fig_record.get("page"):
                        issue("EVIDENCE_PAGE_MISMATCH", "error", sn,
                              "figure %r is on page %s, not cited page %s" % (fid, fig_record.get("page"), ev.get("page")),
                              {"figure_id": fid, "expected_page": fig_record.get("page"), "cited_page": ev.get("page")})
            if tid:
                if tid not in tbl_ids:
                    issue(
                        "HALLUCINATED_REF",
                        "error",
                        sn,
                        "evidence[%d] cites table %r which does not exist in doc %r"
                        % (ei, tid, doc_id),
                        {"evidence_index": ei, "table_id": tid, "doc_id": doc_id},
                    )
                elif ev.get("page") != tbls_by_id[tid].get("page"):
                    issue("EVIDENCE_PAGE_MISMATCH", "error", sn,
                          "table %r is on page %s, not cited page %s" % (tid, tbls_by_id[tid].get("page"), ev.get("page")),
                          {"table_id": tid, "expected_page": tbls_by_id[tid].get("page"), "cited_page": ev.get("page")})

            # SCHEMATIC_AS_DATA
            if (
                fid
                and fid in fig_ids
                and fig_kind == "schematic_diagram"
                and str(ev.get("usage") or "") == "quantitative_result"
            ):
                issue(
                    "SCHEMATIC_AS_DATA",
                    "error",
                    sn,
                    "evidence[%d] uses schematic diagram %r as a quantitative "
                    "result source" % (ei, fid),
                    {"evidence_index": ei, "figure_id": fid, "kind": fig_kind},
                )

            # Every evidence item must resolve to a real page and a verbatim
            # anchor. A citation without an anchor is not independently checkable.
            quote = str(ev.get("quote") or "")
            num_claims = ev.get("numeric_claims") or []
            page = ev.get("page")
            page_text = doc_page_text(doc, page)
            if page_text is None:
                issue("SOURCE_PAGE_MISSING", "error", sn,
                      "evidence[%d] cites page %r, which is absent from doc %r" % (ei, page, doc_id),
                      {"evidence_index": ei, "page": page, "doc_id": doc_id})
                continue
            if not quote.strip():
                issue("MISSING_QUOTE", "error", sn,
                      "evidence[%d] has no verbatim quote anchor" % ei,
                      {"evidence_index": ei})
            norm_page = _normalize_text(page_text, casefold=True)
            if quote.strip() and _normalize_text(quote, casefold=True) not in norm_page:
                issue(
                    "QUOTE_NOT_FOUND",
                    "error",
                    sn,
                    "evidence[%d] quote not found verbatim on page %r of doc %r" % (ei, page, doc_id),
                    {"evidence_index": ei, "page": page, "doc_id": doc_id, "quote": quote[:120]},
                )
            for ni, nc in enumerate(num_claims):
                ntext = str(nc.get("text") or "") if isinstance(nc, dict) else str(nc or "")
                if not ntext.strip():
                    continue
                if _normalize_text(ntext, casefold=True) not in norm_page:
                    issue(
                        "UNGROUNDED_NUMBER", "error", sn,
                        "evidence[%d] numeric claim %r not found on page %r of doc %r" % (ei, ntext, page, doc_id),
                        {"evidence_index": ei, "numeric_index": ni, "text": ntext, "page": page, "doc_id": doc_id},
                    )

        # Validate measurements that actually appear on the slide. Direct values
        # must occur on at least one cited page. A derived value must declare
        # source operands and an arithmetic expression that reproduces it.
        cited_page_texts = []
        for ev in evidence:
            if not isinstance(ev, dict):
                continue
            doc = docs.get(ev.get("doc_id"))
            if doc:
                page_text = doc_page_text(doc, ev.get("page"))
                if page_text is not None:
                    cited_page_texts.append(page_text)
        compact_sources = [re.sub(r"\s+", "", _normalize_text(text, casefold=True)) for text in cited_page_texts]
        derived_claims = slide.get("derived_claims") or []
        for measurement in _visible_measurements(slide):
            anchor = _measurement_anchor(measurement)
            compact_anchor = re.sub(r"\s+", "", _normalize_text(anchor, casefold=True))
            if compact_anchor and any(compact_anchor in source for source in compact_sources):
                continue
            derived_result = None
            for claim in derived_claims if isinstance(derived_claims, list) else []:
                ok, reason = _derived_claim_valid(claim, measurement, cited_page_texts)
                if ok:
                    derived_result = True
                    break
                derived_result = reason
            if derived_result is not True:
                issue("UNGROUNDED_VISIBLE_NUMBER", "error", sn,
                      "visible measurement %r is absent from cited pages and has no valid derivation" % measurement,
                      {"measurement": measurement, "anchor": anchor,
                       "derivation": derived_result or "none",
                       "required_derived_fields": ["text", "expression", "source_values"]})

        # NOTES_MISSING
        notes = slide.get("notes")
        missing_segs = []
        if not isinstance(notes, dict):
            missing_segs = list(NOTE_SEGMENTS)
        else:
            for seg in NOTE_SEGMENTS:
                if not str(notes.get(seg) or "").strip():
                    missing_segs.append(seg)
        if role in STRUCTURAL_ROLES and "transition" in missing_segs:
            missing_segs.remove("transition")
        if role in ("toc", "section", "closing", "thanks"):
            for _opt in ("emphasis", "qa_backup"):
                if _opt in missing_segs:
                    missing_segs.remove(_opt)
        if missing_segs:
            issue(
                "NOTES_MISSING",
                "error",
                sn,
                "speaker notes missing or empty segments: "
                + ", ".join(missing_segs),
                {"missing_segments": missing_segs},
            )

        # NOTES_PARROTING
        ntext = _notes_text(slide)
        vtext = _visible_text(slide)
        jac = _jaccard(ntext, vtext) if ntext and vtext else 0.0
        ng4 = _ngram_overlap(ntext, vtext, 4) if ntext and vtext else 0.0
        if ntext and vtext and (jac > JACCARD_LIMIT or ng4 > NGRAM4_LIMIT):
            issue(
                "NOTES_PARROTING",
                "error",
                sn,
                "speaker notes duplicate slide text (jaccard=%.3f>%.2f or "
                "4gram=%.3f>%.2f); notes must add presenter value"
                % (jac, JACCARD_LIMIT, ng4, NGRAM4_LIMIT),
                {"jaccard": round(jac, 4), "ngram4": round(ng4, 4)},
            )

        # OVERFLOW
        estimated_overflow = False
        cap = body_capacity_for_slide(slide)
        total_bullet_chars = sum(len(t) for t in bullet_texts)
        if cap is not None and total_bullet_chars > cap:
            estimated_overflow = True
            issue(
                "OVERFLOW",
                "warning",
                sn,
                "bullets total %d chars exceeds estimated body capacity %d "
                "chars for the resolved layout" % (total_bullet_chars, cap),
                {"bullet_chars": total_bullet_chars, "estimated_max_chars": cap},
            )

        # Displayed images must be canonical Stage-2 assets, not arbitrary files.
        fig = slide.get("figure")
        if isinstance(fig, dict):
            ap = fig.get("asset_path")
            if ap and str(ap).strip():
                ap = str(ap)
                resolved_ap = ap if os.path.isabs(ap) or not plan_dir else os.path.join(plan_dir, ap)
                ok = os.path.isfile(resolved_ap)
                if not ok:
                    issue("ASSET_MISSING", "error", sn,
                          "figure asset %r does not exist on disk" % ap, {"asset_path": ap})
                canonical_matches = []
                ap_key = os.path.normcase(os.path.abspath(resolved_ap))
                for doc in docs.values():
                    for source_fig in doc.get("figures") or []:
                        source_path = source_fig.get("asset_path")
                        if source_path and os.path.normcase(os.path.abspath(str(source_path))) == ap_key:
                            canonical_matches.append((doc.get("doc_id"), source_fig))
                if not canonical_matches:
                    issue("NONCANONICAL_ASSET", "error", sn,
                          "displayed figure is not an asset_path from paper_evidence.json",
                          {"asset_path": ap})
                else:
                    evidence_fids = [e.get("figure_id") for e in evidence if isinstance(e, dict) and e.get("figure_id")]
                    matched_ids = [record.get("figure_id") for _doc_id, record in canonical_matches]
                    if not any(fid in matched_ids for fid in evidence_fids):
                        issue("FIGURE_EVIDENCE_MISMATCH", "error", sn,
                              "displayed asset %s is not bound to any evidence.figure_id on this slide" % matched_ids,
                              {"asset_figure_ids": matched_ids, "evidence_figure_ids": evidence_fids})
                    source_kind = canonical_matches[0][1].get("kind")
                    if fig.get("kind") and source_kind != "unknown" and fig.get("kind") != source_kind:
                        issue("FIGURE_KIND_MISMATCH", "error", sn,
                              "displayed kind %r differs from extracted kind %r" % (fig.get("kind"), source_kind))
                    paper_ref = str(fig.get("paper_ref") or "")
                    ref_number = re.search(r"([A-Z]?\d+)", paper_ref)
                    source_number = re.search(r"([A-Z]?\d+)", matched_ids[0] or "")
                    if paper_ref and (not ref_number or not source_number or ref_number.group(1) != source_number.group(1)):
                        issue("FIGURE_LABEL_MISMATCH", "error", sn,
                              "paper_ref %r does not match canonical figure %r" % (paper_ref, matched_ids[0]))

        # PLACEHOLDER_UNKNOWN
        ref = slide.get("layout")
        if (
            ref is not None
            and not isinstance(ref, bool)
            and layouts
        ):
            _, found = find_layout(ref)
            if not found:
                issue(
                    "PLACEHOLDER_UNKNOWN",
                    "warning",
                    sn,
                    "layout reference %r not found in template_spec; build will "
                    "fall back to a recommended layout" % (ref,),
                    {"layout": ref},
                )

        metrics.append(
            {
                "slide_number": sn,
                "bullet_count": n_bullets,
                "estimated_overflow": estimated_overflow,
                "notes_jaccard": round(jac, 4),
                "notes_4gram": round(ng4, 4),
                "evidence_count": len(evidence),
            }
        )

    error_count = sum(1 for i in issues if i["severity"] == "error")
    warning_count = sum(1 for i in issues if i["severity"] == "warning")
    return {
        "schema_version": "1.0",
        "valid": error_count == 0,
        "error_count": error_count,
        "warning_count": warning_count,
        "final_slide_count": n_slides,
        "issues": issues,
        "per_slide_metrics": metrics,
        "uncertainty": uncertainty,
        "generated_at": _now_iso(),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _optional_json(path, name, uncertainty):
    """Load an optional input; missing/None -> (None, note). Unreadable
    explicit path -> raise (fatal)."""
    if path is None:
        uncertainty.append("%s not provided; dependent checks degraded" % name)
        return None
    return _load_json_file(path)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Pre-render machine gate for deck_plan.json "
        "(paper2ppt skill). See INTERFACES.md."
    )
    parser.add_argument("--plan", required=True, help="deck_plan.json")
    parser.add_argument("--template-spec", default=None, help="template_spec.json")
    parser.add_argument("--paper-evidence", default=None, help="paper_evidence.json")
    parser.add_argument("--preflight", default=None, help="preflight_report.json")
    parser.add_argument("--out", required=True, help="plan_validation.json")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="warnings count as errors for the exit code (severity unchanged)",
    )
    args = parser.parse_args(argv)

    uncertainty = []

    # ---- fatal inputs ------------------------------------------------------
    try:
        plan = _load_json_file(args.plan)
    except Exception as exc:  # noqa: BLE001
        print("plan_validate: cannot read --plan %r: %s" % (args.plan, exc), file=sys.stderr)
        return 1

    errs = structural_errors(plan)
    if errs:
        for e in errs:
            print("plan_validate: input error: %s" % e, file=sys.stderr)
        return 1

    # ---- optional inputs -----------------------------------------------------
    try:
        template_spec = _optional_json(args.template_spec, "template_spec", uncertainty)
        paper_evidence = _optional_json(args.paper_evidence, "paper_evidence", uncertainty)
        preflight = _optional_json(args.preflight, "preflight_report", uncertainty)
    except Exception as exc:  # noqa: BLE001
        print("plan_validate: cannot read input: %s" % exc, file=sys.stderr)
        return 1

    try:
        result = validate(
            plan,
            template_spec,
            paper_evidence,
            preflight,
            plan_dir=os.path.dirname(os.path.abspath(args.plan)),
        )
    except Exception as exc:  # noqa: BLE001 - never crash without output
        result = {
            "schema_version": "1.0",
            "valid": False,
            "error_count": 0,
            "warning_count": 0,
            "issues": [],
            "per_slide_metrics": [],
            "uncertainty": ["validation aborted unexpectedly: %s" % exc],
            "generated_at": _now_iso(),
        }
        _write_json_file(args.out, result)
        print("plan_validate: internal error (degraded report written): %s" % exc, file=sys.stderr)
        return 1

    for note in uncertainty:
        if note not in result["uncertainty"]:
            result["uncertainty"].append(note)

    try:
        _write_json_file(args.out, result)
    except Exception as exc:  # noqa: BLE001
        print("plan_validate: cannot write --out %r: %s" % (args.out, exc), file=sys.stderr)
        return 1

    if result["error_count"] > 0 or (args.strict and result["warning_count"] > 0):
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

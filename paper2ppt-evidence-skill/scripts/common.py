#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""common.py -- shared utilities for the paper2ppt-evidence-skill skill.

Python 3.8+ stdlib-only. Windows/Linux portable. No function in this module
raises on bad input unless explicitly documented (load_json / read_text /
sha256_file propagate I/O errors; callers are expected to handle them).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

__all__ = [
    "EMU_PER_INCH",
    "CHARS_PER_SQ_IN",
    "MIN_CAPACITY",
    "METADATA_KEYS",
    "load_json",
    "write_json",
    "read_text",
    "sha256_file",
    "normalize_text",
    "jaccard_similarity",
    "ngram_overlap",
    "contract_fields",
    "find_skill_dir",
    "add_uncertainty",
    "make_change_record",
    "estimate_text_capacity",
    "run_cmd",
    "which_any",
    "now_iso",
    "clamp",
]

EMU_PER_INCH = 914400
CHARS_PER_SQ_IN = 14          # ~18pt body text capacity heuristic
MIN_CAPACITY = 20             # lower bound for estimated_max_chars

# output_contract metadata keys (never treated as contract fields)
METADATA_KEYS = frozenset({
    "title", "description", "type", "version", "$schema", "additionalProperties",
})


# ---------------------------------------------------------------------------
# JSON / text / hashing I/O
# ---------------------------------------------------------------------------

def load_json(path):
    """Load a JSON file, tolerating a UTF-8 BOM (utf-8-sig)."""
    with open(str(path), "r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def write_json(path, obj):
    """Write JSON as UTF-8, ensure_ascii=False, indent=2, trailing newline.

    Parent directories are created automatically. Returns the path string.
    """
    p = Path(str(path))
    parent = p.parent
    if parent and str(parent) not in ("", "."):
        parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    with open(str(p), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text + "\n")
    return str(p)


def read_text(path, limit=None):
    """Read text as UTF-8 (BOM-tolerant, undecodable bytes replaced)."""
    with open(str(path), "r", encoding="utf-8-sig", errors="replace") as fh:
        return fh.read() if limit is None else fh.read(limit)


def sha256_file(path):
    """Streaming SHA-256 hex digest of a file (1 MiB chunks)."""
    digest = hashlib.sha256()
    with open(str(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Text normalization & similarity
# ---------------------------------------------------------------------------

# Unicode -> ASCII equivalences: minus/dash variants, percent variants,
# curly quotes/primes, plus common non-breaking spaces -> plain space.
_UNICODE_MAP = {
    "−": "-",  # U+2212 minus sign
    "‒": "-",  # U+2012 figure dash
    "–": "-",  # U+2013 en dash
    "—": "-",  # U+2014 em dash
    "―": "-",  # U+2015 horizontal bar
    "﹘": "-",  # U+FE58 small em dash
    "﹣": "-",  # U+FE63 small hyphen-minus
    "－": "-",  # U+FF0D fullwidth hyphen-minus
    "％": "%",  # U+FF05 fullwidth percent
    "٪": "%",  # U+066A Arabic percent sign
    "‘": "'",  # U+2018
    "’": "'",  # U+2019
    "‚": "'",  # U+201A
    "‛": "'",  # U+201B
    "′": "'",  # U+2032 prime
    "“": '"',  # U+201C
    "”": '"',  # U+201D
    "„": '"',  # U+201E
    "‟": '"',  # U+201F
    "″": '"',  # U+2033 double prime
    " ": " ",  # U+00A0 no-break space
    " ": " ",  # U+202F narrow no-break space
    " ": " ",  # U+2009 thin space
    "​": "",   # U+200B zero-width space
}
_UNICODE_TRANS = {ord(k): v for k, v in _UNICODE_MAP.items()}
_WS_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"\w+", re.UNICODE)


def normalize_text(s):
    """Collapse all whitespace runs to single spaces and unify unicode
    minus/percent/curly-quote variants to their ASCII equivalents."""
    if s is None:
        return ""
    if not isinstance(s, str):
        s = str(s)
    s = s.translate(_UNICODE_TRANS)
    s = _WS_RE.sub(" ", s)
    return s.strip()


def _words(s):
    """Token sequence used by the similarity metrics: normalized text,
    lowercased, split into word tokens (punctuation dropped)."""
    return _WORD_RE.findall(normalize_text(s).lower())


def jaccard_similarity(a, b):
    """Jaccard similarity |A∩B| / |A∪B| over normalized word sets.
    Returns 0.0 when both texts are empty."""
    wa = set(_words(a))
    wb = set(_words(b))
    union = wa | wb
    if not union:
        return 0.0
    return len(wa & wb) / len(union)


def ngram_overlap(a, b, n=4):
    """Containment overlap of word n-grams: |grams(a) ∩ grams(b)| divided by
    the smaller gram set. Texts shorter than n words contribute their whole
    token sequence as a single gram. Returns 0.0 when either side is empty."""
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = 4
    if n < 1:
        n = 1

    def grams(tokens):
        if not tokens:
            return set()
        if len(tokens) < n:
            return {tuple(tokens)}
        return {tuple(tokens[i:i + n]) for i in range(len(tokens) - n + 1)}

    ga = grams(_words(a))
    gb = grams(_words(b))
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / float(min(len(ga), len(gb)))


# ---------------------------------------------------------------------------
# output_contract multi-shape parsing
# ---------------------------------------------------------------------------

def contract_fields(contract):
    """Extract the ordered, de-duplicated list of field names from an
    output_contract given in any of the supported shapes:

    - dict            -> non-metadata keys (metadata keys: title, description,
                         type, version, $schema, additionalProperties);
                         "fields"/"required" lists contribute their items;
                         nested "properties"/"outputs" containers are recursed.
    - list            -> string items or {"name": ...} items.
    - {"fields": [...]}   -> the list items.
    - {"required": [...]} -> the list items.

    Multiple sources are unioned (order of first appearance preserved).
    """
    fields = []

    def add(value):
        if isinstance(value, str):
            value = value.strip()
            if value and value not in fields:
                fields.append(value)

    def from_list(lst):
        for item in lst:
            if isinstance(item, str):
                add(item)
            elif isinstance(item, dict):
                add(item.get("name"))

    def walk(node, depth):
        if node is None or depth > 8:
            return
        if isinstance(node, list):
            from_list(node)
            return
        if not isinstance(node, dict):
            return
        if isinstance(node.get("fields"), list):
            from_list(node["fields"])
        if isinstance(node.get("required"), list):
            from_list(node["required"])
        for key, value in node.items():
            if key in METADATA_KEYS or key in ("fields", "required"):
                continue
            if key in ("properties", "outputs") and isinstance(value, (dict, list)):
                walk(value, depth + 1)
                continue
            add(key)

    walk(contract, 0)
    return fields


# ---------------------------------------------------------------------------
# Skill directory resolution
# ---------------------------------------------------------------------------

def find_skill_dir():
    """Return the skill root directory: /skills/weekly-skill when it contains
    scripts/ (Harbor runtime), else the parent directory of the scripts/
    directory containing this module."""
    harbor = Path("/skills/weekly-skill")
    try:
        if (harbor / "scripts").is_dir():
            return harbor
    except OSError:
        pass
    try:
        here = Path(__file__).resolve().parent
    except (OSError, NameError):
        return Path.cwd()
    return here.parent if here.name == "scripts" else here


# ---------------------------------------------------------------------------
# Uncertainty / change records
# ---------------------------------------------------------------------------

def add_uncertainty(lst, code, message, severity="warning", scope=None, slide_index=None):
    """Append an objectified uncertainty entry to ``lst`` (in place).

    Entries are de-duplicated on (code, message): an identical existing entry
    is returned instead of appending a duplicate. Returns the entry.
    """
    if not isinstance(lst, list):
        raise TypeError("add_uncertainty target must be a list")
    entry = {
        "code": str(code),
        "severity": str(severity),
        "message": str(message),
    }
    if scope is not None:
        entry["scope"] = str(scope)
    if slide_index is not None:
        entry["slide_index"] = slide_index
    for existing in lst:
        if (isinstance(existing, dict)
                and existing.get("code") == entry["code"]
                and existing.get("message") == entry["message"]):
            return existing
    lst.append(entry)
    return entry


def make_change_record(kind, target, detail, reason):
    """Create a change-record object matching build_report.change_records."""
    return {
        "kind": None if kind is None else str(kind),
        "target": None if target is None else str(target),
        "detail": detail,
        "reason": None if reason is None else str(reason),
    }


# ---------------------------------------------------------------------------
# Geometry capacity estimate
# ---------------------------------------------------------------------------

def estimate_text_capacity(cx_emu, cy_emu, is_title=False):
    """Estimated character capacity of a placeholder box.

    Body boxes: (cx/914400) * (cy/914400) * 14 chars (~14 chars per square
    inch at ~18pt), floored at 20. Title-type boxes: (cx/914400) * 14,
    same floor. Non-numeric input degrades to the floor value.
    """
    try:
        cx = float(cx_emu)
        cy = float(cy_emu)
    except (TypeError, ValueError):
        return MIN_CAPACITY
    if cx < 0:
        cx = 0.0
    if cy < 0:
        cy = 0.0
    if is_title:
        return max(MIN_CAPACITY, int(round((cx / EMU_PER_INCH) * CHARS_PER_SQ_IN)))
    cap = (cx / EMU_PER_INCH) * (cy / EMU_PER_INCH) * CHARS_PER_SQ_IN
    return max(MIN_CAPACITY, int(round(cap)))


# ---------------------------------------------------------------------------
# Process execution / discovery
# ---------------------------------------------------------------------------

def _to_text(value):
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def run_cmd(argv, timeout=120):
    """Run a command, capturing output as UTF-8 (errors replaced).

    Returns {"returncode", "stdout", "stderr", "ok"}. NEVER raises:
    timeouts, missing executables and OS errors are reported in-band with
    ok=False and returncode=None.
    """
    result = {"returncode": None, "stdout": "", "stderr": "", "ok": False}
    try:
        argv = [os.fspath(a) if isinstance(a, os.PathLike) else str(a) for a in argv]
    except Exception as exc:  # noqa: BLE001 - must never raise
        result["stderr"] = "invalid argv: %s" % exc
        return result
    if not argv:
        result["stderr"] = "empty argv"
        return result
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
        result["returncode"] = proc.returncode
        result["stdout"] = _to_text(proc.stdout)
        result["stderr"] = _to_text(proc.stderr)
        result["ok"] = (proc.returncode == 0)
    except subprocess.TimeoutExpired as exc:
        result["stdout"] = _to_text(exc.stdout)
        result["stderr"] = "timeout after %s s; partial stderr: %s" % (
            timeout, _to_text(exc.stderr))
    except FileNotFoundError:
        result["stderr"] = "executable not found: %s" % argv[0]
    except Exception as exc:  # noqa: BLE001 - must never raise
        result["stderr"] = "%s: %s" % (type(exc).__name__, exc)
    return result


def which_any(names):
    """shutil.which wrapper. Accepts a single name or an iterable of names;
    returns {name: resolved_path_or_None}. Never raises."""
    if isinstance(names, (str, os.PathLike)):
        names = [names]
    found = {}
    for name in names:
        key = str(name)
        try:
            found[key] = shutil.which(key)
        except Exception:  # noqa: BLE001 - must never raise
            found[key] = None
    return found


# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------

def now_iso():
    """Current UTC time as an ISO-8601 string with a 'Z' suffix."""
    return (datetime.datetime.now(datetime.timezone.utc)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z"))


def clamp(v, lo, hi):
    """Clamp ``v`` into [lo, hi]. Non-comparable input degrades to ``lo``."""
    try:
        if v < lo:
            return lo
        if v > hi:
            return hi
        return v
    except TypeError:
        return lo

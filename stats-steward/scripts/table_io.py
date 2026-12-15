#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""table_io.py — 表格接入层（仅标准库）。

职责：读入 CSV/TSV 文本表与 SQLite 数据库；处理编码错误、双重编码乱码、
分隔符猜测、哨兵值分类与 Decimal 精确数值解析。绝不修改原始文件。
"""
import csv
import hashlib
import os
import re
import sqlite3
from decimal import Decimal, InvalidOperation

GLOBAL_SENTINELS = ["-999", "-999.0", "NA", "N/A", "na", "n/a",
                    "null", "NULL", "None", "none", "n.d.", "nd", "ND",
                    "NaN", "nan", "missing", "Missing", ""]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def decode_bytes(raw, hint=None):
    cands = ([hint] if hint else []) + ["utf-8-sig", "utf-8", "gb18030"]
    for enc in cands:
        try:
            return raw.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1"), "latin-1"


def mojibake_score(text):
    return sum(1 for c in text if c == "�" or 0x80 <= ord(c) <= 0xFF)


def repair_cell(text):
    """逐单元格修复双重编码乱码；有 CJK 等无法 latin-1 往返的字符则跳过。"""
    if mojibake_score(text) == 0:
        return text, False
    try:
        fixed = text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text, False
    if mojibake_score(fixed) * 2 < mojibake_score(text):
        return fixed, True
    return text, False


def sniff_delimiter(text):
    sample = text[:8192]
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        pass
    lines = [l for l in sample.splitlines() if l.strip()][:20]
    best, best_score = ",", -1
    for cand in [",", ";", "\t", "|"]:
        counts = [l.count(cand) for l in lines]
        if counts and min(counts) > best_score:
            best, best_score = cand, min(counts)
    return best


def parse_number(s):
    """解析数值 → (Decimal|None, 说明)。处理空白、不换行空格、Unicode 负号、
    千分位逗号（仅当模式明确如 1,234.56）、小数逗号（仅当无小数点且单逗号）。"""
    t = s.strip().replace(" ", "").replace(" ", "")
    t = t.replace("−", "-").replace("－", "-")
    if t == "":
        return None, "empty"
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", t):
        t = t.replace(",", "")
    elif re.fullmatch(r"-?\d+,\d+", t):
        t = t.replace(",", ".")
    try:
        return Decimal(t), "ok"
    except InvalidOperation:
        return None, "not_numeric"


def classify_cell(s, extra_sentinels=None):
    """返回 (kind, Decimal|None)。kind ∈ number / sentinel / empty / text。"""
    if s is None:
        return "empty", None
    t = str(s).strip()
    if t == "":
        return "empty", None
    sent = set(GLOBAL_SENTINELS) | set(extra_sentinels or [])
    if t in sent:
        return "sentinel", None
    v, why = parse_number(t)
    if v is not None:
        return "number", v
    return "text", None


def read_csv_table(path, encoding_hint=None, extra_sentinels=None):
    """返回 dict: columns, rows(list of list str), encoding, delimiter,
    mojibake_repaired_cells, sha256。"""
    with open(path, "rb") as f:
        raw = f.read()
    text, enc = decode_bytes(raw, encoding_hint)
    delim = sniff_delimiter(text)
    reader = csv.reader(text.splitlines(), delimiter=delim)
    rows = [r for r in reader if any(c.strip() for c in r)]
    repaired = 0
    clean_rows = []
    for r in rows:
        nr = []
        for c in r:
            c2, fixed = repair_cell(c)
            if fixed:
                repaired += 1
            nr.append(c2)
        clean_rows.append(nr)
    columns = clean_rows[0] if clean_rows else []
    return {"columns": [c.strip() for c in columns],
            "rows": clean_rows[1:] if clean_rows else [],
            "encoding": enc, "delimiter": delim,
            "mojibake_repaired_cells": repaired,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "path": os.path.abspath(path), "kind": "csv"}


def inspect_sqlite(path):
    """列出 SQLite 数据库的表与字段结构（只读）。"""
    uri = "file:" + os.path.abspath(path).replace("\\", "/") + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        tables = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        info = {}
        for t in tables:
            cols = con.execute(f"PRAGMA table_info(\"{t}\")").fetchall()
            n = con.execute(f"SELECT COUNT(*) FROM \"{t}\"").fetchone()[0]
            info[t] = {"columns": [{"name": c[1], "decl_type": c[2],
                                    "notnull": bool(c[3]), "pk": bool(c[5])}
                                   for c in cols],
                       "row_count": n}
        return {"path": os.path.abspath(path), "tables": info,
                "sha256": sha256_file(path)}
    finally:
        con.close()


def read_sqlite_table(path, table, limit=None):
    """只读导出 SQLite 表为行记录（值转 str，None 保留为 None 由上层判 empty）。"""
    uri = "file:" + os.path.abspath(path).replace("\\", "/") + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        cols = [c[1] for c in con.execute(f"PRAGMA table_info(\"{table}\")")]
        sql = f"SELECT * FROM \"{table}\"" + (f" LIMIT {int(limit)}" if limit else "")
        rows = con.execute(sql).fetchall()
        return {"columns": cols,
                "rows": [[("" if v is None else str(v)) for v in r] for r in rows],
                "encoding": "sqlite", "delimiter": None,
                "mojibake_repaired_cells": 0,
                "sha256": sha256_file(path),
                "path": os.path.abspath(path), "kind": "sqlite", "table": table}
    finally:
        con.close()


def detect_column_types(columns, rows, extra_sentinels=None):
    """按内容推断字段类型：numeric / categorical / text / empty。"""
    out = {}
    for ci, name in enumerate(columns):
        kinds = {"number": 0, "sentinel": 0, "empty": 0, "text": 0}
        samples = []
        for r in rows:
            if ci >= len(r):
                kinds["empty"] += 1
                continue
            k, _ = classify_cell(r[ci], extra_sentinels)
            kinds[k] += 1
            if len(samples) < 3 and r[ci].strip():
                samples.append(r[ci].strip())
        n_vals = kinds["number"] + kinds["text"]
        if n_vals == 0:
            ctype = "empty"
        elif kinds["number"] / max(n_vals, 1) >= 0.9:
            ctype = "numeric"
        else:
            uniq = set()
            for r in rows:
                if ci < len(r) and r[ci].strip():
                    uniq.add(r[ci].strip())
                if len(uniq) > 50:
                    break
            ctype = "categorical" if len(uniq) <= 50 else "text"
        out[name] = {"type": ctype, "counts": kinds, "samples": samples}
    return out

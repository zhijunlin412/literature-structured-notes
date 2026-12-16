#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""inspect_input.py — 输入侦察（只读）。

扫描指定目录（或单个文件），识别 CSV/TSV 文本表与 SQLite 数据库，
输出每个数据源的：编码/分隔符/乱码修复数、行数、字段清单、推断类型、
哨兵值分布、精确重复行数、可疑大数（可能单位问题）等事实。
Agent 据此 + task.md/数据字典编写 plan.json，不猜数据内容。

用法：
  python inspect_input.py --dir /input [--out inspection.json]
  python inspect_input.py --file data.csv [--table tbl --sqlite]
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import table_io as tio

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DATA_EXT = {".csv", ".tsv", ".txt", ".dat"}
DB_EXT = {".db", ".sqlite", ".sqlite3"}


def profile_table(tab, max_dup_scan=200000):
    cols, rows = tab["columns"], tab["rows"]
    types = tio.detect_column_types(cols, rows)
    # 精确重复行（整行内容一致）
    seen, dups = {}, 0
    for r in rows[:max_dup_scan]:
        key = "\x1f".join(r)
        if key in seen:
            dups += 1
        else:
            seen[key] = 1
    # 每字段可疑统计
    col_notes = {}
    for ci, name in enumerate(cols):
        note = {}
        vals = []
        for r in rows:
            if ci < len(r):
                k, v = tio.classify_cell(r[ci])
                if k == "number":
                    vals.append(float(v))
        if vals:
            big = sum(1 for v in vals if abs(v) >= 100000)
            if big:
                note["suspicious_large_values"] = big
            note["min"], note["max"] = min(vals), max(vals)
        if note:
            col_notes[name] = note
    return {"row_count": len(rows), "column_count": len(cols),
            "exact_duplicate_rows": dups,
            "columns": types, "column_notes": col_notes,
            "encoding": tab["encoding"], "delimiter": tab["delimiter"],
            "mojibake_repaired_cells": tab["mojibake_repaired_cells"],
            "sha256": tab["sha256"]}


def scan_file(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in DB_EXT:
        info = tio.inspect_sqlite(path)
        tables = {}
        for tname in info["tables"]:
            tab = tio.read_sqlite_table(path, tname)
            tables[tname] = profile_table(tab)
        return {"kind": "sqlite", "path": info["path"], "sha256": info["sha256"],
                "tables": tables}
    tab = tio.read_csv_table(path)
    return {"kind": "csv", "path": tab["path"], **profile_table(tab)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", help="扫描目录（非递归）")
    ap.add_argument("--file", help="扫描单个文件（可重复）", action="append")
    ap.add_argument("--out", help="inspection.json 输出路径", default=None)
    args = ap.parse_args()

    files = []
    if args.dir:
        for name in sorted(os.listdir(args.dir)):
            p = os.path.join(args.dir, name)
            if os.path.isfile(p) and os.path.splitext(name)[1].lower() in DATA_EXT | DB_EXT:
                files.append(p)
    for f in args.file or []:
        files.append(f)
    if not files:
        print("未发现数据文件（支持 csv/tsv/txt/dat/db/sqlite）", file=sys.stderr)
        sys.exit(2)

    result = {"files": {}, "errors": {}}
    for p in files:
        try:
            result["files"][os.path.basename(p)] = scan_file(p)
        except Exception as e:
            result["errors"][p] = f"{type(e).__name__}: {e}"

    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"written: {args.out}")
    # 控制台摘要
    for name, info in result["files"].items():
        if info["kind"] == "csv":
            print(f"[csv] {name}: {info['row_count']}行 x {info['column_count']}列, "
                  f"编码={info['encoding']}, 精确重复行={info['exact_duplicate_rows']}")
        else:
            for t, ti in info["tables"].items():
                print(f"[sqlite] {name}::{t}: {ti['row_count']}行 x "
                      f"{ti['column_count']}列, 精确重复行={ti['exact_duplicate_rows']}")
    for p, e in result["errors"].items():
        print(f"[error] {p}: {e}", file=sys.stderr)


if __name__ == "__main__":
    main()

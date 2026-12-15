#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""clean_table.py — 确定性科研表格清洗流水线（仅标准库）。

输入：原始表格文件（CSV/TSV 等文本表格，可有编码/存储故障）+ rules.json（由 Agent
按数据字典与清洗工单编写）。输出：cleaned.csv、change_log.jsonl、field_issues.json、
duplicates.json、quality_report.md、run_manifest.json。

铁律（与工单约定一致）：
- 不填补缺失值、不推断总体统计；缺失/非法值只标记，策略由 rules 显式给出。
- 一切修改写入 change_log（可逆：记旧值、新值、规则、理由）。
- quality_report.md 的数字由脚本从实际产物重算并自检，保证与结果表一致。
"""
import argparse
import csv
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

VERSION = "1.0.0"

GLOBAL_SENTINELS = ["-999", "-999.0", "NA", "N/A", "na", "n/a", "null", "NULL",
                    "None", "none", "n.d.", "nd", "ND", "n/a."]
DEFAULT_MISSING_SEMANTICS = {"-999": "entry_missing", "-999.0": "entry_missing",
                             "n.d.": "not_detected", "nd": "not_detected", "ND": "not_detected"}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def decode_bytes(raw, hint=None):
    """按候选编码解码；返回 (text, encoding)。"""
    cands = ([hint] if hint else []) + ["utf-8-sig", "utf-8", "gb18030"]
    for enc in cands:
        try:
            return raw.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("latin-1"), "latin-1"


def mojibake_score(text):
    """可疑乱码字符计数：U+0080–U+00FF（双重编码 UTF-8 的典型足迹）与替换符。"""
    return sum(1 for c in text if c == "�" or 0x80 <= ord(c) <= 0xFF)


def repair_mojibake(text):
    """尝试修复 UTF-8 被误按 latin-1 解码后再存成 UTF-8 的双重编码。返回 (text, repaired)。"""
    before = mojibake_score(text)
    if before == 0:
        return text, False
    try:
        fixed = text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text, False
    if mojibake_score(fixed) * 2 < before:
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


def norm_key(v):
    return re.sub(r"[\s_\-]+", "", v.strip().lower())


def parse_number(s, thousands_sep=None, decimal_comma=False):
    """返回 (Decimal, normalized_str)。规范化：去空白/不换行空格、Unicode 负号→ASCII、
    千分位/小数逗号按显式配置。normalized_str 供留痕对照。"""
    t = s.strip().replace(" ", "").replace(" ", "")
    t = t.replace("−", "-").replace("－", "-")  # Unicode 负号/全角连字符 → ASCII
    if decimal_comma:
        t = t.replace(".", "").replace(",", ".")
    elif thousands_sep:
        t = t.replace(thousands_sep, "")
    return Decimal(t), t


def fmt_num(x):
    """Decimal 的十进制精确表示（如 2.1×0.001=0.0021），不产生二进制浮点噪声。"""
    return format(x.normalize(), "f")


class TableResult:
    def __init__(self, name):
        self.name = name
        self.change_log = []          # list of dict
        self.issues = {}              # field -> {missing:{cat:n}, out_of_range:n, invalid:n, converted:n, unknown_unit:n}
        self.duplicate_groups = []    # {key, rows, kept_row, dropped_rows, policy, kind}
        self.encoding = None
        self.mojibake_repaired = False
        self.delimiter = None
        self.rows_in = 0
        self.rows_out = 0
        self.columns = []
        self.cleaned_rows = []        # list of dict (canonical columns)
        self.row_idx = []             # cleaned_rows 对应的原始数据行号
        self.notes = []

    def log(self, row, column, action, old, new, rule, reason):
        self.change_log.append({"row": row, "column": column, "action": action,
                                "old": old, "new": new, "rule": rule, "reason": reason})

    def issue(self, field):
        return self.issues.setdefault(field, {"missing": {}, "out_of_range": 0,
                                              "invalid": 0, "converted": 0, "unknown_unit": 0})


def clean_one_table(path, rules, tr: TableResult):
    raw = open(path, "rb").read()
    text, enc = decode_bytes(raw, rules.get("encoding_hint"))
    tr.encoding = enc
    tr.log("-", "-", "encoding", None, enc, "decode_bytes",
           "按候选编码解码" + ("（rules 指定）" if rules.get("encoding_hint") else ""))
    delim = sniff_delimiter(text)
    tr.delimiter = {"\t": "TAB"}.get(delim, delim)
    reader = csv.reader(io_text(text), delimiter=delim)
    rows = [r for r in reader if any(c.strip() for c in r)]
    # 单元格级 mojibake 修复（可处理混合内容：部分单元格双重编码、部分为正常 CJK；
    # 合法的 latin-1 单元字符如 µ、é 无法通过 utf-8 解码校验，不会被误改）
    repaired_cells = 0
    for ridx, r in enumerate(rows):
        for cidx, cell in enumerate(r):
            fixed, did = repair_mojibake(cell)
            if did:
                rows[ridx][cidx] = fixed
                repaired_cells += 1
                tr.log(ridx, f"col{cidx}", "mojibake_repair", cell, fixed,
                       "repair_mojibake", "双重编码单元格，按可逆映射还原")
    if repaired_cells:
        tr.mojibake_repaired = True
    if not rows:
        tr.notes.append("空表：无数据行")
        return
    header = [h.strip() for h in rows[0]]
    data = rows[1:]
    tr.rows_in = len(data)

    column_map = dict(rules.get("column_map", {}))
    canon = [column_map.get(h, h) for h in header]
    tr.columns = canon
    order = rules.get("canonical_columns") or canon
    fields = rules.get("fields", {})
    sent_global = set(rules.get("sentinels_global", GLOBAL_SENTINELS))
    sem_global = dict(DEFAULT_MISSING_SEMANTICS)
    sem_global.update(rules.get("missing_semantics", {}))
    num_cfg = rules.get("number", {})

    cleaned = []
    for i, r in enumerate(data, start=1):
        row = {}
        for h, c in zip(header, canon):
            v = r[header.index(h)] if header.index(h) < len(r) else ""
            row[c] = v.strip()
        cleaned.append((i, row))

    # 1) 重复记录先行识别：被删行的单元格问题不计入字段级清单（其完整内容留在 duplicates.json）
    dup_cfg = rules.get("duplicates", {})
    keys = [k for k in rules.get("key", []) if k in tr.columns]
    dropped_idx = set()
    if keys and dup_cfg.get("enabled", True):
        fuzzy = dup_cfg.get("fuzzy", True)
        keep = dup_cfg.get("keep", "most_complete")
        groups = {}
        for i, row in cleaned:
            k = tuple(norm_key(row[c]) if fuzzy else row[c] for c in keys)
            groups.setdefault(k, []).append((i, row))
        for k, members in groups.items():
            if len(members) < 2:
                continue
            def completeness(m):
                return sum(1 for c in members[0][1] if m[1][c] != "")
            if keep == "first":
                kept = members[0]
            elif keep == "last":
                kept = members[-1]
            else:
                kept = min(members, key=lambda m: (-completeness(m), m[0]))  # 并列取最早出现
            kind = "fuzzy" if any(tuple(row[c] for c in keys) != tuple(kept[1][c] for c in keys)
                                  for _, row in members) else "exact"
            dropped = [m for m in members if m[0] != kept[0]]
            for d in dropped:
                dropped_idx.add(d[0])
            tr.duplicate_groups.append({
                "key": {c: kept[1][c] for c in keys},
                "kind": kind, "rows": [m[0] for m in members],
                "kept_row": kept[0], "dropped_rows": [m[0] for m in dropped],
                "policy": keep,
                "dropped_content": [m[1] for m in dropped]})
            for d in dropped:
                tr.log(d[0], "/".join(keys), "duplicate_drop",
                       json.dumps(d[1], ensure_ascii=False), "",
                       "duplicates", f"与第 {kept[0]} 行构成{kind}重复，策略={keep}，保留更完整记录")
            tr.log(kept[0], "/".join(keys), "duplicate_keep",
                   json.dumps(kept[1], ensure_ascii=False), json.dumps(kept[1], ensure_ascii=False),
                   "duplicates", f"{kind}重复组保留行")
    elif rules.get("key") and not keys:
        tr.notes.append("声明的主键列在表中不存在，跳过重复识别")

    # 2) 逐字段处理（仅保留行）
    for i, row in cleaned:
        if i in dropped_idx:
            continue
        for col in list(row.keys()):
            spec = fields.get(col, {})
            v = row[col]
            ftype = spec.get("type", "string")
            iss = tr.issue(col)
            # 1) 缺失判定：空串或哨兵值；只标记，不填补
            sentinels = set(spec.get("missing", [])) | sent_global
            if v == "" or v in sentinels:
                cat = spec.get("missing_semantics", {}).get(v) or sem_global.get(v, "unspecified_missing")
                if v == "":
                    cat = "blank"
                iss["missing"][cat] = iss["missing"].get(cat, 0) + 1
                tr.log(i, col, "missing_mark", v if v else "(blank)", "", "sentinel",
                       f"缺失（{cat}），按工单不填补，仅标记")
                row[col] = ""
                continue
            # 2) 数值解析
            if ftype in ("float", "int"):
                try:
                    x, x_norm = parse_number(v, num_cfg.get("thousands_sep"),
                                             num_cfg.get("decimal_comma", False))
                    if x_norm != v:
                        tr.log(i, col, "format_normalize", v, x_norm, "number",
                               "数字格式规范化（去千分位/Unicode 负号等），数值不变")
                except (ValueError, InvalidOperation):
                    iss["invalid"] += 1
                    pol = spec.get("invalid_policy", "flag")
                    tr.log(i, col, "invalid_flag", v, v if pol == "flag" else "",
                           "parse_number", f"无法解析为数值，策略={pol}")
                    if pol == "blank":
                        row[col] = ""
                    continue
                if ftype == "int" and x != x.to_integral_value():
                    iss["invalid"] += 1
                    tr.log(i, col, "invalid_flag", v, v, "int_check", "声明为整数但含小数，保留原值并标记")
                    continue
                # 3) 单位换算
                unit_in = None
                usrc = spec.get("unit_source", "rules")
                if usrc.startswith("column:"):
                    ucol = usrc.split(":", 1)[1]
                    unit_in = row.get(ucol, "").strip()
                else:
                    unit_in = spec.get("unit_assumed") or spec.get("unit_out")
                factors = spec.get("unit_in", {})
                if factors and spec.get("unit_out"):
                    if unit_in not in factors:
                        iss["unknown_unit"] += 1
                        tr.log(i, col, "unknown_unit", unit_in, v, "unit_in",
                               "未识别的单位，保留原值，需人工确认")
                    else:
                        factor = factors[unit_in]
                        if float(factor) != 1.0:
                            fdec = Decimal(str(factor))
                            new = x * fdec
                            iss["converted"] += 1
                            tr.log(i, col, "unit_convert", f"{v} {unit_in}",
                                   f"{fmt_num(new)} {spec['unit_out']}", "unit_in",
                                   f"换算系数 {factor}（可逆：新值/{factor} 还原）")
                            x = new
                # 4) 范围/异常判定（物理上下限，来自 QC 规则；只标记）
                lo, hi = (spec.get("range") or [None, None])
                lo = Decimal(str(lo)) if lo is not None else None
                hi = Decimal(str(hi)) if hi is not None else None
                if (lo is not None and x < lo) or (hi is not None and x > hi):
                    iss["out_of_range"] += 1
                    tr.log(i, col, "outlier_flag", fmt_num(x), fmt_num(x), "range",
                           f"超出 QC 范围 [{lo}, {hi}]，保留原值并标记，待人工确认")
                row[col] = fmt_num(x)
            elif ftype == "date":
                ok = False
                for f in spec.get("date_formats", ["%Y-%m-%d", "%Y/%m/%d"]):
                    try:
                        row[col] = datetime.strptime(v, f).strftime("%Y-%m-%d")
                        ok = True
                        break
                    except ValueError:
                        continue
                if not ok:
                    iss["invalid"] += 1
                    tr.log(i, col, "invalid_flag", v, v, "date_formats",
                           "日期格式未识别，保留原值并标记")

    # 3) 跨字段顺序校验（可选规则：如 min ≤ mean ≤ max；只标记，不改值）
    for chk_rule in rules.get("row_checks", []):
        if chk_rule.get("type") != "order":
            continue
        cols = chk_rule["columns"]
        for i, row in cleaned:
            if i in dropped_idx:
                continue
            vals, ok_all = [], True
            for c in cols:
                v = row.get(c, "")
                if v == "":
                    ok_all = False
                    break
                try:
                    vals.append(Decimal(v))
                except InvalidOperation:
                    ok_all = False
                    break
            if ok_all and any(vals[k] > vals[k + 1] for k in range(len(vals) - 1)):
                tr.log(i, "/".join(cols), "order_flag",
                       " ".join(f"{c}={row[c]}" for c in cols), "", "row_checks",
                       f"跨字段顺序违反：{' ≤ '.join(cols)} 不成立，保留原值并标记")

    final_pairs = [(i, row) for i, row in cleaned if i not in dropped_idx]
    tr.rows_out = len(final_pairs)
    tr.row_idx = [i for i, _ in final_pairs]
    tr.cleaned_rows = [{c: row.get(c, "") for c in order} for _, row in final_pairs]


def io_text(text):
    import io
    return io.StringIO(text)


def write_outputs(tr: TableResult, outdir, rules, rules_path):
    os.makedirs(outdir, exist_ok=True)
    order = rules.get("canonical_columns") or tr.columns
    cleaned_path = os.path.join(outdir, "cleaned.csv")
    with open(cleaned_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=order, extrasaction="ignore")
        w.writeheader()
        for row in tr.cleaned_rows:
            w.writerow(row)
    # 运行标识与审计时间戳（Guo 2023：每次修改须标记日期）
    run_ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    run_id = f"{os.path.splitext(os.path.basename(tr.name))[0]}-" \
             f"{sha256_file(tr.name)[:8]}"
    for e in tr.change_log:
        e.setdefault("run", run_id)
        e.setdefault("ts", run_ts)
    with open(os.path.join(outdir, "change_log.jsonl"), "w", encoding="utf-8") as f:
        for e in tr.change_log:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    # cell_flags.csv：行级动作标记（下游统计与审计用；Beesley 2021 missing indicators 的扩展）
    FLAG_ACTIONS = ("missing_mark", "outlier_flag", "unknown_unit", "invalid_flag",
                    "order_flag", "unit_convert", "format_normalize")
    flag_map = {}
    for e in tr.change_log:
        if e["action"] in FLAG_ACTIONS and isinstance(e["row"], int):
            flag_map.setdefault((e["row"], e["column"]), e["action"])
    keys = [k for k in rules.get("key", []) if k in tr.columns]
    with open(os.path.join(outdir, "cell_flags.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow((keys or ["row_no"]) + [c for c in order if c not in keys])
        for ri, row in zip(tr.row_idx, tr.cleaned_rows):
            w.writerow(([row.get(k, "") for k in keys] or [ri]) +
                       [flag_map.get((ri, c), "") for c in order if c not in keys])
    # units.json：字段→输出单位（机器可读）
    units = {c: spec["unit_out"] for c, spec in rules.get("fields", {}).items()
             if spec.get("unit_out") and c in tr.columns}
    with open(os.path.join(outdir, "units.json"), "w", encoding="utf-8") as f:
        json.dump(units, f, ensure_ascii=False, indent=2)
    # field_issues：补 missing_rate
    issues = {}
    for col in order:
        iss = tr.issues.get(col, {"missing": {}, "out_of_range": 0, "invalid": 0,
                                  "converted": 0, "unknown_unit": 0})
        nmiss = sum(iss["missing"].values())
        issues[col] = dict(iss)
        issues[col]["missing_total"] = nmiss
        issues[col]["missing_rate"] = round(nmiss / tr.rows_out, 4) if tr.rows_out else None
        spec = rules.get("fields", {}).get(col, {})
        if spec.get("unit_out"):
            issues[col]["unit_out"] = spec["unit_out"]
    with open(os.path.join(outdir, "field_issues.json"), "w", encoding="utf-8") as f:
        json.dump(issues, f, ensure_ascii=False, indent=2)
    with open(os.path.join(outdir, "duplicates.json"), "w", encoding="utf-8") as f:
        json.dump(tr.duplicate_groups, f, ensure_ascii=False, indent=2)

    # 一致性自检：从写出的 cleaned.csv 重算，与报告口径核对
    with open(cleaned_path, encoding="utf-8", newline="") as f:
        reread = list(csv.DictReader(f))
    checks = []
    ok = True
    def chk(name, a, b):
        nonlocal ok
        good = (a == b)
        ok = ok and good
        checks.append({"check": name, "expected": a, "actual": b, "pass": good})
    chk("rows_out = 文件数据行数", tr.rows_out, len(reread))
    n_dropped = sum(len(g["dropped_rows"]) for g in tr.duplicate_groups)
    chk("rows_in = rows_out + 重复删除", tr.rows_in, tr.rows_out + n_dropped)
    for col in order:
        empty_in_file = sum(1 for r in reread if (r.get(col) or "") == "")
        rep = issues[col]["missing_total"] + sum(
            1 for e in tr.change_log if e["column"] == col and e["action"] == "invalid_flag"
            and e["new"] == "")
        chk(f"{col} 空单元格 = 缺失+置空非法值", rep, empty_in_file)
    # run_manifest
    manifest = {
        "script": "clean_table.py", "version": VERSION,
        "run_id": run_id,
        "generated_at": run_ts,
        "input_readonly": True,
        "input_file": os.path.basename(tr.name),
        "input_sha256": sha256_file(tr.name),
        "rules_sha256": sha256_file(rules_path),
        "encoding": tr.encoding, "mojibake_repaired": tr.mojibake_repaired,
        "delimiter": tr.delimiter,
        "rows_in": tr.rows_in, "rows_out": tr.rows_out,
        "columns": order,
        "duplicates_dropped": n_dropped,
        "consistency_check": "pass" if ok else "FAIL",
        "notes": tr.notes,
    }
    with open(os.path.join(outdir, "run_manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    # quality_report.md
    L = []
    L.append(f"# 数据质量报告 — {os.path.basename(tr.name)}\n")
    L.append("> 本报告全部数字由 clean_table.py 从实际产物重算，与 cleaned.csv 一致"
             f"（自检：{'通过' if ok else '失败，见下方'}）。\n")
    L.append("## 概览\n")
    L.append(f"| 项 | 值 |\n|---|---|")
    L.append(f"| 输入文件 | {os.path.basename(tr.name)} (sha256 {manifest['input_sha256'][:12]}…) |")
    L.append(f"| 编码 | {tr.encoding}{'，双重编码已修复' if tr.mojibake_repaired else ''} |")
    L.append(f"| 分隔符 | {tr.delimiter} |")
    L.append(f"| 行数（输入→输出） | {tr.rows_in} → {tr.rows_out} |")
    L.append(f"| 重复组 / 删除行 | {len(tr.duplicate_groups)} / {n_dropped} |")
    L.append(f"| 修改记录条数 | {len(tr.change_log)} |")
    if tr.notes:
        L.append(f"| 备注 | {'；'.join(tr.notes)} |")
    L.append("\n## 字段级问题清单\n")
    L.append("| 字段 | 输出单位 | 缺失(分类计数) | 缺失率 | 超范围 | 非法值 | 单位换算 | 未知单位 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for col in order:
        i = issues[col]
        miss = ", ".join(f"{k}:{v}" for k, v in i["missing"].items()) or "0"
        L.append(f"| {col} | {i.get('unit_out','')} | {miss} | "
                 f"{i['missing_rate'] if i['missing_rate'] is not None else ''} | "
                 f"{i['out_of_range']} | {i['invalid']} | {i['converted']} | {i['unknown_unit']} |")
    if tr.duplicate_groups:
        L.append("\n## 重复记录组\n")
        L.append("| 主键 | 类型 | 涉及行 | 保留行 | 删除行 | 策略 |")
        L.append("|---|---|---|---|---|---|")
        for g in tr.duplicate_groups:
            L.append(f"| {json.dumps(g['key'], ensure_ascii=False)} | {g['kind']} | "
                     f"{g['rows']} | {g['kept_row']} | {g['dropped_rows']} | {g['policy']} |")
    L.append("\n## 异常与待人工确认\n")
    pend = [e for e in tr.change_log if e["action"] in ("outlier_flag", "unknown_unit",
                                                       "invalid_flag", "order_flag")]
    if pend:
        for e in pend:
            L.append(f"- 第 {e['row']} 行 `{e['column']}`：{e['action']}，原值 `{e['old']}` — {e['reason']}")
    else:
        L.append("- 无")
    L.append("\n## 一致性自检\n")
    L.append("| 检查项 | 报告值 | 重算值 | 结果 |")
    L.append("|---|---|---|---|")
    for c in checks:
        mark = "✓" if c["pass"] else "✗"
        L.append(f"| {c['check']} | {c['expected']} | {c['actual']} | {mark} |")
    L.append("\n全部逐单元格修改见 `change_log.jsonl`（含旧值/新值/规则/理由/run_id/时间戳，可逆复跑）；"
             "行级动作标记见 `cell_flags.csv`，字段输出单位见 `units.json`。"
             "输入文件只读，未被改写（sha256 见 run_manifest.json）。")
    with open(os.path.join(outdir, "quality_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    return ok, manifest


def main():
    ap = argparse.ArgumentParser(description="确定性科研表格清洗流水线")
    ap.add_argument("--table", action="append", required=True, help="原始表格文件（可多个）")
    ap.add_argument("--rules", required=True, help="rules.json（由数据字典与工单编写）")
    ap.add_argument("--out", required=True, help="输出目录")
    args = ap.parse_args()

    with open(args.rules, encoding="utf-8") as f:
        rules = json.load(f)

    all_ok = True
    manifests = []
    for path in args.table:
        stem = os.path.splitext(os.path.basename(path))[0]
        odir = os.path.join(args.out, stem) if len(args.table) > 1 else args.out
        if not os.path.isfile(path):
            os.makedirs(odir, exist_ok=True)
            with open(os.path.join(odir, "ERROR.json"), "w", encoding="utf-8") as f:
                json.dump({"status": "failed", "reason": f"输入文件不可读: {path}"}, f,
                          ensure_ascii=False, indent=2)
            print(f"[FAIL] 输入文件不可读: {path}")
            all_ok = False
            continue
        tr = TableResult(path)
        clean_one_table(path, rules, tr)
        ok, manifest = write_outputs(tr, odir, rules, args.rules)
        manifests.append(manifest)
        print(f"[{'OK' if ok else 'FAIL'}] {os.path.basename(path)}: "
              f"{tr.rows_in}->{tr.rows_out} 行, 修改 {len(tr.change_log)} 条, "
              f"重复组 {len(tr.duplicate_groups)}, 自检 {'通过' if ok else '失败'}")
        all_ok = all_ok and ok
    sys.exit(0 if all_ok else 3)


if __name__ == "__main__":
    main()

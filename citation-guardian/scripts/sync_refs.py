# -*- coding: utf-8 -*-
"""sync_refs.py — 确定性重排编号并同步正文标记与文末列表。

模型不做算术：合并映射与取舍由 Agent 审定后写在 plan.json 里，
编号重排、正文改写、列表重建全部由本脚本确定性完成。

plan.json:
{
  "merges": [{"survivor": "1", "absorbed": ["6"], "justification": "...", "matched_criteria": [3]}],
  "drop_entries": [{"key": "2", "reason": "全篇未被引用"}],
  "keep_uncited": false
}

用法:
  python sync_refs.py --manuscript manuscript.md --entries entries.json \
      --plan plan.json --out-dir work/sync
输出: manuscript_updated.md（正文标记已重排，文末恰好一份重建的文献表）、
      entries_synced.json（新编号）、change_log.json
"""
import argparse, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from parse_refs import (RE_MARKER, expand_marker, norm,  # noqa: E402
                        read_text_or_fatal, split_reference_section)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

def load_json_or_fatal(path, label):
    """读取 JSON 文件；任何读取/解析失败都 FATAL exit 2，绝不抛 traceback。"""
    try:
        with open(path, encoding="utf-8-sig") as f:
            raw = f.read()
    except OSError as ex:
        print(f"FATAL: 无法读取{label} {path}: {ex}")
        sys.exit(2)
    if not raw.strip():
        print(f"FATAL: {label}为空文件: {path}")
        sys.exit(2)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as ex:
        print(f"FATAL: {label}不是合法 JSON: {path}: {ex}")
        sys.exit(2)

def fmt_synced_entry(e):
    """把结构化条目尽力渲染成一行文献（GB/T 7714 精排由 assemble_refs 完成）。"""
    if e.get("raw"):
        return re.sub(r"\s+", " ", str(e["raw"])).strip()
    parts = []
    auth = e.get("authors")
    if isinstance(auth, list):
        parts.append(", ".join(str(x) for x in auth))
    elif auth:
        parts.append(str(auth))
    if e.get("title"):
        parts.append(str(e["title"]))
    tail = ", ".join(str(e[k]) for k in ("journal", "year", "volume", "issue", "pages") if e.get(k))
    if tail:
        parts.append(tail)
    if e.get("doi"):
        parts.append("DOI: " + str(e["doi"]))
    line = ". ".join(str(p).strip().rstrip(".") for p in parts if str(p).strip())
    return (line + ".") if line else str(e.get("key", "?"))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manuscript", required=True)
    ap.add_argument("--entries", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--out-dir", required=True)
    a = ap.parse_args()

    os.makedirs(a.out_dir, exist_ok=True)
    text = norm(read_text_or_fatal(a.manuscript, "稿件", binary_hint=True))

    raw = load_json_or_fatal(a.entries, "entries.json")
    if isinstance(raw, dict):
        raw = raw.get("entries")
    if not isinstance(raw, list):
        print("FATAL: entries.json 应为条目数组，或含 entries 数组的 JSON 对象:", a.entries)
        sys.exit(2)
    entries = {}
    dup = []
    for i, e in enumerate(raw):
        if not isinstance(e, dict) or e.get("key") is None:
            print(f"FATAL: entries.json 第 {i} 条（0 起）缺 key 字段: {a.entries}")
            sys.exit(2)
        k = str(e["key"])  # JSON int key 统一归一为字符串
        if k in entries:
            dup.append(k)
        entries[k] = e
    if dup:
        print(f"FATAL: entries.json 存在重复 key {sorted(set(dup))}：同号条目无法取舍，请先人工去重: {a.entries}")
        sys.exit(2)

    plan = load_json_or_fatal(a.plan, "plan.json")
    if not isinstance(plan, dict):
        print("FATAL: plan.json 应为 JSON 对象（含 merges / drop_entries）:", a.plan)
        sys.exit(2)
    merges = plan.get("merges") or []
    drops = plan.get("drop_entries") or []

    # 0. plan 引用完整性：指向不存在的条目要清楚报错，不许抛异常
    plan_keys = set()
    for m in merges:
        if not isinstance(m, dict):
            print("FATAL: plan.json merges 元素应为对象（含 survivor / absorbed）")
            sys.exit(2)
        if m.get("survivor") is None:
            print("FATAL: plan.json merges 有条目缺 survivor 字段")
            sys.exit(2)
        plan_keys.add(str(m["survivor"]))
        plan_keys.update(str(x) for x in (m.get("absorbed") or []))
    for d in drops:
        if not isinstance(d, dict) or d.get("key") is None:
            print("FATAL: plan.json drop_entries 有条目缺 key 字段")
            sys.exit(2)
        plan_keys.add(str(d["key"]))
    unknown = plan_keys - set(entries)
    if unknown:
        print(f"FATAL: plan 引用了不存在的条目号 {sorted(unknown)}；entries.json 的 key 必须与稿件引用号一致")
        sys.exit(2)

    # 1. 合并映射：被吸收号 → 保留号
    alias = {}
    for m in merges:
        for ab in (m.get("absorbed") or []):
            alias[str(ab)] = str(m["survivor"])
    dropped = {str(d["key"]) for d in drops}

    # 2. 正文所有被引号（应用合并映射、剔除被删条目）
    def map_num(n):
        k = str(n)
        seen = []
        while k in alias:  # 链式合并兜底（带循环检测）
            if k in seen:
                cyc = " -> ".join(seen[seen.index(k):] + [k])
                print(f"FATAL: 合并映射存在循环（{cyc}），请修正 plan.json 的 merges")
                sys.exit(2)
            seen.append(k)
            k = alias[k]
        if k in dropped:
            return None
        try:
            return int(k)
        except ValueError:
            print(f"FATAL: 合并目标 '{k}' 不是数字编号，无法重排；请检查 plan.json 的 survivor")
            sys.exit(2)

    # 稿件内嵌的文献表段不参与正文标记改写（[1] 是列表标签，不是正文引用）
    body, _refsec = split_reference_section(text)

    order = []  # 首次出现顺序的旧号（映射后）
    def collect(m):
        for n in expand_marker(m.group(1)):
            mn = map_num(n)
            if mn is not None and mn not in order:
                order.append(mn)
        return m.group(0)
    RE_MARKER.sub(collect, body)

    # 2b. 悬空引用预检：正文引号必须 ⊆ 条目 ∪ 方案覆盖，否则清楚报错（不许 KeyError）
    dangling = [mn for mn in order if str(mn) not in entries]
    if dangling:
        print(f"FATAL: 正文引用了文献表中不存在的编号 {dangling}，且合并/删除方案未覆盖；"
              f"请先补齐 entries.json 或修正 plan.json")
        sys.exit(2)

    # 3. 新编号：按首次出现顺序 1..N
    new_no = {old: i + 1 for i, old in enumerate(order)}

    # 4. 改写正文标记（仅限正文部分）
    def rewrite(m):
        nums = []
        for n in expand_marker(m.group(1)):
            mn = map_num(n)
            if mn is not None:
                nums.append(new_no[mn])
        nums = sorted(set(nums))
        if not nums:
            return ""
        # 连续区间压缩：2,3,4 -> 2-4
        ranges, start, prev = [], nums[0], nums[0]
        for n in nums[1:] + [None]:
            if n is not None and n == prev + 1:
                prev = n
                continue
            ranges.append(f"{start}-{prev}" if prev > start else str(start))
            if n is not None:
                start = prev = n
        return "[" + ",".join(ranges) + "]"
    updated_body = RE_MARKER.sub(rewrite, body)

    # 5. 重建条目列表
    synced = []
    for old, new in new_no.items():
        e = dict(entries[str(old)])
        e["old_key"] = str(old)
        e["key"] = str(new)
        synced.append(e)
    synced.sort(key=lambda e: int(e["key"]))
    uncited = [e for k, e in entries.items()
               if k not in alias and k not in dropped
               and (not k.isdigit() or int(k) not in order)]

    # 6. 文末恰好一份重建的文献表（旧的内嵌表已被切出并替换；没有则追加）
    ref_block = "## 参考文献\n\n" + \
        "\n\n".join(f"[{e['key']}] {fmt_synced_entry(e)}" for e in synced) + "\n"
    updated = updated_body.rstrip() + "\n\n" + ref_block

    with open(os.path.join(a.out_dir, "manuscript_updated.md"), "w", encoding="utf-8") as f:
        f.write(updated)
    with open(os.path.join(a.out_dir, "entries_synced.json"), "w", encoding="utf-8") as f:
        json.dump({"entries": synced, "uncited_entries": uncited}, f, ensure_ascii=False, indent=2)
    log = {
        "renumber_map": {str(k): v for k, v in sorted(new_no.items())},
        "merges_applied": merges,
        "dropped": drops,
        "uncited_kept": [e.get("key") for e in uncited],
    }
    with open(os.path.join(a.out_dir, "change_log.json"), "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, indent=2)
    print(f"重排 {len(new_no)} 条（旧→新 {log['renumber_map']}）| 合并 {len(merges)} 组 | "
          f"删除 {len(dropped)} 条 | 未引用保留 {len(uncited)} 条")

if __name__ == "__main__":
    main()

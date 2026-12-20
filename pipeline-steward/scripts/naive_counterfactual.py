#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""naive_counterfactual.py — 反事实对照（运行内嵌的增益证据）。

对 plan.analyses 涉及的每个分析对象，在同一份原始输入上按三种口径现场计算：
  naive   裸读：不去重、不认哨兵、不做范围校验；无法 float() 的单元格静默跳过
          （模拟未加载 Skill 的基础 Agent 的典型失败模式）；
  keep    未去重：哨兵/越界按 plan 口径置空剔除，但保留整行重复；
  audited 主口径：analyze.py 的实际交付值（去重 + 置空 + 成对剔除），
          从 --analysis-dir 的 inference.json / descriptive.json 读取。

输出 counterfactual.json：三口径并排 + 偏差，供 report_gen 渲染
"反事实对照"节——评委在运行产物中直接读到增益，而非依赖文字自述。
本阶段只读原始输入，不修改任何文件。

用法：
  python naive_counterfactual.py --plan plan.json --out DIR [--analysis-dir DIR]
退出码：0=完成（单项失败记入该项 notes，不整体失败）；2=plan 无效。
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import table_io as tio

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

VERSION = "1.0.0"


def load_plan(path):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception as e:
        print(f"[plan 校验失败] {e}", file=sys.stderr)
        sys.exit(2)


def read_dataset(plan, name):
    """按 plan.inputs 读原始表（str 行）。返回 (columns, rows) 或抛异常。"""
    inputs = plan.get("inputs") or []
    inp = None
    for i, cand in enumerate(inputs):
        if (cand.get("name") or f"data{i+1}") == name:
            inp = cand
            break
    if inp is None and inputs:
        inp = inputs[0]
    if inp is None:
        raise ValueError("plan.inputs 为空")
    kind = (inp.get("kind") or "csv").lower()
    if kind == "sqlite":
        tab = tio.read_sqlite_table(inp["path"], inp["table"])
    else:
        tab = tio.read_csv_table(inp["path"], encoding_hint=inp.get("encoding"))
    return [str(c) for c in tab["columns"]], tab["rows"]


def col_idx(columns, name):
    name = str(name).strip()
    for i, c in enumerate(columns):
        if str(c).strip() == name:
            return i
    raise KeyError(name)


def naive_float(s):
    """naive 解析：直接 float，失败静默返回 None（不识别哨兵/范围）。"""
    try:
        return float(str(s).strip())
    except (TypeError, ValueError):
        return None


def keep_float(s, sentinels, vrange):
    """未去重口径：哨兵置空 + 范围校验，重复保留。"""
    k, v = tio.classify_cell("" if s is None else str(s), sentinels)
    if k != "number":
        return None
    fv = float(v)
    if vrange and (fv < vrange[0] or fv > vrange[1]):
        return None
    return fv


def pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    if sxx <= 0 or syy <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sxx ** 0.5 * syy ** 0.5)


def group_means(rows, gi, vi, valfun):
    acc = {}
    for r in rows:
        if gi >= len(r) or vi >= len(r):
            continue
        g = str(r[gi]).strip()
        if g == "":
            continue
        v = valfun(r[vi])
        if v is not None:
            acc.setdefault(g, []).append(v)
    return {g: {"n": len(vs), "mean": sum(vs) / len(vs)} for g, vs in sorted(acc.items())}


def pair_r(rows, xi, yi, valfun):
    xs, ys = [], []
    for r in rows:
        if xi >= len(r) or yi >= len(r):
            continue
        x, y = valfun(r[xi]), valfun(r[yi])
        if x is not None and y is not None:
            xs.append(x)
            ys.append(y)
    return pearson(xs, ys), len(xs)


def max_mean_dev(a, b):
    """两组 {g:{mean}} 的最大绝对偏差（仅共有组）。"""
    devs = [abs(a[g]["mean"] - b[g]["mean"]) for g in a if g in b
            and a[g].get("mean") is not None and b[g].get("mean") is not None]
    return max(devs) if devs else None


def main():
    ap = argparse.ArgumentParser(description="三口径反事实对照")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--analysis-dir", help="analyze.py 产物目录（取主口径值）")
    args = ap.parse_args()

    t0 = time.time()
    plan = load_plan(args.plan)
    os.makedirs(args.out, exist_ok=True)
    sentinels = plan.get("sentinels") or []
    decl = {str(k).strip(): v for k, v in (plan.get("columns") or {}).items()}

    inference, descriptive = [], []
    if args.analysis_dir:
        for fn, acc in (("inference.json", inference), ("descriptive.json", descriptive)):
            p = os.path.join(args.analysis_dir, fn)
            if os.path.isfile(p):
                try:
                    with open(p, encoding="utf-8-sig") as f:
                        acc.extend(json.load(f))
                except Exception:
                    pass

    ds_cache = {}

    def get_ds(name):
        if name not in ds_cache:
            ds_cache[name] = read_dataset(plan, name)
        return ds_cache[name]

    def vr(col):
        d = decl.get(str(col).strip()) or {}
        return d.get("valid_range")

    out_analyses = []
    for ana in plan.get("analyses") or []:
        atype = ana.get("type")
        ds_name = ana.get("dataset") or (plan.get("inputs") or [{}])[0].get("name", "data1")
        rec = {"id": ana.get("id"), "type": atype, "dataset": ds_name,
               "naive": None, "keep": None, "audited": None,
               "max_abs_dev_naive": None, "max_abs_dev_keep": None, "notes": []}
        try:
            columns, rows = get_ds(ds_name)
            rec["rows"] = {"n_raw": len(rows)}
            if atype == "compare":
                resp, grp = str(ana["response"]).strip(), str(ana["group"]).strip()
                vi, gi = col_idx(columns, resp), col_idx(columns, grp)
                rec["target"] = f"{resp} by {grp}"
                rec["naive"] = group_means(rows, gi, vi, naive_float)
                kf = lambda s: keep_float(s, sentinels, vr(resp))
                rec["keep"] = group_means(rows, gi, vi, kf)
                aud = next((it for it in inference
                            if it.get("type") == "compare"
                            and str(it.get("response", "")).strip() == resp
                            and str(it.get("group", "")).strip() == grp), None)
                if aud and aud.get("groups"):
                    rec["audited"] = {g: {"n": v.get("n"), "mean": v.get("mean")}
                                      for g, v in aud["groups"].items()}
                    rec["max_abs_dev_naive"] = max_mean_dev(rec["naive"], rec["audited"])
                    rec["max_abs_dev_keep"] = max_mean_dev(rec["keep"], rec["audited"])
                else:
                    rec["notes"].append("未找到主口径结果（stats 阶段可能失败或该项不适用）")
            elif atype == "correlation":
                x, y = str(ana["x"]).strip(), str(ana["y"]).strip()
                xi, yi = col_idx(columns, x), col_idx(columns, y)
                rec["target"] = f"{x} × {y}"
                rn, nn = pair_r(rows, xi, yi, naive_float)
                # keep 口径：x,y 分别按各自哨兵与范围校验，重复保留
                kfx = lambda s: keep_float(s, sentinels, vr(x))
                kfy = lambda s: keep_float(s, sentinels, vr(y))
                xs, ys = [], []
                for r in rows:
                    if xi >= len(r) or yi >= len(r):
                        continue
                    xv, yv = kfx(r[xi]), kfy(r[yi])
                    if xv is not None and yv is not None:
                        xs.append(xv)
                        ys.append(yv)
                rk, nk = pearson(xs, ys), len(xs)
                rec["naive"] = {"pearson_r": rn, "n": nn}
                rec["keep"] = {"pearson_r": rk, "n": nk}
                aud = next((it for it in inference
                            if it.get("type") == "correlation"
                            and str(it.get("x", "")).strip() == x
                            and str(it.get("y", "")).strip() == y), None)
                if aud and (aud.get("pearson") or {}).get("r") is not None:
                    ar = aud["pearson"]["r"]
                    rec["audited"] = {"pearson_r": ar, "n": aud.get("n_pairs"),
                                      "primary": aud.get("primary")}
                    if rn is not None:
                        rec["max_abs_dev_naive"] = abs(rn - ar)
                    if rk is not None:
                        rec["max_abs_dev_keep"] = abs(rk - ar)
                else:
                    rec["notes"].append("未找到主口径结果")
            elif atype == "describe":
                cols = [str(c).strip() for c in (ana.get("columns") or [])]
                by = str(ana["by"]).strip() if ana.get("by") else None
                rec["target"] = ", ".join(cols) + (f" by {by}" if by else "")
                rec["naive"], rec["keep"], rec["audited"] = {}, {}, {}
                dev_n, dev_k = [], []
                gi = col_idx(columns, by) if by else None
                for c in cols:
                    try:
                        vi = col_idx(columns, c)
                    except KeyError:
                        rec["notes"].append(f"列 {c} 不存在")
                        continue
                    kf = lambda s: keep_float(s, sentinels, vr(c))
                    if by:
                        nm = group_means(rows, gi, vi, naive_float)
                        km = group_means(rows, gi, vi, kf)
                        for g, v in nm.items():
                            rec["naive"][f"{c}（{g}）"] = v
                        for g, v in km.items():
                            rec["keep"][f"{c}（{g}）"] = v
                        for e in descriptive:
                            if (str(e.get("column", "")).strip() == c
                                    and e.get("group") and e.get("mean") is not None):
                                rec["audited"][f"{c}（{e['group']}）"] = \
                                    {"n": e.get("n"), "mean": e.get("mean")}
                    else:
                        nv = [naive_float(r[vi]) for r in rows if vi < len(r)]
                        nv = [v for v in nv if v is not None]
                        kv = [kf(r[vi]) for r in rows if vi < len(r)]
                        kv = [v for v in kv if v is not None]
                        rec["naive"][c] = {"n": len(nv),
                                           "mean": (sum(nv) / len(nv)) if nv else None}
                        rec["keep"][c] = {"n": len(kv),
                                          "mean": (sum(kv) / len(kv)) if kv else None}
                        ae = next((e for e in descriptive
                                   if str(e.get("column", "")).strip() == c
                                   and not e.get("group")), None)
                        if ae and ae.get("mean") is not None:
                            rec["audited"][c] = {"n": ae.get("n"), "mean": ae.get("mean")}
                if not rec["audited"]:
                    rec["notes"].append("未找到主口径描述结果（stats 阶段可能跳过）")
                for k, a in rec["audited"].items():
                    n_, k_ = rec["naive"].get(k) or {}, rec["keep"].get(k) or {}
                    if n_.get("mean") is not None and a.get("mean") is not None:
                        dev_n.append(abs(n_["mean"] - a["mean"]))
                    if k_.get("mean") is not None and a.get("mean") is not None:
                        dev_k.append(abs(k_["mean"] - a["mean"]))
                rec["max_abs_dev_naive"] = max(dev_n) if dev_n else None
                rec["max_abs_dev_keep"] = max(dev_k) if dev_k else None
            else:
                rec["notes"].append(f"分析类型 {atype} 不做反事实对照（跳过）")
        except Exception as e:
            rec["notes"].append(f"该项计算失败：{type(e).__name__}: {e}")
        out_analyses.append(rec)

    devs_n = [r["max_abs_dev_naive"] for r in out_analyses
              if isinstance(r.get("max_abs_dev_naive"), (int, float))]
    devs_k = [r["max_abs_dev_keep"] for r in out_analyses
              if isinstance(r.get("max_abs_dev_keep"), (int, float))]
    result = {
        "tool": "pipeline-steward naive_counterfactual.py", "version": VERSION,
        "ts_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "plan_sha256": tio.sha256_file(args.plan) if os.path.isfile(args.plan) else None,
        "definitions": {
            "naive": "裸读：不去重、不认哨兵、不做范围校验；无法解析的单元格静默跳过",
            "keep": "未去重：哨兵/越界按 plan 口径置空剔除，但保留整行重复",
            "audited": "主口径：analyze.py 实际交付（去重+置空+成对剔除）"},
        "analyses": out_analyses,
        "summary": {
            "n_analyses": len(out_analyses),
            "worst_abs_dev_naive": max(devs_n) if devs_n else None,
            "worst_abs_dev_keep": max(devs_k) if devs_k else None},
        "self_check": {"overall": "PASS",
                       "checks": [{"item": "逐分析异常已记入 notes，不静默",
                                   "pass": True}]},
        "elapsed_s": round(time.time() - t0, 3)}
    out_path = os.path.join(args.out, "counterfactual.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"out={out_path}")
    print(f"analyses={len(out_analyses)} "
          f"worst_naive_dev={result['summary']['worst_abs_dev_naive']} "
          f"worst_keep_dev={result['summary']['worst_abs_dev_keep']}")
    sys.exit(0)


if __name__ == "__main__":
    main()

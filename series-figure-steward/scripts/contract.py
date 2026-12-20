#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""contract.py — case.json / output_contract / style.json 方言宽容解析与 result.json 组装。

纪律：
- case_id 逐字复制，多别名探测（case_id/id/case.case_id/meta.case_id/case.id）。
- output_contract 方言：字段名列表 / {fields:[...]} / {required:[...]} /
  {required_fields:[...]} / {field:{type,required,..}} / {properties:{...}}（JSON Schema 风）。
- 填不了的必填字段置 null 并列入 unresolved_required_fields，status 自动降 partial；
  绝不编造字段值。status 由核验结论推导，不手写 success。
"""
import json
import os
import re

CASE_ID_KEYS = ("case_id", "caseId", "id", "name")
CONTRACT_KEYS = ("output_contract", "contract", "outputs", "output", "deliverables")
REQUIRED_LIST_KEYS = ("required", "required_fields", "mandatory", "fields")
FIELD_NAME_KEYS = ("name", "field", "key", "path", "file", "filename", "file_name")


def read_json(path):
    with open(path, "rb") as f:
        return json.loads(f.read().decode("utf-8-sig"))


def write_json(path, obj):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def find_case_id(case):
    if not isinstance(case, dict):
        return None
    for k in CASE_ID_KEYS:
        v = case.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    for wrap in ("case", "meta", "metadata", "info"):
        sub = case.get(wrap)
        if isinstance(sub, dict):
            for k in CASE_ID_KEYS:
                v = sub.get(k)
                if isinstance(v, str) and v.strip():
                    return v.strip()
    return None


def find_contract(case):
    if not isinstance(case, dict):
        return None
    for k in CONTRACT_KEYS:
        if k in case and case[k]:
            return case[k]
    for wrap in ("case", "task", "spec"):
        sub = case.get(wrap)
        if isinstance(sub, dict):
            for k in CONTRACT_KEYS:
                if k in sub and sub[k]:
                    return sub[k]
    return None


def parse_contract_fields(contract):
    """把各种方言的 output_contract 归一为 [(field_name, spec_dict), ...]（保序）。"""
    fields = []
    if contract is None:
        return fields
    if isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                fields.append((item, {"required": True}))
            elif isinstance(item, dict):
                name = None
                for k in FIELD_NAME_KEYS:
                    if isinstance(item.get(k), str):
                        name = item[k]
                        break
                if name is None and len(item) == 1:
                    name = next(iter(item))
                if name:
                    spec = dict(item)
                    spec.setdefault("required", True)
                    fields.append((name, spec))
        return fields
    if isinstance(contract, dict):
        for lk in REQUIRED_LIST_KEYS:
            if isinstance(contract.get(lk), list):
                for item in contract[lk]:
                    if isinstance(item, str):
                        fields.append((item, {"required": True}))
                    elif isinstance(item, dict):
                        name = next((item[k] for k in FIELD_NAME_KEYS
                                     if isinstance(item.get(k), str)), None)
                        if name:
                            spec = dict(item)
                            spec.setdefault("required", True)
                            fields.append((name, spec))
                if fields:
                    return fields
        props = contract.get("properties")
        if isinstance(props, dict):
            req = set(contract.get("required", [])) if isinstance(contract.get("required"), list) else set()
            for name, spec in props.items():
                spec = spec if isinstance(spec, dict) else {}
                fields.append((name, {"required": name in req or spec.get("required", False),
                                      **spec}))
            return fields
        # 顶层 {field: spec} 形态
        for name, spec in contract.items():
            if name in ("description", "note", "notes", "version"):
                continue
            if isinstance(spec, dict):
                fields.append((name, {"required": bool(spec.get("required", True)), **spec}))
            elif isinstance(spec, str):
                fields.append((name, {"required": True, "type": spec}))
        return fields
    return fields


# ---------------------------------------------------------------- style.json → IR

PALETTE_HINTS = ("palette", "colors", "colours", "color_palette", "series_colors",
                 "categorical")
GRAY_HINTS = ("grays", "greys", "gray_scale", "greys_scale", "neutral")
FONT_HINTS = ("font", "fonts", "font_family", "typeface", "fontFamily", "typography")
SIZE_HINTS = ("font_sizes", "fontSizes", "sizes", "font_size_tiers")
WIDTH_HINTS = ("stroke_widths", "line_widths", "strokeWidths", "linewidths", "widths")
COLORMAP_HINTS = ("color_map", "colour_map", "colormap", "color_mapping", "replace_colors")
BG_HINTS = ("background", "background_color", "bg", "canvas_background")
TYPECOLOR_HINTS = ("categories", "category_colors", "object_types", "type_colors",
                   "object_colors")


def _is_hex_key(k):
    return bool(re.match(r"^#([0-9a-fA-F]{3,8})$", str(k).strip())) or \
        bool(re.match(r"^rgba?\(", str(k).strip()))


def _flatten_colors(obj, out):
    """从任意嵌套结构里收集颜色字符串。"""
    if isinstance(obj, str):
        if re.match(r"^#([0-9a-fA-F]{3,8})$", obj.strip()) or \
           re.match(r"^rgba?\(", obj.strip()) or obj.strip().lower() in (
               "black", "white", "gray", "grey", "red", "blue", "green", "orange",
               "purple", "brown", "navy", "teal", "olive"):
            out.append(obj.strip())
    elif isinstance(obj, dict):
        for v in obj.values():
            _flatten_colors(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _flatten_colors(v, out)


def _flatten_numbers(obj, out):
    if isinstance(obj, (int, float)):
        out.append(float(obj))
    elif isinstance(obj, str):
        m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(px|pt)?\s*$", obj)
        if m:
            out.append(float(m.group(1)))
    elif isinstance(obj, dict):
        for v in obj.values():
            _flatten_numbers(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _flatten_numbers(v, out)


def normalize_style_ir(style_json, observed_stats=None):
    """style.json（任意方言）→ 本包 IR；返回 (ir, coverage)。

    coverage 记录 style.json 每个顶层键 mapped/UNMAPPED，UNMAPPED 键进 ir["unmapped"]
    供模型审阅时决定 custom color_map，绝不静默丢弃。
    """
    ir = {"palette": [], "grays": [], "color_map": {}, "font_family": None,
          "font_sizes": [], "stroke_widths": [], "background": None,
          "type_colors": {}, "type_colors_loose": {}, "font_levels": {},
          "snap": {"delta_e": 12.0, "font_size_tol": 0.6, "width_tol": 0.4},
          "unmapped": {}}
    coverage = {}
    sj = style_json if isinstance(style_json, dict) else {}
    used_keys = set()

    for hints, target in ((PALETTE_HINTS, "palette"), (GRAY_HINTS, "grays")):
        for h in hints:
            if h in sj:
                v = sj[h]
                # palette 里的背景键单独提取（嵌套方言 {"palette":{"background":..,"colors":[..]}}）
                if isinstance(v, dict):
                    for bk in BG_HINTS:
                        if isinstance(v.get(bk), str) and ir["background"] is None:
                            ir["background"] = v[bk]
                            coverage["{}.{}".format(h, bk)] = "mapped→background"
                    for tk in TYPECOLOR_HINTS:
                        if isinstance(v.get(tk), dict):
                            for kk, vv in v[tk].items():
                                if isinstance(vv, str):
                                    ir["type_colors"][kk] = vv
                            coverage["{}.{}".format(h, tk)] = "mapped→type_colors"
                    if isinstance(v.get("roles"), dict):
                        for kk, vv in v["roles"].items():
                            if isinstance(vv, str):
                                ir["type_colors_loose"][kk] = vv
                        coverage["{}.roles".format(h)] = "mapped→type_colors_loose"
                _flatten_colors(v, ir[target])
                used_keys.add(h)
                coverage[h] = coverage.get(h, "mapped→{}".format(target))
    for h in TYPECOLOR_HINTS:
        if h in sj and isinstance(sj[h], dict):
            for k, v in sj[h].items():
                if isinstance(v, str):
                    ir["type_colors"][k] = v
            used_keys.add(h)
            coverage[h] = "mapped→type_colors"
    for h in COLORMAP_HINTS:
        if h in sj and isinstance(sj[h], dict):
            for k, v in sj[h].items():
                if not isinstance(v, str):
                    continue
                # 全 HEX 键=旧色→新色映射；非 HEX 键=宽松类型色（不驱动强制应用）
                if _is_hex_key(k):
                    ir["color_map"][k] = v
                else:
                    ir["type_colors_loose"][k] = v
            used_keys.add(h)
            coverage[h] = "mapped→color_map/type_colors"
    for h in BG_HINTS:
        if h in sj and isinstance(sj[h], str):
            ir["background"] = sj[h]
            used_keys.add(h)
            coverage[h] = "mapped→background"
    if isinstance(sj.get("canvas"), dict):
        for bk in BG_HINTS:
            if isinstance(sj["canvas"].get(bk), str) and ir["background"] is None:
                ir["background"] = sj["canvas"][bk]
                coverage["canvas.{}".format(bk)] = "mapped→background"
        used_keys.add("canvas")
        coverage.setdefault("canvas", "mapped→canvas")
    for h in FONT_HINTS:
        if h in sj:
            v = sj[h]
            if isinstance(v, str):
                ir["font_family"] = v
            elif isinstance(v, dict):
                fam = v.get("family") or v.get("name") or v.get("font_family")
                if isinstance(fam, str):
                    ir["font_family"] = fam
                nums = []
                _flatten_numbers({k: vv for k, vv in v.items()
                                  if k in ("sizes", "font_sizes", "tiers")}, nums)
                if nums:
                    ir["font_sizes"].extend(nums)
                # 字号层级（typography.levels: figure_title/panel_label/...）
                lv = v.get("levels")
                if isinstance(lv, dict):
                    for lk, lvv in lv.items():
                        if isinstance(lvv, (int, float)):
                            ir["font_levels"][lk] = float(lvv)
                            ir["font_sizes"].append(float(lvv))
            elif isinstance(v, list) and v and isinstance(v[0], str):
                ir["font_family"] = v[0]
            used_keys.add(h)
            coverage[h] = "mapped→font"
    for h in SIZE_HINTS:
        if h in sj:
            _flatten_numbers(sj[h], ir["font_sizes"])
            used_keys.add(h)
            coverage[h] = "mapped→font_sizes"
    for h in WIDTH_HINTS + ("stroke",):
        if h in sj:
            _flatten_numbers(sj[h], ir["stroke_widths"])
            used_keys.add(h)
            coverage[h] = "mapped→stroke_widths"

    for k, v in sj.items():
        if k not in used_keys:
            coverage[k] = "UNMAPPED"
            ir["unmapped"][k] = v

    # 去重保序
    ir["palette"] = list(dict.fromkeys(ir["palette"]))
    ir["grays"] = list(dict.fromkeys(ir["grays"]))
    ir["font_sizes"] = sorted(set(ir["font_sizes"]))
    ir["stroke_widths"] = sorted(set(ir["stroke_widths"]))

    # style.json 未给时的保守回退：用观测统计中的最高频值（记在来源里）
    observed_stats = observed_stats or {}
    src = {}
    if not ir["font_family"]:
        fonts = observed_stats.get("font-family") or {}
        if fonts:
            ir["font_family"] = max(fonts.items(), key=lambda kv: kv[1])[0]
            src["font_family"] = "observed_most_frequent"
    if not ir["palette"]:
        fills = [c for c in (observed_stats.get("fill") or {})
                 if re.match(r"^#", c)]
        ir["palette"] = fills[:8]
        src["palette"] = "observed_fills_top8"
    ir["sources"] = src
    return ir, coverage


# ---------------------------------------------------------------- result.json 组装

# 字段名关键词 → 填充器（从运行产物真实取值；匹配不到 → null + unresolved）
def _fill_field(name, ctx):
    n = name.lower()
    out = ctx["out_dir"]
    rel = lambda p: os.path.relpath(p, out).replace("\\", "/")

    if n in ("case_id", "caseid", "id"):
        return ctx["case_id"], True
    if any(k in n for k in ("figure", "figures", "svg", "artwork", "plots")) and \
       not any(k in n for k in ("config", "style", "map")):
        figs = ctx.get("figures") or []
        return [rel(f) for f in figs], bool(figs)
    if "png" in n or "preview" in n or "raster" in n:
        pngs = ctx.get("pngs") or []
        if pngs:
            return [rel(p) for p in pngs], True
        return None, False
    if any(k in n for k in ("style_config", "style_guide", "style_spec", "stylesheet",
                            "style", "tokens", "theme")):
        p = ctx.get("style_config_path")
        return (rel(p), True) if p else (None, False)
    if any(k in n for k in ("asset_map", "assets_map", "asset_mapping", "assets",
                            "mapping", "asset")):
        p = ctx.get("asset_map_path")
        return (rel(p), True) if p else (None, False)
    if any(k in n for k in ("verif", "consistency", "report", "check", "audit", "qa")):
        p = ctx.get("verification_path")
        return (rel(p), True) if p else (None, False)
    if "status" in n:
        return ctx["status"], True
    if any(k in n for k in ("note", "limit", "uncertain", "comment", "remark")):
        return ctx.get("notes") or "", True
    if "log" in n:
        p = ctx.get("changelog_path")
        return (rel(p), True) if p else (None, False)
    return None, False


def assemble_result(case, ctx):
    """组装 result.json（字典）。ctx 见 series.py assemble 命令。

    永远返回一个合法 dict；异常路径由调用方兜底。
    """
    case_id = ctx.get("case_id") or find_case_id(case)
    contract = find_contract(case)
    fields = parse_contract_fields(contract)

    result = {"case_id": case_id, "status": ctx["status"]}
    unresolved = []
    filled = {}
    for name, spec in fields:
        value, ok = _fill_field(name, ctx)
        if ok:
            filled[name] = value
        else:
            filled[name] = None
            if spec.get("required", True):
                unresolved.append(name)
    result.update(filled)

    # 统一外层信息（不覆盖合同字段）
    result.setdefault("figures", [os.path.relpath(f, ctx["out_dir"]).replace("\\", "/")
                                  for f in (ctx.get("figures") or [])])
    result.setdefault("style_config",
                      os.path.relpath(ctx["style_config_path"], ctx["out_dir"]).replace("\\", "/")
                      if ctx.get("style_config_path") else None)
    if ctx.get("asset_map_path"):
        result.setdefault("asset_map",
                          os.path.relpath(ctx["asset_map_path"], ctx["out_dir"]).replace("\\", "/"))
    if ctx.get("verification_path"):
        result.setdefault("verification",
                          os.path.relpath(ctx["verification_path"], ctx["out_dir"]).replace("\\", "/"))
    result["status"] = ctx["status"]
    if unresolved:
        result["unresolved_required_fields"] = unresolved
        if result["status"] == "success":
            result["status"] = "partial"
    if ctx.get("notes"):
        result.setdefault("notes", ctx["notes"])
    if ctx.get("limits"):
        result.setdefault("limitations", ctx["limits"])
    if ctx.get("contract_path_materialized"):
        result.setdefault("contract_path_materialized",
                          [{"field": n, "path": p}
                           for n, p in ctx["contract_path_materialized"]])
    result["artifacts"] = ctx.get("artifacts") or []
    result["generator"] = "series-figure-steward"
    return result


# ---------------------------------------------------------------- terms.csv 方言

ALIAS_HEADERS = ("variant", "alias", "deprecated", "old_term", "incorrect", "wrong",
                 "source", "from", "旧", "别名")
CANON_HEADERS = ("canonical", "preferred", "target", "new_term", "correct", "standard",
                 "to", "正名", "标准")
PROTECT_HEADERS = ("protected", "protect", "keep", "preserve", "保护")


def read_terms(path):
    """解析 terms.csv → {mode, rules, protected, headers, rows}。

    形态：①含别名/正名列 → replace（执行替换）；
    ②en/zh 或双列无语义头 → glossary（只登记不翻译）；
    ③单列 → checklist（必须原样出现的术语清单）。
    protected 列给出额外保护词（正则或字面量）。
    """
    import csv
    out = {"mode": "glossary", "rules": [], "protected": [], "headers": [], "rows": 0}
    try:
        with open(path, "rb") as f:
            text = f.read().decode("utf-8-sig", errors="replace")
    except Exception:
        return out
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return out
    reader = list(csv.reader(lines))
    header = [h.strip() for h in reader[0]]
    out["headers"] = header
    body = reader[1:]
    # 无表头探测：首行两列都不像已知头词时，把首行当数据
    header_set = {h.lower() for h in header}
    if not (header_set & set(ALIAS_HEADERS) or header_set & set(CANON_HEADERS)
            or header_set & {"en", "zh", "term", "terms"}):
        body = reader
        header = []
        out["headers"] = []
    out["rows"] = len(body)
    low = [h.lower() for h in header]
    ai = next((i for i, h in enumerate(low) if h in ALIAS_HEADERS), None)
    ci = next((i for i, h in enumerate(low) if h in CANON_HEADERS), None)
    pi = next((i for i, h in enumerate(low) if h in PROTECT_HEADERS), None)
    if pi is not None:
        for row in body:
            if pi < len(row) and row[pi].strip():
                out["protected"].append(row[pi].strip())
    if ai is not None and ci is not None and ai != ci:
        out["mode"] = "replace"
        for row in body:
            if ai < len(row) and ci < len(row) and row[ai].strip() and row[ci].strip():
                out["rules"].append((row[ai].strip(), row[ci].strip()))
    elif len(header) == 1 and header:
        out["mode"] = "checklist"
        out["rules"] = [(row[0].strip(), row[0].strip()) for row in body if row and row[0].strip()]
    elif not header and body and all(len(r) <= 2 for r in body):
        out["mode"] = "glossary"
    return out


# ---------------------------------------------------------------- status 词汇映射

STATUS_MAPS = [
    (("ok", "partial", "needs_review", "failed"),
     {"success": "ok", "partial": "partial", "failed": "failed"}),
    (("completed", "partial", "failed"),
     {"success": "completed", "partial": "partial", "failed": "failed"}),
    (("success", "partial", "failed"),
     {"success": "success", "partial": "partial", "failed": "failed"}),
    (("成功", "部分完成", "无法判断", "失败"),
     {"success": "成功", "partial": "部分完成", "failed": "失败"}),
]


def map_status(internal, contract_fields):
    """按合同字段的 enum 提示映射 status 词汇；无提示用 success/partial/failed。"""
    for name, spec in contract_fields or []:
        if "status" not in name.lower():
            continue
        enum = spec.get("enum") or spec.get("values") or spec.get("choices")
        if isinstance(enum, list) and enum:
            for enum_set, mapping in STATUS_MAPS:
                if set(e.lower() if isinstance(e, str) else "" for e in enum) & set(enum_set):
                    return mapping.get(internal, internal)
            return internal
    return internal


# ---------------------------------------------------------------- 合同精确路径物化

def materialize_contract_paths(fields, ctx):
    """合同字段若给精确路径（{"type":"path","value":"exports/xx.svg"}），
    把语义匹配的产物复制到该路径。返回 [(field, rel_path)]（供填充用）。"""
    import shutil
    out_dir = ctx["out_dir"]
    placed = []
    for name, spec in fields:
        if not isinstance(spec, dict):
            continue
        target = spec.get("value") or spec.get("path") or spec.get("file") \
            or spec.get("filename") or spec.get("file_name")
        if not (isinstance(target, str) and re.search(r"\.\w{2,5}$", target)):
            continue
        target = target.replace("\\", "/").lstrip("/")
        if ".." in target.split("/"):
            continue
        low = name.lower() + " " + target.lower()
        src = None
        if any(k in low for k in ("style", "config", "tokens", "guide")) and \
           not any(k in low for k in ("map",)):
            src = ctx.get("style_config_path")
        elif any(k in low for k in ("asset", "map", "reuse")):
            src = ctx.get("asset_map_path")
        elif any(k in low for k in ("verif", "report", "check", "audit")):
            src = ctx.get("verification_path")
        elif target.lower().endswith(".png"):
            stem = target.split("/")[-1].rsplit(".", 1)[0]
            cand = [p for p in (ctx.get("pngs") or [])
                    if p.split("\\")[-1].split("/")[-1].rsplit(".", 1)[0]
                    in (stem, stem.replace("_unified", "").replace("_preview", ""))]
            src = cand[0] if cand else None
        elif target.lower().endswith(".svg"):
            stem = target.split("/")[-1].rsplit(".", 1)[0]
            cand = [f for f in (ctx.get("figures") or [])
                    if f.split("\\")[-1].split("/")[-1].rsplit(".", 1)[0]
                    in (stem, stem.replace("_unified", ""))]
            src = cand[0] if cand else None
        if src and os.path.isfile(src):
            dst = os.path.join(out_dir, target)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.abspath(src) != os.path.abspath(dst):
                shutil.copyfile(src, dst)
            placed.append((name, target))
    return placed

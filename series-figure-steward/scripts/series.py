#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""series.py — 系列图素材与风格统一：统一 CLI（仅标准库）。

子命令（按流水线顺序）：
  doctor    环境探测（渲染器/输入/生图工具线索）→ doctor.json
  inspect   只读侦察（case.json/图稿/素材/style/terms + 逐图样式统计与指纹）→ inspection.json
  plan      确定性生成 style_config.json / asset_map.json / plan.json 草案，并立刻落盘 partial result.json
  unify     应用风格配置 + 素材插入 → 统一后 SVG + change_log.json
  render    SVG → PNG 预览（渲染器降级链；无渲染器如实记录）
  verify    读回核验（重开落盘文件，不做内存自证）→ verification.json + consistency_report.md
  assemble  镜像 output_contract 组装 result.json（partial-safe，可随时重跑）
  run       doctor→inspect→plan→unify→render→verify→assemble 一键串联
  selftest  包内自检（含负向注入：篡改必须被 verify 拦截）

路径约定：--input 默认 /input，--work 默认 /app/work，--out 默认 /app/output。
退出码：0 成功；2 输入问题；3 统一/素材失败；4 核验发现 error；5 合同字段无法填满（partial）。
"""
import argparse
import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import svgkit
import contract
import render_png

IMG_TOOL_HINTS = ("image", "gen", "draw", "seedream", "doubao", "dall", "gpt-image",
                  "banana", "flux", "sd", "stable", "midjourney", "绘图", "生图")
SVG_EXT = (".svg",)
RASTER_EXT = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")


# ---------------------------------------------------------------- 通用

def _read_json(p):
    return contract.read_json(p)


def _write_json(work_or_out, name, obj):
    path = os.path.join(work_or_out, name)
    contract.write_json(path, obj)
    return path


def _list_files(root, exts):
    out = []
    for dirpath, _dirs, files in os.walk(root):
        for fn in files:
            if fn.lower().endswith(exts):
                out.append(os.path.join(dirpath, fn))
    return sorted(out)


ASSET_KEYS = ("asset", "file", "name", "src", "source", "path", "asset_file", "asset_id")


def _asset_refs_from_map(raw):
    """从 assets_map 方言中提取素材文件名引用（不取 target/figure 等字段）。"""
    refs = []
    items = []
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict):
        for wrap in ("bindings", "assets", "map", "items", "mappings"):
            if isinstance(raw.get(wrap), list):
                items = raw[wrap]
                break
        else:
            items = [{"asset": k, "target": v} for k, v in raw.items()]
    for it in items:
        if isinstance(it, str):
            refs.append(it)
        elif isinstance(it, dict):
            for k in ASSET_KEYS:
                v = it.get(k)
                if isinstance(v, str) and v.strip():
                    refs.append(v.strip())
                    break
    return refs


def _find_input_file(input_dir, names):
    for n in names:
        p = os.path.join(input_dir, n)
        if os.path.isfile(p):
            return p
    for dirpath, _dirs, files in os.walk(input_dir):
        for fn in files:
            if fn.lower() in names:
                return os.path.join(dirpath, fn)
    return None


def _status_from(verif):
    if verif is None:
        return "partial"
    errs = sum(1 for c in verif["checks"] if not c["pass"] and c["severity"] == "error")
    warns = sum(1 for c in verif["checks"] if not c["pass"] and c["severity"] == "warning")
    if errs > 0:
        return "partial" if verif.get("figures_produced") else "failed"
    if warns > 0:
        return "partial"
    return "success"


# ---------------------------------------------------------------- doctor

def cmd_doctor(a):
    info = {
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "renderers": render_png.probe_renderers(),
        "input_dir": a.input, "work_dir": a.work, "out_dir": a.out,
        "input_files": sorted(os.listdir(a.input)) if os.path.isdir(a.input) else None,
        "image_tool_hints": [],
    }
    # 生图工具线索：resources.yaml 与环境变量名（只记录名字，不打印值）
    for rel in ("environment/resources.yaml", "resources.yaml", "../environment/resources.yaml"):
        p = os.path.join(a.input, rel)
        if os.path.isfile(p):
            with open(p, "rb") as f:
                txt = f.read().decode("utf-8-sig", errors="replace")
            info["resources_yaml"] = txt[:4000]
            for line in txt.splitlines():
                low = line.lower()
                if any(h in low for h in IMG_TOOL_HINTS):
                    info["image_tool_hints"].append(line.strip()[:200])
    env_hints = [k for k in os.environ if any(h in k.lower() for h in IMG_TOOL_HINTS)
                 and not any(s in k.lower() for s in ("key", "token", "secret", "pass"))]
    info["image_tool_env_names"] = sorted(env_hints)
    _write_json(a.work, "doctor.json", info)
    print(json.dumps({"ok": True, "renderers": info["renderers"],
                      "image_tool_hints": len(info["image_tool_hints"])}, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- inspect

def cmd_inspect(a):
    case_path = _find_input_file(a.input, ("case.json",))
    if not case_path:
        print(json.dumps({"ok": False, "error": "case.json not found in " + a.input}))
        return 2
    case = _read_json(case_path)
    case_id = contract.find_case_id(case)

    task_md = _find_input_file(a.input, ("task.md", "instruction.md"))
    style_path = _find_input_file(a.input, ("style.json", "style_config.json", "styles.json"))
    assets_map_path = _find_input_file(a.input, ("assets_map.json", "asset_map.json",
                                                 "assets.json", "asset_mapping.json"))
    terms_path = _find_input_file(a.input, ("terms.csv", "glossary.csv", "terms.txt"))

    svgs = [p for p in _list_files(a.input, SVG_EXT)]
    rasters = [p for p in _list_files(a.input, RASTER_EXT)]

    # 素材 svg 与图稿 svg 的区分：被 assets_map 的素材字段引用，或在 assets/ 目录下的算素材。
    # 只从 asset/file/name/src/path 等素材键取值，避免 target_figure 等字段误命中图稿。
    asset_files = set()
    asset_name_refs = set()
    if assets_map_path:
        try:
            _am = _read_json(assets_map_path)
            for nm in _asset_refs_from_map(_am):
                asset_name_refs.add(os.path.basename(str(nm)))
                asset_name_refs.add(os.path.splitext(os.path.basename(str(nm)))[0])
            for p in svgs:
                bn = os.path.basename(p)
                if bn in asset_name_refs or os.path.splitext(bn)[0] in asset_name_refs:
                    asset_files.add(os.path.abspath(p))
        except Exception:
            pass
    for p in svgs:
        if os.sep + "assets" + os.sep in os.path.abspath(p).lower() or \
           "/assets/" in p.replace("\\", "/").lower():
            asset_files.add(os.path.abspath(p))

    figure_svgs = [p for p in svgs if os.path.abspath(p) not in asset_files]
    asset_svgs = [p for p in svgs if os.path.abspath(p) in asset_files]

    figures = []
    stats_pool = {"font-family": {}, "fill": {}}
    for p in figure_svgs:
        entry = {"path": p, "name": os.path.basename(p)}
        try:
            doc = svgkit.SvgDoc(path=p)
            entry["stats"] = doc.style_stats()
            entry["fingerprint_before"] = svgkit.fingerprint_report(doc)
            entry["viewbox"] = doc.viewbox()
            entry["parse_ok"] = True
            for prop in ("font-family", "fill"):
                for k, v in entry["stats"].get(prop, {}).items():
                    stats_pool[prop][k] = stats_pool[prop].get(k, 0) + v
        except Exception as e:
            entry["parse_ok"] = False
            entry["error"] = str(e)
        figures.append(entry)

    insp = {
        "case_path": case_path, "case_id": case_id,
        "task_md": task_md,
        "style_path": style_path,
        "assets_map_path": assets_map_path,
        "terms_path": terms_path,
        "contract_fields": [n for n, _s in contract.parse_contract_fields(
            contract.find_contract(case))],
        "figure_svgs": figures,
        "asset_svgs": [{"path": p, "name": os.path.basename(p),
                        "sha256": svgkit.file_sha256(p)} for p in asset_svgs],
        "raster_figures": [{"path": p, "name": os.path.basename(p)} for p in rasters],
        "observed_stats": stats_pool,
        "case_keys": sorted(case.keys()) if isinstance(case, dict) else [],
    }
    _write_json(a.work, "inspection.json", insp)
    print(json.dumps({"ok": True, "case_id": case_id,
                      "figures": len(figure_svgs), "assets": len(asset_svgs),
                      "rasters": len(rasters),
                      "contract_fields": insp["contract_fields"]}, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- plan

def cmd_plan(a):
    insp = _load_work(a, "inspection.json")
    if insp is None:
        return 2
    style_json = {}
    if insp.get("style_path"):
        try:
            style_json = _read_json(insp["style_path"])
        except Exception:
            style_json = {}
    ir, coverage = contract.normalize_style_ir(style_json, insp.get("observed_stats"))

    style_config = {
        "version": 1,
        "case_id": insp.get("case_id"),
        "style_ir": ir,
        "style_json_coverage": coverage,
        "source_style_file": insp.get("style_path"),
        "note": "本文件是系列图唯一风格权威。新增/替换图稿时复用本配置，不要凭记忆重派。",
    }
    style_path = _write_json(a.out, "style_config.json", style_config)

    # 素材映射：优先案例 assets_map.json 的显式绑定；否则空表 + 说明
    asset_map = {"version": 1, "bindings": [], "unused_assets": [], "note": None}
    if insp.get("assets_map_path"):
        try:
            raw = _read_json(insp["assets_map_path"])
            asset_map["source"] = insp["assets_map_path"]
            asset_map["raw"] = raw
        except Exception as e:
            asset_map["note"] = "assets_map 解析失败: " + str(e)
    known_assets = {a_["name"]: a_ for a_ in insp.get("asset_svgs", [])}
    bound = set()
    raw = asset_map.get("raw")
    items = []
    if isinstance(raw, dict):
        items = list(raw.get("bindings", raw.get("assets", raw.get("map", []))) or []) \
                if isinstance(raw.get("bindings", raw.get("assets", raw.get("map", []))), list) else \
                [{"asset": k, **(v if isinstance(v, dict) else {"target": v})}
                 for k, v in raw.items() if isinstance(v, (dict, str))]
    elif isinstance(raw, list):
        items = raw
    for it in items:
        if not isinstance(it, dict):
            continue
        name = it.get("asset") or it.get("file") or it.get("name") or it.get("id")
        if not name:
            continue
        key = os.path.basename(str(name))
        rec = known_assets.get(key) or known_assets.get(os.path.splitext(key)[0]) or \
            known_assets.get(os.path.splitext(key)[0] + ".svg")
        binding = {
            "asset": key,
            "asset_path": (rec or {}).get("path"),
            "target_figure": it.get("target_figure") or it.get("figure") or it.get("target"),
            "role": it.get("role") or it.get("object") or it.get("meaning"),
            "placement": it.get("placement") or {},
            "count": it.get("count", 1),
        }
        asset_map["bindings"].append(binding)
        bound.add(key)
    for a_ in insp.get("asset_svgs", []):
        if a_["name"] not in bound:
            asset_map["unused_assets"].append({"asset": a_["name"], "sha256": a_["sha256"]})
    asset_path = _write_json(a.out, "asset_map.json", asset_map)

    plan = {
        "case_id": insp.get("case_id"),
        "figures": [{"source": f["path"], "name": f["name"],
                     "action": "unify" if f.get("parse_ok") else "error",
                     "error": f.get("error")} for f in insp.get("figure_svgs", [])],
        "raster_figures": insp.get("raster_figures", []),
        "assets": asset_map["bindings"],
        "style_config": style_path,
        "image_lane": {"available": False,
                       "note": "未在环境中确认生图工具；SVG 路线为默认。"
                               "若 case 或 resources.yaml 明确声明生图工具，由模型按 PROMPT_LANE.md 调用。"},
    }
    _write_json(a.work, "plan.json", plan)

    # L1 保底：立即落盘一版 partial result.json
    ctx = _mk_ctx(a, insp, status="partial",
                  notes="plan 完成后的保底交付；统一与核验尚未执行。",
                  figures=[], style_config_path=style_path, asset_map_path=asset_path,
                  verification_path=None)
    _do_assemble(a, insp, ctx)
    print(json.dumps({"ok": True, "palette": ir["palette"], "font": ir["font_family"],
                      "unmapped_style_keys": [k for k, v in coverage.items() if v == "UNMAPPED"],
                      "asset_bindings": len(asset_map["bindings"]),
                      "partial_result_written": True}, ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- unify

def cmd_unify(a):
    insp = _load_work(a, "inspection.json")
    plan = _load_work(a, "plan.json")
    if insp is None or plan is None:
        return 2
    style_config = _read_json(plan["style_config"])
    ir = style_config["style_ir"]
    os.makedirs(a.out, exist_ok=True)
    change_log = []
    out_figures = []
    errors = []

    targets = {}
    for b in (plan.get("assets") or []):
        if b.get("target_figure") and b.get("asset_path"):
            targets.setdefault(os.path.basename(str(b["target_figure"])), []).append(b)

    for fplan in plan.get("figures", []):
        if fplan.get("action") != "unify":
            if fplan.get("error"):
                errors.append({"figure": fplan["name"], "error": fplan["error"]})
            continue
        src, name = fplan["source"], fplan["name"]
        try:
            doc = svgkit.SvgDoc(path=src)
            before = svgkit.fingerprint_report(doc)
            flog = []
            doc.unify(ir, flog)
            for b in targets.get(name, []):
                for i in range(max(1, int(b.get("count", 1)))):
                    plc = dict(b.get("placement") or {})
                    if i > 0:
                        plc["x"] = float(plc.get("x", 0)) + i * float(plc.get("width", 60)) * 1.2
                    doc.insert_asset(b["asset_path"],
                                     os.path.splitext(os.path.basename(b["asset"]))[0],
                                     plc, flog)
            after = svgkit.fingerprint_report(doc)
            diffs = svgkit.compare_fingerprints(before, after)
            dst = os.path.join(a.out, name)
            doc.write(dst)
            out_figures.append(dst)
            change_log.append({"figure": name, "source": src, "output": dst,
                               "changes": flog, "content_diffs": diffs})
        except Exception as e:
            errors.append({"figure": name, "error": str(e),
                           "trace": traceback.format_exc()[-800:]})
    _write_json(a.work, "change_log.json", {"entries": change_log, "errors": errors})
    print(json.dumps({"ok": not errors, "figures_out": len(out_figures),
                      "errors": errors}, ensure_ascii=False))
    return 3 if errors else 0


# ---------------------------------------------------------------- render

def cmd_render(a):
    plan = _load_work(a, "plan.json")
    if plan is None:
        return 2
    svg_outs = [os.path.join(a.out, f["name"]) for f in plan.get("figures", [])
                if f.get("action") == "unify" and os.path.isfile(os.path.join(a.out, f["name"]))]
    results = []
    for svg in svg_outs:
        png = os.path.splitext(svg)[0] + ".png"
        used = render_png.render(svg, png)
        rec = {"svg": os.path.basename(svg), "png": os.path.basename(png) if used else None,
               "renderer": used}
        if used:
            rec["png_check"] = render_png.png_check(png)
        results.append(rec)
    _write_json(a.work, "render_report.json", {"results": results})
    n_ok = sum(1 for r in results if r["renderer"])
    print(json.dumps({"ok": True, "rendered": n_ok, "total": len(results)},
                     ensure_ascii=False))
    return 0


# ---------------------------------------------------------------- verify

def cmd_verify(a):
    insp = _load_work(a, "inspection.json")
    plan = _load_work(a, "plan.json")
    if insp is None or plan is None:
        return 2
    checks = []

    def add(cid, name, ok, severity, detail=None):
        checks.append({"id": cid, "name": name, "pass": bool(ok),
                       "severity": severity, "detail": detail})

    # C1 合同字段可填充性（试运行组装）
    case = _read_json(insp["case_path"])
    fields = contract.parse_contract_fields(contract.find_contract(case))
    ctx_probe = _mk_ctx(a, insp, status="partial", notes=None,
                        figures=[os.path.join(a.out, f["name"]) for f in plan.get("figures", [])
                                 if os.path.isfile(os.path.join(a.out, f["name"]))],
                        style_config_path=plan.get("style_config"),
                        asset_map_path=os.path.join(a.out, "asset_map.json")
                        if os.path.isfile(os.path.join(a.out, "asset_map.json")) else None,
                        verification_path=os.path.join(a.out, "verification.json"))
    unresolved = []
    for name, spec in fields:
        _v, ok = contract._fill_field(name, ctx_probe)
        if not ok and spec.get("required", True):
            unresolved.append(name)
    add("C1", "output_contract 必填字段均可填充", not unresolved, "error",
        {"unresolved": unresolved, "contract_fields": [n for n, _ in fields]})

    # C2 交付图存在且可解析（读回落盘文件）
    produced, parse_bad = [], []
    for f in plan.get("figures", []):
        if f.get("action") != "unify":
            continue
        p = os.path.join(a.out, f["name"])
        if not os.path.isfile(p):
            parse_bad.append({"figure": f["name"], "error": "missing"})
            continue
        try:
            svgkit.SvgDoc(path=p)
            produced.append(p)
        except Exception as e:
            parse_bad.append({"figure": f["name"], "error": str(e)})
    add("C2", "交付 SVG 存在且可解析", produced and not parse_bad, "error",
        {"produced": len(produced), "bad": parse_bad})

    # C3 内容保留：指纹对比（源 vs 交付，读回）
    diffs_all = []
    for f in insp.get("figure_svgs", []):
        if not f.get("parse_ok"):
            continue
        out_p = os.path.join(a.out, f["name"])
        if not os.path.isfile(out_p):
            continue
        before = svgkit.fingerprint_report(svgkit.SvgDoc(path=f["path"]))
        after = svgkit.fingerprint_report(svgkit.SvgDoc(path=out_p))
        d = svgkit.compare_fingerprints(before, after)
        if d:
            diffs_all.append({"figure": f["name"], "diffs": d})
    add("C3", "文本/几何/节点数/viewBox 完整保留", not diffs_all, "error", diffs_all)

    # C4 跨图风格一致：统一后各图 font-family 主族唯一、颜色都在配置域内
    style_config = _read_json(plan["style_config"])
    ir = style_config["style_ir"]
    fam_seen, color_out, size_out = {}, [], []
    pal = set(h.lower() for h in ir.get("palette", [])) | \
          set(h.lower() for h in ir.get("grays", [])) | {"none"}
    for p in produced:
        doc = svgkit.SvgDoc(path=p)
        pmap = doc._parent_map()
        for e in doc.all_elements():
            if not isinstance(e.tag, str) or doc._inside_asset(e) or doc._inside_defs(e):
                continue
            st = doc.computed_style(e, pmap)
            fam = st.get("font-family")
            if fam:
                fam_seen[fam] = fam_seen.get(fam, 0) + 1
            for prop in ("fill", "stroke"):
                v = st.get(prop)
                if not v or v.startswith("url(") or v.lower() == "none":
                    continue
                rgb = svgkit.parse_color(v)
                if rgb and svgkit.to_hex(rgb).lower() not in pal:
                    color_out.append({"figure": os.path.basename(p), "prop": prop, "value": v})
            fs = st.get("font-size")
            if fs and ir.get("font_sizes"):
                v = svgkit._parse_length(fs)
                if v is not None and all(abs(v - s) > 0.51 for s in ir["font_sizes"]):
                    size_out.append({"figure": os.path.basename(p), "value": fs})
    tgt_fam = (ir.get("font_family") or "").split(",")[0].strip().strip("'\"").lower()
    fam_bad = {k: v for k, v in fam_seen.items()
               if tgt_fam and k.split(",")[0].strip().strip("'\"").lower() != tgt_fam}
    add("C4a", "字体族全系列唯一", not fam_bad, "error",
        {"target": ir.get("font_family"), "seen": fam_seen})
    add("C4b", "颜色均在配置色板域内", not color_out, "warning",
        {"outside_count": len(color_out), "samples": color_out[:20]})
    add("C4c", "字号均落在配置档位", not size_out, "warning",
        {"outside_count": len(size_out), "samples": size_out[:20]})

    # C5 素材落实：绑定素材的 <use> 实例数与映射一致
    asset_detail = []
    amap = {}
    am_path = os.path.join(a.out, "asset_map.json")
    if os.path.isfile(am_path):
        amap = _read_json(am_path)
    for b in amap.get("bindings", []):
        if not b.get("target_figure"):
            continue
        out_p = os.path.join(a.out, os.path.basename(str(b["target_figure"])))
        if not os.path.isfile(out_p):
            asset_detail.append({"asset": b["asset"], "ok": False, "reason": "target_missing"})
            continue
        doc = svgkit.SvgDoc(path=out_p)
        aid = os.path.splitext(os.path.basename(b["asset"]))[0]
        n_use = sum(1 for e in doc.all_elements()
                    if isinstance(e.tag, str) and e.tag.split("}")[-1] == "use"
                    and e.get("data-asset-id") == aid)
        expect = max(1, int(b.get("count", 1)))
        asset_detail.append({"asset": b["asset"], "expected": expect,
                             "found": n_use, "ok": n_use == expect})
    add("C5", "素材绑定与图上实例一致",
        all(d["ok"] for d in asset_detail), "error", asset_detail)

    # C6 PNG 预览（若已渲染则读回魔数；未渲染记 warning 不扣 error）
    png_bad = []
    render_rep = _try_load(a, "render_report.json") or {"results": []}
    for r in render_rep.get("results", []):
        if r.get("png"):
            chk = render_png.png_check(os.path.join(a.out, r["png"]))
            if not chk.get("valid"):
                png_bad.append({"png": r["png"], "check": chk})
    any_renderer = any(render_png.probe_renderers().values())
    add("C6", "PNG 预览已渲染且读回合法", not png_bad and render_rep.get("results") is not None,
        "warning" if not any_renderer else ("error" if png_bad else "warning"),
        {"rendered": [r for r in render_rep.get("results", []) if r.get("png")],
         "bad": png_bad, "renderer_available": any_renderer})

    # C7 术语表（只报告出现情况，不做翻译）
    terms_detail = None
    if insp.get("terms_path"):
        try:
            with open(insp["terms_path"], "rb") as f:
                terms_text = f.read().decode("utf-8-sig", errors="replace")
            terms_detail = {"path": insp["terms_path"],
                            "rows": max(0, len(terms_text.splitlines()) - 1)}
        except Exception as e:
            terms_detail = {"path": insp.get("terms_path"), "error": str(e)}
    add("C7", "术语表已登记（双语词汇不翻译）", terms_detail is None or "error" not in (terms_detail or {}),
        "warning", terms_detail)

    # 风格漂移前后对比（增益证据）
    drift = {"before": {"figures": []}, "after": {"figures": []}}
    for f in insp.get("figure_svgs", []):
        if f.get("parse_ok"):
            drift["before"]["figures"].append({"figure": f["name"], "stats": f["stats"]})
    for p in produced:
        d = svgkit.SvgDoc(path=p)
        drift["after"]["figures"].append({"figure": os.path.basename(p), "stats": d.style_stats()})

    def _distinct(bucket, prop):
        s = set()
        for f in bucket["figures"]:
            s |= set((f["stats"].get(prop) or {}).keys())
        return sorted(s)
    drift["summary"] = {
        "font_families_before": _distinct(drift["before"], "font-family"),
        "font_families_after": _distinct(drift["after"], "font-family"),
        "fills_before": _distinct(drift["before"], "fill"),
        "fills_after": _distinct(drift["after"], "fill"),
    }
    verif = {
        "case_id": insp.get("case_id"),
        "checks": checks,
        "figures_produced": bool(produced),
        "summary": {
            "errors": sum(1 for c in checks if not c["pass"] and c["severity"] == "error"),
            "warnings": sum(1 for c in checks if not c["pass"] and c["severity"] == "warning"),
        },
        "style_drift": drift,
    }
    verif["derived_status"] = _status_from(verif)
    verif_path = _write_json(a.out, "verification.json", verif)

    # 人读报告（含增益证据）
    lines = ["# 系列图一致性核验报告", "",
             "case_id: {}".format(insp.get("case_id")), "",
             "## 结论", "",
             "- 派生状态：**{}**（errors={}，warnings={}）".format(
                 verif["derived_status"], verif["summary"]["errors"], verif["summary"]["warnings"]),
             "", "## 逐项检查", ""]
    for c in checks:
        mark = "PASS" if c["pass"] else ("FAIL" if c["severity"] == "error" else "WARN")
        lines.append("- [{}] {} `{}`".format(mark, c["name"], c["id"]))
    lines += ["", "## 风格漂移对照（统一前 → 统一后）", "",
              "| 指标 | 统一前 | 统一后 |", "|---|---|---|",
              "| 字体族 | {} | {} |".format(len(drift["summary"]["font_families_before"]),
                                            len(drift["summary"]["font_families_after"])),
              "| 填充色 | {} | {} |".format(len(drift["summary"]["fills_before"]),
                                            len(drift["summary"]["fills_after"])), "",
              "统一前字体族: {}".format("、".join(drift["summary"]["font_families_before"][:10])),
              "统一后字体族: {}".format("、".join(drift["summary"]["font_families_after"][:10])), ""]
    with open(os.path.join(a.out, "consistency_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(json.dumps({"ok": verif["summary"]["errors"] == 0,
                      "status": verif["derived_status"],
                      "errors": verif["summary"]["errors"],
                      "warnings": verif["summary"]["warnings"]}, ensure_ascii=False))
    return 4 if verif["summary"]["errors"] else 0


# ---------------------------------------------------------------- assemble

def _mk_ctx(a, insp, status, notes, figures, style_config_path, asset_map_path,
            verification_path, limits=None):
    artifacts = []
    if os.path.isdir(a.out):
        for dirpath, _d, files in os.walk(a.out):
            for fn in sorted(files):
                p = os.path.join(dirpath, fn)
                artifacts.append({"path": os.path.relpath(p, a.out).replace("\\", "/"),
                                  "bytes": os.path.getsize(p),
                                  "sha256": svgkit.file_sha256(p)})
    pngs = [os.path.join(a.out, f) for f in os.listdir(a.out) if f.lower().endswith(".png")] \
        if os.path.isdir(a.out) else []
    return {"out_dir": a.out, "case_id": insp.get("case_id"), "status": status,
            "notes": notes, "figures": figures, "pngs": pngs,
            "style_config_path": style_config_path, "asset_map_path": asset_map_path,
            "verification_path": verification_path, "limits": limits or [],
            "changelog_path": os.path.join(a.work, "change_log.json")
            if os.path.isfile(os.path.join(a.work, "change_log.json")) else None,
            "artifacts": artifacts}


def _do_assemble(a, insp, ctx):
    case = _read_json(insp["case_path"])
    try:
        result = contract.assemble_result(case, ctx)
    except Exception as e:
        result = {"case_id": insp.get("case_id"), "status": "partial",
                  "notes": "assemble 异常（已兜底）: " + str(e)}
    _write_json(a.out, "result.json", result)
    return result


def cmd_assemble(a):
    insp = _load_work(a, "inspection.json")
    plan = _load_work(a, "plan.json")
    if insp is None:
        return 2
    verif = None
    vp = os.path.join(a.out, "verification.json")
    if os.path.isfile(vp):
        verif = _read_json(vp)
    status = _status_from(verif) if verif else "partial"
    figures = [os.path.join(a.out, f["name"]) for f in (plan or {}).get("figures", [])
               if os.path.isfile(os.path.join(a.out, f["name"]))]
    limits = []
    rr = _try_load(a, "render_report.json")
    if rr and any(not r.get("png") for r in rr.get("results", [])):
        if not any(render_png.probe_renderers().values()):
            limits.append("运行环境无可用 SVG→PNG 渲染器，PNG 预览未生成；SVG 为有效交付。")
    ctx = _mk_ctx(a, insp, status=status,
                  notes="统一流程执行完毕；状态由 verification.json 派生。"
                  if verif else "保底交付：verify 尚未执行。",
                  figures=figures,
                  style_config_path=(plan or {}).get("style_config"),
                  asset_map_path=os.path.join(a.out, "asset_map.json")
                  if os.path.isfile(os.path.join(a.out, "asset_map.json")) else None,
                  verification_path=vp if os.path.isfile(vp) else None,
                  limits=limits)
    result = _do_assemble(a, insp, ctx)
    print(json.dumps({"ok": True, "status": result.get("status"),
                      "unresolved": result.get("unresolved_required_fields", [])},
                     ensure_ascii=False))
    return 5 if result.get("unresolved_required_fields") else 0


# ---------------------------------------------------------------- selftest

def cmd_selftest(a):
    """包内自检：正向样例跑通 + 负向注入必须被拦截。"""
    here = os.path.dirname(os.path.abspath(__file__))
    ex = os.path.normpath(os.path.join(here, "..", "resources", "example"))
    if not os.path.isdir(ex):
        print(json.dumps({"ok": False, "error": "example missing: " + ex}))
        return 2
    import shutil
    import tempfile
    tmp = tempfile.mkdtemp(prefix="sfs_selftest_")
    inp = os.path.join(tmp, "input")
    shutil.copytree(ex, inp)
    work, out = os.path.join(tmp, "work"), os.path.join(tmp, "out")
    os.makedirs(work); os.makedirs(out)

    class A:
        pass
    ns = A(); ns.input, ns.work, ns.out = inp, work, out
    seq = [cmd_inspect, cmd_plan, cmd_unify, cmd_verify, cmd_assemble]
    rc_trace = []
    for fn in seq:
        rc = fn(ns)
        rc_trace.append(rc)
    verif = _read_json(os.path.join(out, "verification.json"))

    # 负向注入 1：篡改交付图文本 → verify 必须报 error
    victim = os.path.join(out, "fig1.svg")
    tampered = False
    if os.path.isfile(victim):
        with open(victim, "rb") as f:
            t = f.read().decode("utf-8")
        t2 = t.replace("Control", "Hacked", 1)
        if t2 != t:
            with open(victim, "w", encoding="utf-8") as f:
                f.write(t2)
            tampered = True
        rc_bad = cmd_verify(ns)
        verif2 = _read_json(os.path.join(out, "verification.json"))
        c3 = next((c for c in verif2["checks"] if c["id"] == "C3"), None)
        neg1 = (rc_bad == 4) and c3 and not c3["pass"]
    else:
        neg1 = False
    ok = all(rc == 0 for rc in rc_trace[:4]) and tampered and neg1
    print(json.dumps({"ok": ok, "pipeline_rc": rc_trace,
                      "tamper_injected": tampered,
                      "tamper_blocked": bool(neg1),
                      "example_status": verif.get("derived_status")}, ensure_ascii=False))
    import shutil as sh
    sh.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


# ---------------------------------------------------------------- run

def cmd_run(a):
    for fn in (cmd_doctor, cmd_inspect, cmd_plan, cmd_unify, cmd_render, cmd_verify,
               cmd_assemble):
        rc = fn(a)
        if rc == 2:
            return 2
    return 0


def _load_work(a, name):
    p = os.path.join(a.work, name)
    if not os.path.isfile(p):
        print(json.dumps({"ok": False, "error": name + " missing; run previous steps first"}))
        return None
    return _read_json(p)


def _try_load(a, name):
    """可选产物静默加载（不打印缺文件错误）。"""
    p = os.path.join(a.work, name)
    return _read_json(p) if os.path.isfile(p) else None


def main():
    ap = argparse.ArgumentParser(prog="series.py",
                                 description="系列图素材与风格统一 CLI")
    ap.add_argument("cmd", choices=["doctor", "inspect", "plan", "unify", "render",
                                    "verify", "assemble", "run", "selftest"])
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    os.makedirs(a.out, exist_ok=True)
    fn = {"doctor": cmd_doctor, "inspect": cmd_inspect, "plan": cmd_plan,
          "unify": cmd_unify, "render": cmd_render, "verify": cmd_verify,
          "assemble": cmd_assemble, "run": cmd_run, "selftest": cmd_selftest}[a.cmd]
    try:
        rc = fn(a)
    except Exception as e:
        # 兜底：即便异常也尽量留一份诚实的 result.json
        try:
            _write_json(a.out, "result.json",
                        {"case_id": None, "status": "failed",
                         "notes": "series.py {} 未捕获异常: {}".format(a.cmd, e)})
        except Exception:
            pass
        print(json.dumps({"ok": False, "error": str(e),
                          "trace": traceback.format_exc()[-1000:]}, ensure_ascii=False))
        return 1
    return rc


if __name__ == "__main__":
    sys.exit(main())

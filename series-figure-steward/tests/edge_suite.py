#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""edge_suite.py — series-figure-steward 边界套件（本地开发验证用，不进运行期流程）。

12 项：素材插入与 id 隔离 / <style> 级联 / !important 告警 / 灰阶吸附 /
位图诚实登记 / 术语表登记 / 合同方言×3 / 缺 case.json / 保底交付 / 篡改拦截。
每项打印 PASS/FAIL；末尾汇总，非零退出表示有 FAIL。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.normpath(os.path.join(HERE, "..", "scripts"))
SERIES = os.path.join(SCRIPTS, "series.py")

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print(("PASS" if cond else "FAIL") + "  " + name + ("  | " + str(detail)[:160] if detail else ""))


def run(cmd, inp, work, out):
    r = subprocess.run([sys.executable, SERIES, cmd, "--input", inp,
                        "--work", work, "--out", out],
                       capture_output=True, text=True, timeout=300)
    line = (r.stdout.strip().splitlines() or ["{}"])[-1]
    try:
        payload = json.loads(line)
    except json.JSONDecodeError:
        payload = {"raw": r.stdout[-300:], "stderr": r.stderr[-300:]}
    return r.returncode, payload


def mkcase(root, case, extra_files):
    inp = os.path.join(root, "input")
    os.makedirs(inp, exist_ok=True)
    with open(os.path.join(inp, "case.json"), "w", encoding="utf-8") as f:
        json.dump(case, f, ensure_ascii=False)
    for name, content in extra_files.items():
        p = os.path.join(inp, name)
        os.makedirs(os.path.dirname(p), exist_ok=True) if os.path.dirname(name) else None
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
    work, out = os.path.join(root, "work"), os.path.join(root, "out")
    os.makedirs(work); os.makedirs(out)
    return inp, work, out


FIG_CSS = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300" width="400" height="300">
  <style>
    .box { fill: #1f78b5; stroke: #2c2c2c; }
    #hot { fill: #ff7f0f !important; }
    text { font-family: Helvetica; font-size: 12.2px; }
  </style>
  <rect class="box" x="40" y="40" width="120" height="80" stroke-width="1.7"/>
  <rect id="hot" x="200" y="40" width="60" height="80"/>
  <circle class="box" cx="100" cy="200" r="30"/>
  <text x="50" y="90">Group A</text>
  <text x="50" y="270">Fig 1. CSS case</text>
</svg>
"""

FIG_GRAY = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">
  <rect x="30" y="30" width="100" height="60" fill="#454545"/>
  <rect x="160" y="30" width="100" height="60" fill="#b0b0b0"/>
  <text x="40" y="70" font-family="Arial" font-size="12" fill="#333333">Gray</text>
</svg>
"""

ASSET_TUBE = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">
  <defs><linearGradient id="grad1"><stop offset="0" stop-color="#aaddee"/>
  <stop offset="1" stop-color="#2288aa"/></linearGradient></defs>
  <rect id="tube" x="6" y="2" width="12" height="20" rx="4" fill="url(#grad1)" stroke="#114455"/>
</svg>
"""

FIG_FOR_ASSET = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">
  <defs><linearGradient id="grad1"><stop offset="0" stop-color="#ff0000"/>
  <stop offset="1" stop-color="#880000"/></linearGradient></defs>
  <rect x="40" y="40" width="120" height="80" fill="url(#grad1)"/>
  <text x="50" y="90" font-family="Helvetica" font-size="12" fill="#333333">Incubator</text>
</svg>
"""

STYLE = json.dumps({
    "palette": ["#1f77b4", "#ff7f0e"],
    "grays": ["#333333", "#666666", "#b3b3b3"],
    "font": {"family": "Arial", "sizes": [12, 14]},
    "stroke_widths": [1.5]}, ensure_ascii=False)

CASE_BASE = {"case_id": "edge-0001",
             "output_contract": {"required": ["figures", "style_config", "verification", "status"]}}


def t_assets():
    root = tempfile.mkdtemp(prefix="sfs_e_assets_")
    case = dict(CASE_BASE)
    case["output_contract"] = {"required": ["figures", "style_config", "asset_map",
                                            "verification", "status"]}
    amap = {"bindings": [{"asset": "sample_tube.svg", "target_figure": "fig1.svg",
                          "role": "sample tube", "count": 2}]}
    inp, work, out = mkcase(root, case, {
        "style.json": STYLE, "fig1.svg": FIG_FOR_ASSET,
        "assets_map.json": json.dumps(amap),
        os.path.join("assets", "sample_tube.svg"): ASSET_TUBE})
    rcs = [run(c, inp, work, out)[0] for c in ("inspect", "plan", "unify", "verify", "assemble")]
    verif = json.load(open(os.path.join(out, "verification.json"), encoding="utf-8"))
    c5 = next(c for c in verif["checks"] if c["id"] == "C5")
    with open(os.path.join(out, "fig1.svg"), encoding="utf-8") as f:
        svg = f.read()
    isolated = "asset-sample_tube-grad1" in svg and 'id="grad1"' in svg
    check("素材插入×2 + id 前缀隔离 + C5 计数一致",
          rcs == [0, 0, 0, 0, 0] and c5["pass"] and isolated,
          {"rcs": rcs, "c5": c5["detail"]})
    shutil.rmtree(root, ignore_errors=True)


def t_css_cascade():
    root = tempfile.mkdtemp(prefix="sfs_e_css_")
    inp, work, out = mkcase(root, CASE_BASE, {"style.json": STYLE, "fig1.svg": FIG_CSS})
    rcs = [run(c, inp, work, out)[0] for c in ("inspect", "plan", "unify", "verify", "assemble")]
    with open(os.path.join(out, "fig1.svg"), encoding="utf-8") as f:
        svg = f.read()
    verif = json.load(open(os.path.join(out, "verification.json"), encoding="utf-8"))
    c4a = next(c for c in verif["checks"] if c["id"] == "C4a")
    snapped = "fill:#1f77b4" in svg  # .box #1f78b5 → #1f77b4（CSS 规则来源也被统一）
    font_ok = c4a["pass"]           # Helvetica → Arial 跨 CSS 规则生效
    check("<style> 级联统一（class 选择器颜色+字体）", rcs[0] == 0 and snapped and font_ok,
          {"rcs": rcs, "snapped": snapped, "c4a": c4a})
    shutil.rmtree(root, ignore_errors=True)


def t_important_warn():
    root = tempfile.mkdtemp(prefix="sfs_e_imp_")
    inp, work, out = mkcase(root, CASE_BASE, {"style.json": STYLE, "fig1.svg": FIG_CSS})
    run("inspect", inp, work, out); run("plan", inp, work, out); run("unify", inp, work, out)
    clog = json.load(open(os.path.join(work, "change_log.json"), encoding="utf-8"))
    warned = any(ch.get("kind") == "warning" and ch.get("what") == "important_rules_present"
                 for e in clog["entries"] for ch in e["changes"])
    check("!important 规则被检测并记入 change_log（不静默覆盖）", warned)
    shutil.rmtree(root, ignore_errors=True)


def t_gray_snap():
    root = tempfile.mkdtemp(prefix="sfs_e_gray_")
    inp, work, out = mkcase(root, CASE_BASE, {"style.json": STYLE, "fig1.svg": FIG_GRAY})
    run("inspect", inp, work, out); run("plan", inp, work, out); run("unify", inp, work, out)
    with open(os.path.join(out, "fig1.svg"), encoding="utf-8") as f:
        svg = f.read()
    check("灰阶按亮度吸附（#454545→#333333 或 #666666，#b0b0b0→#b3b3b3）",
          "#b3b3b3" in svg and ("#454545" not in svg), svg[:400])
    shutil.rmtree(root, ignore_errors=True)


def t_raster_and_terms():
    root = tempfile.mkdtemp(prefix="sfs_e_rt_")
    inp, work, out = mkcase(root, CASE_BASE, {
        "style.json": STYLE, "fig1.svg": FIG_GRAY,
        "terms.csv": "term,中文\nincubator,培养箱\nplate reader,酶标仪\n",
        "notes.png": "PNG"})
    rc_i, _ = run("inspect", inp, work, out)
    insp = json.load(open(os.path.join(work, "inspection.json"), encoding="utf-8"))
    run("plan", inp, work, out); run("unify", inp, work, out)
    rc_v, _ = run("verify", inp, work, out)
    verif = json.load(open(os.path.join(out, "verification.json"), encoding="utf-8"))
    c7 = next(c for c in verif["checks"] if c["id"] == "C7")
    check("位图登记 + 术语表登记（glossary 模式，不翻译）",
          rc_i == 0 and len(insp["raster_figures"]) == 1 and c7["pass"]
          and c7["detail"].get("mode") == "glossary", {"c7": c7})
    shutil.rmtree(root, ignore_errors=True)


def t_contract_dialects():
    dialects = [
        ("list", {"case_id": "d1", "output_contract": ["figures", "style_config", "status"]}),
        ("props", {"case_id": "d2", "output_contract": {
            "properties": {"figures": {"type": "array"}, "verification": {"type": "string"},
                           "status": {"type": "string"}},
            "required": ["figures", "verification", "status"]}}),
        ("dictspec", {"case_id": "d3", "output_contract": {
            "fields": [{"name": "figures", "required": True},
                       {"name": "style_config", "required": True}]}}),
    ]
    oks = []
    for tag, case in dialects:
        root = tempfile.mkdtemp(prefix="sfs_e_cd_")
        inp, work, out = mkcase(root, case, {"style.json": STYLE, "fig1.svg": FIG_GRAY})
        for c in ("inspect", "plan", "unify", "verify"):
            run(c, inp, work, out)
        rc, payload = run("assemble", inp, work, out)
        res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        filled = all(res.get(k) not in (None, []) for k in
                     (["figures", "style_config"] if tag != "props" else ["figures", "verification"]))
        oks.append(rc == 0 and res.get("case_id") == case["case_id"] and filled)
        shutil.rmtree(root, ignore_errors=True)
    check("合同方言三种（list/properties/fields-dict）均可填满", all(oks), oks)


def t_missing_case():
    root = tempfile.mkdtemp(prefix="sfs_e_noc_")
    inp = os.path.join(root, "input"); os.makedirs(inp)
    work, out = os.path.join(root, "work"), os.path.join(root, "out")
    os.makedirs(work); os.makedirs(out)
    rc, payload = run("inspect", inp, work, out)
    check("缺 case.json → inspect 退出码 2", rc == 2, payload)
    shutil.rmtree(root, ignore_errors=True)


def t_early_partial():
    root = tempfile.mkdtemp(prefix="sfs_e_ep_")
    inp, work, out = mkcase(root, CASE_BASE, {"style.json": STYLE, "fig1.svg": FIG_GRAY})
    run("inspect", inp, work, out); run("plan", inp, work, out)
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("plan 后即有保底 result.json（status=partial 且 case_id 正确）",
          res.get("status") == "partial" and res.get("case_id") == "edge-0001",
          {"status": res.get("status")})
    shutil.rmtree(root, ignore_errors=True)


def t_tamper_block():
    root = tempfile.mkdtemp(prefix="sfs_e_tb_")
    inp, work, out = mkcase(root, CASE_BASE, {"style.json": STYLE, "fig1.svg": FIG_GRAY})
    for c in ("inspect", "plan", "unify", "verify"):
        run(c, inp, work, out)
    victim = os.path.join(out, "fig1.svg")
    with open(victim, encoding="utf-8") as f:
        t = f.read()
    with open(victim, "w", encoding="utf-8") as f:
        f.write(t.replace("Gray", "Haxx", 1))
    rc, _ = run("verify", inp, work, out)
    verif = json.load(open(os.path.join(out, "verification.json"), encoding="utf-8"))
    c3 = next(c for c in verif["checks"] if c["id"] == "C3")
    check("篡改文本 → verify 退出码 4 且 C3 FAIL", rc == 4 and not c3["pass"],
          {"c3": c3["detail"]})
    shutil.rmtree(root, ignore_errors=True)


def t_tamper_geometry():
    root = tempfile.mkdtemp(prefix="sfs_e_tg_")
    inp, work, out = mkcase(root, CASE_BASE, {"style.json": STYLE, "fig1.svg": FIG_GRAY})
    for c in ("inspect", "plan", "unify", "verify"):
        run(c, inp, work, out)
    victim = os.path.join(out, "fig1.svg")
    with open(victim, encoding="utf-8") as f:
        t = f.read()
    with open(victim, "w", encoding="utf-8") as f:
        f.write(t.replace('x="30"', 'x="31"', 1))
    rc, _ = run("verify", inp, work, out)
    check("篡改几何属性 → verify 退出码 4", rc == 4)
    shutil.rmtree(root, ignore_errors=True)


def t_run_onecmd():
    root = tempfile.mkdtemp(prefix="sfs_e_run_")
    inp, work, out = mkcase(root, CASE_BASE, {"style.json": STYLE, "fig1.svg": FIG_GRAY})
    rc, payload = run("run", inp, work, out)
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check("一键 run 完成全流程且 result.json 状态非 failed", rc == 0 and res.get("status") != "failed",
          {"status": res.get("status")})
    shutil.rmtree(root, ignore_errors=True)


def t_selftest():
    r = subprocess.run([sys.executable, SERIES, "selftest", "--input", "x",
                        "--work", tempfile.mkdtemp(), "--out", tempfile.mkdtemp()],
                       capture_output=True, text=True, timeout=300)
    last = (r.stdout.strip().splitlines() or ["{}"])[-1]
    payload = json.loads(last)
    check("包内 selftest（负向注入拦截至少 1 项）", r.returncode == 0 and payload.get("ok"),
          payload)


FIG_TERMS = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">
  <rect x="40" y="40" width="120" height="80" fill="#1f77b4"/>
  <text x="50" y="80" font-family="Helvetica" font-size="12" fill="#333333">Leucocyte in PBS buffer</text>
  <text x="50" y="120" font-family="Helvetica" font-size="12" fill="#333333"><tspan>Step 1: 样品</tspan><tspan>预处理 done</tspan></text>
</svg>
"""

FIG_DARK = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">
  <rect x="0" y="0" width="400" height="300" fill="#1E3A5F"/>
  <rect x="40" y="40" width="120" height="80" fill="#1f77b4"/>
  <text x="50" y="90" font-family="Arial" font-size="12" fill="#333333">Dark label</text>
</svg>
"""

FIG_TYPE_A = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">
  <rect class="node-device" x="40" y="40" width="120" height="80" fill="#1f77b4"/>
  <text x="50" y="90" font-family="Arial" font-size="12" fill="#333333">Incubator</text>
</svg>
"""

FIG_TYPE_B = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">
  <rect class="node-device" x="40" y="40" width="120" height="80" fill="#1f78b5"/>
  <circle class="node-sample" cx="260" cy="80" r="30" fill="#ff7f0e"/>
  <text x="50" y="90" font-family="Arial" font-size="12" fill="#333333">Reader</text>
</svg>
"""


def t_terms_replace_protected():
    root = tempfile.mkdtemp(prefix="sfs_e_tr_")
    case = {"case_id": "edge-terms",
            "output_contract": {"required": ["figures", "style_config", "verification", "status"]}}
    terms = "variant,canonical\nLeucocyte,leukocyte\n样品预处理,样本前处理\n"
    inp, work, out = mkcase(root, case, {"style.json": STYLE, "fig1.svg": FIG_TERMS,
                                         "terms.csv": terms})
    rcs = [run(c, inp, work, out)[0] for c in ("inspect", "plan", "unify", "verify", "assemble")]
    with open(os.path.join(out, "fig1.svg"), encoding="utf-8") as f:
        svg = f.read()
    # 语义层检查：可见文本（跨 tspan 合并）而非原始标记子串
    import xml.etree.ElementTree as ET
    root_svg = ET.fromstring(svg)
    visible = "".join(t for e in root_svg.iter() if e.tag.endswith("text")
                      for t in e.itertext())
    verif = json.load(open(os.path.join(out, "verification.json"), encoding="utf-8"))
    c3 = next(c for c in verif["checks"] if c["id"] == "C3")
    c7 = next(c for c in verif["checks"] if c["id"] == "C7")
    ok = ("leukocyte in PBS buffer" in visible and "PBS buffer" in visible
          and "样本前处理" in visible and "Leucocyte" not in visible
          and c3["pass"] and c7["pass"] and rcs == [0, 0, 0, 0, 0])
    check("术语替换+保护词（PBS buffer 不动，跨 tspan 合并）", ok,
          {"rcs": rcs, "c7": c7["detail"]})
    shutil.rmtree(root, ignore_errors=True)


def t_dark_bg_contrast():
    root = tempfile.mkdtemp(prefix="sfs_e_db_")
    inp, work, out = mkcase(root, CASE_BASE, {"style.json": STYLE, "fig1.svg": FIG_DARK})
    rcs = [run(c, inp, work, out)[0] for c in ("inspect", "plan", "unify", "verify")]
    with open(os.path.join(out, "fig1.svg"), encoding="utf-8") as f:
        svg = f.read()
    verif = json.load(open(os.path.join(out, "verification.json"), encoding="utf-8"))
    c8 = next(c for c in verif["checks"] if c["id"] == "C8")
    check("深底 #1E3A5F 文本自动调白（C8 通过）",
          "#ffffff" in svg.lower() and c8["pass"], {"rcs": rcs, "c8": c8["detail"]})
    shutil.rmtree(root, ignore_errors=True)


def t_contract_exact_paths():
    root = tempfile.mkdtemp(prefix="sfs_e_xp_")
    case = {"case_id": "edge-paths", "output_contract": {
        "series_a": {"type": "path", "required": True, "value": "exports/fig1_unified.svg"},
        "style_guide": {"type": "path", "required": True, "value": "style_guide.json"},
        "status": {"type": "string", "required": True,
                   "enum": ["ok", "partial", "needs_review"]}}}
    inp, work, out = mkcase(root, case, {"style.json": STYLE, "fig1.svg": FIG_GRAY})
    for c in ("inspect", "plan", "unify", "verify"):
        run(c, inp, work, out)
    rc, _ = run("assemble", inp, work, out)
    res = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    p1 = os.path.isfile(os.path.join(out, "exports", "fig1_unified.svg"))
    p2 = os.path.isfile(os.path.join(out, "style_guide.json"))
    check("合同精确路径物化 + status 枚举映射",
          p1 and p2 and res.get("status") in ("ok", "partial", "needs_review"),
          {"status": res.get("status"), "p1": p1, "p2": p2})
    shutil.rmtree(root, ignore_errors=True)


def t_pil_render():
    try:
        import PIL  # noqa
    except ImportError:
        check("PIL 兜底渲染（本机无 PIL，跳过）", True, "skipped")
        return
    root = tempfile.mkdtemp(prefix="sfs_e_pil_")
    inp, work, out = mkcase(root, CASE_BASE, {"style.json": STYLE, "fig1.svg": FIG_DARK})
    for c in ("inspect", "plan", "unify"):
        run(c, inp, work, out)
    rc, payload = run("render", inp, work, out)
    png = os.path.join(out, "fig1.png")
    ok = os.path.isfile(png) and os.path.getsize(png) > 500
    check("PIL 兜底渲染产出非空 PNG", ok, {"rc": rc, "payload": payload})
    shutil.rmtree(root, ignore_errors=True)


def t_type_color_consistency():
    root = tempfile.mkdtemp(prefix="sfs_e_tc_")
    inp, work, out = mkcase(root, CASE_BASE, {"style.json": STYLE,
                                              "fig1.svg": FIG_TYPE_A, "fig2.svg": FIG_TYPE_B})
    rcs = [run(c, inp, work, out)[0] for c in ("inspect", "plan", "unify", "verify")]
    verif = json.load(open(os.path.join(out, "verification.json"), encoding="utf-8"))
    c9 = next(c for c in verif["checks"] if c["id"] == "C9")
    check("同类对象跨图同色（node-device 两图一致 → C9 通过）",
          c9["pass"], {"rcs": rcs, "c9": c9["detail"]})
    shutil.rmtree(root, ignore_errors=True)


def t_stem_target_binding():
    root = tempfile.mkdtemp(prefix="sfs_e_sb_")
    case = {"case_id": "edge-stem",
            "output_contract": {"required": ["figures", "asset_map", "verification", "status"]}}
    amap = {"bindings": [{"asset": "sample_tube", "target_figure": "series_a",
                          "role": "sample tube", "count": 1}]}
    inp, work, out = mkcase(root, case, {
        "style.json": STYLE,
        "series_a.svg": FIG_GRAY,
        "assets_map.json": json.dumps(amap),
        os.path.join("assets", "sample_tube.svg"): ASSET_TUBE})
    rcs = [run(c, inp, work, out)[0] for c in ("inspect", "plan", "unify", "verify", "assemble")]
    verif = json.load(open(os.path.join(out, "verification.json"), encoding="utf-8"))
    c5 = next(c for c in verif["checks"] if c["id"] == "C5")
    with open(os.path.join(out, "series_a.svg"), encoding="utf-8") as f:
        svg = f.read()
    check("裸词干目标（target=series_a、asset=sample_tube）也能插入",
          rcs == [0, 0, 0, 0, 0] and c5["pass"] and "asset-sample_tube-root" in svg,
          {"rcs": rcs, "c5": c5["detail"]})
    shutil.rmtree(root, ignore_errors=True)


def t_type_colors_apply():
    root = tempfile.mkdtemp(prefix="sfs_e_ta_")
    style = json.dumps({"palette": ["#1f77b4", "#ff7f0e"],
                        "type_colors": {"device": "#ff7f0e"},
                        "font": {"family": "Arial", "sizes": [12]}, "stroke_widths": [1.5]})
    inp, work, out = mkcase(root, CASE_BASE, {"style.json": style, "fig1.svg": FIG_TYPE_A})
    rcs = [run(c, inp, work, out)[0] for c in ("inspect", "plan", "unify", "verify")]
    with open(os.path.join(out, "fig1.svg"), encoding="utf-8") as f:
        svg = f.read()
    check("对象类型色应用（node-device → #ff7f0e）",
          "#ff7f0e" in svg and rcs == [0, 0, 0, 0], {"rcs": rcs})
    shutil.rmtree(root, ignore_errors=True)


def t_background_apply():
    root = tempfile.mkdtemp(prefix="sfs_e_ba_")
    style = json.dumps({"palette": ["#1f77b4", "#ff7f0e"], "background": "#1E3A5F",
                        "grays": ["#333333"], "font": {"family": "Arial", "sizes": [12]},
                        "stroke_widths": [1.5]})
    fig = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300">
  <rect x="0" y="0" width="400" height="300" fill="#ffffff"/>
  <rect x="40" y="40" width="120" height="80" fill="#1f77b4"/>
  <text x="50" y="90" font-family="Arial" font-size="12" fill="#333333">Label</text>
</svg>
"""
    inp, work, out = mkcase(root, CASE_BASE, {"style.json": style, "fig1.svg": fig})
    rcs = [run(c, inp, work, out)[0] for c in ("inspect", "plan", "unify", "verify")]
    with open(os.path.join(out, "fig1.svg"), encoding="utf-8") as f:
        svg = f.read()
    verif = json.load(open(os.path.join(out, "verification.json"), encoding="utf-8"))
    c8 = next(c for c in verif["checks"] if c["id"] == "C8")
    check("style.json 背景色应用 + 深底联动白字",
          "#1e3a5f" in svg.lower() and "#ffffff" in svg.lower() and c8["pass"],
          {"rcs": rcs})
    shutil.rmtree(root, ignore_errors=True)


def t_taskmd_hints():
    root = tempfile.mkdtemp(prefix="sfs_e_tm_")
    inp, work, out = mkcase(root, CASE_BASE, {
        "style.json": "{}",
        "task.md": "# 任务\n请统一系列图风格：主色 #2563eb，辅助色 #0f9d8f；字体用 DejaVu Sans。\n",
        "fig1.svg": FIG_GRAY})
    rc, _ = run("inspect", inp, work, out)
    rc2, payload = run("plan", inp, work, out)
    sc = json.load(open(os.path.join(out, "style_config.json"), encoding="utf-8"))
    pal = sc["style_ir"]["palette"]
    check("task.md 样式提示确定性并入 style_config",
          "#2563eb" in pal and sc["style_ir"]["font_family"] == "DejaVu Sans",
          {"palette": pal, "font": sc["style_ir"]["font_family"]})
    shutil.rmtree(root, ignore_errors=True)


def main():
    t_assets(); t_css_cascade(); t_important_warn(); t_gray_snap()
    t_raster_and_terms(); t_contract_dialects(); t_missing_case()
    t_early_partial(); t_tamper_block(); t_tamper_geometry()
    t_run_onecmd(); t_selftest()
    t_terms_replace_protected(); t_dark_bg_contrast(); t_contract_exact_paths()
    t_pil_render(); t_type_color_consistency(); t_stem_target_binding()
    t_type_colors_apply(); t_background_apply(); t_taskmd_hints()
    n_fail = sum(1 for _n, ok, _d in results if not ok)
    print("\n==== edge_suite: {} 项, FAIL {} 项 ====".format(len(results), n_fail))
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())

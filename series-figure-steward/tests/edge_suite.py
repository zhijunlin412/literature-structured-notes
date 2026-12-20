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
    check("位图登记 + 术语表登记（rows=2，不翻译）",
          rc_i == 0 and len(insp["raster_figures"]) == 1 and c7["pass"]
          and c7["detail"]["rows"] == 2, {"c7": c7})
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


def main():
    t_assets(); t_css_cascade(); t_important_warn(); t_gray_snap()
    t_raster_and_terms(); t_contract_dialects(); t_missing_case()
    t_early_partial(); t_tamper_block(); t_tamper_geometry()
    t_run_onecmd(); t_selftest()
    n_fail = sum(1 for _n, ok, _d in results if not ok)
    print("\n==== edge_suite: {} 项, FAIL {} 项 ====".format(len(results), n_fail))
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())

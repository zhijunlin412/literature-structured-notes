#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py -- synthetic end-to-end self-check for the paper2ppt-evidence-skill skill.

Generates a SMALL SYNTHETIC paper + case (never formal case data), runs the full
seven-stage pipeline through the real CLIs, and asserts the key invariants
(extraction, gates, deck validity, audit honesty, contract coverage). Safe to run
anywhere: stdlib core; matplotlib/poppler/soffice are used when present and skipped
honestly when absent. Nothing here is a case answer.

Usage:  python3 tests/selftest.py [--root DIR] [--keep]
Exit:   0 = all checks passed, 1 = failures (printed).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
SCRIPTS = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS))

FAILS = []


def check(name, cond, extra=""):
    tag = "PASS" if cond else "FAIL"
    line = "%s %s" % (tag, name) if cond else "%s %s | %s" % (tag, name, extra)
    print(line)
    if not cond:
        FAILS.append(name)


def run(argv, timeout=180):
    proc = subprocess.run(argv, capture_output=True, timeout=timeout,
                          encoding="utf-8", errors="replace")
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def make_paper_pdf(path):
    """Tiny synthetic 'paper' (matplotlib). Returns True if written."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.backends.backend_pdf import PdfPages
        import textwrap
    except Exception:
        return False

    def block(t, w=95):
        return "\n\n".join("\n".join(textwrap.wrap(p, w)) for p in t.split("\n\n"))

    with PdfPages(str(path)) as pdf:
        fig = plt.figure(figsize=(8.27, 11.69))
        fig.text(0.1, 0.9, "Block Pruning for Efficient Long-Context Inference", fontsize=15)
        fig.text(0.1, 0.86, "Alice Smith, Bob Jones", fontsize=10)
        fig.text(0.1, 0.75, block(
            "Abstract\n\nWe propose adaptive block pruning, a training-free method that "
            "reduces 64K prefill latency by 38% while preserving baseline accuracy. On the "
            "LongBench suite our method reaches 82.6% F1 at 130 ms latency, against a dense "
            "baseline of 82.9% F1 at 210 ms."), fontsize=9)
        fig.text(0.1, 0.5, block(
            "1 Introduction\n\nLong-context transformers are bottlenecked by the quadratic "
            "attention cost and linear KV-cache growth. Existing static sliding windows miss "
            "long-range dependencies at 64K tokens. Prior work by Chen et al. explores "
            "learned sparsity but requires retraining."), fontsize=9)
        pdf.savefig(fig); plt.close(fig)
        fig = plt.figure(figsize=(8.27, 11.69))
        fig.text(0.1, 0.9, block(
            "3 Method\n\nOur scorer assigns each 64-token block an importance score per head "
            "and keeps the top 30% blocks. Selection is contiguous, which preserves cache "
            "locality and enables a 1.6x prefill speedup."), fontsize=9)
        ax = fig.add_axes([0.15, 0.35, 0.7, 0.25])
        ax.axis("off")
        for i, label in enumerate(["input", "scorer", "top-k", "cache"]):
            ax.add_patch(plt.Rectangle((0.05 + i * 0.24, 0.35), 0.18, 0.3, fill=False))
            ax.text(0.14 + i * 0.24, 0.5, label, ha="center", va="center", fontsize=9)
        ax.set_xlim(0, 1); ax.set_ylim(0, 1)
        fig.text(0.15, 0.28, "Figure 1: Overview of the proposed block-pruning framework.",
                 fontsize=9)
        pdf.savefig(fig); plt.close(fig)
        fig = plt.figure(figsize=(8.27, 11.69))
        ax = fig.add_axes([0.15, 0.55, 0.7, 0.28])
        x = range(3)
        ax.bar([i - 0.2 for i in x], [82.9, 82.6, 79.5], width=0.35, label="F1")
        ax.bar([i + 0.2 for i in x], [210, 130, 118], width=0.35, label="latency (ms)")
        ax.set_xticks(list(x)); ax.set_xticklabels(["dense", "ours-30%", "ours-20%"])
        ax.legend(fontsize=8)
        fig.text(0.15, 0.5, "Figure 2: Accuracy comparison on LongBench with latency.",
                 fontsize=9)
        fig.text(0.1, 0.35, block(
            "4 Experiments\n\nTable 1: Main results on LongBench. dense 82.9% 210 ms; "
            "H2O 81.4% 150 ms; ours-30% 82.6% 130 ms; ours-20% 79.5% 118 ms. Our method "
            "improves F1 by 1.2 points over H2O and cuts latency by 38% versus the dense "
            "baseline."), fontsize=9)
        pdf.savefig(fig); plt.close(fig)
        fig = plt.figure(figsize=(8.27, 11.69))
        fig.text(0.1, 0.9, block(
            "5 Limitations and Conclusion\n\nWe evaluate English benchmarks only; "
            "multilingual performance is untested. Block size is a sensitive hyperparameter. "
            "Contiguous block selection enables fast, auditable 64K inference without "
            "retraining."), fontsize=9)
        pdf.savefig(fig); plt.close(fig)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(HERE / "run"),
                    help="scratch root (created with os.makedirs)")
    ap.add_argument("--keep", action="store_true", help="keep scratch dir on success")
    args = ap.parse_args()

    root = Path(args.root)
    input_dir = root / "input"
    work = root / "work"
    out = root / "output"
    for d in (input_dir, work, out):
        d.mkdir(parents=True, exist_ok=True)

    # ---------- synthetic case ----------
    paper_pdf = input_dir / "paper.pdf"
    pdf_ok = make_paper_pdf(paper_pdf)
    if not pdf_ok:
        (input_dir / "paper.txt").write_text(
            "Abstract\nWe propose adaptive block pruning. It reduces 64K prefill latency "
            "by 38% while preserving baseline accuracy: 82.6% F1 at 130 ms vs 82.9% at "
            "210 ms.\n\n1 Introduction\nExisting static sliding windows miss long-range "
            "dependencies at 64K tokens.\n\n3 Method\nOur scorer keeps the top 30% blocks "
            "per head.\n\n4 Experiments\nTable 1: Main results. ours-30% 82.6% F1 130 ms. "
            "Improves F1 by 1.2 points over H2O and cuts latency by 38%.\n\n"
            "5 Limitations\nWe evaluate English benchmarks only.\n", encoding="utf-8")
    case = {
        "case_id": "selftest-synthetic-001",
        "constraints": {"audience": "group meeting", "duration_minutes": 5,
                        "min_slides": 4, "max_slides": 6, "language": "en",
                        "mode": "create_from_template"},
        "output_contract": {"required": ["case_id", "status", "pptx_path", "deliverables",
                                         "sources", "evidence_map", "speaker_notes_summary",
                                         "uncertainty", "change_records"]},
    }
    if pdf_ok:
        case["paper_pdf"] = "paper.pdf"
    else:
        case["paper"] = "paper.txt"
    (input_dir / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    (input_dir / "task.md").write_text(
        "# Selftest\n\nTurn the attached synthetic paper into a 5-minute talk (4-6 slides).",
        encoding="utf-8")

    import ooxml_engine  # noqa: E402
    ooxml_engine.make_default_template(str(input_dir / "template.pptx"))
    case["template_pptx"] = "template.pptx"
    (input_dir / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    check("case prepared (pdf=%s)" % pdf_ok, (input_dir / "case.json").is_file())

    def cli(script, *rest):
        return run([sys.executable, "-X", "utf8", str(SCRIPTS / script)] + list(rest))

    # ---------- Stage 1 ----------
    rc, log = cli("env_probe.py", "--input-dir", str(input_dir), "--work-dir", str(work),
                  "--output-dir", str(out), "--out", str(work / "preflight_report.json"))
    pre = json.loads((work / "preflight_report.json").read_text(encoding="utf-8"))
    check("stage1 env_probe", rc == 0 and (work / "preflight_report.json").is_file(), log[-400:])
    check("stage1 case_id", pre["case"]["case_id"] == "selftest-synthetic-001")
    check("stage1 contract fields", "evidence_map" in pre["case"]["output_contract_meta"]["fields"])
    early = json.loads((out / "result.json").read_text(encoding="utf-8"))
    check("stage1 early partial", early["status"] == "partial" and early["case_id"] == case["case_id"])

    # ---------- Stage 2 ----------
    rc, log = cli("paper_extract.py", "--preflight", str(work / "preflight_report.json"),
                  "--work-dir", str(work), "--out", str(work / "paper_evidence.json"),
                  "--ocr-auto")
    ev = json.loads((work / "paper_evidence.json").read_text(encoding="utf-8"))
    doc = ev["documents"][0]
    check("stage2 extract rc", rc == 0, log[-400:])
    check("stage2 doc ok", doc["status"] in ("ok", "partial"), doc["status"])
    if pdf_ok:
        kinds = {f["figure_id"]: f["kind"] for f in doc["figures"]}
        check("stage2 figure kinds", kinds.get("fig:1") == "schematic_diagram"
              and kinds.get("fig:2") == "experimental_data", kinds)
        check("stage2 sections", any("Method" in s["title"] for s in doc["sections"]),
              [s["title"] for s in doc["sections"]])
        claims = {c["text"] for c in doc["numeric_claims"]}
        check("stage2 numeric claims", any("82.6" in c for c in claims)
              and any("130" in c for c in claims), sorted(claims)[:8])
    rc, log = cli("template_inspect.py", "--preflight", str(work / "preflight_report.json"),
                  "--out", str(work / "template_spec.json"))
    spec = json.loads((work / "template_spec.json").read_text(encoding="utf-8"))
    check("stage2 template", rc == 0 and spec["present"] and len(spec["layouts"]) >= 2, log[-400:])

    # ---------- Stage 3 (synthetic plan) ----------
    fig2 = next((f for f in doc.get("figures", []) if f["figure_id"] == "fig:2"), None)
    slides = [
        {"slide_number": 1, "role": "title", "layout": 0,
         "headline": "Adaptive block pruning cuts 64K prefill latency by 38%",
         "bullets": [],
         "notes": {"transition": "", "talking_points": "Open on the prefill pain.",
                   "emphasis": "38% is end-to-end.", "qa_backup": "Training-free method."},
         "evidence": [{"doc_id": doc["doc_id"], "section": "Abstract", "page": 1,
                       "usage": "supporting_text", "quote": "reduces 64K prefill latency by 38%",
                       "numeric_claims": [{"text": "38%", "unit": "%"}]}],
         "duration_sec": 40},
        {"slide_number": 2, "role": "problem", "layout": 1,
         "headline": "Static sliding windows miss long-range dependencies at 64K",
         "bullets": ["Attention cost grows quadratically", "KV-cache grows linearly",
                     "Learned sparsity needs retraining"],
         "notes": {"transition": "Why is prefill slow?", "talking_points": "Memory-wall intuition.",
                   "emphasis": "Prior work is prior work.", "qa_backup": "Window 4096."},
         "evidence": [{"doc_id": doc["doc_id"], "section": "1", "page": 1,
                       "usage": "supporting_text",
                       "quote": "sliding windows miss long-range dependencies"}],
         "duration_sec": 60},
        {"slide_number": 3, "role": "method", "layout": 1,
         "headline": "A lightweight scorer keeps the top-30% blocks per head",
         "bullets": ["Blocks of 64 tokens scored per head", "Contiguous selection keeps locality",
                     "Selection preserves cache locality"],
         "notes": {"transition": "Now the design.", "talking_points": "Walk the pipeline.",
                   "emphasis": "Inference-time only.", "qa_backup": "Block size 64 wins."},
         "evidence": [{"doc_id": doc["doc_id"], "section": "3",
                       "page": 2 if pdf_ok else 1, "usage": "context_diagram",
                       "quote": "keeps the top 30% blocks",
                       "numeric_claims": [{"text": "30%", "unit": "%"}]}],
         "duration_sec": 70},
        {"slide_number": 4, "role": "results", "layout": 1,
         "headline": "82.6% F1 at 130 ms — dense parity at 62% latency",
         "bullets": ["F1 82.6% vs dense 82.9%", "Latency 130 ms vs 210 ms",
                     "Beats H2O by 1.2 F1 points"],
         "notes": {"transition": "The numbers.", "talking_points": "Middle bar group.",
                   "emphasis": "ours-20% is faster but weaker.", "qa_backup": "Table 1."},
         "evidence": [{"doc_id": doc["doc_id"], "section": "4",
                       "page": 3 if pdf_ok else 1, "usage": "quantitative_result",
                       "quote": "improves F1 by 1.2 points over H2O",
                       "numeric_claims": [{"text": "82.6%", "unit": "%"}]}],
         "derived_claims": [{"text": "62%", "expression": "130 / 210 * 100",
                              "source_values": ["130 ms", "210 ms"]}],
         "duration_sec": 70},
        {"slide_number": 5, "role": "conclusion", "layout": 1,
         "headline": "Auditable 64K inference, with English-only evidence so far",
         "bullets": ["Multilingual performance untested", "Block size is sensitive",
                     "No retraining required"],
         "notes": {"transition": "Wrap up.", "talking_points": "Own the limitations.",
                   "emphasis": "From Section 5.", "qa_backup": "Multilingual next."},
         "evidence": [{"doc_id": doc["doc_id"], "section": "5",
                       "page": 4 if pdf_ok else 1, "usage": "limitation",
                       "quote": "English benchmarks only"}],
         "duration_sec": 50},
    ]
    if fig2 and fig2.get("asset_path"):
        slides[3]["figure"] = {"asset_path": fig2["asset_path"], "paper_ref": "Figure 2",
                               "caption": "Accuracy comparison on LongBench with latency.",
                               "kind": "experimental_data", "max_height_in": 2.8}
        slides[3]["evidence"][0]["figure_id"] = "fig:2"
    plan = {"schema_version": "1.0", "case_id": case["case_id"], "language": "en",
            "audience": "group meeting", "duration_minutes": 5,
            "deck_title": "Block Pruning (selftest)", "mode": "create_from_template",
            "slides": slides}
    (work / "deck_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2),
                                         encoding="utf-8")

    # ---------- Stage 4 ----------
    rc, log = cli("plan_validate.py", "--plan", str(work / "deck_plan.json"),
                  "--template-spec", str(work / "template_spec.json"),
                  "--paper-evidence", str(work / "paper_evidence.json"),
                  "--preflight", str(work / "preflight_report.json"),
                  "--out", str(work / "plan_validation.json"))
    val = json.loads((work / "plan_validation.json").read_text(encoding="utf-8"))
    check("stage4 validate rc", rc == 0, [i["code"] for i in val["issues"]] + [log[-300:]])
    check("stage4 valid", val["valid"] is True and val["error_count"] == 0,
          [i for i in val["issues"] if i["severity"] == "error"][:3])

    # negative gate: an ungrounded number must be caught
    bad = json.loads(json.dumps(plan))
    bad["slides"][3]["evidence"][0]["numeric_claims"] = [{"text": "99.9%", "unit": "%"}]
    (work / "deck_plan_bad.json").write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    rc2, _log2 = cli("plan_validate.py", "--plan", str(work / "deck_plan_bad.json"),
                     "--template-spec", str(work / "template_spec.json"),
                     "--paper-evidence", str(work / "paper_evidence.json"),
                     "--preflight", str(work / "preflight_report.json"),
                     "--out", str(work / "plan_validation_bad.json"))
    val2 = json.loads((work / "plan_validation_bad.json").read_text(encoding="utf-8"))
    check("stage4 negative gate", rc2 == 2 and any(
        i["code"] == "UNGROUNDED_NUMBER" for i in val2["issues"]),
        [i["code"] for i in val2["issues"]])

    # ---------- Stage 5 ----------
    rc, log = cli("deck_build.py", "--plan", str(work / "deck_plan.json"),
                  "--template-spec", str(work / "template_spec.json"),
                  "--preflight", str(work / "preflight_report.json"),
                  "--work-dir", str(work), "--out", str(out / "presentation.pptx"),
                  "--report", str(work / "build_report.json"))
    rep = json.loads((work / "build_report.json").read_text(encoding="utf-8"))
    check("stage5 build", rc == 0 and rep["status"] == "completed",
          "%s %s" % (rep.get("status"), log[-300:]))
    check("stage5 slide count", rep["slide_count"] == 5, rep["slide_count"])
    zf = zipfile.ZipFile(str(out / "presentation.pptx"))
    names = zf.namelist()
    check("stage5 zip ok", zf.testzip() is None)
    check("stage5 notes slides", len([n for n in names if n.startswith("ppt/notesSlides/")]) >= 5)
    s4 = zf.read("ppt/slides/slide4.xml").decode("utf-8")
    check("stage5 figure embedded" if fig2 and fig2.get("asset_path") else "stage5 text deck",
          ("<p:pic>" in s4) if fig2 and fig2.get("asset_path") else True)
    zf.close()

    # ---------- Stage 6 ----------
    rc, log = cli("render_audit.py", "--pptx", str(out / "presentation.pptx"),
                  "--plan", str(work / "deck_plan.json"),
                  "--paper-evidence", str(work / "paper_evidence.json"),
                  "--preflight", str(work / "preflight_report.json"),
                  "--build-report", str(work / "build_report.json"),
                  "--work-dir", str(work), "--output-dir", str(out),
                  "--out", str(work / "render_audit.json"))
    aud = json.loads((work / "render_audit.json").read_text(encoding="utf-8"))
    pc = aud["pptx_checks"]
    check("stage6 audit rc", rc == 0, log[-300:])
    check("stage6 static clean", pc["valid_archive"] and not pc["out_of_bounds"]
          and not pc["negative_coords"] and not pc["footer_collisions"],
          {k: pc[k] for k in ("out_of_bounds", "negative_coords", "footer_collisions")})
    check("stage6 notes coverage", pc["notes_coverage"] == 1.0, pc["notes_missing_slides"])
    check("stage6 render honest", aud["render"]["render_status"] in
          ("rendered_pdf_and_png", "pdf_only", "partial_missing_renderer"),
          aud["render"]["render_status"])

    # ---------- Stage 7 ----------
    rc, log = cli("result_finalize.py", "--case", str(input_dir / "case.json"),
                  "--task", str(input_dir / "task.md"),
                  "--preflight", str(work / "preflight_report.json"),
                  "--plan", str(work / "deck_plan.json"),
                  "--validation", str(work / "plan_validation.json"),
                  "--audit", str(work / "render_audit.json"),
                  "--build-report", str(work / "build_report.json"),
                  "--output-dir", str(out), "--out", str(out / "result.json"))
    res = json.loads((out / "result.json").read_text(encoding="utf-8"))
    check("stage7 finalize rc", rc == 0, log[-300:])
    check("stage7 case_id", res["case_id"] == "selftest-synthetic-001")
    check("stage7 contract complete", res["contract_coverage"]["missing"] == [],
          res["contract_coverage"])
    check("stage7 evidence map", len(res["evidence_map"]) == 5, len(res["evidence_map"]))
    check("stage7 honest status", res["status"] in ("completed", "partial"), res["status"])
    check("stage7 artifacts hashed", all(a.get("sha256") for a in res["artifacts"]))
    if res["status"] == "completed":
        check("stage7 previews exist", bool(res["rendered_previews"]["pdf_path"]))

    print()
    if FAILS:
        print("SELFTEST: %d FAILURES" % len(FAILS))
        return 1
    print("SELFTEST: ALL PASS (synthetic end-to-end; renderer=%s)" % aud["render"]["render_status"])
    if not args.keep:
        print("(scratch kept at %s -- pass no --keep to inspect)" % root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

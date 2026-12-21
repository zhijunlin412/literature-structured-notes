#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Normalize a G04 case input into a single case_plan.json.

Reads /input/case.json (and optionally task.md) and tolerates the field
dialects seen across cases: labels / targets / edits / label_table /
corrections, old / original / before, new / correct / replacement,
zh / zh_text / target_zh, bbox / box / rect / region (+bbox_norm, +xywh),
language / target_language / language_version, and several output_contract
shapes.  Unknown structures degrade to explicit ``unresolved`` entries
instead of guesses -- the target text is never invented or translated here.

Usage:
    python prepare_case.py CASE.json [TASK.md] [--image-root DIR] [-o case_plan.json]

Exit codes: 0 ok, 2 case unreadable or no labels found.
"""

import argparse
import json
import os
import re
import sys

CASE_ID_KEYS = ("case_id", "caseId", "id", "case", "case_name", "name")
LANGUAGE_KEYS = ("language", "lang", "target_language", "output_language",
                 "language_version", "languages", "output_lang", "locale")
IMAGE_KEYS = ("image", "image_path", "input_image", "figure", "figure_path",
              "source_image", "original_image", "source", "original", "input",
              "picture", "png")
LABELS_KEYS = ("labels", "targets", "edits", "annotations", "items",
               "replacements", "pairs", "label_table", "corrections",
               "fix_table", "fixTable", "labelTable")
CONTRACT_KEYS = ("output_contract", "outputContract", "contract",
                 "outputs_contract", "deliverables", "output_spec")
FONT_KEYS = ("font", "font_requirement", "typography", "fonts", "font_spec")
NEST_KEYS = ("input", "task", "data", "spec", "request", "case")

ID_KEYS = ("id", "label_id", "labelId", "name", "key", "tag")
OLD_KEYS = ("old", "original", "old_text", "source_text", "before", "current",
            "baseline", "wrong", "incorrect", "typo", "src", "from")
NEW_KEYS = ("new", "correct", "new_text", "target_text", "replacement",
            "after", "fixed", "target", "corrected", "to", "approved")
ZH_KEYS = ("zh", "zh_text", "target_zh", "zh_label", "chinese", "cn",
           "zh_cn", "chinese_text")
EN_KEYS = ("en", "en_text", "target_en", "en_label", "english",
           "en_us", "english_text")
BBOX_KEYS = ("bbox", "box", "rect", "region", "bounds", "frame", "area")
OBJECT_KEYS = ("object", "anchor", "description", "location", "where",
               "target_object", "position_text", "note")
ALIGN_KEYS = ("align", "alignment", "halign")

CJK_RE = re.compile(r"[一-鿿㐀-䶿]")


def read_text(path):
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except (UnicodeDecodeError, LookupError):
            continue
    raise ValueError("cannot decode %s as utf-8/gb18030" % path)


def read_json(path):
    return json.loads(read_text(path))


def write_json(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def first_key(obj, keys, depth=1):
    """Return (key, value) of the first matching key, optionally one nest level down."""
    if not isinstance(obj, dict):
        return None, None
    for k in keys:
        if k in obj and obj[k] not in (None, ""):
            return k, obj[k]
    if depth:
        for nest in NEST_KEYS:
            inner = obj.get(nest)
            if isinstance(inner, dict):
                hit = first_key(inner, keys, depth=0)
                if hit[0] is not None:
                    return hit
    return None, None


def norm_language(value):
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        value = "+".join(str(v) for v in value)
    s = str(value).strip().lower().replace(" ", "").replace("_", "-")
    zh = ("zh" in s) or ("中文" in s) or ("汉" in s) or ("中" == s)
    en = ("en" in s) or ("英文" in s) or ("英" == s)
    bi = ("bi" in s[:2]) or ("双语" in s) or ("中英" in s) or ("bilingual" in s)
    both = ("+" in s and zh and en) or ("zh-en" in s) or ("zh/en" in s)
    if bi or both or (zh and en):
        return "bilingual"
    if zh:
        return "zh"
    if en:
        return "en"
    return None


def language_from_task(task_text):
    if not task_text:
        return None
    t = task_text
    if re.search(r"双语|中英|bilingual", t, re.I):
        return "bilingual"
    if re.search(r"中文版|中文版本|改成中文|译为中文|输出中文", t):
        return "zh"
    if re.search(r"英文版|英文版本|保持英文|输出英文|英文图", t):
        return "en"
    return None


def norm_bbox(value, canvas):
    """Accept [x0,y0,x1,y1], [x,y,w,h], {x,y,w,h}, normalized 0..1, or {left,top,right,bottom}."""
    if value is None or canvas is None:
        return None
    if isinstance(value, dict):
        if all(k in value for k in ("left", "top", "right", "bottom")):
            value = [value["left"], value["top"], value["right"], value["bottom"]]
        elif all(k in value for k in ("x0", "y0", "x1", "y1")):
            value = [value["x0"], value["y0"], value["x1"], value["y1"]]
        elif all(k in value for k in ("x", "y", "w", "h")):
            value = [value["x"], value["y"],
                     value["x"] + value["w"], value["y"] + value["h"]]
        elif all(k in value for k in ("x", "y", "width", "height")):
            value = [value["x"], value["y"],
                     value["x"] + value["width"], value["y"] + value["height"]]
        else:
            return None
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        vals = [float(v) for v in value]
    except (TypeError, ValueError):
        return None
    w, h = canvas
    if all(0.0 <= v <= 1.0 for v in vals) and (vals[2] > vals[0] or vals[3] > vals[1]):
        vals = [vals[0] * w, vals[1] * h, vals[2] * w, vals[3] * h]
    x0, y0, x1, y1 = (int(round(v)) for v in vals)
    if x1 <= x0 or y1 <= y0:
        return None
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, x1), min(h, y1)
    if x1 <= x0 or y1 <= y0:
        return None
    return [x0, y0, x1, y1]


def image_size(path):
    """Minimal PNG/JPEG dimension probe without Pillow."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(26)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return (int.from_bytes(head[16:20], "big"),
                    int.from_bytes(head[20:24], "big"))
        if head[:2] == b"\xff\xd8":
            with open(path, "rb") as fh:
                data = fh.read()
            i = 2
            while i < len(data) - 9:
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2):
                    return (int.from_bytes(data[i + 7:i + 9], "big"),
                            int.from_bytes(data[i + 5:i + 7], "big"))
                seg = int.from_bytes(data[i + 2:i + 4], "big")
                i += 2 + max(seg, 1)
    except OSError:
        pass
    return None


def find_image(case, root):
    key, value = first_key(case, IMAGE_KEYS)
    candidates = []
    if isinstance(value, str):
        candidates.append(value)
    elif isinstance(value, dict):
        for k in ("path", "file", "name", "filename"):
            if isinstance(value.get(k), str):
                candidates.append(value[k])
    files = case.get("input_files")
    if isinstance(files, list):
        for f in files:
            if isinstance(f, dict):
                p = f.get("path") or f.get("name")
                if isinstance(p, str) and re.search(r"\.(png|jpe?g|bmp|webp|gif)$", p, re.I):
                    candidates.append(p)
    for cand in candidates:
        p = cand if os.path.isabs(cand) else os.path.join(root, cand)
        if os.path.isfile(p):
            return os.path.normpath(p)
    if os.path.isdir(root):
        pics = [f for f in sorted(os.listdir(root))
                if re.search(r"\.(png|jpe?g|bmp|webp|gif)$", f, re.I)]
        if len(pics) == 1:
            return os.path.normpath(os.path.join(root, pics[0]))
        for f in pics:
            if f.lower() in ("original.png", "figure.png", "input.png"):
                return os.path.normpath(os.path.join(root, f))
    return None


def md_tables(text):
    """Yield (header, rows) for github-flavored markdown tables."""
    if not text:
        return
    lines = text.splitlines()
    i = 0
    while i < len(lines) - 1:
        if lines[i].lstrip().startswith("|") and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            header = [c.strip() for c in lines[i].strip().strip("|").split("|")]
            rows = []
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                rows.append([c.strip() for c in lines[j].strip().strip("|").split("|")])
                j += 1
            yield header, rows
            i = j
        else:
            i += 1


def labels_from_task(task_text, warnings):
    out = []
    for header, rows in md_tables(task_text):
        norm = [re.sub(r"\s+", "", h).lower() for h in header]
        def col(*names):
            for n in names:
                if n in norm:
                    return norm.index(n)
            return None
        ci = col("id", "标签", "编号")
        co = col("原文", "旧文字", "original", "old", "before", "当前", "错字")
        cn = col("改为", "正确文字", "correct", "new", "replacement", "目标", "应改为")
        cz = col("中文", "zh")
        ce = col("英文", "en")
        cb = col("bbox", "位置框", "框", "box")
        if co is None and cn is None and cz is None and ce is None:
            continue
        for r in rows:
            def cell(idx):
                return r[idx] if idx is not None and idx < len(r) else None
            bbox = None
            rawb = cell(cb)
            if rawb:
                nums = re.findall(r"-?\d+(?:\.\d+)?", rawb)
                if len(nums) >= 4:
                    bbox = [float(v) for v in nums[:4]]
            lab = {"id": cell(ci), "old": cell(co), "new": cell(cn),
                   "zh": cell(cz), "en": cell(ce), "bbox": bbox, "source": "task.md"}
            if any(lab[k] for k in ("old", "new", "zh", "en")):
                out.append(lab)
    if out:
        warnings.append("labels extracted from task.md markdown table; verify against figure")
    return out


def parse_label(item, index):
    if not isinstance(item, dict):
        return None
    lab = {"warnings": []}
    _, lab["id"] = first_key(item, ID_KEYS, depth=0)
    if not lab["id"]:
        lab["id"] = "L%d" % (index + 1)
    _, lab["old"] = first_key(item, OLD_KEYS, depth=0)
    _, lab["new"] = first_key(item, NEW_KEYS, depth=0)
    _, lab["zh"] = first_key(item, ZH_KEYS, depth=0)
    _, lab["en"] = first_key(item, EN_KEYS, depth=0)
    _, lab["object"] = first_key(item, OBJECT_KEYS, depth=0)
    _, lab["align"] = first_key(item, ALIGN_KEYS, depth=0)
    for k in ("bbox", "bbox_norm", "xywh", "slot"):
        if k in item:
            lab.setdefault("_bbox_raw", item[k])
            lab["_bbox_kind"] = k
            break
    else:
        _, v = first_key(item, BBOX_KEYS, depth=0)
        if v is not None:
            lab["_bbox_raw"] = v
            lab["_bbox_kind"] = "bbox"
    return lab


def resolve_rows(lab, language, warnings):
    """Decide which exact text rows to render for this label."""
    zh, en = lab.get("zh"), lab.get("en")
    target = lab.get("new")
    missing = []
    if language == "bilingual":
        if not zh and not en:
            if target:
                has_cjk = bool(CJK_RE.search(target))
                zh, en = (target, None) if has_cjk else (None, target)
                lab["warnings"].append(
                    "bilingual requested but only single-language target given; "
                    "rendered that language only")
                missing.append("en" if has_cjk else "zh")
            else:
                missing += ["zh", "en"]
        elif not zh:
            missing.append("zh")
        elif not en:
            missing.append("en")
        rows = [r for r in (zh, en) if r]
        langs = [x for x, r in (("zh", zh), ("en", en)) if r]
    elif language == "zh":
        rows = [zh or target] if (zh or target) else []
        langs = ["zh"] if rows else []
        if en and not zh and not target:
            missing.append("zh")
    elif language == "en":
        rows = [en or target] if (en or target) else []
        langs = ["en"] if rows else []
        if zh and not en and not target:
            missing.append("en")
    else:
        rows = [target] if target else []
        langs = ["unknown"] if rows else []
    lab["rows"] = rows
    lab["row_langs"] = langs
    if missing:
        lab["missing_language_fields"] = missing
    return rows


REMOVE_WORDS = ("删除", "移除", "删掉", "去除", "去掉")


def load_side_files(root, warnings):
    """Read organizer side files next to case.json: capability_scope/font_rules/terms."""
    out = {}
    for name in ("capability_scope.json", "font_rules.json", "terms.json"):
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            continue
        try:
            out[os.path.splitext(name)[0]] = read_json(path)
        except Exception as exc:
            warnings.append("side file %s unreadable: %s" % (name, exc))
    return out


def norm_glossary(terms):
    """tolerate dict {en: zh}, list of {en, zh, id, ...}, or list of [en, zh]."""
    pairs = []
    if isinstance(terms, dict):
        for k, v in terms.items():
            if isinstance(v, str):
                pairs.append({"en": str(k), "zh": v})
            elif isinstance(v, dict):
                rec = dict(v)
                rec.setdefault("en", k)
                pairs.append(rec)
    elif isinstance(terms, list):
        for item in terms:
            if isinstance(item, dict):
                en = item.get("en") or item.get("english") or item.get("source")
                zh = item.get("zh") or item.get("chinese") or item.get("target")
                if en and zh:
                    pairs.append({"en": en, "zh": zh,
                                  "id": item.get("id") or item.get("term_id")})
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                pairs.append({"en": item[0], "zh": item[1]})
    return pairs


def resolve_via_glossary(lab, glossary, language):
    """Fill missing zh/en target from the confirmed glossary; never invent."""
    if not glossary:
        return False
    old = (lab.get("old") or "").strip()
    en = (lab.get("en") or "").strip()
    probe = en or old
    if not probe:
        return False
    low = probe.lower()
    best = None
    for term in glossary:
        t_en = str(term.get("en", "")).strip()
        if not t_en:
            continue
        t_low = t_en.lower()
        if t_low == low or (len(t_low) >= 3 and t_low in low):
            if best is None or len(t_en) > len(best.get("en", "")):
                best = term
    if best is None:
        return False
    if language in ("zh", "bilingual") and not lab.get("zh"):
        lab["zh"] = best["zh"]
        lab.setdefault("warnings", []).append(
            "zh resolved via terms.json entry '%s'" % best.get("en"))
        return True
    if language == "en" and not lab.get("en") and lab.get("old"):
        lab["en"] = best["en"]
        return True
    return False


def detect_remove(lab, task_text):
    """Explicit removal: action keywords on the label, or empty target with task-level
    removal wording. Conservative: anything ambiguous stays unresolved."""
    action = str(lab.get("action") or lab.get("op") or "").lower()
    if action in ("remove", "delete", "erase", "clear", "drop"):
        return True
    has_target = bool(lab.get("new") or lab.get("zh") or lab.get("en"))
    if not has_target and lab.get("old") and task_text:
        pos = task_text.find(str(lab["old"]))
        if pos >= 0:
            segment = task_text[max(0, pos - 40): pos + len(str(lab["old"])) + 40]
            if any(w in segment for w in REMOVE_WORDS):
                return True
    return False


def norm_contract(raw):
    """Return {'required_files': [...], 'required_fields': [...], 'hints': {...}}."""
    out = {"required_files": [], "required_fields": [], "hints": {}}
    if raw is None:
        return out
    file_pat = re.compile(r"\.(png|jpe?g|json|md|csv|txt|svg)$", re.I)

    def eat(name, desc):
        if isinstance(desc, str):
            out["hints"][name] = desc
            m = file_pat.search(desc)
            if m:
                tok = desc.split()[0] if " " not in desc.strip() else None
                for word in re.findall(r"[A-Za-z0-9_\-./]+\.(?:png|jpe?g|json|md|csv|txt|svg)", desc):
                    out["required_files"].append(word.split("/")[-1])
        elif isinstance(desc, dict):
            t = desc.get("type") or desc.get("kind") or ""
            if "file" in str(t).lower() or "path" in str(t).lower() \
                    or "image" in str(name).lower():
                p = desc.get("path") or desc.get("filename") \
                    or desc.get("name_hint") or desc.get("value")
                if isinstance(p, str) and file_pat.search(p):
                    out["required_files"].append(p.split("/")[-1])
            out["hints"][name] = desc

    if isinstance(raw, dict):
        for key in ("required_files", "files", "required", "fields", "required_fields"):
            v = raw.get(key)
            if isinstance(v, list):
                for item in v:
                    if isinstance(item, str):
                        (out["required_files"] if file_pat.search(item)
                         else out["required_fields"]).append(item)
        for key in ("fields", "properties", "outputs", "schema"):
            v = raw.get(key)
            if isinstance(v, dict):
                for name, desc in v.items():
                    eat(name, desc)
        for name, desc in raw.items():
            if name in ("required_files", "files", "required", "fields",
                        "required_fields", "properties", "outputs", "schema", "type"):
                continue
            if isinstance(desc, (str, dict)):
                eat(name, desc)
                if isinstance(desc, dict) and desc.get("required") is True:
                    if name not in out["required_fields"]:
                        out["required_fields"].append(name)
                if isinstance(desc, dict) and isinstance(desc.get("value"), str):
                    val = desc["value"]
                    if file_pat.search(val) and val not in out["required_files"]:
                        out["required_files"].append(val)
                    out["hints"].setdefault(name, desc)
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                (out["required_files"] if file_pat.search(item)
                 else out["required_fields"]).append(item)
    out["required_files"] = list(dict.fromkeys(out["required_files"]))
    out["required_fields"] = list(dict.fromkeys(out["required_fields"]))
    return out


def build_plan(case, task_text, case_path, image_root):
    warnings, unresolved = [], []
    root = image_root or os.path.dirname(os.path.abspath(case_path))
    _, case_id = first_key(case, CASE_ID_KEYS)
    if not case_id:
        case_id = os.path.splitext(os.path.basename(case_path))[0]
        warnings.append("case_id missing; derived from file name: %s" % case_id)
    image = find_image(case, root)
    if not image:
        unresolved.append("input_image_not_found")
    canvas = image_size(image) if image else None
    if image and not canvas:
        warnings.append("image dimensions unreadable without Pillow; bbox parsing deferred")
    language = norm_language(first_key(case, LANGUAGE_KEYS)[1])
    if not language:
        language = language_from_task(task_text)
        if language:
            warnings.append("language inferred from task.md: %s" % language)
    _, raw_labels = first_key(case, LABELS_KEYS)
    labels = []
    if isinstance(raw_labels, list):
        labels = [x for x in (parse_label(v, i) for i, v in enumerate(raw_labels)) if x]
    if not labels and task_text:
        labels = [x for x in (parse_label(v, i) if isinstance(v, dict) else v
                              for i, v in enumerate(labels_from_task(task_text, warnings))) if x]
    if not labels:
        unresolved.append("no_labels_found")
    seen = set()
    side = load_side_files(root, warnings)
    glossary = norm_glossary(side.get("terms")) if side.get("terms") is not None else []
    for lab in labels:
        if lab["id"] in seen:
            unresolved.append("duplicate_label_id:%s" % lab["id"])
        seen.add(lab["id"])
        lab["bbox"] = norm_bbox(lab.pop("_bbox_raw", None), canvas)
        if lab.get("bbox") is None and lab.pop("_bbox_kind", None):
            lab["warnings"].append("bbox unparseable; needs overrides")
        else:
            lab.pop("_bbox_kind", None)
        if detect_remove(lab, task_text):
            lab["action"] = "remove"
            lab["rows"] = []
            lab["row_langs"] = []
            continue
        resolve_rows(lab, language, warnings)
        if not lab["rows"] and glossary:
            resolve_via_glossary(lab, glossary, language)
            if lab.get("zh") or lab.get("en"):
                resolve_rows(lab, language, warnings)
        if not lab["rows"]:
            unresolved.append("no_target_text:%s" % lab["id"])
    _, font_hint = first_key(case, FONT_KEYS)
    _, raw_contract = first_key(case, CONTRACT_KEYS)
    protect = []
    _, raw_protect = first_key(case, ("protect_rects", "protected",
                                      "protected_regions", "protect",
                                      "keep_regions", "no_edit_regions"))
    if isinstance(raw_protect, list):
        for item in raw_protect:
            box = norm_bbox(item, canvas)
            if box:
                protect.append(box)
            else:
                warnings.append("unparseable protect rect ignored: %r" % (item,))
    return {
        "schema": "case_plan/1",
        "case_id": str(case_id),
        "source": image,
        "canvas": list(canvas) if canvas else None,
        "language": language,
        "protect": protect,
        "font_rules": side.get("font_rules") if isinstance(side.get("font_rules"), dict) else None,
        "capability_scope": side.get("capability_scope"),
        "glossary_source": "terms.json" if glossary else None,
        "glossary_size": len(glossary),
        "font_hint": font_hint if isinstance(font_hint, (dict, str)) else None,
        "labels": labels,
        "output_contract": norm_contract(raw_contract),
        "output_contract_raw": raw_contract,
        "unresolved": unresolved,
        "warnings": warnings,
        "provenance": {"case_path": os.path.abspath(case_path)},
    }



def _utf8_stdio():
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("case")
    ap.add_argument("task", nargs="?", default=None)
    ap.add_argument("--image-root", default=None)
    ap.add_argument("-o", "--out", default=None)
    args = ap.parse_args(argv)
    try:
        case = read_json(args.case)
    except Exception as exc:
        print("prepare_case: cannot read case: %s" % exc, file=sys.stderr)
        return 2
    task_text = None
    if args.task and os.path.isfile(args.task):
        task_text = read_text(args.task)
    elif not args.task:
        for cand in (os.path.join(os.path.dirname(os.path.abspath(args.case)), "task.md"),
                     "/input/task.md"):
            if os.path.isfile(cand):
                task_text = read_text(cand)
                break
    plan = build_plan(case, task_text, args.case, args.image_root)
    out = args.out or "case_plan.json"
    write_json(out, plan)
    print("prepare_case: %d labels, language=%s, image=%s" % (
        len(plan["labels"]), plan["language"],
        plan["source"] or "MISSING"))
    for u in plan["unresolved"]:
        print("prepare_case: UNRESOLVED %s" % u, file=sys.stderr)
    for w in plan["warnings"]:
        print("prepare_case: warning: %s" % w, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

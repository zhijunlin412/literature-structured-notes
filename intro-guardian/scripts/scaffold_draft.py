# -*- coding: utf-8 -*-
"""scaffold_draft.py — 从事实底稿与文献库自动生成 draft 骨架。

把"从零写合规 draft.json"降级为"填散文"：
- 每篇文献自动抽取候选证据句（逐字摘自 text，按含数字/结果动词优先排序），
  模型只需从候选句中**照抄**一句作为 evidence.quote，天然满足逐字绑定；
- 每个底稿锚点自动生成一条贡献槽位并附 anchor_text，模型只写贡献句；
- 所有文献先放进一个"待分组"组，模型按问题/方法路线拆组并补比较句。

用法:
  python scaffold_draft.py --fact-draft work/fact_draft.json --library work/library.json \
      --out work/draft.skeleton.json [--max-quotes 3]
"""
import argparse, json, re, sys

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

SENT_ZH = re.compile(r"(?<=[。！？；])")
SENT_EN = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\[])")
RESULT_WORDS = re.compile(
    r"achiev|demonstrat|show|report|outperform|improv|deliver|exhibit|"
    r"表明|证实|实现|达到|优于|提升|降低|报道", re.I)
# 常见缩写中的句点不是句界（vs. RHE / et al. / i.e. / Fig. 等），切句前保护、切完还原
_ABBR_PROTECT = [r"\bvs\.", r"\bet al\.", r"\bi\.e\.", r"\be\.g\.", r"\bcf\.",
                 r"\bFig\.", r"\bFigs\.", r"\bEq\.", r"\bDr\.", r"\bProf\.",
                 r"\bca\.", r"\bapprox\.", r"\bNo\.", r"\betc\.", r"\bwt\.", r"\bvol\."]
_ABBR_RE = re.compile("(" + "|".join(_ABBR_PROTECT) + ")")
_SENTINEL = "\x01"

def _protect(m):
    return m.group(0).replace(".", _SENTINEL)

def sentences(text):
    """中英混合切句；返回的每句都是 text 的逐字片段（仅压缩了空白）。"""
    flat = re.sub(r"\s+", " ", text or "").strip()
    if not flat:
        return []
    flat = _ABBR_RE.sub(_protect, flat)
    parts = []
    for chunk in SENT_ZH.split(flat):
        parts.extend(SENT_EN.split(chunk))
    return [p.strip().replace(_SENTINEL, ".") for p in parts if p and len(p.strip()) >= 20]

def candidate_quotes(text, n):
    """按"含数字/结果动词优先、保持原文顺序"挑 n 句候选证据。"""
    sents = sentences(text)
    if not sents:
        return []
    def score(s):
        return (2 if re.search(r"\d", s) else 0) + (1 if RESULT_WORDS.search(s) else 0)
    ranked = sorted(range(len(sents)), key=lambda i: (-score(sents[i]), i))
    keep = sorted(ranked[:n])
    return [sents[i] for i in keep]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fact-draft", required=True)
    ap.add_argument("--library", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-quotes", type=int, default=3)
    a = ap.parse_args()

    fd = load_json_or_fatal(a.fact_draft, "事实底稿")
    lib = load_json_or_fatal(a.library, "文献库")
    if not isinstance(fd, dict):
        fd = {}
    if not isinstance(lib, dict):
        lib = {}
    anchors = [x for x in (fd.get("anchors") or []) if isinstance(x, dict) and x.get("id")]
    works = [w for w in (lib.get("works") or []) if isinstance(w, dict) and w.get("key")]

    skeleton = {
        "_填写说明": [
            "本文件由 scaffold_draft.py 生成：只需填写散文字段，另存为 draft.json 后重跑流水线。",
            "background[i].text：背景句（2-4 句，citations 填文献 key；空话套话必须同句带引用或具体对象）。",
            "related_work.groups：把'待分组'里的文献按问题/方法路线拆成 2-4 组，给每组写 dimension 与 comparison（同维度取舍/适用条件/局限）。",
            "每篇文献的 claim 是你写的转述句（句中数字必须出自该文献原文）；evidence.quote 必须从 candidates 里**整句照抄**（check 逐字核验，改写即 error）；role 填引用功能（背景脉络/方法基础/对比基准），route 填方法路线、limitation 填局限（供综合矩阵复核）。",
            "gap[i].statement：研究空白（具体指到缺口，不写'相关研究较少'式空话）；derived_from 填推出它所依据的文献 key，basis 必须写明推导说明；属于作者判断的把 status 改为 author_judgment。",
            "contributions[i].statement：贡献句；数字必须能在 anchor_text 中找到（与他文比较的数字须把该文献 key 填入 citations）；addresses 填该贡献填补的空白序号（如 [1]）。",
            "填完后删除所有 candidates / anchor_text / _填写说明 字段亦可（check 会忽略它们），留着不影响校验。",
        ],
        "background": [
            {"text": "", "citations": [], "move": "问题", "note": "宏观问题及其重要性"},
            {"text": "", "citations": [], "move": "应对", "note": "针对该问题已有的应对路线/评价基准"},
            {"text": "", "citations": [], "move": "对象", "note": "收窄到本文的具体材料/方法对象"},
            {"text": "", "citations": [], "move": "矛盾", "note": "该对象的核心矛盾——引出本文问题"},
        ],
        "related_work": {
            "groups": [{
                "dimension": "待分组（请按问题/方法路线拆成 2-4 组并重命名本字段）",
                "topic": "",
                "works": [
                    {"key": w.get("key"),
                     "title": w.get("title"),
                     "claim": "",
                     "role": "", "route": "", "limitation": "",
                     "evidence": {"quote": "",
                                  "candidates": candidate_quotes(w.get("text") or "", a.max_quotes)}}
                    for w in works
                ],
                "comparison": "",
            }]
        },
        "gap": [
            {"statement": "", "derived_from": [], "basis": "", "status": "derived"},
        ],
        "contributions": [
            {"statement": "", "anchor": x.get("id"),
             "anchor_text": (x.get("text") or "")[:200],
             "citations": [], "addresses": [], "evidence_note": ""}
            for x in anchors
        ] or [{"statement": "", "anchor": "", "citations": [], "addresses": [],
               "evidence_note": "底稿无锚点：贡献只写方法层面并注明'结果待补'"}],
        "human_review": [],
        "uncertainty": [],
    }
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(skeleton, f, ensure_ascii=False, indent=2)
    n_cand = sum(len(w["evidence"]["candidates"])
                 for g in skeleton["related_work"]["groups"] for w in g["works"])
    print(f"骨架已生成：文献 {len(works)} 篇（候选证据句 {n_cand} 条）| 贡献槽位 {len(skeleton['contributions'])} 个")
    print(f"written: {a.out}")
    print("下一步：填写散文字段后另存为 draft.json，重跑流水线（intro_pipeline.py）。")

if __name__ == "__main__":
    main()

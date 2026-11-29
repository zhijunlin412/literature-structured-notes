#!/usr/bin/env python3
# tex_autofix.py — LaTeX 工程**安全、确定性、可审计**自动修复（纯标准库，跨平台）
#
# 原则：
#   * 先把整个工程复制到 --out，只在副本上改，**绝不改动源目录**；
#   * --dry-run 只报告会做什么，一个字节都不写盘；
#   * 只修"安全项"；凡需作者判断的（奇数 $、\ref 无 \label、\cite 无 bib 键）
#     一律记入 skipped 而不动源码；
#   * 幂等：对已修复工程再跑一次应得 status=no_change（applied 为空）。
#
# 修复规则（每条修复记录 {rule, file, line, action, detail}，跳过记 {rule, target, reason}）：
#   a) 缺 \documentclass          → 文件最顶部插入 ctexart（正文含 CJK）或 article
#   b) 缺 \begin{document}        → 插到最后一个 \usepackage 行之后
#      缺 \end{document}          → 文件末尾追加
#   c) 命令/环境缺宏包（assets/command_packages.json；siunitx 按 v3：\qty/\unit→siunitx，
#      绝不建议 \SI/\si/\celsius）→ 最后一个 \usepackage 行后一次性插入，去重按字母序；
#      被注释掉的 \usepackage 不算已加载（按 (?<!\\)%.* 剥离行内注释后判断）
#   d) 环境不闭合：栈式扫描 \begin{X}/\end{X}（跳过 verbatim/lstlisting/minted 环境体），
#      \end{document} 前仍未闭合的按栈序补 \end{X}；只补不删——多余的 \end{X} 记 skip
#   e) \includegraphics/\input/\include 目标在工程中不存在（试 .pdf/.png/.jpg/.eps/.tex）
#      → 该行注释化，行首加 "% AUTOFIX: 文件缺失，已注释：" 前缀
#   f) CJK 正文但导言区无 ctex/xeCJK/fontspec → 插入 \usepackage{ctex}
#      （若规则 a 已插入 ctexart 文档类则跳过），engine_hint 写 "xelatex"
#   g) 奇数个未转义 $ 的行、\ref 无对应 \label、\cite 无对应 bib 键 → 不修，记 skipped
#
# 产物：--out/autofix_report.json 与 --out/autofix_diff.md；stdout 一行摘要。
# 退出码：0 正常（含 fixed/partial/no_change）；2 输入/环境致命问题（FATAL，绝不抛 traceback）。
import argparse, json, os, re, shutil, sys

# ---- 正则（与 tex_lint.py 保持一致；行内注释按 (?<!\\)%.* 剥离） ----
RE_COMMENT = re.compile(r'(?<!\\)%.*')
RE_DOCCLASS = re.compile(r'\\documentclass(?:\[([^\]]*)\])?\{([^}]+)\}')
RE_USEPKG = re.compile(r'\\(?:usepackage|RequirePackage)(?:\[([^\]]*)\])?'
                       r'\{([^}]+)\}')
RE_BEGIN_DOC = re.compile(r'\\begin\{document\}')
RE_END_DOC = re.compile(r'\\end\{document\}')
RE_BEGINEND = re.compile(r'\\(begin|end)\{([^}]+)\}')
RE_GRAPHICS = re.compile(r'\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}')
RE_INPUT = re.compile(r'\\(?:input|include)\{([^}]+)\}')
RE_LABEL = re.compile(r'\\label\{([^}]+)\}')
RE_REF = re.compile(r'\\(?:eqref|autoref|pageref|[Cc]?ref|ref)\{([^}]+)\}')
RE_CITE = re.compile(
    r'\\(?:citep|citet|citealp|citeauthor|citeyearpar|citeyear|parencite|'
    r'textcite|footcite|autocite|fullcite|cite)(?:\*?)'
    r'(?:\[[^\]]*\])*\{([^}]+)\}')
RE_NEWCMD = re.compile(
    r'\\(?:newcommand|renewcommand|providecommand|DeclareRobustCommand)'
    r'\*?(?:\{\s*(\\[a-zA-Z@]+)\s*\}|(\\[a-zA-Z@]+))')
RE_DEF = re.compile(r'\\def(\\[a-zA-Z@]+)')
RE_NEWENV = re.compile(r'\\(?:newenvironment|newtheorem)\{([^}]+)\}')
RE_CMD_USE = re.compile(r'\\([a-zA-Z]+)')
RE_CJK = re.compile(r'[一-鿿]')
RE_BIBENTRY = re.compile(r'@\w+\s*\{\s*([^,\s}]+)')
RE_DOLLAR = re.compile(r'(?<!\\)\$')
RE_VERB_BEGIN = re.compile(r'\\begin\{(verbatim|lstlisting|minted)\}')

VERBATIM_ENVS = {"verbatim", "lstlisting", "minted"}
REF_EXTS = ["", ".pdf", ".png", ".jpg", ".jpeg", ".eps", ".tex"]
CTEX_CLASSES = {"ctexart", "ctexrep", "ctexbook", "ctexbeamer", "ctexletter"}
CJK_PACKAGES = {"ctex", "xeCJK", "fontspec"}
XELATEX_PACKAGES = {"fontspec", "xeCJK", "ctex", "polyglossia"}
MISSING_FILE_PREFIX = "% AUTOFIX: 文件缺失，已注释："


def fatal(msg):
    """输入/环境致命问题：打印 FATAL 并 exit(2)，绝不抛 traceback。"""
    print("FATAL: %s" % msg)
    sys.exit(2)


def load_json(path, what):
    """所有 JSON 加载失败一律 FATAL exit(2)。"""
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError,
            UnicodeDecodeError) as e:
        fatal("无法读取%s %s: %s" % (what, path, e))


def read_file(path):
    """统一按 utf-8-sig 读（容忍 BOM）。"""
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            return f.read()
    except OSError as e:
        fatal("源文件不可读 %s: %s" % (path, e))


def write_file(path, text):
    """统一按 utf-8 写（绝不写出 BOM），换行固定 \\n，保证跨平台确定性。"""
    try:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    except OSError as e:
        fatal("写文件失败 %s: %s" % (path, e))


def strip_comment(line):
    return RE_COMMENT.sub("", line)


def stripped_lines(lines):
    return [strip_comment(l) for l in lines]


def blank_verbatim(sc):
    """把 verbatim/lstlisting/minted 环境体整行置空（避免误判其中的命令/$/环境）。"""
    out, verb = [], None
    for s in sc:
        if verb:
            out.append("")
            if re.search(r'\\end\{%s\}' % re.escape(verb), s):
                verb = None
            continue
        m = RE_VERB_BEGIN.search(s)
        out.append(s)
        if m:
            verb = m.group(1)
    return out


class FixLog:
    """修复/跳过记录累积器。applied 另带 before/after 供 autofix_diff.md 使用。"""

    def __init__(self):
        self.applied = []
        self.skipped = []

    def fix(self, rule, file, line, action, detail, before="", after=""):
        self.applied.append({"rule": rule, "file": file, "line": line,
                             "action": action, "detail": detail,
                             "before": before, "after": after})

    def skip(self, rule, target, reason):
        self.skipped.append({"rule": rule, "target": target,
                             "reason": reason})


# ---------------------------------------------------------------- 规则 a/b

def fix_skeleton(main_rel, lines, fx):
    r"""规则 a/b：补 \documentclass、\begin{document}、\end{document}。
    返回 (lines, inserted_ctexart)。"""
    inserted_ctexart = False
    sc = stripped_lines(lines)
    # a) 缺 \documentclass → 文件最顶部插入
    if not any(RE_DOCCLASS.search(s) for s in sc):
        has_cjk = any(RE_CJK.search(s) for s in sc)
        cls = "ctexart" if has_cjk else "article"
        new_line = "\\documentclass{%s}" % cls
        lines.insert(0, new_line)
        inserted_ctexart = (cls == "ctexart")
        fx.fix("insert_documentclass", main_rel, 1, "insert",
               "缺 \\documentclass：正文%s CJK，文件最顶部插入 %s"
               % ("含" if has_cjk else "不含", new_line),
               before="", after=new_line)
        sc = stripped_lines(lines)
    # b) 缺 \begin{document} → 最后一个 \usepackage 行之后（无则 \documentclass 行之后）
    if not any(RE_BEGIN_DOC.search(s) for s in sc):
        idx = None
        for i in range(len(sc) - 1, -1, -1):
            if RE_USEPKG.search(sc[i]):
                idx = i
                break
        if idx is None:
            for i in range(len(sc) - 1, -1, -1):
                if RE_DOCCLASS.search(sc[i]):
                    idx = i
                    break
        pos = idx + 1 if idx is not None else 0
        lines.insert(pos, "\\begin{document}")
        fx.fix("insert_begin_document", main_rel, pos + 1, "insert",
               "缺 \\begin{document}：插到导言区末尾", before="",
               after="\\begin{document}")
        sc = stripped_lines(lines)
    # b) 缺 \end{document} → 文件末尾追加
    if not any(RE_END_DOC.search(s) for s in sc):
        lines.append("\\end{document}")
        fx.fix("insert_end_document", main_rel, len(lines), "insert",
               "缺 \\end{document}：文件末尾追加", before="",
               after="\\end{document}")
    return lines, inserted_ctexart


# ---------------------------------------------------------------- 规则 c/f

def fix_packages(main_rel, lines, tex_files, lines_map, inserted_ctexart,
                 cmd2pkg, env2pkg, fx):
    """规则 c（命令/环境缺宏包）+ 规则 f（CJK 无支撑补 ctex）。
    一次性插入全部缺失宏包，去重、按字母序。返回 (lines, engine_forced_xelatex)。"""
    sc = stripped_lines(lines)
    doc_begin = next((i for i, s in enumerate(sc)
                      if RE_BEGIN_DOC.search(s)), len(sc))
    # 已加载宏包：仅看导言区、剥离注释后匹配（被注释掉的不算已加载）
    loaded = set()
    docclass = ""
    for s in sc[:doc_begin]:
        for m in RE_USEPKG.finditer(s):
            for p in m.group(2).split(","):
                if p.strip():
                    loaded.add(p.strip())
        if not docclass:
            m = RE_DOCCLASS.search(s)
            if m:
                docclass = m.group(2).strip()
    if docclass in CTEX_CLASSES:
        loaded.add("ctex")  # ctex 文档类自带中文支持
    # 用户自定义命令/环境（全工程范围，避免把自定义误判为缺包）
    user_cmds, user_envs = set(), set()
    for rel2 in tex_files:
        for s in blank_verbatim(stripped_lines(lines_map[rel2])):
            for m in RE_NEWCMD.finditer(s):
                user_cmds.add((m.group(1) or m.group(2)).lstrip("\\"))
            for m in RE_DEF.finditer(s):
                user_cmds.add(m.group(1).lstrip("\\"))
            for m in RE_NEWENV.finditer(s):
                user_envs.add(m.group(1).strip())
    # 正文用到的命令/环境（跳过 verbatim 体）
    body = blank_verbatim(sc)[doc_begin:]
    used_cmds, used_envs = set(), set()
    for s in body:
        for m in RE_CMD_USE.finditer(s):
            used_cmds.add(m.group(1))
        for m in RE_BEGINEND.finditer(s):
            if m.group(1) == "begin":
                used_envs.add(m.group(2))
    # 命令/环境 → 宏包（command_packages.json；siunitx 按 v3 维护）
    needed = {}
    for cmd in sorted(used_cmds):
        pkg = cmd2pkg.get(cmd)
        if pkg and pkg not in loaded and cmd not in user_cmds:
            needed.setdefault(pkg, set()).add("\\" + cmd)
    for env in sorted(used_envs):
        pkg = env2pkg.get(env)
        if pkg and pkg not in loaded and env not in user_envs:
            needed.setdefault(pkg, set()).add("环境 " + env)
    # f) CJK 正文但导言区无 ctex/xeCJK/fontspec
    has_cjk = any(RE_CJK.search(s) for s in body)
    if has_cjk and inserted_ctexart:
        fx.skip("cjk_support", main_rel,
                "已插入 ctexart 文档类（自带中文支持），跳过 \\usepackage{ctex}")
    elif (has_cjk and not (loaded & CJK_PACKAGES)
          and docclass not in CTEX_CLASSES):
        needed.setdefault("ctex", set()).add("（CJK 正文中文支持）")
    if not needed:
        return lines
    pkgs = sorted(needed)
    idx = None
    for i in range(doc_begin - 1, -1, -1):
        if RE_USEPKG.search(sc[i]):
            idx = i
            break
    if idx is None:
        for i in range(doc_begin - 1, -1, -1):
            if RE_DOCCLASS.search(sc[i]):
                idx = i
                break
    pos = idx + 1 if idx is not None else 0
    lines[pos:pos] = ["\\usepackage{%s}" % p for p in pkgs]
    for j, p in enumerate(pkgs):
        fx.fix("add_package", main_rel, pos + 1 + j, "insert",
               "%s 需要宏包 %s，导言区未加载（注释掉的不算）"
               % ("、".join(sorted(needed[p])), p),
               before="", after="\\usepackage{%s}" % p)
    return lines


# ---------------------------------------------------------------- 规则 d

def fix_environments(rel, lines, fx):
    r"""规则 d：栈式核对 \begin{X}/\end{X}，未闭合的按栈序补 \end{X}。
    只补不删；多余的 \end{X} 记 skip。verbatim/lstlisting/minted 体跳过。"""
    stack = []          # [(env, lineno)]
    verb = None
    inserts = {}        # 原行号 idx -> 在该行之前补的 \end{X} 列表
    eof_close = []      # 文件末尾补的 \end{X} 列表
    for idx, line in enumerate(lines):
        s = strip_comment(line)
        for m in RE_BEGINEND.finditer(s):
            kind, env = m.group(1), m.group(2)
            if verb:
                if kind == "end" and env == verb:
                    verb = None
                continue
            if kind == "begin":
                if env in VERBATIM_ENVS:
                    verb = env
                elif env != "document":
                    stack.append((env, idx + 1))
            else:  # \end
                if env == "document":
                    if stack:  # \end{document} 前仍未闭合 → 按栈序补
                        for e, ln in reversed(stack):
                            inserts.setdefault(idx, []).append(e)
                            fx.fix("close_environment", rel, idx + 1, "insert",
                                   "\\begin{%s}（第%d行）未闭合，在 \\end{document}"
                                   " 前补 \\end{%s}" % (e, ln, e),
                                   before="", after="\\end{%s}" % e)
                        stack = []
                elif not stack:
                    fx.skip("env_balance", "%s:%d \\end{%s}"
                            % (rel, idx + 1, env),
                            "多余的 \\end{%s}（环境栈为空）：只补不删，"
                            "是否多写需人工确认" % env)
                elif stack[-1][0] == env:
                    stack.pop()
                elif any(e == env for e, _ in stack):
                    while stack and stack[-1][0] != env:
                        e2, ln2 = stack.pop()
                        fx.skip("env_balance", "%s:%d \\end{%s}"
                                % (rel, idx + 1, env),
                                "\\end{%s} 与栈顶 \\begin{%s}（第%d行）嵌套"
                                "不匹配，需人工核对，未自动修改" % (env, e2, ln2))
                    stack.pop()
                else:
                    fx.skip("env_balance", "%s:%d \\end{%s}"
                            % (rel, idx + 1, env),
                            "多余的 \\end{%s}（无对应 \\begin）：不删除，"
                            "需人工确认" % env)
    if stack:  # 非主文件没有 \end{document}：文件末尾补
        for e, ln in reversed(stack):
            eof_close.append(e)
            fx.fix("close_environment", rel, len(lines), "insert",
                   "\\begin{%s}（第%d行）未闭合，文件末尾补 \\end{%s}"
                   % (e, ln, e), before="", after="\\end{%s}" % e)
    if not inserts and not eof_close:
        return lines
    out = []
    for idx, line in enumerate(lines):
        for e in inserts.get(idx, []):
            out.append("\\end{%s}" % e)
        out.append(line)
    for e in eof_close:
        out.append("\\end{%s}" % e)
    return out


# ---------------------------------------------------------------- 规则 e

def ref_exists(root, file_dir, target):
    """引用文件是否存在：相对引用文件目录与工程根各试一次，并尝试常见扩展名。"""
    norm = target.replace("\\", "/")
    for base in (file_dir, root):
        for ext in REF_EXTS:
            if os.path.isfile(os.path.join(base, norm + ext)):
                return True
    return False


def fix_missing_files(rel, lines, work, fx):
    r"""规则 e：\includegraphics/\input/\include 目标缺失 → 行首注释化。"""
    file_dir = os.path.join(work, os.path.dirname(rel))
    bv = blank_verbatim(stripped_lines(lines))
    out, changed = list(lines), False
    for idx, line in enumerate(lines):
        s = bv[idx]
        if not s.strip():
            continue
        targets = [m.group(1).strip() for m in RE_GRAPHICS.finditer(s)]
        targets += [m.group(1).strip() for m in RE_INPUT.finditer(s)]
        hit = None
        for t in targets:
            if not t or "://" in t:
                continue
            if not ref_exists(work, file_dir, t):
                hit = t
                break
        if hit is not None:
            new_line = MISSING_FILE_PREFIX + line
            out[idx] = new_line
            changed = True
            fx.fix("comment_missing_file", rel, idx + 1, "comment",
                   "引用的文件 %s 在工程中不存在（已试扩展名 %s），整行注释化"
                   % (hit, "/".join(e for e in REF_EXTS if e)),
                   before=line, after=new_line)
    return out if changed else lines


# ---------------------------------------------------------------- 规则 g

def scan_skips(tex_files, lines_map, work, fx):
    """规则 g：只记录、不修复（需要作者决策）。"""
    # 奇数个未转义 $ 的行
    for rel in tex_files:
        for idx, s in enumerate(
                blank_verbatim(stripped_lines(lines_map[rel]))):
            if len(RE_DOLLAR.findall(s)) % 2 == 1:
                fx.skip("math_delimiter", "%s:%d" % (rel, idx + 1),
                        "奇数个未转义 $：数学定界位置需作者决策，不自动修改")
    # \ref 无对应 \label
    labels, refs = set(), []
    for rel in tex_files:
        for idx, s in enumerate(
                blank_verbatim(stripped_lines(lines_map[rel]))):
            for m in RE_LABEL.finditer(s):
                labels.add(m.group(1))
            for m in RE_REF.finditer(s):
                refs.append((m.group(1), rel, idx + 1))
    for key, rel, ln in refs:
        if key not in labels:
            fx.skip("undefined_ref", "%s:%d \\ref{%s}" % (rel, ln, key),
                    "引用键 '%s' 无对应 \\label：补 \\label 还是改键名需作者"
                    "决策，不自动修改" % key)
    # \cite 无对应 bib 键
    bib_keys, bib_found = set(), []
    for dirpath, _dirnames, filenames in os.walk(work):
        for name in sorted(filenames):
            if name.lower().endswith(".bib"):
                bib_found.append(name)
                bib_keys.update(RE_BIBENTRY.findall(
                    read_file(os.path.join(dirpath, name))))
    cites = []
    for rel in tex_files:
        for idx, s in enumerate(
                blank_verbatim(stripped_lines(lines_map[rel]))):
            for m in RE_CITE.finditer(s):
                for key in m.group(1).split(","):
                    key = key.strip()
                    if key:
                        cites.append((key, rel, idx + 1))
    for key, rel, ln in cites:
        if key not in bib_keys:
            reason = ("文献键 '%s' 不在任何 .bib 中" % key)
            if not bib_found:
                reason += "（工程中未发现 .bib 文件）"
            fx.skip("undefined_citation", "%s:%d \\cite{%s}" % (rel, ln, key),
                    reason + "：补条目还是改键名需作者决策，不自动修改")


# ---------------------------------------------------------------- 汇总

def compute_engine_hint(lines):
    """与 tex_lint 一致：ctex 类/中文/相关宏包 → xelatex，否则 pdflatex。"""
    sc = stripped_lines(lines)
    doc_begin = next((i for i, s in enumerate(sc)
                      if RE_BEGIN_DOC.search(s)), len(sc))
    packages, docclass = set(), ""
    for s in sc[:doc_begin]:
        for m in RE_USEPKG.finditer(s):
            for p in m.group(2).split(","):
                packages.add(p.strip())
        if not docclass:
            m = RE_DOCCLASS.search(s)
            if m:
                docclass = m.group(2).strip()
    has_cjk = any(RE_CJK.search(s) for s in sc[doc_begin:])
    if (packages & XELATEX_PACKAGES or docclass in CTEX_CLASSES or has_cjk):
        return "xelatex"
    return "pdflatex"


def render_diff_md(report, root, out_root):
    """autofix_diff.md：逐条列出 文件:行号 原文→新文，附跳过项。"""
    L = ["# autofix 差异清单（确定性自动修复）", "",
         "- 源工程：`%s`" % root,
         "- 输出目录：`%s`" % out_root,
         "- 状态：**%s**（applied=%d，skipped=%d，engine_hint=%s）"
         % (report["status"], len(report["applied"]),
            len(report["skipped"]), report["engine_hint"]), "",
         "## 逐条修改（文件:行号 原文 → 新文）", ""]
    if not report["applied"]:
        L.append("- （无修改）")
    for a in report["applied"]:
        L.append("- [%s] `%s:%s`" % (a["rule"], a["file"], a["line"]))
        L.append("  - 原文：`%s`" % (a.get("before") or "（新插入）"))
        L.append("  - 新文：`%s`" % (a.get("after") or ""))
        L.append("  - 说明：%s" % a["detail"])
    L += ["", "## 跳过项（需作者/模型决策，未改动源码）", ""]
    if not report["skipped"]:
        L.append("- （无）")
    for s in report["skipped"]:
        L.append("- [%s] `%s` — %s" % (s["rule"], s["target"], s["reason"]))
    return "\n".join(L) + "\n"


def run_autofix(project, report_path, out, dry_run):
    """主流程：复制工程 → 逐规则修复 → 写报告。返回报告 dict。"""
    root = os.path.abspath(project)
    if not os.path.isdir(root):
        fatal("工程目录不存在: %s" % root)
    if not out:
        fatal("必须指定 --out 输出目录（绝不原地修改源工程）")
    out_root = os.path.abspath(out)
    if out_root == root or out_root.startswith(root + os.sep):
        fatal("--out 不能是源工程目录或其子目录: %s" % out_root)
    assets = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "..", "assets", "command_packages.json")
    pkg_table = load_json(assets, "命令-宏包对照表")
    if not isinstance(pkg_table, dict):
        fatal("命令-宏包对照表不是 JSON 对象: %s" % assets)
    pkg_table = {k: v for k, v in pkg_table.items() if not k.startswith("_")}
    cmd2pkg, env2pkg = {}, {}
    for pkg, info in pkg_table.items():
        for c in info.get("commands", []):
            cmd2pkg.setdefault(c, pkg)
        for e in info.get("environments", []):
            env2pkg.setdefault(e, pkg)
    if report_path:
        lint_report = load_json(report_path, "tex_lint 报告")
        if not isinstance(lint_report, dict):
            fatal("tex_lint 报告不是 JSON 对象: %s" % report_path)
    # ---- 复制工程到 --out（dry-run 只在内存里分析源目录，不写盘） ----
    if dry_run:
        work = root
    else:
        try:
            shutil.copytree(root, out_root, dirs_exist_ok=True)
        except OSError as e:
            fatal("复制工程到 --out 失败: %s" % e)
        work = out_root
    # ---- 收集 .tex 文件并读入行列表 ----
    tex_files = []
    for dirpath, dirnames, filenames in os.walk(work):
        dirnames.sort()
        for name in sorted(filenames):
            if name.lower().endswith(".tex"):
                rel = os.path.relpath(os.path.join(dirpath, name), work)
                tex_files.append(rel.replace("\\", "/"))
    if not tex_files:
        fatal("工程中没有任何 .tex 文件: %s" % root)
    lines_map = {rel: read_file(os.path.join(work, rel)).splitlines()
                 for rel in tex_files}
    # ---- 主文件：优先根目录含 \documentclass 者 ----
    main_rel = None
    for rel in tex_files:
        if os.path.dirname(rel) == "" and RE_DOCCLASS.search(
                strip_comment("\n".join(lines_map[rel]))):
            main_rel = rel
            break
    if main_rel is None:
        for rel in tex_files:
            if RE_DOCCLASS.search(
                    strip_comment("\n".join(lines_map[rel]))):
                main_rel = rel
                break
    if main_rel is None:  # 全工程都没有 \documentclass：规则 a 会补到主文件
        main_rel = "main.tex" if "main.tex" in tex_files else tex_files[0]
    fx = FixLog()
    changed = set()
    # ---- 规则 a/b/c/f：只作用主文件 ----
    # 注意 fix_skeleton/fix_packages 原地修改列表，用内容比较判断是否变更
    orig_main = list(lines_map[main_rel])
    lines, inserted_ctexart = fix_skeleton(main_rel, lines_map[main_rel], fx)
    lines = fix_packages(main_rel, lines, tex_files, lines_map,
                         inserted_ctexart, cmd2pkg, env2pkg, fx)
    lines_map[main_rel] = lines
    if lines != orig_main:
        changed.add(main_rel)
    # ---- 规则 d/e：作用全部 .tex 文件（d 先补环境，e 再注释缺文件行） ----
    for rel in tex_files:
        lines = fix_environments(rel, lines_map[rel], fx)
        lines = fix_missing_files(rel, lines, work, fx)
        if lines is not lines_map[rel]:
            lines_map[rel] = lines
            changed.add(rel)
    # ---- 规则 g：只扫描记录，不改源码 ----
    scan_skips(tex_files, lines_map, work, fx)
    # ---- 落盘 ----
    engine_hint = compute_engine_hint(lines_map[main_rel])
    applied, skipped = fx.applied, fx.skipped
    if applied and skipped:
        status = "partial"
    elif applied:
        status = "fixed"
    else:
        status = "no_change"
    summary = ("自动修复 %d 处，跳过 %d 项（需作者决策），建议编译引擎 %s。"
               % (len(applied), len(skipped), engine_hint))
    files_written = sorted(changed) if not dry_run else []
    if not dry_run:
        files_written += ["autofix_report.json", "autofix_diff.md"]
    report = {"status": status, "applied": applied, "skipped": skipped,
              "files_written": files_written, "engine_hint": engine_hint,
              "summary": summary, "project": root, "out": out_root,
              "dry_run": bool(dry_run)}
    if not dry_run:
        for rel in sorted(changed):
            write_file(os.path.join(work, rel),
                       "\n".join(lines_map[rel]) + "\n")
        write_file(os.path.join(out_root, "autofix_report.json"),
                   json.dumps(report, ensure_ascii=False, indent=1) + "\n")
        write_file(os.path.join(out_root, "autofix_diff.md"),
                   render_diff_md(report, root, out_root))
    return report


def main():
    ap = argparse.ArgumentParser(
        description="LaTeX 工程确定性自动修复（安全、可审计、幂等）")
    ap.add_argument("--project", required=True, help="源工程目录（只读）")
    ap.add_argument("--report", default=None,
                    help="tex_lint 报告 JSON（可选，仅作校验与留痕）")
    ap.add_argument("--out", required=True, help="修复后工程输出目录")
    ap.add_argument("--dry-run", action="store_true",
                    help="只报告会做什么，不写盘")
    args = ap.parse_args()
    report = run_autofix(args.project, args.report, args.out, args.dry_run)
    print("autofix: status=%s applied=%d skipped=%d engine_hint=%s out=%s"
          % (report["status"], len(report["applied"]),
             len(report["skipped"]), report["engine_hint"],
             report["out"]))
    if args.dry_run:  # dry-run 不落盘，完整报告打到 stdout 供审阅
        print(json.dumps(report, ensure_ascii=False, indent=1))
    sys.exit(0)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# tex_lint.py — LaTeX 静态诊断（确定性脚本，纯标准库，**不需要任何 TeX 环境**）
#
# 不编译就能查出的硬问题（全部定位到 文件:行号 + 修复指引）：
#   1) 缺文件：\input/\include/\includegraphics/\bibliography/\addbibresource 指向不存在
#   2) 骨架缺失：\documentclass / \begin{document} / \end{document}
#   3) 环境不配平：\begin{X} 与 \end{X} 栈式核对（跨文件）
#   4) 数学定界不配平：$、\[ \] 全局配对
#   5) 交叉引用闭合：\ref/\eqref/\pageref/\cref 指向不存在的 \label（PDF 里的 "??"）
#   6) 文献键闭合：\cite/\citep/\parencite 等指向 .bib 里不存在的键
#   7) 宏包缺失：用到的命令/环境需要某宏包（assets/command_packages.json）但未加载
#   8) 中文无支撑：源文件含 CJK 但文档类/宏包不支持中文 → 指引 ctex + xelatex
#   9) 模板必填项：\title \author 等为空（--require 可配）
# 另给 warning 级：疑似未定义命令（不在内核白名单/已加载宏包/自定义中）、
# 定义了但没被引用的 label、.bib 里没被引用的条目。
# 退出码：0 无 error；1 有 error；2 输入/环境致命问题。
import argparse, glob, json, os, re, sys

# LaTeX 内核与极高频命令白名单（warning 级疑似命令判定用；宁宽勿窄）
KERNEL_COMMANDS = set("""
documentclass usepackage RequirePackage begin end input include includeonly
section subsection subsubsection paragraph subparagraph chapter part appendix
title author date thanks maketitle tableofcontents listoffigures listoftables
textbf textit textrm textsf texttt textsc emph underline footnote item caption
label ref eqref pageref cite bibliography bibliographystyle
frac sqrt sum prod int lim infty partial nabla pm mp div cap cup in ni notin
subset subseteq supset supseteq forall exists neg land lor to circ perp
parallel angle prime emptyset approx sim simeq equiv propto leq geq neq ll gg
left right big Big bigg Bigg bigl bigr Bigl Bigr bigm Bigm
cdot cdots ldots dots vdots ddots times otimes oplus
overline underline hat tilde bar vec dot ddot acute grave breve check widetilde widehat
quad qquad hspace vspace noindent newline linebreak pagebreak clearpage newpage
centering raggedright raggedleft hline cline multicolumn
small large Large LARGE huge Huge normalsize footnotesize scriptsize tiny
bfseries itshape slshape sffamily ttfamily rmfamily scshape mdseries upshape
setlength addtolength newlength setcounter addtocounter stepcounter refstepcounter
newcommand renewcommand providecommand newenvironment renewenvironment newtheorem def let
verb maketitle thanks protect expandafter noexpandcsname csname endcsname
alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa
lambda mu nu xi pi varpi rho varrho sigma varsigma tau upsilon phi varphi chi psi omega
Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega
mathrm mathbf mathit mathsf mathtt mathcal mathnormal
fbox mbox makebox framebox parbox raisebox rule centerline clap
hfill vfill hfil vfil hspace vspace today TeX LaTeX LaTeXe
textsuperscript textsubscript footnotemark footnotetext
hline vline dots space quad em ex
""".split())

KERNEL_ENVIRONMENTS = set("""
document figure table tabular tabularx center flushleft flushright itemize
enumerate description equation displaymath math verbatim quote quotation
abstract thebibliography minipage picture letter titlepage verse
""".split())

RE_COMMENT = re.compile(r'(?<!\\)%.*')
RE_INPUT = re.compile(r'\\(?:input|include)\{([^}]+)\}')
RE_GRAPHICS = re.compile(r'\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}')
RE_BIBLIOGRAPHY = re.compile(r'\\bibliography\{([^}]+)\}')
RE_ADDBIB = re.compile(r'\\addbibresource(?:\[[^\]]*\])?\{([^}]+)\}')
RE_LABEL = re.compile(r'\\label\{([^}]+)\}')
RE_REF = re.compile(r'\\(eqref|autoref|pageref|[Cc]?ref|ref)\{([^}]+)\}')
RE_CITE = re.compile(
    r'\\(citep|citet|citealp|citeauthor|citeyearpar|citeyear|parencite|'
    r'textcite|footcite|autocite|fullcite|cite)(?:\*?)'
    r'(?:\[[^\]]*\])*\{([^}]+)\}')
RE_BEGIN = re.compile(r'\\begin\{([^}]+)\}')
RE_END = re.compile(r'\\end\{([^}]+)\}')
RE_DOCCLASS = re.compile(r'\\documentclass(?:\[([^\]]*)\])?\{([^}]+)\}')
RE_USEPKG = re.compile(r'\\(?:usepackage|RequirePackage)(?:\[([^\]]*)\])?'
                       r'\{([^}]+)\}')
RE_NEWCMD = re.compile(
    r'\\(?:newcommand|renewcommand|providecommand|DeclareRobustCommand)'
    r'\*?(?:\{\s*(\\[a-zA-Z@]+)\s*\}|(\\[a-zA-Z@]+))')
RE_DEF = re.compile(r'\\def(\\[a-zA-Z@]+)')
RE_DECLOP = re.compile(r'\\DeclareMathOperator\*?(?:\{\s*(\\[a-zA-Z]+)\s*\})')
RE_NEWENV = re.compile(r'\\(?:newenvironment|newtheorem)\{([^}]+)\}')
RE_CMD_USE = re.compile(r'\\([a-zA-Z]+)')
RE_CJK = re.compile(r'[一-鿿]')
RE_BIBENTRY = re.compile(r'@\w+\s*\{\s*([^,\s}]+)')
GRAPHICS_EXT = ["", ".pdf", ".png", ".jpg", ".jpeg", ".eps"]
CTEX_CLASSES = {"ctexart", "ctexrep", "ctexbook", "ctexbeamer", "ctexletter"}


def err(class_, file, line, text, guide):
    return {"class": class_, "file": file, "line": line,
            "text": text.strip()[:160], "guide": guide}


def strip_comment(line):
    return RE_COMMENT.sub("", line)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--main", default=None)
    ap.add_argument("--require", default="title,author",
                    help="模板必填命令（逗号分隔，不含反斜杠）")
    ap.add_argument("--commands", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "assets",
        "command_packages.json"))
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    root = os.path.abspath(args.project)
    if not os.path.isdir(root):
        print("FATAL: 工程目录不存在: %s" % root)
        sys.exit(2)
    try:
        with open(args.commands, encoding="utf-8") as f:
            pkg_table = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError) as e:
        print("FATAL: 无法读取命令-宏包对照表: %s" % e)
        sys.exit(2)
    pkg_table = {k: v for k, v in pkg_table.items() if not k.startswith("_")}

    # ---- 主文件 ----
    main_rel = args.main
    if not main_rel:
        cand = []
        for name in sorted(os.listdir(root)):
            if name.endswith(".tex"):
                try:
                    text = open(os.path.join(root, name), encoding="utf-8",
                                errors="replace").read()
                except OSError:
                    continue
                if "\\documentclass" in text:
                    cand.append(name)
        if not cand:
            print("FATAL: 未找到含 \\documentclass 的主文件，请用 --main 指定")
            sys.exit(2)
        main_rel = cand[0]

    errors, warnings = [], []

    # ---- 收集全部源文件（\input/\include 递归） ----
    tex_files = {}   # rel -> text
    missing = []

    def load_tex(rel):
        rel = rel.replace("\\", "/")
        if rel in tex_files:
            return
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            base, ext = os.path.splitext(rel)
            if not ext and os.path.isfile(path + ".tex"):
                rel, path = rel + ".tex", path + ".tex"
            else:
                missing.append(rel)
                return
        try:
            tex_files[rel] = open(path, encoding="utf-8",
                                  errors="replace").read()
        except OSError as e:
            print("FATAL: 源文件不可读 %s: %s" % (rel, e))
            sys.exit(2)
        for m in RE_INPUT.finditer(tex_files[rel]):
            sub = m.group(1).strip()
            load_tex(sub)

    load_tex(main_rel)
    for rel in missing:
        errors.append(err("missing_file", main_rel, None, "\\input{%s}" % rel,
                          "\\input/\\include 指向的文件不存在：确认文件名与相对"
                          "路径，或从工程移除该引用。"))

    # ---- 骨架 ----
    main_text = tex_files.get(main_rel, "")
    if "\\documentclass" not in main_text:
        errors.append(err("missing_skeleton", main_rel, 1, main_text[:60],
                          "主文件缺 \\documentclass。"))
    if "\\begin{document}" not in main_text:
        errors.append(err("missing_skeleton", main_rel, 1, "",
                          "缺 \\begin{document}：交付物必须是完整可编译的文档。"))
    if "\\end{document}" not in main_text:
        errors.append(err("missing_skeleton", main_rel, None, "",
                          "缺 \\end{document}。"))

    # ---- 文档类与已加载宏包（按行去注释后匹配，注释里的 \usepackage 不算） ----
    def nocomment(text):
        return "\n".join(strip_comment(l) for l in text.splitlines())

    main_nc = nocomment(main_text)
    dc = RE_DOCCLASS.search(main_nc)
    docclass = dc.group(2) if dc else "unknown"
    packages = set()
    for m in RE_USEPKG.finditer(main_nc):
        for p in m.group(2).split(","):
            packages.add(p.strip())
    # 类选项里的宏包（如 \documentclass[ctex] 不常见，忽略）；ctex 文档类自带中文
    known_commands = set(KERNEL_COMMANDS)
    known_envs = set(KERNEL_ENVIRONMENTS)
    for p in packages:
        info = pkg_table.get(p)
        if info:
            known_commands.update(info.get("commands", []))
            known_envs.update(info.get("environments", []))

    # ---- 用户自定义命令/环境 ----
    for rel, text in tex_files.items():
        for line in text.splitlines():
            s = strip_comment(line)
            for m in RE_NEWCMD.finditer(s):
                known_commands.add((m.group(1) or m.group(2)).lstrip("\\"))
            for m in RE_DEF.finditer(s):
                known_commands.add(m.group(1).lstrip("\\"))
            for m in RE_DECLOP.finditer(s):
                if m.group(1):
                    known_commands.add(m.group(1).lstrip("\\"))
            for m in RE_NEWENV.finditer(s):
                known_envs.add(m.group(1).strip())

    # ---- 逐文件检查 ----
    labels, label_locs = {}, []
    ref_uses, cite_uses = [], []
    bib_files = []
    graphics_missing = []
    env_stack = []
    dollar_open = None     # (file, line)
    bracket_open = None
    suspect = {}
    used_commands = set()
    used_envs = set()

    VERBATIM_ENVS = ("verbatim", "lstlisting", "minted")
    for rel, text in tex_files.items():
        in_preamble = (rel == main_rel)
        in_verbatim = None
        for ln, raw in enumerate(text.splitlines(), 1):
            s = strip_comment(raw)
            if in_verbatim:
                # 逐字环境内的 $ \cite 等不参与分析，只等待对应 \end
                if re.search(r'\\end\{%s\}' % re.escape(in_verbatim), s):
                    if env_stack and env_stack[-1][0] == in_verbatim:
                        env_stack.pop()
                    in_verbatim = None
                continue
            vb = re.search(r'\\begin\{(%s)\}'
                           % "|".join(VERBATIM_ENVS), s)
            if vb:
                in_verbatim = vb.group(1)
                used_envs.add(vb.group(1))
                env_stack.append((vb.group(1), rel, ln))
                if re.search(r'\\end\{%s\}' % re.escape(vb.group(1)), s):
                    env_stack.pop()
                    in_verbatim = None
                continue
            if rel == main_rel and "\\begin{document}" in s:
                in_preamble = False
            for m in RE_LABEL.finditer(s):
                key = m.group(1).strip()
                if key in labels:
                    errors.append(err("duplicate_label", rel, ln, raw,
                                      "label '%s' 重复定义（首见 %s:%s）：\\ref "
                                      "会指向后者，改掉其中一个。"
                                      % (key, labels[key][0], labels[key][1])))
                labels.setdefault(key, (rel, ln))
                label_locs.append(key)
            for m in RE_REF.finditer(s):
                for key in m.group(2).split(","):
                    ref_uses.append((key.strip(), rel, ln, raw))
            for m in RE_CITE.finditer(s):
                for key in m.group(2).split(","):
                    if key.strip():
                        cite_uses.append((key.strip(), rel, ln, raw))
            for m in RE_BIBLIOGRAPHY.finditer(s):
                for b in m.group(1).split(","):
                    bib_files.append(b.strip())
            for m in RE_ADDBIB.finditer(s):
                bib_files.append(m.group(1).strip())
            for m in RE_GRAPHICS.finditer(s):
                g = m.group(1).strip()
                if not any(os.path.isfile(os.path.join(root, g + e))
                           for e in GRAPHICS_EXT):
                    graphics_missing.append((g, rel, ln, raw))
            for m in RE_BEGIN.finditer(s):
                name = m.group(1).strip()
                used_envs.add(name)
                env_stack.append((name, rel, ln))
            for m in RE_END.finditer(s):
                name = m.group(1).strip()
                if not env_stack:
                    errors.append(err("environment_mismatch", rel, ln, raw,
                                      "\\end{%s} 没有对应的 \\begin。" % name))
                elif env_stack[-1][0] != name:
                    open_name, of, oln = env_stack.pop()
                    errors.append(err(
                        "environment_mismatch", rel, ln, raw,
                        "\\end{%s} 与 %s:%s 的 \\begin{%s} 不配平：通常是少写了"
                        " \\end{%s} 或环境名拼错。"
                        % (name, of, oln, open_name, open_name)))
                else:
                    env_stack.pop()
            # 数学定界（去掉 \[ \] 与已转义 \$ 后数 $）
            t = re.sub(r'\\[\[\]]', '', s)
            n_dollar = len(re.findall(r'(?<!\\)\$', t))
            for _ in range(n_dollar):
                if dollar_open is None:
                    dollar_open = (rel, ln)
                else:
                    dollar_open = None
            n_open = len(re.findall(r'(?<!\\)\\\[', s))
            n_close = len(re.findall(r'(?<!\\)\\\]', s))
            for _ in range(n_open):
                if bracket_open is not None:
                    errors.append(err("math_delimiter", rel, ln, raw,
                                      "\\[ 未闭合又开新 \\[（首见 %s:%s）。"
                                      % bracket_open))
                bracket_open = (rel, ln)
            for _ in range(n_close):
                if bracket_open is None:
                    errors.append(err("math_delimiter", rel, ln, raw,
                                      "\\] 没有配对的 \\[。"))
                else:
                    bracket_open = None
            if not in_preamble:
                for m in RE_CMD_USE.finditer(s):
                    name = m.group(1)
                    used_commands.add(name)
                    if name not in known_commands:
                        suspect.setdefault(name, (rel, ln, raw))

    for name, of, oln in env_stack:
        errors.append(err("environment_mismatch", of, oln, "\\begin{%s}" % name,
                          "\\begin{%s} 到文件结束没有 \\end{%s}。"
                          % (name, name)))
    if dollar_open is not None:
        errors.append(err("math_delimiter", dollar_open[0], dollar_open[1],
                          "$", "存在未闭合的 $ 数学定界（自此行起配对失败）："
                               "检查行内公式是否少写 $，或文本中的货币 $ 未转义。"))
    if bracket_open is not None:
        errors.append(err("math_delimiter", bracket_open[0], bracket_open[1],
                          "\\[", "\\[ 未闭合。"))

    for g, rel, ln, raw in graphics_missing:
        errors.append(err("missing_file", rel, ln, raw,
                          "图片 '%s' 不存在（含 .pdf/.png/.jpg 等扩展名查找）："
                          "补文件或改路径。" % g))

    # ---- 交叉引用与文献键闭合 ----
    undefined_refs = sorted({k for k, _r, _l, _raw in ref_uses
                             if k not in labels})
    for k, rel, ln, raw in ref_uses:
        if k not in labels:
            errors.append(err("undefined_reference", rel, ln, raw,
                              "\\ref 指向不存在的 label '%s'：PDF 里会显示 "
                              "??。补上 \\label{%s} 或修正拼写。" % (k, k)))

    bib_keys = set()
    bib_found = []
    for b in dict.fromkeys(bib_files):
        cand = b if b.endswith(".bib") else b + ".bib"
        path = os.path.join(root, cand)
        if not os.path.isfile(path):
            errors.append(err("missing_file", main_rel, None,
                              "\\bibliography{%s}" % b,
                              "文献库文件 %s 不存在。" % cand))
            continue
        bib_found.append(cand)
        try:
            bib_text = open(path, encoding="utf-8",
                            errors="replace").read()
        except OSError as e:
            print("FATAL: 文献库不可读 %s: %s" % (cand, e))
            sys.exit(2)
        if "@" not in bib_text:
            warnings.append({"class": "bib_format", "file": cand, "line": None,
                             "text": "文献库不含 @ 条目，格式可能不是 BibTeX"})
        for m in RE_BIBENTRY.finditer(bib_text):
            bib_keys.add(m.group(1).strip())

    undefined_cites = sorted({k for k, _r, _l, _raw in cite_uses
                              if bib_files and k not in bib_keys})
    for k, rel, ln, raw in cite_uses:
        if bib_files and k not in bib_keys:
            errors.append(err("undefined_citation", rel, ln, raw,
                              "\\cite 的键 '%s' 不在文献库中：PDF 里会显示 "
                              "[?]。核对 .bib 键（大小写敏感）或补条目。" % k))
    if cite_uses and not bib_files and "\\begin{thebibliography}" not in \
            "".join(tex_files.values()):
        warnings.append({"class": "no_bibliography", "file": main_rel,
                         "line": None,
                         "text": "正文有 \\cite 但没有 \\bibliography/"
                                 "thebibliography：引用无法解析。"})
    unused_bib = sorted(bib_keys - {k for k, _r, _l, _raw in cite_uses})
    unused_labels = sorted(set(labels) - {k for k, _r, _l, _raw in ref_uses})

    # ---- 命令/环境 → 宏包需求（每个缺失宏包只报一次；命中的命令不再列为
    #      suspect_command，避免同一问题重复告警） ----
    loaded_hints = packages | {docclass}
    flagged_pkgs, pkg_hit_cmds = set(), set()
    for cmd in sorted(used_commands):
        for pkg, info in pkg_table.items():
            if cmd in info.get("commands", []) and pkg not in loaded_hints:
                pkg_hit_cmds.add(cmd)
                if pkg in flagged_pkgs:
                    break
                flagged_pkgs.add(pkg)
                rel, ln, raw = suspect.get(cmd) or next(
                    ((r, l, "") for r, t in tex_files.items()
                     for l, line in enumerate(t.splitlines(), 1)
                     if re.search(r'\\%s\b' % re.escape(cmd),
                                  strip_comment(line))), (None, None, ""))
                errors.append(err(
                    "missing_package", rel, ln, raw or "\\" + cmd,
                    "\\%s 由宏包 %s 提供，但导言区未加载：在导言区加 "
                    "\\usepackage{%s}（注意加载顺序，如 hyperref 靠后）。"
                    % (cmd, pkg, pkg)))
                break
    for env in sorted(used_envs):
        base = env.rstrip("*")
        if base in known_envs or env in known_envs:
            continue
        for pkg, info in pkg_table.items():
            envs = info.get("environments", [])
            if base in envs or env in envs:
                if pkg not in loaded_hints:
                    errors.append(err(
                        "missing_package", main_rel, None,
                        "\\begin{%s}" % env,
                        "环境 %s 由宏包 %s 提供，但导言区未加载：加 "
                        "\\usepackage{%s}。" % (env, pkg, pkg)))
                break
        else:
            errors.append(err("undefined_environment", main_rel, None,
                              "\\begin{%s}" % env,
                              "环境 %s 未知：不是内核环境、未由已加载宏包提供、"
                              "也未自定义——检查拼写或加载相应宏包。" % env))

    # ---- 中文支撑（注释里的中文不算，只看正文） ----
    has_cjk = any(RE_CJK.search(nocomment(t)) for t in tex_files.values())
    if has_cjk and docclass not in CTEX_CLASSES \
            and not (packages & {"ctex", "xeCJK", "CJKutf8", "CJK"}):
        errors.append(err("cjk_without_support", main_rel, None,
                          "源文件含中文",
                          "文档类 %s 与已加载宏包都不支持中文：改用 "
                          "\\documentclass{ctexart}（或加载 ctex/xeCJK 宏包），"
                          "并用 xelatex 编译；直接用 pdflatex 会得到一堆 "
                          "Unicode character 错误。" % docclass))
    engine_hint = "xelatex" if (
        packages & {"fontspec", "xeCJK", "ctex", "polyglossia"}
        or docclass in CTEX_CLASSES or has_cjk) else "pdflatex"

    # ---- 模板必填项 ----
    missing_keys = []
    for key in [k.strip() for k in args.require.split(",") if k.strip()]:
        m = re.search(r'\\%s\{(.*?)\}' % re.escape(key), main_nc, re.S)
        if not m or not m.group(1).strip():
            missing_keys.append(key)
            errors.append(err("required_field", main_rel, None,
                              "\\%s{}" % key,
                              "模板必填项 \\%s 为空或缺失：写实质内容，材料里没"
                              "有的信息标 %% TODO: 待作者确认，不编造。" % key))

    # ---- warning 级汇总 ----
    for cmd, (rel, ln, raw) in sorted(suspect.items()):
        if cmd in pkg_hit_cmds:
            continue
        warnings.append({"class": "suspect_command", "file": rel, "line": ln,
                         "text": ("\\%s 未在内核/已加载宏包/自定义中定义"
                                  % cmd) + "，首见：" + raw.strip()[:100]})
    for k in unused_labels:
        warnings.append({"class": "unused_label", "file": labels[k][0],
                         "line": labels[k][1],
                         "text": "label '%s' 定义了但没有被 \\ref 引用" % k})
    for k in unused_bib:
        warnings.append({"class": "unused_bib_entry", "file": None,
                         "line": None,
                         "text": "文献键 '%s' 在 .bib 中但未被引用" % k})

    report = {
        "project": root, "main": main_rel, "documentclass": docclass,
        "packages_loaded": sorted(packages), "engine_hint": engine_hint,
        "errors": errors, "warnings": warnings,
        "undefined_refs": undefined_refs,
        "undefined_citations": undefined_cites,
        "stats": {"tex_files": len(tex_files), "labels": len(labels),
                  "ref_uses": len(ref_uses), "cite_uses": len(cite_uses),
                  "bib_files": bib_found, "bib_entries": len(bib_keys),
                  "required_missing": missing_keys},
        "note": "静态诊断（未编译）：ref/cite 闭合、宏包缺失、环境配平、缺文件"
                "均为源文件级真实核对；编译级问题（宏包内部错误、字体、溢出）"
                "需 tex_build 补充。"}
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)),
                    exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
    print("lint: files=%d labels=%d refs=%d cites=%d bib=%d engine_hint=%s"
          % (len(tex_files), len(labels), len(ref_uses), len(cite_uses),
             len(bib_keys), engine_hint))
    print("errors=%d warnings=%d undefined_refs=%d undefined_cites=%d"
          % (len(errors), len(warnings), len(undefined_refs),
             len(undefined_cites)))
    for e in errors[:20]:
        print("ERROR [%s] %s:%s %s" % (e["class"], e["file"] or "?",
                                       e["line"] or "?", e["text"][:80]))
        print("  指引: %s" % e["guide"][:100])
    for w in warnings[:10]:
        print("WARN [%s] %s:%s %s" % (w["class"], w.get("file") or "?",
                                      w.get("line") or "?",
                                      w["text"][:90]))
    sys.exit(0 if not errors else 1)


if __name__ == "__main__":
    main()

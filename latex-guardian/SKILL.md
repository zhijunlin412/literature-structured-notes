---
name: latex-guardian
description: LaTeX 写作与编译（修复报错工程、迁入模板、从材料生成稿件三类任务）。静态诊断优先——不需要任何 TeX 环境即可核验交叉引用/文献键闭合、宏包缺失、环境配平、缺文件、必填项；有编译器时再多轮编译+bibtex 收敛验证。机器清点与门禁、Agent 定点修复与写作，修改留痕、来源可溯、缺口明示；不凭第一条报错猜，不假装编译成功，不交付无法编辑的片段。
---

# latex-guardian：静态先查、编译再验、改得要对、交得可用、复现得了

## 运行预算纪律（先读）

平台预算：64 次模型请求、900 秒、单次回复 16384 token。

1. **本 Skill 安装在 `/skills/weekly-skill`，脚本一律用绝对路径调用**：
   `python /skills/weekly-skill/scripts/tex_lint.py ...`（不要依赖当前目录）。
2. 必读文件只有本 SKILL.md；`assets/command_packages.json`（命令→宏包对照）与 `assets/error_taxonomy.json`（编译错误分类）由脚本使用，不必读。
3. **最小路径（预算紧张就只做这个）**：`tex_lint → (tex_autofix) → 修复/成稿 → tex_lint → tex_build → tex_check`，每步产物立即落盘，中断也有最近一次报告。
4. 你只手工改 .tex 源码；报告、清单、result.json 全部由脚本生成，不许誊写或改写脚本产物。
5. 不要通读完整 .log（动辄数千行）：编译日志已由 tex_build 解析成 build_report.json，只看报告摘要。

## 第 0 步：读输入契约，判定任务类型

读 `/input/case.json` 与 `task.md`，记录：`case_id`、**输出契约**（case.json 中的 `output_contract`/`output_fields`/`outputs` 等字段声明——有什么算什么，第 4 步镜像进 result.json）、工程目录位置、目标模板/期刊、必填项。全部产物落 `/app/output`。

同时判定任务类型（决定第 2 步的做法）：

| 类型 | 判据 | 第 2 步做法 |
|---|---|---|
| **修复** | 给了现成工程，要求编译通过/修复报错 | 按 lint+build 报告定点修复 |
| **适配** | 给了稿件+目标模板，要求迁入模板 | 按"模板适配要点"迁移 |
| **生成** | 给了事实底稿/材料，要求生成 LaTeX 产物 | 按"生成要点"成稿后再诊断 |

## 第 1 步：静态诊断（任何环境都能跑，不需要编译器）

```bash
python /skills/weekly-skill/scripts/tex_lint.py --project <工程目录> --out /app/work/lint_report.json
```

一次给出全部硬问题（**文件:行号 + 修复指引**，不要停在第一条）：缺文件（\input/图片/.bib）、骨架缺失、环境不配平、数学定界未闭合、**未解析 \ref**（PDF 里的 "??"）、**不在 .bib 中的 cite 键**、**用到但未加载的宏包**（如 \toprule→booktabs、\qty/\unit→siunitx、\ce→mhchem）、中文无 ctex 支撑、必填项为空。生成类任务先完成第 2 步成稿再跑本步。

修复类任务：**这份报告就是修复清单的主体**，按它逐条修，改一处重跑一次。

## 第 1.5 步：确定性自动修复（可选但推荐先跑）

```bash
python /skills/weekly-skill/scripts/tex_autofix.py --project <工程目录> --report /app/work/lint_report.json --out /app/work/fixed
```

脚本先把整个工程复制到 `--out`（**绝不改动源目录**；`--dry-run` 只报告不写盘），只修安全、确定的项：补 `\documentclass`（含中文补 ctexart）/`\begin{document}`/`\end{document}` 骨架；按 command_packages.json 补缺失宏包（siunitx 按 v3，`\qty/\unit`→siunitx；注释掉的 `\usepackage` 不算已加载）；`\end{document}` 前按栈序补未闭合环境的 `\end{X}`（只补不删）；把引用缺失文件的行加 `% AUTOFIX:` 前缀注释化；CJK 正文无 ctex/xeCJK/fontspec 时补 `\usepackage{ctex}` 并在报告写 `engine_hint=xelatex`。奇数 `$`、`\ref` 无 `\label`、`\cite` 无 bib 键**不修**，原样记入 `skipped`。

产物：`/app/work/fixed/autofix_report.json`（status/applied/skipped/files_written/engine_hint）与 `autofix_diff.md`（逐条 文件:行号 原文→新文）。**剩余 skipped 项才是需要模型判断的**；修复后应对 `/app/work/fixed` 重跑第 1 步 tex_lint 确认，再进入第 2 步手工修复。脚本幂等：对已修复工程再跑一次输出 `no_change`（applied 为空）。

## 第 2 步：分类型执行（Agent 的手工工作）

### 修复类：定点修复

按报告的 `file:line + guide` 修源码。修根因不掩盖症状：宽表溢出用列宽/换行/longtable，禁止 `\resizebox` 缩放掩盖；未定义命令先查拼写再查宏包；`\cite` 未解析先核对 .bib 键大小写。**不改无关内容**，每处修改记录到 `/app/work/changes.json`：`[{"file","before","after","reason"}]`（before/after 为逐字片段）。改完重跑第 1 步直到 errors 清零。

### 适配类：迁入模板

保留原稿的章节结构与实质内容，只换"壳"：换 \documentclass、按模板要求组织导言区；必填项（\title \author 及任务指定项）写实质内容，材料里没有的信息标 `% TODO: 待作者确认 <内容>`，**不编造**；原稿自定义命令与宏包按需带入，注意加载顺序（hyperref 靠后）。迁入后跑第 1 步诊断。

### 生成类：从材料成稿

从事实底稿/材料成稿，**每个数字、术语、论断都能回溯来源**：在相应行尾加 `% source: <材料文件>#<位置>` 注释；材料缺口标 `% TODO: 待作者确认`，不补数据。学术书面语、术语与材料一致。成稿后跑第 1 步诊断并修到 0 错误。

## 第 3 步：编译验证（有编译器才做；没有就用静态结论，不假装）

```bash
python /skills/weekly-skill/scripts/tex_build.py --project <工程目录> --out /app/work/build_report.json
```

脚本自动探测编译器：PATH → 常见安装目录（TeX Live/MiKTeX/TinyTeX 标准位置，评测镜像一般自带 latex-compiler）→ 都没有才用远程公共服务（texlive.net latexcgi，TeX Live 官方后端，需外网），清单如实记 backend 与引擎版本。自动完成 engine → bibtex/biber → engine×N（检测"需再编译"自动加轮，上限 5 轮）。

- **errors 清零、无未解析引用、converged=true** 才算编译验证通过；未收敛或未解析引用视同未完成（PDF 里是 "??"）。
- 报错级联（一个错引出几十条）：按报告顺序修最上面的根因，重跑后级联通常消失。
- 缺宏包且环境允许：`tlmgr install <pkg>`；装不了换发行版自带方案并在 result.json 记录。
- 远程后端失败：脚本会写出如实记录失败的报告再退出——**禁止把错误页面当日志、禁止假装编译成功**；改用本地或如实标注编译未验证。

## 第 4 步：门禁与交付

契约字段由 tex_check **自动填真实内容**（目标产物=主文件源码+编译产物路径、事实与来源映射=**逐条结构化对象**［修改留痕逐项含 file/before/after/reason；诊断映射含静态诊断计数、编译状态、问题清单；交付物索引指向可独立复核的报告文件］、版本与边界=status/门禁/限制），一般无需手写；只有要覆盖自动值时才写 `/app/work/contract_fill.json`（字段名→内容）。然后：

```bash
python /skills/weekly-skill/scripts/tex_check.py --project <工程目录> --main <主文件> \
  --lint /app/work/lint_report.json --report /app/work/build_report.json \
  --case /input/case.json --contract-fill /app/work/contract_fill.json \
  --changes /app/work/changes.json --require title,author --outdir /app/output
```

五项门禁：静态诊断干净；编译三态（clean/failed/unavailable）；无 "??"（有 PDF 用 pdftotext 真实抽取，无 PDF 用静态引用闭合替代判定）；必填项非空；交付物是含完整 document 环境的可编辑 .tex。

**落位与预览（tex_check 自动完成）**：最终源码树（排除 aux/log 等中间文件）复制到 `/app/output/project_src/`，编译 PDF 复制到 `/app/output/`，并用 pdftoppm 渲染前 3 页 PNG 预览（`preview-*.png`）——评审可直接在 /app/output 复核，无需进入工程目录。任一步失败只记 note 且如实说明，不影响门禁结论。

**审计报告（tex_check 自动生成 `/app/output/audit_report.md`）**：逐条错误的类型（错误分类表中文名＋class id）/文件:行号/出错行/修复指引，编译轮次与命令序列，修改留痕（前/后/原因），问题与限制——评审无需读 JSON 即可逐条核对每次修改的依据。

**状态语义（诚实）**：`complete` = 静态干净+编译干净+门禁全过；`partial` = 静态全过但编译未验证（本环境无编译器）等中间态，限制写入 limitations；`failed` = 静态或编译仍有错。**没有 PDF 就没有 PDF**，禁止编造编译状态。契约字段缺失会在 result.json 显式标 `contract.missing`——尽量别缺。

## 输出契约

- 交付物：工程源码（原地修改或新生成）+ `/app/output/project_src/`（源码树副本）+ 有编译器时 `/app/output/<主文件>.pdf` 与 `/app/output/preview-*.png`（前 3 页渲染预览）+ `/app/output/audit_report.md`（逐条审计报告）+ `/app/work/lint_report.json`（静态诊断）+ `/app/work/build_report.json`（编译诊断）+ `manifest.json`（引擎/宏包版本/命令/轮次）+ `result.json`。
- 复现：他人按 manifest 的引擎与宏包版本、相同命令序列即可得到同一 PDF。

## 异常处理

- 找不到编译器：tex_build 自动探测 PATH 与常见安装目录；都没有则用远程公共服务并在清单标注；远程也不可用则写出诚实失败报告 exit 2——此时以 lint 静态结论交付 partial，**禁止假装编译成功**。
- 中文文档报一堆 "Unicode character … not set up"：lint 的 `cjk_without_support` 会提前指出——改用 ctexart/ctexrep/ctexbook 文档类或加载 ctex/xeCJK，用 xelatex 编译。
- 多文件工程：lint 自动沿 \input/\include 递归；多个 \documentclass 候选时用 `--main` 显式指定。
- bibtex/biber 报错：看 build_report 对应轮的 note（.blg 摘要），多为 .bib 语法问题（缺逗号/花括号不配平）；lint 也会静态核对 cite 键与 .bib 条目的闭合。
- 编译超时（单轮 180s）：报告记 TIMEOUT，检查死循环宏/特大图片。
- 疑似未定义命令是 warning 级（静态无法穷举宏包命令）：核对拼写即可，不必全部清零；error 必须清零。
- 宏包版本陷阱（静态查不出、编译才暴露）：siunitx v3（TeX Live ≥2021）移除了 \celsius/\SI/\si 等 v2 命令——改用 \qty{120}{\degreeCelsius}/\unit，或干脆用内核写法 120~$^{\circ}$C（跨版本最稳）。command_packages.json 按 v3 维护；遇到"lint 干净但编译报 Undefined control sequence"时先想版本差异。

## 最小示例

`example/project/` 是含 3 处典型错误（\qty 无 siunitx、\toprule 无 booktabs、fig:sem 无 label）的最小工程，`example/expected_report.json` 为 tex_lint 诊断报告示意（**仅说明接口，非正式案例结果**）：不编译即可全部定位。修复流程见 README。

## 已验证能力

- 静态诊断（无需任何 TeX 环境）：\toprule→booktabs、\qty→siunitx 等命令-宏包缺失（对照表按 siunitx v3 等现行版本维护），未解析 \ref/\cite（含多文件工程、.bib 键大小写敏感）、环境不配平、$ 定界未闭合、缺图片/缺 .bib、中文无 ctex 支撑（注释里的中文不误报）、必填项为空，全部定位到 文件:行号；verbatim/lstlisting 内容不误报；注释掉的 \usepackage 不算已加载。
- 真实演示（TeX Live 2026，texlive.net 公共服务）：含 4 处注入错误的英文化学稿件，lint 先行定位，修复后编译 converged、0 错误、引用真实解析（Suen et al., Chem. Soc. Rev. 2017, DOI 10.1039/c6cs00328a），门禁全过（pdftotext 真实抽取无 "??"）。**中文工程（ctexart + xelatex）全流程同样验证通过**：lint 提前检出 cjk_without_support 并指引换 ctexart，tex_build 依 ctex 文档类/中文内容自动选 xelatex，修复后 converged、0 错误、中文字体真实嵌入（FandolSong/FandolKai 子集 + ToUnicode）。
- 编译诊断：服务端 batchmode 只报首错的问题用 `\nonstopmode` 包装器解决，一次运行暴露全部错误且行号指向真实源文件；错误分类表 12 类（assets/error_taxonomy.json）。
- 破坏测试：缺宏包/数学错误/环境不配平/label 拼错/cite 键拼错均正确归类；无编译器（--backend local）、目录不存在、无主文件均 exit 2 干净失败；远程不可达写出诚实失败报告。

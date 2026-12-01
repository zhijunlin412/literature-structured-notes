# latex-guardian

LaTeX 写作与编译：**静态诊断优先、编译验证可选、交付可复核**。
覆盖三类任务——修复报错工程、迁入目标模板、从材料生成 LaTeX 稿件。

## 工作原理

```
LaTeX 工程 / 材料 ──tex_lint.py──> lint_report.json（静态诊断，无需任何 TeX 环境）
              │    缺文件 / 环境不配平 / $ 未闭合 / 未解析 \ref \cite /
              │    命令-宏包缺失 / 中文无支撑 / 必填项为空 → 文件:行号+指引
              ▼
tex_autofix.py 确定性自动修复（复制工程到 work/fixed，不动源目录）：
               补骨架/补宏包（siunitx 按 v3）/闭合环境/注释缺失文件/补 ctex；
               修不了的（悬空 \ref、奇数 $）诚实记入 skipped + autofix_diff.md
              ▼
Agent 分类型执行：修复（定点改 skipped 余项）/ 适配（换壳迁内容）/ 生成
              （从材料成稿，数字带 % source 注释）；修改逐字记入 changes.json
              ▼
tex_build.py   有编译器才跑：PATH → 常见安装目录 → 远程公共服务（诚实标注）
               多轮编译+bibtex/biber 收敛；日志解析成 build_report.json；
               manifest.json 记引擎/宏包版本/命令 → 可复现构建
              ▼
tex_check.py   五项门禁：静态干净 / 编译三态 / 无 "??"（PDF 抽取或静态
               引用闭合替代判定）/ 必填项 / 可编辑源码
               交付落位：源码树→project_src/、PDF 与前 3 页 PNG 预览→输出目录
               audit_report.md：逐条错误类型/位置/指引 + 修改前后对照
               └──> result.json（case_id + 契约字段镜像 + 诚实 status）
```

## 目录

| 路径 | 说明 |
|---|---|
| `SKILL.md` | 使用说明（预算纪律、任务分诊、工作流程、输出契约、异常处理） |
| `scripts/tex_lint.py` | **静态诊断（纯标准库，零依赖，不需要 TeX）** |
| `scripts/tex_autofix.py` | **确定性自动修复**：安全项一键修，可疑项诚实跳过，幂等 |
| `scripts/tex_scan.py` | 工程结构识别（主文件/依赖图/引擎建议） |
| `scripts/tex_build.py` | 编译驱动 + 日志诊断 + 复现清单（本地探测/远程后备） |
| `scripts/tex_check.py` | 交付门禁与 result.json（含输出契约镜像；交付物落位输出目录 + PNG 预览） |
| `assets/command_packages.json` | 命令/环境 → 宏包对照表（lint 用，可扩展） |
| `assets/error_taxonomy.json` | 编译错误分类表：模式 → 根因 → 修复指引（12 类） |
| `example/` | 最小示例工程（含 3 处典型错误）+ 诊断报告示意 |

## 设计要点

- **静态优先**：未解析引用、缺宏包、环境不配平、缺文件这些高频硬伤不需要编译就能从源文件核对——评测/使用环境没有 TeX 时依然交付可复核的诊断与修复；有 TeX 时编译是增强验证，不是前提。
- **不停在第一条错误**：lint 与 build 报告都一次给全，按根因排序修复。
- **引用未解析视同未完成**：undefined refs/citations 在编译日志里只是 warning，但它们是 PDF 里的 "??"；lint 静态闭合核验与 pdftotext 抽取双重把关。
- **诚实状态**：没有编译器就明说"编译未验证"，partial 写明限制；绝不假装编译成功，不把错误页面当日志解析。
- **复现得了**：manifest 记录引擎路径与版本、宏包及版本、命令与轮次。

## 已验证

- 自动修复：示例工程 lint 报 3 错 → tex_autofix 修 2（补 siunitx/booktabs）跳 1（悬空 \ref 需作者决策）→ 复 lint 仅剩该 1 项；二次运行 no_change 幂等；中文残缺稿（缺 \end{document}、未闭合 itemize、缺图片、无 ctex）修复后骨架完整、宏包就位、缺失文件行被注释、engine_hint=xelatex；--dry-run 零写盘。
- 静态诊断：示例工程 3 处注入错误（\qty 无 siunitx、\toprule 无 booktabs、fig:sem 无 label）不编译全部定位；破坏测试 18/18 覆盖缺图片、缺 .bib、cite 键不在库、环境不配平、$ 未闭合、中文无 ctex（注释中中文不误报）、必填项为空、verbatim 不误报、注释掉的 \usepackage 不算已加载、多文件工程、label 重复定义。
- 真实演示（TeX Live 2026，texlive.net 公共服务）：4 处注入错误的化学稿件 lint 先行定位，修复后编译收敛、引用真实解析（Suen et al., Chem. Soc. Rev. 2017, DOI 10.1039/c6cs00328a），门禁全过。
- 编译诊断破坏测试 8/8：缺宏包/数学错误/环境不配平/label 拼错/cite 键拼错正确归类；无本地 TeX、目录不存在、无主文件干净失败；远程不可达写出诚实失败报告再 exit 2。
- 交付落位：tex_check 收尾把最终源码树复制到输出目录 project_src/、编译 PDF 复制到输出目录，并用 pdftoppm 渲染前 3 页 PNG 预览；重复运行幂等（旧副本先清再写）；无 PDF 路径不渲染、只记 note，门禁结论不受影响（实测 complete/partial 两路径与重跑）。
- 审计报告：audit_report.md 自动生成——逐条错误带分类表中文名与 class id、文件：行号、出错行、修复指引，含编译轮次/命令序列、修改前后对照、问题与限制；示例工程 3 处注入错误正确映射为 缺宏包（missing_package）/未解析交叉引用（undefined_reference）（实测 clean 与 failed 两路径）。

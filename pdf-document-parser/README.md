# pdf-document-parser

把科研论文 PDF 解析成**结构化结果**：正文逐字提取、双栏/多栏阅读顺序修正、章节层级识别、表格/公式/图表题注/参考文献结构化，并把每块内容回链到原文页码与区块坐标。

## 为什么需要它

`pdftotext` 直接输出有两个典型问题：

1. **双栏串栏**：左右两栏交错成一句，读者读不通。
2. **页眉页脚混入正文**：期刊名、页码、水印和正文混在一起。

本 Skill 用**词级坐标**（`pdftotext -bbox`）做版式识别，把这两类问题确定性地修正，再交给模型做语义判断。

## 四条硬标准

| 标准 | 含义 |
|------|------|
| 提得全 | 正文、题注、脚注、参考文献逐字提取，页眉页脚分离 |
| 排得对 | 多栏内容按原版面顺序输出，不串栏、不错行 |
| 拆得清 | 章节层级、表格行列、公式上下标还原成结构 |
| 核得回 | 每块回链页码 + 区块坐标，读不出的如实标注 |

## 结构

```
SKILL.md                      # 方法、输入/输出契约、异常处理、自查
scripts/pdf_parse.py          # 确定性解析器 v3（纯标准库）：递归 XY-cut 版式切分 + 结构识别
scripts/validate_parse.py     # 校验（结构 fatal + 保真/覆盖 warning）+ 契约填充 + 组装 result.json + parse_report.md
assets/fields.json            # 输出字段字典与锚点格式
assets/example_parse.json     # 示意示例（非任何正式案例答案）
GITHUB_URL.txt                # 本题作品公开链接（附加分要求）
```

## 流程

```
PDF
  └─ pdf_parse.py  →  layout.json（块 id + 锚点 + margin/order_suspect 标记） + parsed.md（阅读顺序重排）
        └─ Agent 修序（order_suspect 块按 pdftotext -x -y -W -H 裁剪重取，记 change_record）
              └─ Agent 精修  →  parse_spec.json（章节/段落/表格/图/公式/参考文献）
                    └─ validate_parse.py  →  result.json（校验组装）
```

## 核心算法（scripts/pdf_parse.py，v3）

- **词级坐标**：`pdftotext -bbox` stdout 模式取每个词的 `(xMin, yMin, xMax, yMax)`（无中间文件、非 ASCII 路径自动暂存）；扫描件用 tesseract TSV 取同样坐标（中间件放临时目录根、带进程号前缀）。
- **递归 XY-cut 版式切分**（Nagy & Seth 1984 经典算法的净缝变体）：每个区域先试 x 切（栏）再试 y 切（带），只沿"无词盒跨越"的净缝切，候选间隙按宽度降序逐个尝试；超宽净缝（≥6×最小缝宽）允许切出页边栏、页码等孤立小侧。混排页（通栏标题/摘要 + 双栏正文）天然分带，不串栏。
- **行内大缝拆分**：行内词间横向间隙超阈值（≈5×词距中位数，实测边栏-正文间隙可达 90+ pt）处拆行，页边栏文字不与正文拼成一句；拆出的片段禁止跨缝并段。
- **段落合并**：按纵向间距 + 首行缩进 + 断词连接把行并成段；**跨版式区不并段**（仅两个窄栏区之间的栏底→栏顶续行例外）；题注续行自动吸收。
- **页眉页脚跨页复现判定**：页边带内的行需文本（去数字归一化）在 ≥2 页复现才判 `margin`——期刊页眉页脚逐页复现，正文行与摘要末行 DOI 注不再被位置启发式误伤；页眉页脚行不与正文并段。
- **结构识别**：标题（编号模式 + 词高）、题注（`Fig.`/`Table`/`图`/`表`）、公式（数学符号密集，提取式末编号）、参考文献（References 之后逐条，数字编号式自动拆条）。
- **上下标重建**：按词高与基线偏移识别上下标，重建为 Unicode（Fe³⁺、H₂O、CO₃²⁻）。
- **串栏标记**：残存可疑块标 `order_suspect`，由 Agent 按 SKILL.md 第 3 步用 `pdftotext` 裁剪参数按栏重取修复，修复记入 `change_record`。
- **锚点**：每块保留 `id + page + bbox`，可独立复核。

## 校验与审计（scripts/validate_parse.py，v2）

- **结构校验（fatal）**：case_id、document_meta.title、sections/paragraphs 锚点必填。
- **保真核验（warning）**：每条解析文本与所引 layout 块词重合度 ≥0.8，否则须在 `change_record` 有该块修改依据——篡改、凭印象改写、张冠李戴会被逐条点名。
- **覆盖核验（warning）**：未被任何 parse_spec 条目引用的正文/题注/参考文献块逐一点名，覆盖率量化（提得全的可核验证据）。
- **契约自动填充**：`--case` 提供时按 output_contract 自动填结构化字段（阅读/解析结果、证据与边界、运行状态）。
- **审计工件**：`parse_report.md` 汇总覆盖率、保真比对、修改留痕与不确定项。

## 已知限制

- 表格检测偏保守（宁可漏表格，不把正文误判成表格）。
- 跨页断词（上一页末尾断词到下一页）需 Agent 按 `continues_next_page` 合并。
- OCR 依赖评测环境的 ocr-tool（tesseract）与语言包。

## 依赖

`pdftotext`（pdf-text-tool）；扫描件另需 `pdftoppm` + `tesseract`（pdf-render-tool + ocr-tool）。脚本仅用 Python 标准库。

## 许可证

MIT

---
name: pipeline-steward
description: 科研数据多步骤分析编排：把导入、字段对齐、清洗审计、统计检验、可视化、报告生成五段在同一次运行里串通，交付可复核结果与计算依据。当任务给出原始数据表（CSV/TSV/SQLite，可多表多来源）并要求完成"清洗→分组差异/相关分析→出图→写报告"全链路，或要求说明缺失/重复/越界处理口径、字段映射、图上数值来源、报告数字可回算时使用；尤其适用于数据带缺失、重复记录、哨兵/越界值、字段口径不明、多来源字段不一致的场景。不用于实验设计、样本量估算、回归预测建模、图像美化或论文写作。
---

# pipeline-steward：给出结果，也保留计算依据

模型做语义（读题、写分析计划），脚本做计算（确定性、可复算）。五个阶段全部由纯标准库脚本实际执行；你只负责把题目要求正确翻译成一份统一 plan.json，再两次调用脚本完成全流程。

## 铁律（违反即返工）

1. **不插补、不静默删改**。缺失/越界/哨兵值只标记并按变量成对剔除；原始行数、去重数、分析行数三个口径必须同时出现在交付物中。
2. **检验方法由数据决定，不由习惯决定**。k≥3 组禁止用两样本 t；先正态性（Shapiro–Wilk）与方差齐性（Levene），按决策树选方法，决策路径写进报告。
3. **p 值不得单独出现**。每个检验结论同时给效应量（Hedges g / η² / ε² / rank-biserial / Cramér's V）与关键估计的置信区间；α 事先声明（默认 0.05），多重比较必须 Holm 校正。
4. **图型由数据结构与分析目的决定**；图上每个数必须能回查到源数据；柱状图基线为 0；对数轴数据必须全正；标注（单位、误差线含义、显著性方法、每组 n）完整自足。
5. **报告数字只来自脚本回填**。report.md 正文数字由 report_gen.py 从各阶段 JSON 产物生成，禁止手写数字进报告；你的语义判断（研究问题的回答、不确定性）只写进 contract_fill.json。
6. **不适用要明说，失败不互掩**。n 不足、零方差、全部并列、类型不符、读取失败等，在结果中写明原因并照实交付已完成部分；任一阶段失败不阻断其他阶段，状态按最弱环节降级。

## 工作流程（6 步）

**第 1 步：读题**。读 `/input/case.json`（含 output_contract）、`task.md`、数据字典/说明文件。明确：研究问题、响应变量、分组变量、单位口径、数据来源变体（如 Iris 须区分 bezdek 与 Fisher 原始版，写进 source_note）、多表之间的语义关系。

**第 2 步：侦察输入**（只读）：

```
python /skills/weekly-skill/scripts/inspect_input.py --dir /input --out /app/work/inspection.json
```

输出每个数据文件/SQLite 表的行数、字段、推断类型、哨兵值、精确重复行数、编码与乱码修复数。**以侦察到的事实为准，不猜列名与内容。**

**第 3 步：写统一 plan.json**。模板：`/skills/weekly-skill/assets/plan_template.json`。要点：

- `inputs`：/input 下真实路径；SQLite 加 `"kind": "sqlite"` 与 `"table"`；多来源全部列出（编排器会做跨源字段对齐）。
- `columns`：所有分析+绘图涉及的列声明 `role`/`unit`/`valid_range`（越界=无效置空，不插补）；列名以侦察输出为准（已 strip）。
- `analyses`：describe/compare/correlation/association（见模板注释）；`figures`：图件列表（单图可用单个 `figure` 对象）。
- `duplicate_policy` 默认 `drop_exact`；题目说明重复是合法重复测量时改 `keep` 并在 source_note 说明。
- 保存为 UTF-8 **无 BOM**。

**第 4 步：一键编排执行**：

```
python /skills/weekly-skill/scripts/pipeline_run.py --plan /app/work/plan.json --work /app/work
```

依次执行 ingest（字段对齐）→ stats（清洗审计+统计）→ viz（逐图渲染）→ report（数字回填报告）。退出码 0=全部自检 PASS；2=某阶段 plan 校验失败（stderr 指明阶段与原因，通常附可用列名，修 plan 整体重跑，幂等）；3=自检 FAIL 或子进程崩溃（读 /app/work/pipeline_manifest.json 的 stages 定位）。**多来源案例：先读 /app/work/ingest/field_mapping.json 核对字段映射/候选键/单位疑点，必要时修 plan 重跑一次。**

**第 5 步：核对并写语义填充**。读 /app/work/report/report.md 与各 self_check。写 /app/work/contract_fill.json：`{"output_contract": {<按 case.json 的 output_contract 字段逐个给出基于报告事实的回答>}, "uncertainty": "<口径限制与不确定性>"}`。回答中的数字必须能在 report.md 中找到（同源）。

**第 6 步：交付**：

```
python /skills/weekly-skill/scripts/assemble_result.py --case /input/case.json \
  --analysis-dir /app/work/analysis --analysis-dir /app/work/figure1 \
  --analysis-dir /app/work/ingest \
  --report-dir /app/work/report \
  --pipeline-manifest /app/work/pipeline_manifest.json \
  --plan /app/work/plan.json \
  --contract-fill /app/work/contract_fill.json \
  --out /app/output
```

多张图时 figure2、figure3 同样以 --analysis-dir 追加。result.json 自动镜像 output_contract 全部字段；任一阶段自检非 PASS 或退出码非 0 时 status 自动降级 partial。跳过某阶段（如无图需求）就省略对应参数。

## 产物清单（/app/work 下按阶段分目录）

- `ingest/field_mapping.json`：来源清单、字段名变体映射、类型混淆、单位/量纲疑点、候选连接键（重合度与 1:1/1:N/N:M）、多版本哈希、plan 交叉核对。
- `analysis/`：`cleaned_<名>.csv`、`data_audit.json`（缺失/无效/越界/重复/单位全量审计）、`descriptive.json`、`inference.json`（含决策路径与原始浮点值）、`report.md`（统计叙述）、`charts/*.png`、`run_manifest.json`、`self_check.json`。
- `figure<N>/`：`figure.svg`（矢量主交付）/`figure.png`（300dpi）/`figure.pdf`（字体嵌入）、`figure_spec.json`（元素↔源数据映射）、`caption.md`、`plot_figure.py`（可独立重跑）、`quality_check.json`、`self_check.json`。
- `report/report.md`：**最终报告**（九节：来源口径→字段对齐→清洗规则→描述→推断→图件→质量核查→异常说明→复算溯源），数字全部脚本回填；`report_self_check.json` 核对关键数字逐一在文中。
- `pipeline_manifest.json`：各阶段命令、退出码、耗时、stderr 摘要——失败定位与"每步记录输入、规则、结果、失败状态"的直接证据。

## 异常处置

- 阶段 exit=2：按其 stderr 提示修 plan（常见：列名写错——以 field_mapping.json 的列清单为准），整体重跑 pipeline_run.py（幂等）。
- 阶段 exit=3：读该阶段 self_check.json 的 FAIL 项；数据问题在 uncertainty 说明并照实交付，不要删分析项。
- 检验不可用（零方差、n 不足、全部并列）：inference.json 中 status=not_applicable/invalid 含原因；报告"异常说明"节自动汇总。
- SQLite 打不开/表不存在：用 inspect_input 的表名清单核对后修 plan；仍失败把错误写入 uncertainty。
- matplotlib 不可用：自动跳过 PNG/PDF，SVG 主交付不受影响，quality_check 注明。
- 对数轴遇非正值：viz 阶段 exit=2，改 linear 或先核查数据。
- 环境只给单个数据文件：ingest 阶段自动退化为单源画像（字段对齐各表为空属正常），不要伪造多源结论。

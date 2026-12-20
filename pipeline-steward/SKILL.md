---
name: pipeline-steward
description: 科研数据多步骤分析编排：把导入、字段对齐、清洗审计、统计检验、可视化、报告生成五段在同一次运行里串通，交付可复核结果与计算依据。当任务给出原始数据表（CSV/TSV/SQLite，可多表多来源）并要求完成"清洗→分组差异/相关分析→出图→写报告"全链路，或要求说明缺失/重复/越界处理口径、字段映射、图上数值来源、报告数字可回算时使用；尤其适用于数据带缺失、重复记录、哨兵/越界值、字段口径不明、多来源字段不一致的场景。不用于实验设计、样本量估算、回归预测建模、图像美化或论文写作。
---

# pipeline-steward：给出结果，也保留计算依据

模型做语义（读题、审改计划），脚本做计算（确定性、可复算）。

## 最短路径（时间紧就照抄这段）

```bash
# ① 侦察输入（只读；以侦察到的事实为准，不猜列名）
python /skills/weekly-skill/scripts/inspect_input.py --dir /input --out /app/work/inspection.json

# ② 生成 draft plan（确定性脚本；无需从零手写）
python /skills/weekly-skill/scripts/plan_wizard.py \
  --inspection /app/work/inspection.json --case /input/case.json \
  --out /app/work/plan_draft.json

# ③ 按 wizard 打印的审改清单逐项确认，保存为 /app/work/plan.json（UTF-8 无 BOM）。
#    来不及审改时：cp /app/work/plan_draft.json /app/work/plan.json 也能跑通。

# ④ 一键编排（五段串通；--case/--output-dir 启用保底交付：stats 完成即落盘 result.json）
python /skills/weekly-skill/scripts/pipeline_run.py \
  --plan /app/work/plan.json --work /app/work \
  --case /input/case.json --output-dir /app/output

# ⑤ 语义填充 + 最终交付（读 /app/work/report/report.md 写 contract_fill.json）
python /skills/weekly-skill/scripts/assemble_result.py \
  --case /input/case.json --out /app/output \
  --analysis-dir /app/work/analysis --analysis-dir /app/work/figure1 \
  --analysis-dir /app/work/ingest --analysis-dir /app/work/counterfactual \
  --report-dir /app/work/report \
  --pipeline-manifest /app/work/pipeline_manifest.json \
  --plan /app/work/plan.json --contract-fill /app/work/contract_fill.json
```

**预算护栏**：第 ④ 步成功后 /app/output 已有合法 result.json（partial）——
任何时刻预算不足，直接跳到第 ⑤ 步（contract_fill 可省略）收尾；
第 ④ 步失败，读 /app/work/pipeline_manifest.json 的 stages 定位，
修 plan 重跑 ④（幂等），仍失败就把已有阶段目录交给 assemble_result.py 按 partial 交付。

## 铁律（违反即返工）

1. **不插补、不静默删改**。缺失/越界/哨兵值只标记并按变量成对剔除；原始行数、去重数、分析行数三个口径必须同时出现在交付物中。
2. **检验方法由数据决定，不由习惯决定**。k≥3 组禁止用两样本 t；先正态性（Shapiro–Wilk）与方差齐性（Levene），按决策树选方法，决策路径写进报告。
3. **p 值不得单独出现**。每个检验结论同时给效应量（Hedges g / η² / ε² / rank-biserial / Cramér's V）与置信区间；α 事先声明（默认 0.05），多重比较必须 Holm 校正。
4. **图型由数据结构与分析目的决定**；图上每个数可回查源数据；柱状图基线为 0；对数轴数据必须全正；标注（单位、误差线含义、显著性方法、每组 n）完整自足。
5. **报告数字只来自脚本回填**。report.md 正文数字由 report_gen.py 从各阶段 JSON 产物生成；你的语义判断（研究问题的回答、不确定性）只写进 contract_fill.json，其中数字必须能在 report.md 中找到。
6. **不适用要明说，失败不互掩**。n 不足、零方差、读取失败等在结果中写明原因并照实交付已完成部分；任一阶段失败不阻断其他阶段，状态按最弱环节降级。

## 工作流程（详版）

**第 1 步：读题**。读 `/input/case.json`（含 output_contract）、`task.md`、数据字典/说明文件。明确：研究问题、响应变量、分组变量、单位口径、数据来源变体（如 Iris 须区分 bezdek 与 Fisher 原始版，写进 source_note）、多表语义关系。

**第 2 步：侦察输入**。运行 inspect_input.py（见最短路径①）。输出每个数据文件/SQLite 表的行数、字段、推断类型、哨兵值、精确重复行数、编码与乱码修复数。

**第 3 步：审改 plan**。运行 plan_wizard.py（见②），按审改清单确认：
- `question`/`source_note`/图标题必须按题目填写；
- 各数值列 `unit` 与 `valid_range` 查数据字典（越界=置空，不插补）；
- 响应变量/分组列选择是否符合研究问题（草稿取第一个数值列与名字最像分组的分类列）；
- `sentinels`（题目声明的额外哨兵值）；`duplicate_policy`（默认 drop_exact，重复是合法测量时改 keep 并说明）；
- 多来源案例：`columns` 的列名以 field_mapping.json（第④步后产生）的变体映射为准复核。
模板参考：`/skills/weekly-skill/assets/plan_template.json`。保存为 UTF-8 **无 BOM**（带 BOM 编排器会自动规范化并留痕，但请直接写无 BOM）。

**第 4 步：一键编排**。运行 pipeline_run.py（见④）。阶段：ingest（字段对齐）→ stats（清洗审计+统计）→ **floor_assemble（保底交付）** → viz（逐图渲染）→ counterfactual（三口径反事实对照）→ report（数字回填报告）。退出码 0=全部自检 PASS；2=某阶段 plan 校验失败（stderr 指明阶段与原因，通常附可用列名，修 plan 整体重跑，幂等）；3=自检 FAIL 或子进程崩溃（读 pipeline_manifest.json 定位）。

**第 5 步：核对**。读 /app/work/report/report.md（九节 + 反事实对照节）与各 self_check、pipeline_manifest.json 的 stages。多来源案例重点核对 field_mapping.json 的字段映射/候选键/单位疑点；若口径判断变化，修 plan 重跑 ④。

**第 6 步：最终交付**。写 /app/work/contract_fill.json：`{"output_contract": {<按 case.json 的 output_contract 字段逐个给出基于报告事实的回答>}, "uncertainty": "<口径限制与不确定性>"}`，再运行 assemble_result.py（见⑤）。result.json 自动镜像 output_contract 全部字段；任一阶段自检非 PASS 或退出码非 0 时 status 自动降级 partial。多图时 figure2、figure3 同样以 --analysis-dir 追加；跳过某阶段就省略对应目录参数。

## 产物清单（/app/work 下按阶段分目录）

- `ingest/field_mapping.json`：来源清单、字段名变体映射、类型混淆、单位/量纲疑点、候选连接键（重合度与 1:1/1:N/N:M）、多版本哈希、plan 交叉核对。
- `analysis/`：`cleaned_<名>.csv`、`data_audit.json`、`descriptive.json`、`inference.json`（含决策路径与原始浮点值）、`report.md`、`charts/*.png`、`run_manifest.json`、`self_check.json`。
- `figure<N>/`：`figure.svg`（矢量主交付）/`figure.png`/`figure.pdf`、`figure_spec.json`（元素↔源数据映射）、`caption.md`、`plot_figure.py`（可独立重跑）、`quality_check.json`、`self_check.json`。
- `counterfactual/counterfactual.json`：naive（裸读）/未去重/主口径三口径并排——**加载 Skill 的量化增益在运行产物中的直接证据**。
- `report/report.md`：最终报告（来源口径→字段对齐→清洗规则→**反事实对照**→描述→推断→图件→质量核查→异常说明→复算溯源），数字全部脚本回填；`report_self_check.json` 核对关键数字逐一在文。
- `pipeline_manifest.json`：各阶段命令、退出码、耗时、stderr 摘要——失败定位与"每步记录输入、规则、结果、失败状态"的证据。

## 异常处置

- 阶段 exit=2：按其 stderr 提示修 plan（常见：列名写错——以 inspection/field_mapping 的列清单为准），整体重跑 ④（幂等）。
- 阶段 exit=3：读该阶段 self_check.json 的 FAIL 项；数据问题在 uncertainty 说明并照实交付，不要删分析项。
- 检验不可用（零方差、n 不足、全部并列）：inference.json 中 status=not_applicable/invalid 含原因；报告"异常说明"节自动汇总。
- SQLite 打不开/表不存在：用 inspect_input 的表名清单核对后修 plan；仍失败把错误写入 uncertainty。
- matplotlib 不可用：自动跳过 PNG/PDF，SVG 主交付不受影响，quality_check 注明。
- 对数轴遇非正值：viz 阶段 exit=2，改 linear 或先核查数据。
- 单来源案例：ingest 阶段退化为单源画像（字段对齐各表为空属正常），不要伪造多源结论。

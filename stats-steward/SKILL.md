---
name: stats-steward
description: 科研数据统计分析与结果解读。当任务要求对实验/观测数据表（CSV/TSV/SQLite）做描述统计、组间差异检验、效应量与置信区间估计并产出可复核报告时使用；尤其适用于数据带缺失、重复记录、越界值或字段口径不明、需要先审计再统计的场景。不用于实验设计、样本量估算、回归建模预测或论文写作。
---

# stats-steward：给出结果，也保留计算依据

模型做语义（读题、写分析计划），脚本做计算（确定性、可复算）。所有统计量由纯标准库脚本实际算出；你只负责把题目要求正确翻译成 plan.json。

## 铁律（违反即返工）

1. **不插补、不静默删改**。缺失/越界值只标记并按变量成对剔除；原始行数、去重数、分析行数三个口径必须同时出现在交付物中。
2. **检验方法由数据决定，不由习惯决定**。k≥3 组禁止用两样本 t；必须先做正态性（Shapiro–Wilk）与方差齐性（Levene）检验，按决策树选方法，决策路径写进报告。
3. **p 值不得单独出现**。每个检验结论必须同时给出效应量（Hedges g / η² / ε² / rank-biserial / Cramér's V）与关键估计的置信区间。
4. **α 事先声明**（默认 0.05），多重比较必须校正（Holm）。不得为凑显著而更换方法或 α。
5. **不适用要明说**。n<2 的组、零方差、全部并列、缺失比例过高等导致检验不可用时，在结果中写明原因与替代口径，不得硬算。

## 工作流程（5 步）

**第 1 步：读题**。读 `/input/case.json`（含 output_contract）、`task.md`、数据字典/说明文件。明确：研究问题、响应变量、分组变量、单位口径、数据来源变体（如 Iris 须区分 bezdek 与 Fisher 原始版，写进 source_note）。

**第 2 步：侦察输入**（只读）：

```
python /skills/weekly-skill/scripts/inspect_input.py --dir /input --out /app/work/inspection.json
```

输出每个数据文件/SQLite 表的行数、字段、推断类型、哨兵值、精确重复行数、编码与乱码修复数。SQLite 会列出全部表名与 PRAGMA 结构。**以侦察到的事实为准，不猜列名与内容。**

**第 3 步：写 plan.json**。模板：`/skills/weekly-skill/assets/plan_template.json`。要点：

- `inputs`：数据文件路径（/input 下的真实路径）；SQLite 需给出 `"kind": "sqlite"` 与 `"table"`。
- `columns`：每个分析涉及的列声明 `role`（numeric/group/categorical）、`unit`、`valid_range`（来自数据字典；越界=无效置空，不插补）。
- `analyses`：`describe`（可 `by` 分组）、`compare`（response+group，事后比较默认开；配对设计用 `response`+`response2` 两列并加 `"paired": true`）、`correlation`（两个数值列 x/y，自动按正态性与偏度选 Pearson/Spearman 主口径）、`association`（两个分类列）。
- `duplicate_policy` 默认 `drop_exact`（整行精确重复只保留首行并计数）；题目说明重复是合法重复测量时改 `keep` 并在 source_note 说明。
- `source_note` 写数据来源与变体；`question` 写题目原文问题。

**第 4 步：执行**：

```
python /skills/weekly-skill/scripts/analyze.py --plan /app/work/plan.json --out /app/work/analysis
```

退出码 0=自检 PASS；2=plan 校验失败（报错会列出可用列名，按提示修 plan）；3=自检 FAIL（读 self_check.json 定位，修 plan 重跑，幂等）。决策树：k=2 时正态→Welch t，否则 Mann–Whitney；k≥3 时正态+方差齐→ANOVA，正态+不齐→Welch ANOVA，非正态→Kruskal–Wallis；配对设计按差值正态性选配对 t / Wilcoxon 符号秩；相关分析按双变量正态性与 |偏度|≤1 选 Pearson / Spearman 主口径；总检验显著才做事后比较（参数法两两 Welch t / 非参数 Dunn，均 Holm 校正）。

**第 5 步：交付**：

```
python /skills/weekly-skill/scripts/assemble_result.py --case /input/case.json \
  --analysis-dir /app/work/analysis --out /app/output
```

result.json 自动镜像 output_contract 全部字段；如需语义填充（研究问题的直接回答、uncertainty），先写 contract_fill.json（`{"output_contract": {...}, "uncertainty": "..."}`）再加 `--contract-fill`。self_check 非 PASS 时 status 自动降级 partial。把 report.md 的核心结论（方法、p、效应量、CI）写进 output_contract 的答案字段。

## 产物清单（/app/work/analysis）

`cleaned_<名>.csv`（分析用表）、`data_audit.json`（缺失/无效/越界/重复/单位全量审计）、`descriptive.json`、`inference.json`（含决策路径与原始浮点值）、`report.md`（中文解释，数字全部由脚本生成）、`charts/*.png`（有 matplotlib 时）、`run_manifest.json`（输入+代码哈希）、`self_check.json`。

## 异常处置

- 检验不可用（零方差、n 不足、全部并列）：inference.json 中 status=not_applicable/invalid 并含原因；照实交付，不要删分析项。
- SQLite 打不开/表不存在：用 inspect_input 的表名清单核对后修 plan；仍失败则把错误写入 uncertainty，交付已完成部分。
- 列名对不上：inspect 输出的列名为准（脚本已按 strip 规范化），不要凭题目文本猜。
- 环境无 matplotlib：自动跳过绘图并在 manifest 注明，统计结果不受影响。

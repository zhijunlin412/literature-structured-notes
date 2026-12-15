---
name: data-cleaning-steward
description: 对科研表格数据（尤其是发表级汇总表誊抄件及其注入的存储/编码故障）执行可复核清洗：缺失值分类标记（不填补）、物理范围异常标记、真实主键与近似重复识别、编码/分隔符/单位/日期/千分位修复与换算，并生成数字与结果表严格一致的字段级数据质量报告和可逆修改日志。当任务要求"数据清洗 / 缺失值 / 异常值 / 重复记录 / 单位或格式转换 / 数据质量报告"时使用；输入是原始表格加数据字典、QC 规则或清洗工单，输出是可直接支撑下游统计的清洗结果与审计材料。不用于统计建模与假设检验、图表美化排版、数据库运维、论文写作。
---

# data-cleaning-steward

## 用途

把"脏"科研表格清洗成可直接支撑下游统计的结果，并交付可独立复核的证据：清洗表、字段级问题清单、数据质量报告、逐单元格可逆修改日志、运行清单。分工原则：**模型做语义**（读数据字典与清洗工单、判断字段含义与策略），**脚本做确定性工作**（解析、标记、换算、计数、自检），报告数字由脚本从实际产物重算，保证与结果表一致。

## 何时使用 / 何时不使用

- 使用：任务要求数据清洗、缺失/异常/重复处理、单位与格式转换、数据质量报告。
- 不使用：统计建模与假设检验、图表美化与出版排版、数据库运维、实验设计、论文写作。

## 五条铁律（与工单约定一致，违反即判错）

1. **不填补、不推断**：缺失/非法值只标记，不把"未检出"当 0，不用均值填补，不推断总体统计。
2. **不静默修改**：一切改动写入 change_log（行号、字段、动作、旧值、新值、规则、理由、run_id、时间戳），单位换算可逆；**输入文件只读，永不改写**（数据管理文献的共同要求，Guo 2023；DIME Data Handbook）。
3. **真主键去重**：按工单声明的主键识别重复，近似重复（大小写/空格/连字符差异）规范化后判定；保留哪条按工单策略并记理由。
4. **报告数字必须对得上**：质量报告由脚本自检，任何计数与结果表不符时脚本非零退出，先修再交。
5. **异常只标记不掩藏**：超范围值、未知单位、跨字段矛盾、解析失败保留原值并标记"待人工确认"。

## 输入契约（执行时按路径实际读取）

- `/input/case.json`：case_id、任务说明、材料路径、`output_contract` 字段。
- `/input/task.md`：本题约定（以它为准）。
- 材料：原始表格 + 数据字典 + 清洗工单/QC 规则，按 case.json 给的真实路径读取。

## 输出契约（全部落在 `/app/output`）

`result.json`（case_id + status + output_contract 全字段镜像 + 统计摘要）、`cleaned.csv`、`quality_report.md`、`change_log.jsonl`、`cell_flags.csv`（行级动作标记，下游统计与审计用）、`units.json`（字段→输出单位）、`field_issues.json`、`duplicates.json`、`run_manifest.json`。

## 方法（五步，脚本一律绝对路径调用）

1. **读输入**：读 `/input/case.json`、`task.md`、数据字典与清洗工单。提取：主键、规范列名映射、各字段类型/单位/QC 范围、缺失哨兵及其语义（录入缺失/未检出/空）、重复保留策略、换算目标单位。
2. **编 rules.json**：按 `assets/rules_template.json` 把工单规则写成机器可执行配置（这是模型唯一的"填表"工作；拿不准的策略如实写入 uncertainty，不猜）。注意 µ 与 μ 是不同字符，单位映射两个都写。
3. **确定性清洗**：
   `python /skills/weekly-skill/scripts/clean_table.py --table <原始表> [--table ...] --rules <rules.json> --out /app/work/clean`
   脚本完成：编码探测（utf-8/gb18030/latin-1）→ 单元格级 mojibake 双重编码修复 → 分隔符嗅探 → 列名映射 → 缺失分类标记 → 数值解析（千分位/Unicode 负号/小数逗号按配置）→ 单位换算（Decimal 精确十进制，无浮点噪声）→ 物理范围异常标记 → 主键/近似重复识别与保留 → 可选跨字段顺序校验（rules 中 `row_checks: [{"type":"order","columns":["min","mean","max"]}]`，只标记不改值，专治汇总表誊抄的 mean>max 类矛盾）→ 一致性自检。退出码非 0 即自检失败，必须排查后再继续。
4. **语义核查**：读 `quality_report.md` 的"异常与待人工确认"清单，逐条按工单裁定（保留/剔除/盖帽均需写明理由并记入 contract_fill 的 uncertainty）；脚本报 unknown_unit 的单位不要硬编进换算表，保持标记待确认。
5. **组装交付**：
   `python /skills/weekly-skill/scripts/assemble_result.py --case /input/case.json --clean-dir /app/work/clean [--clean-dir ...] --out /app/output [--contract-fill contract_fill.json] [--status complete|partial|failed]`
   脚本自动镜像 output_contract 全部字段（contract_fill.json 提供语义覆盖，结构为 `{"output_contract": {...}}`），复制全部产物并汇总统计。预算紧张时先跑脚本交占位版 result.json，再补 contract_fill 重跑一次（幂等）。

## 使用脚本

- `scripts/clean_table.py`（仅标准库）：`--table`（可多个）`--rules` `--out`；退出码 0=自检通过，3=自检失败或输入不可读（此时写 ERROR.json 诚实落盘）。
- `scripts/assemble_result.py`（仅标准库）：`--case --clean-dir（可多个）--out [--contract-fill] [--status]`。

## 异常处理

- 文件不可读/损坏 → 写 ERROR.json，status=failed，不补造数据。
- 空表/全列缺失 → 正常产出，报告如实记 0 行或 100% 缺失率。
- 编码乱码 → 单元格级可逆修复；修复失败的字符保留原样并在 uncertainty 说明。
- 未知单位 → 保留原值、标 unknown_unit，不做换算。
- 主键列不存在 → 跳过重复识别并在报告备注说明。
- 小数逗号与千分位歧义 → 必须由工单/字典在 rules 显式指定，脚本不猜。

## 自查（交付前逐项过）

1. clean_table 退出码为 0（自检通过）？
2. 缺失是否只标记未填补？"未检出"是否与 0 区分？
3. 重复组保留行是否符合工单策略，被删行完整内容是否在 duplicates.json？
4. 每笔单位换算是否可逆（change_log 有旧值+系数）？未知单位是否保持标记？
5. cell_flags.csv 行数与 cleaned.csv 一致、标记与 change_log 一致？
6. result.json 是否含 case_id 与 output_contract 全部字段？status/uncertainty 是否如实？

## 最小调用示例

见 `assets/example_mini/`：**示意示例**（非任何正式案例答案），含输入 `raw.csv`、`rules.json` 与对应输出。流程：读工单 → 编 rules.json → clean_table.py → 核查报告 → assemble_result.py → 自查。

# SUBMISSION — data-cleaning-steward

## 好任务

科研数据进入分析前的清洗——缺失值、异常值、重复记录、格式与单位转换、数据质量报告——是真实课题里高频且必须"一次做对、可被他人核对"的环节。通用 Agent 的典型失败模式是：不读数据字典就套通用脚本、把"未检出"当 0 用均值填补、只删整行完全相同的重复、单位换算静默丢精度、质量报告的数字与结果表对不上。本题要求交付的不只是清洗后的表，而是**可被复核的清洗**：每个字段的处理有明确规则和依据，报告数字与结果表严格一致，全过程可复跑。

## 好作品

`data-cleaning-steward` 采用"模型做语义、脚本做确定性工作"的分工：

1. Agent 读 `/input/case.json`、数据字典与清洗工单，把规则写成一份可读的 `rules.json`（模板见 `assets/rules_template.json`）；
2. `scripts/clean_table.py`（仅 Python 标准库）执行确定性清洗：编码探测与单元格级 mojibake 双重编码修复、分隔符嗅探、列名映射、缺失值**分类标记（不填补）**、数值解析（千分位/Unicode 负号/小数逗号按显式配置）、单位换算（Decimal 精确十进制、逐格可逆留痕）、物理范围异常标记、真实主键与近似重复（大小写/空格/连字符规范化）识别与按策略保留、可选跨字段顺序校验（min ≤ mean ≤ max，只标记不改值）；
3. 脚本内置**一致性自检**：质量报告的全部数字从写出的 cleaned.csv 重算核对，不符即非零退出，从机制上保证"报告数字与结果表一致"；
4. `scripts/assemble_result.py` 自动镜像 `output_contract` 全部字段生成 `result.json`，复制全部审计产物（cleaned.csv、quality_report.md、change_log.jsonl、cell_flags.csv、units.json、field_issues.json、duplicates.json、run_manifest.json）。

设计依据来自数据清洗实践文献而非个人经验：原始数据先备份、清洗过程不改写原文件（Guo et al. 2023, "Normal Workflow and Key Strategies for Data Cleaning Toward Real-World Data"）；每次修改标记日期、清洗报告覆盖清洗前/操作/留存三阶段（同前）；行级 missing indicators 供下游分析区分缺失机制（Beesley et al. 2021, Stat Methods Med Res）；对"看似错误但可能合法"的真实值采取标记而非自动修正的保守策略（CleanBench, arXiv:2612.17791, 2026——1000 张真实表格的标注显示真实错误分布与合成注入故障差异很大，自动"修正"风险高）。

适用条件：文本表格（CSV/TSV 等）+ 数据字典/清洗工单；缺失策略由工单显式给出。不适用：统计建模、图表排版、无规则依据的自动填补。

## 好效果

相对基础 Agent 的增益是机制性的而非自述：

- **不填补、不混淆**：缺失按录入缺失/未检出/空分类标记，与真值 0 严格区分（工单铁律，脚本无填补代码路径）；
- **报告一致性可证**：自检失败即非零退出，交付的报告数字必然与结果表相符；
- **修改可逆可复跑**：change_log.jsonl 逐格记录旧值/新值/规则/理由/run_id/时间戳，run_manifest.json 记录输入与规则的 sha256，输入文件只读未改写；
- **异常不掩藏**：超范围值、未知单位、跨字段矛盾保留原值并进入"待人工确认"清单；
- **下游可直接使用**：cell_flags.csv 提供行级动作标记（缺失类别/超范围/换算等），units.json 提供字段单位，清洗表可直接进 pandas/R 等统计工具。

最小调用示例（含输入、rules、真实运行输出，已标注为示意示例）见 `assets/example_mini/`。开发期间用两类案例验证：

1. **合成案例**（10 行，注入 mojibake、-999/空白/n.d. 缺失、近似重复、μg/mL→mg/L 换算、千分位、超范围 pH、未知单位 ppm），端到端自检通过；
2. **真实论文案例**：Sui et al. 2025（PMC12136830，开放获取）Table 1 地表水重金属汇总表逐值誊抄，注入 9 类故障（含 mean>max 跨字段矛盾），Skill 全部命中、单位换算与论文原值逐值一致（Cr6+ 背景值 4470 µg/L → 4.47 mg/L = 原值 4.47E-03）。

另通过空表、GBK 编码、全缺失列、输入文件缺失四类边界测试，自检全部通过。

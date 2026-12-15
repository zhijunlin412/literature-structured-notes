# 最小调用示例（example_mini）

**本目录全部输出均为示例**，数据为合成小样本（13 行，含 1 条重复、2 个哨兵缺失、1 个越界值），仅用于说明接口与流程，不是正式案例结果。

## 文件

- `mini.csv` — 合成输入数据
- `plan.json` — 分析计划（在 skill 根目录下运行时路径有效）
- `inspection.json` — 第 2 步侦察的真实输出
- `expected_output/` — 第 4 步的真实输出（`report.md`、`inference.json`、`self_check.json` 等）

## 复现（在 skill 根目录下）

```
python scripts/inspect_input.py --dir assets/example_mini --out assets/example_mini/inspection.json
python scripts/analyze.py --plan assets/example_mini/plan.json --out assets/example_mini/expected_output
```

预期：`self_check=PASS`，退出码 0；审计捕获 1 条重复 + 2 个哨兵 + 1 个越界；
两组比较自动选择 Welch t（正态性满足），报告含 Hedges g 与 95% CI。

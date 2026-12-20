# 最小调用示例（示例，非正式案例结果）

演示 pipeline-steward 的一次完整最小运行：两个来源（主表 `mini.csv` + 键值表 `mini_ref.csv`，
字段名变体 `id`/`ID`）、一个哨兵值（`NA`）、一次两组比较与一张图。

## 调用方式

```bash
# 在本目录下执行（plan.json 内为相对路径）
python ../../scripts/pipeline_run.py --plan plan.json --work work \
  --case case_mock.json --output-dir output_floor
python ../../scripts/assemble_result.py \
  --case case_mock.json \
  --analysis-dir work/analysis --analysis-dir work/figure1 \
  --analysis-dir work/ingest --analysis-dir work/counterfactual \
  --report-dir work/report \
  --pipeline-manifest work/pipeline_manifest.json \
  --plan plan.json --out output
```

正式运行中 `--case` 指向平台提供的 `/input/case.json`；此处 `case_mock.json` 为演示用模拟契约。

## 预期看点（对应 expected_output/ 内容）

- `field_mapping.json`：自动识别 `id`/`ID` 为候选 1:1 连接键（覆盖率 7/8 vs 7/7，未做连接）；
  `value` 列哨兵 `NA` 命中 1 格。
- `analysis/data_audit.json`：n_raw=8、缺失 1 格置空、成对剔除的完整口径。
- `counterfactual.json`：naive（裸读含哨兵）/未去重/主口径三口径并排——哨兵 `NA`
  被 naive 静默丢弃导致 n 与均值差异，量化增益的直接证据。
- `report/report.md`：九节报告 + 反事实对照节，正文数字全部由脚本从阶段 JSON 回填。
- `figure1/figure.svg`：矢量图 + `figure_spec.json`（图上数值↔源数据映射）。

本目录全部输出为示意输出，不代表正式案例成绩。

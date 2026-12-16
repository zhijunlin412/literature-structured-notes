# 最小调用示例（示意输出，非正式案例结果）

合成数据：某监测点 10 天 PM2.5 与温度记录（`mini.csv`，含 1 个哨兵缺失 `NA`）。
`plan.json` 声明趋势目的（日期 x × 连续 y），`chart: "auto"` 由决策树选折线图。

调用：

```
python ../scripts/viz_run.py --plan plan.json --out expected_output
```

`expected_output/` 为一次真实运行的产物（**示意输出**）：日期轴自动转换为
"距首日天数"（转换说明见图注备注），2026-03-04 的 `NA` 被标记置空、成对剔除，
折线在该日断开；`figure.svg` 为主交付，`figure.png/pdf` 为 matplotlib 可用时的
发表级位图/矢量副本，`self_check.json` 记录从清洗表独立重算的逐项核对。

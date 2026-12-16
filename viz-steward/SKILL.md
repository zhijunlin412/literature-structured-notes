---
name: viz-steward
description: 科研数据可视化：把数据表（CSV/TSV/SQLite）做成可投稿的图件并保留计算依据。当任务要求绘制分组比较、分布、相关、趋势或构成图，且要求图注、误差线含义、显著性标记、发表级导出（矢量/300dpi/字体嵌入）时使用；尤其适用于数据带缺失、重复记录、越界值、中文列名或口径不明、需要先审计再绘图的场景。不用于图像后期美化、统计方法创新或论文写作。
---

# viz-steward：给出图件，也保留计算依据

模型做语义（读题、写绘图计划），脚本做计算与渲染（确定性、可复算）。图上每个数值都由纯标准库脚本从源数据实际算出并独立重算核对；你只负责把题目要求正确翻译成 plan.json。

## 铁律（违反即返工）

1. **图型由数据结构与分析目的决定**。连续×分类→比较（箱线/均值柱）、连续→分布（直方图）、连续×连续→相关（散点）、时间/有序→趋势（折线）、部分-整体→构成。禁止把无序比较画成饼图、把时间序列画成并列柱、把相关画成双轴折线。
2. **图上每个数必须能回查到源数据**。先审计口径（原始行数/去重数/上图点数三个口径同时出现），缺失/越界值只标记并按变量成对剔除，不插补、不静默删改。
3. **标注必须完整且自足**。坐标轴标目带单位；误差线写明是 SD、SE 还是 95%CI（图内页脚+图注双重声明）；显著性标记给出检验方法与星号含义；每组样本量可见；图注脱离正文可读。
4. **柱状图基线必须为 0**；对数轴必须明示 scale=log 且数据全为正；配色用色盲友好调色板，灰度/色觉障碍不可辨时叠加形状或填充图案。
5. **不适用要明说**。n 不足、零方差、类别过多、字体缺失、导出失败等，写入 quality_check.json 与图注，不得硬画或静默降级。

## 工作流程（5 步）

**第 1 步：读题**。读 `/input/case.json`（含 output_contract）、`task.md`、数据字典。明确：图要回答的问题、变量角色（x/y/分组）、单位、分析目的（比较/分布/相关/趋势/构成）、数据来源变体（如 Iris 须区分 bezdek 与 Fisher 版，写进 source_note）。

**第 2 步：侦察输入**（只读）：

```
python /skills/weekly-skill/scripts/inspect_input.py --dir /input --out /app/work/inspection.json
```

输出行数、字段、推断类型、哨兵值、重复行数、编码与乱码修复数；SQLite 列出全部表名与结构。**以侦察到的事实为准，不猜列名与内容。**

**第 3 步：写 plan.json**。模板：`/skills/weekly-skill/assets/plan_template.json`。要点：

- `inputs`：真实路径；SQLite 加 `"kind": "sqlite"` 与 `"table"`。
- `columns`：涉及列声明 `role`（numeric/group/categorical）、`unit`、`valid_range`（越界=无效置空，不插补）。
- `figure`：`purpose`（auto/compare/distribution/correlation/trend/composition）、`chart`（auto 或指定 boxplot/bar/scatter/line/histogram/heatmap）、`x`/`y`/`group` 列名、`error_bar`（se/sd/ci95，柱图用）、`significance`（auto/none/always）、`regression`（散点是否加回归线）、`y_scale`（linear/log）、`journal`（generic/nature/science/acs）、`width`（single/double）、`title`。
- **宽表并排比较**：不给 x/y，给 `wide_columns: [数值列…]`（列名作类别轴，箱线或均值柱）。跨列显著性默认不做（不同变量均值比较无统计意义），确有需要设 `significance: "always"`。单位不一致会警示共用 y 轴风险。
- **相关矩阵热图**：`chart: "heatmap"`，`columns` 可选（默认全部数值列），输出 Pearson r 矩阵+色标（范围固定 [-1,1]）。长列名用 `col_labels: {原列名: 显示别名}` 控制画幅。
- 一道题要多张图就写多个 plan 分别执行（幂等，输出目录分开）。

**第 4 步：执行**：

```
python /skills/weekly-skill/scripts/viz_run.py --plan /app/work/plan.json --out /app/work/figure1
```

退出码 0=自检 PASS；2=plan 校验失败（报错列出可用列名，按提示修 plan）；3=自检 FAIL（读 self_check.json 定位，修 plan 重跑，幂等）。`chart: "auto"` 时按决策树选图型并在 figure_spec.json 记录推荐/备选/不推荐及理由。

**第 5 步：交付**：

```
python /skills/weekly-skill/scripts/assemble_result.py --case /input/case.json \
  --analysis-dir /app/work/figure1 --out /app/output
```

result.json 自动镜像 output_contract 全部字段；多图时 `--analysis-dir` 可重复。如需语义填充（对题目问题的回答、uncertainty），先写 contract_fill.json 再加 `--contract-fill`。self_check 非 PASS 时 status 自动降级 partial。

## 产物清单（每个输出目录）

`figure.svg`（矢量主交付，纯文本可审查）、`figure.png`（300 dpi，有 matplotlib 时）、`figure.pdf`（字体嵌入，有 matplotlib 时）、`figure_spec.json`（图上全部数值与元素清单，含图型选择理由）、`caption.md`（中文图注：图型理由、数据口径、误差线含义、检验方法、n、导出规格）、`plot_figure.py`（可独立重跑的绘图代码，先核对 spec 再复绘）、`cleaned_<名>.csv`、`data_audit.json`（缺失/无效/越界/重复全量审计）、`quality_check.json`（配色灰度/色盲检查、期刊导出合规、元素清单）、`self_check.json`（从清洗表独立重算图上数值逐项比对）、`run_manifest.json`。

## 异常处置

- matplotlib 不可用：仍交付 SVG（矢量、文字未转曲，阅读端自动回退字体），quality_check 注明位图/PDF 未生成。
- 系统无 CJK 字体：SVG 不受影响；位图/PDF 中文可能缺字形，quality_check 注明。
- 类别 >12：警告并建议合并/分面；颜色循环时叠加填充图案区分。
- 检验不可用（n 不足、零方差）：显著性括号不画，原因写入 caption 与 figure_spec.json，照实交付。
- 对数轴遇非正值：报错退出码 2，提示改 linear 或先核查数据。
- 列名对不上：以 inspect 输出的列名为准（脚本已按 strip 规范化），不要凭题目文本猜。

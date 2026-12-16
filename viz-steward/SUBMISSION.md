# viz-steward：给出图件，也保留计算依据

## 好任务

科研可视化的真实风险不在"画不出图"，而在"图画错了还很漂亮"：图型与数据结构不匹配
（无序比较画成饼图、时间序列画成并列柱）、柱状图截断基线、误差线不写明是 SD/SE/CI、
配色在灰度打印或色觉障碍读者眼中不可分、导出分辨率或字体不合期刊要求、过程无法复跑。
本作品把"从原始数据表到可投稿图件"做成一个可被 Agent 调用的 Skill：模型只做语义
（读题、写绘图计划 plan.json），图型选择、统计计算（误差棒/显著性）、渲染、标注、
导出与一致性自检全部由确定性脚本完成，图上每个数值都能从源数据独立重算核对。

问题真实且高频：几乎所有实验学科论文的结果图都走这条链，而通用 Agent 的典型失败
（图型错配、标注缺失、口径不记录）正是题目列出的失败模式。

## 好作品

**调用方式**（Agent 按 SKILL.md 执行，5 步）：

```
python scripts/inspect_input.py --dir /input --out work/inspection.json   # 侦察输入
# 模型据侦察事实写 plan.json（模板 assets/plan_template.json）
python scripts/viz_run.py --plan work/plan.json --out work/figure1        # 出图+自检
python scripts/assemble_result.py --case /input/case.json \
    --analysis-dir work/figure1 --out /app/output                         # 组装 result.json
```

**关键流程**：输入审计（缺失/哨兵/越界/整行重复，全部留痕不插补）→ 图型决策树
（数据类型×分析目的 → 推荐/备选/不推荐及理由，写入 figure_spec.json）→ 统计计算
（均值/SD/SE/95%CI、中位数/四分位、Welch t / Welch ANOVA + Holm、Pearson r + Fisher z，
纯 Python 标准库实现，含正则化不完全 β 函数与 Shapiro–Wilk 的 R 同算法移植）→
双通道渲染（**纯 Python SVG 引擎**零依赖必有矢量输出；matplotlib 可用时补
300 dpi PNG 与 fonttype=42 字体嵌入 PDF）→ 图注自动生成（数据口径三数字、误差线
含义、检验方法、星号规则、导出规格）→ 独立自检（从清洗表重算图上全部数值逐项比对，
元素清单/期刊导出合规/配色灰度与 deuteranopia 模拟检查，FAIL 则退出码 3 且
result.json 自动降级 partial）。

**输入**：CSV/TSV/SQLite + plan.json（变量角色、单位、valid_range、图型偏好、期刊预设）。
**输出**：figure.svg（主交付，文本可审查）/png/pdf、figure_spec.json（元素↔源数据映射）、
caption.md、plot_figure.py（可独立重跑的绘图代码，先核对 spec 再复绘）、
cleaned_*.csv、data_audit.json、quality_check.json、self_check.json、run_manifest.json。

**适用条件**：单图单面板的分组比较（长表箱线/均值柱；宽表 `wide_columns` 多列并排，
跨列显著性默认关闭并在文档说明理由）、分布（直方图）、相关（散点+回归；多列
`heatmap` 相关矩阵，色标固定 [-1,1] 并逐格标注 r）、趋势（折线，日期 x 自动转
"距首日天数"并留痕，缺测断线不插值）、构成（比例条）。**不适用**：多面板拼图
（需分多次调用）、三维/地理图、交互图、图像后处理。

## 好效果

**正确性锚点**（固定案例同源数据，本地测评 7/7 通过）：

- UCI Iris（bezdek 变体）三物种萼片长度箱线图：组中位数 5.0/5.9/6.5 cm，
  与文献锚点一致；Welch ANOVA + Holm 三对括号全部 ***。
- UCI Wine 三类酒精含量均值柱：13.745/12.279/13.154，与锚点一致（容差 2e-3）。
- UCI Concrete 水泥×强度散点：Pearson r=0.4883（去重后 n=1005，1030 行中 25 行
  整行重复），回归线与 r 标注同图呈现。
- 故障注入 SQLite（哨兵缺失+越界+重复行）：去重留痕、口径三数字齐备、自检 PASS。
- 宽表：Iris 四个测量列并排箱线（中位数与去重后 n=149 的锚点一致；跨变量
  显著性按设计关闭）；热图：Concrete 三变量相关矩阵，cement×strength 格
  r=0.4883，对角线恒 1，色标 [-1,1]，全部格值自检独立复算通过。

**与基础 Agent 的公平对照**（本地 A/B，bohrium/viz-local-eval/AB_report.md）：
在同一故障库（实测含 9999 越界值、-999 数值哨兵、4 条整行重复，共 153 行）上，
裸读均值的最大偏差达 **+195.95**（越界值污染组均值）；viz-steward 12 个
物种×列单元格与金色基准全部一致（|偏差|≤0.02），并附口径披露、图型理由、
误差定义、自检与可重跑代码。基础 Agent 的图"看起来漂亮"但结论已被改变——
这正是本题要消除的失败模式。

**异常处置**（bohrium/viz-edge，10/10 通过）：坏列名（退出码 2 并列出可用列）、
中文列名、15 类别（警告+填充图案兜底）、对数轴遇非正值（拒绝并提示）、零方差组
（检验标 invalid 不崩溃）、n=2/组（稳定性警告）、重复行去重计数、强行指定饼图
（明确拒绝并说明理由，不静默错画）、哨兵 -999 置空留痕、柱图基线恒为 0（spec 断言）。

**与基础 Agent 的对照逻辑**：基础 Agent 直接写 matplotlib 代码出图，典型结果是
图型凭习惯选、误差线含义不声明、口径不记录、换机器重跑数字对不上；本 Skill 把
选型理由、口径审计、误差定义、一致性自检固化为每次运行必然产出的结构化文件，
增益可由 figure_spec.json/self_check.json/quality_check.json 逐项核对。

**方法依据**：图型与编码规则遵循图形感知实验的结论（位置/长度编码优于角度/面积，
Cleveland & McGill 1984, doi:10.1080/01621459.1984.10478080）；配色采用
Okabe–Ito 色盲友好调色板并做灰度/deuteranopia 模拟检查（Wong 2011,
doi:10.1038/nmeth.1618）；多重比较校正 Holm；p 值声明遵循 ASA 建议（不单独出现，
与效应量/置信区间同报，见 stats 侧说明）。

**限制**：多面板、双轴、分面暂未实现；位图/PDF 依赖环境 matplotlib（无则 SVG 照常
交付并在 quality_check 注明）；系统无 CJK 字体时位图中文缺字形（SVG 不受影响，
文字未转曲）。

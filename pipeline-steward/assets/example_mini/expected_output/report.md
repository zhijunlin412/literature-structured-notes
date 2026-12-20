# A/B 两组的 value 是否存在差异？两表按样本编号能否对齐？

> pipeline-steward report_gen.py v1.0.0 生成；case_id=example-mini；生成时间 2026-12-20T03:42:44Z。正文数字全部由脚本从各阶段 JSON 产物回填，未经人工转录。

## 1. 数据来源与口径

**研究问题**：A/B 两组的 value 是否存在差异？两表按样本编号能否对齐？

**数据来源与变体**：随包最小示例数据（非正式案例）：mini.csv 主表 + mini_ref.csv 键值表

显著性水平 α 事先声明为 0.05；重复记录策略：drop_exact（整行精确重复只保留首行并计数，不插补任何缺失/越界值）。

三个口径（原始行数 / 去重剔除 / 分析行数）同时列出，输入文件按内容哈希标识：

| 数据集 | 类型 | 文件 | n_raw | n_duplicates_dropped | n_analysis | sha256 前12位 |
|---|---|---|---|---|---|---|
| main | csv | mini.csv | 8 | 0 | 8 | 133df41d25c5 |
| ref | csv | mini_ref.csv | 7 | 0 | 7 | ccd3942fad00 |

## 2. 数据导入与字段对齐

读入来源 2 个、字段 5 个；名字变体组 1、类型混淆 0、单位疑点 0、候选连接键 1。全部结论为只读画像，未对数据做任何改名、换算或连接。

| 来源 | 类型 | 表 | 行数 | 列数 | 同库附带 |
|---|---|---|---|---|---|
| main | csv | — | 8 | 3 | 否 |
| ref | csv | — | 7 | 2 | 否 |

**字段名变体映射**（规范化键 → 各来源实际列名）：

| 规范化键 | 来源.列名 |
|---|---|
| id | main.id；ref.ID |

**候选连接键评估**（仅评估重合度，未做连接）：

| 键 | 左 | 右 | 覆盖(左) | 覆盖(右) | 关系 |
|---|---|---|---|---|---|
| id | main.id | ref.ID | 7/8 | 7/7 | 1:1 |

## 3. 清洗规则与影响

字段口径声明（越界=无效置空，不插补）：

| 列 | 角色 | 单位 | 有效范围 |
|---|---|---|---|
| `group` | group | — | — |
| `id` | categorical | — | — |
| `value` | numeric | a.u. | [0, 100] |

- **main**：缺失：`value` 1 格

- **ref**：未发现缺失/无效/越界值，无需剔除

## 4. 描述统计

（未请求描述统计）

## 5. 推断统计

### 组间比较：value by group

响应变量单位：a.u.。

| 组 | n | 均值 | SD | 中位数 | Shapiro–Wilk |
|---|---|---|---|---|---|
| A | 3 | 10.7667 | 0.251661 | 10.8 | W=0.986842，p=0.7804 |
| B | 4 | 12.75 | 0.310913 | 12.75 | W=0.972228，p=0.8552 |

方差齐性：Levene (Brown-Forsythe, 中位数中心化)，统计量 0.686813，p=0.445。

**方法选择决策路径**（由数据决定，不由习惯决定）：

> 组数 k=2；正态性=全部满足（Shapiro–Wilk, α=0.05）；方差齐性 p=0.445
> 正态性满足 → Welch t（对方差不等稳健，默认优于 Student t）

**检验**：Welch 双样本 t 检验，统计量 -9.3208(4.91018)，p<0.001。

## 6. 图件

### 图：figure1（boxplot / compare）

**选型理由**：箱线图+原始散点同时展示中位数、离散度、异常值与每组样本量，避免仅用均值±误差棒掩盖分布形态（双峰/偏态时均值概括会误导）

**被否图型**：pie（无序分组的连续量比较用饼图会以角度/面积夸大差异，且无法表达不确定性）；stacked_bar（堆叠柱中非基线分段没有公共基线，组间比较不可靠）

图上统计口径（与第 4/5 节同源）：

| 组 | n | 均值 | 中位数 | IQR |
|---|---|---|---|---|
| A | 3 | 10.7667 | 10.8 | [10.65, 10.9] |
| B | 4 | 12.75 | 12.75 | [12.55, 12.95] |

产物：`figure.svg`、`figure.png`、`figure.pdf`、`plot_figure.py`、`figure_spec.json`、`caption.md`（figure_spec.json 记录图上全部数值与源数据映射；plot_figure.py 可独立重跑复绘）。

**质量核查警示**：最小组 n=3<5，均值/误差棒不稳定，箱线图也难估计四分位，图上必须标注每组 n

**图注**（脱离正文可读）：

# A/B 两组 value 比较（示例）

**图型与选型理由**　boxplot。推荐理由：箱线图+原始散点同时展示中位数、离散度、异常值与每组样本量，避免仅用均值±误差棒掩盖分布形态（双峰/偏态时均值概括会误导）。
未采用：pie（无序分组的连续量比较用饼图会以角度/面积夸大差异，且无法表达不确定性）；stacked_bar（堆叠柱中非基线分段没有公共基线，组间比较不可靠）。

**数据口径**　原始 8 行；整行重复剔除 0 行；进入绘图 8 行。
缺失单元格 1、非法值 0、越界 0（均置空留痕、成对剔除，未插补）。

**各组样本量**　A n=3；B n=4。
箱线图：箱体为四分位距（Q1–Q3），中线为中位数，须线为 1.5×IQR 内最值，须外点为离群值，灰点为原始数据。

**统计检验**　Welch 双样本 t 检验，F=-9.3208，p<0.001。
两两比较：Welch t + Holm 校正；图中括号标记 * p<0.05，** p<0.01，*** p<0.001，ns 不显著。

**可读性与导出**　Okabe–Ito 色盲友好配色（灰度可辨）；矢量 SVG 为主交付；PNG 300 dpi 与字体嵌入 PDF 已随附。画布 89 mm（generic 预设）。
**一致性**　图内全部数值由 stats_core 独立重算核对：PASS。

**备注**　最小组 n=3<5，均值/误差棒不稳定，箱线图也难估计四分位，图上必须标注每组 n。

## 7. 质量核查汇总

| 阶段 | 自检 | 核对项数 |
|---|---|---|
| ingest_align | PASS | 2 |
| analyze(analysis) | PASS | 4 |
| viz_run(figure1) | PASS | 18 |

各阶段自检均从写出的产物**重新读数独立重算**比对（非同一内存对象自证）；任一 FAIL 时 result.json 自动降级 partial。

## 8. 异常说明（不静默修改或掩盖）

- main 存在缺失值：`value`（1 格，置空成对剔除）
- 图件 figure1：最小组 n=3<5，均值/误差棒不稳定，箱线图也难估计四分位，图上必须标注每组 n

## 9. 复算与溯源
- plan.json 哈希（本报告全部数字的规则来源）：`c6ab3bf4a36d001b36678bea72ad7b98a3f84ee2bf7ff55c94a3815ce479faf1`
- 输入 `main`：D:\Users\波尔\files\sessions\prod\5ec5f139-5a04-4be0-b838-237a21c08150\bohrium\pipeline-steward\assets\example_mini\mini.csv（sha256 `133df41d25c5`，只读未修改）
- 输入 `ref`：D:\Users\波尔\files\sessions\prod\5ec5f139-5a04-4be0-b838-237a21c08150\bohrium\pipeline-steward\assets\example_mini\mini_ref.csv（sha256 `ccd3942fad00`，只读未修改）

**重跑命令**（在相同输入上可复算本报告全部数字）：

```
python scripts/analyze.py --plan plan.json --out <analysis_dir>
python scripts/viz_run.py --plan plan_fig1.json --out <figure1_dir>
python scripts/report_gen.py --plan plan.json --work <work> --out <report_dir> \
  --analysis-dir <analysis_dir> --figure-dir <figure1_dir>
```

图件可由各 figure 目录中的 plot_figure.py 独立重跑复绘（先核对 figure_spec.json 再渲染）。


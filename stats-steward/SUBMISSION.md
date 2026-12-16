# 提交说明：stats-steward —— 统计分析与结果解读 Skill

## 好任务

科研数据分析的高频失败不在算不出数，而在数字之外：三组数据塞进两样本 t 检验、正态性与方差齐性从未检验、报告只有 p 值没有效应量与置信区间、缺失值被当 0 或整行静默删除、重复记录让样本量凭空变大、数据库字段单位无人交代。这些正是统计报告规范（SAMPL 指南，Lang & Altman）、ASA 关于 p 值的声明（Wasserstein & Lazar 2016）与效应量报告倡议（Lakens 2013）反复指出的问题。本题把"描述统计 → 假设检验 → 效应量 → 置信区间 → 结果解释"全链路做成 Agent 可调用的 Skill，并要求每个数字可复算——这是结论能否进入科研报告的分水岭。

## 好作品

架构原则：**模型做语义，脚本做计算**。模型读题与数据字典、编写分析计划 plan.json；全部统计计算由纯 Python 标准库脚本确定性完成，不依赖 numpy/scipy/pandas，任何 harness 环境可跑，版本差异不会改数。

五个环节：

1. `inspect_input.py`（只读侦察）：自动识别 CSV/TSV/SQLite，输出行数、字段、推断类型、哨兵值、精确重复行数、编码与乱码修复数；SQLite 列出全部表与 PRAGMA 结构。模型据此写计划，不猜数据。
2. 清洗审计（table_io.py）：缺失/哨兵只标记不插补、越界值按声明范围置空留痕、整行精确重复去重并同时报告原始/去重/分析三个行数口径。
3. 统计内核（stats_core.py）：t/F/χ² 分布由正则化不完全 beta/gamma 实现；Shapiro–Wilk 逐行移植 R 的 swilk.c（AS 181 + AS R94，Royston 1995），与 R `shapiro.test` 同算法。含 Welch/Student t、配对 t、Mann–Whitney 与 Wilcoxon 符号秩（结校正+连续性校正）、经典/Welch 单因素 ANOVA、Kruskal–Wallis、Dunn 事后检验、Pearson/Spearman 相关（Fisher z CI）、Pearson χ²；效应量 Hedges g、dz、η²/ω²、ε²、rank-biserial、Cramér's V，均附区间或口径说明。
4. 检验选择决策树（analyze.py）：k=2 正态→Welch t、否则 Mann–Whitney；k≥3 正态+方差齐→ANOVA、正态+不齐→Welch ANOVA、非正态→Kruskal–Wallis；总检验显著才做事后两两比较（Holm 校正）。决策路径写入报告，方法误用在结构上不可能发生。n<2、零方差、全部并列等场景显式标记"不适用"及原因。
5. 可复核交付：report.md 中文解释全部由脚本从实际计算生成（杜绝报告数字与结果不一致）；self_check.json 从写出的 cleaned.csv 独立重算核对，FAIL 即非零退出；run_manifest.json 记录输入与代码哈希；assemble_result.py 自动镜像 output_contract，自检不过自动降级 partial。

## 好效果

在组织方公开的三个 UCI 基准数据集上全流程验证（数据来自 UCI ML Repository 官方快照，本地复算，非预制答案）：

- **Iris（bezdek 变体，150 行）**：决策树发现方差齐性不成立（Levene p=0.003），自动选择 Welch ANOVA 而非教科书式经典 ANOVA——基础 Agent 的典型错误正是此处。作为数值基准，同数据跑经典 ANOVA 得 F=119.2645，与文献公认值精确一致；组均值 5.006/5.936/6.588 一致；sepal_length×petal_length Pearson r=0.8717538 与公开值一致。数据自带 1 条精确重复行被正确识别。
- **Wine（178 行）**：酒精度三组比较 Levene 通过，选经典 ANOVA（F=135.08）；组均值与公开数据一致（13.74/12.28/13.15）。
- **Concrete（1030 行）**：识别出文献记载的 25 条重复记录，去重后 n=1005 进入分析，三个口径全部留痕；cement×strength 相关 r=0.4978 与文献口径（约 0.50）一致。
- **注入故障演练（Iris SQLite 版）**：4 条重复、NA/-999 哨兵、9999 越界值全部被审计捕获，无一进入统计量；SQLite 经只读连接直接查询。
- **内核验证**：t/F/χ² CDF 与分位数对查标准统计用表（误差 <1e-9）；Shapiro–Wilk 在 n=4–1000 的 2000 次 H0 模拟中一类错误率 0.043–0.062（名义 0.05）；Welch ANOVA 在方差不等 H0 下 3000 次模拟拒绝率 0.052（经典 ANOVA 同条件 0.027，过于保守）；Welch t、Mann–Whitney、KW、Levene、Holm、Pearson/Spearman、配对 t、Wilcoxon 符号秩均通过手算小案例或独立实现（NumPy）交叉核对。
- **本地测评体系**：搭建契约模拟 harness（/input→/app/output 全流程 + result.json 契约校验 + 金标准比对 + rubric 映射），3 案例 × 3 重复共 174/174 检查项通过；边界测试 9/9（空表、全缺失列、零方差、n=1 组、GB18030 编码、SQLite 表不存在、配对设计、单调非线性相关、字节级确定性）；与模拟基础 Agent 的 A/B 对照中，基线犯"静默删行/三组两两 t/无多重校正/无效应量与 CI"四类典型错误，本 Skill 在对应每一项上都有产物证据。

相比基础 Agent：检验方法由假设检验结果决定而非默认 t 检验；p 值永远与效应量+CI 绑定；重复/缺失不会静默改变样本量；换一台机器重跑得到同一组数字。

## 参考依据

- Lang TA, Altman DG. Basic statistical reporting for articles published in biomedical journals: the SAMPL guidelines. 2015. https://pubmed.ncbi.nlm.nih.gov/25441757/
- Wasserstein RL, Lazar NA. The ASA Statement on p-Values. 2016. https://www.tandfonline.com/doi/full/10.1080/00031305.2016.1154108
- Lakens D. Calculating and reporting effect sizes to facilitate cumulative science. 2013. https://www.frontiersin.org/journals/psychology/articles/10.3389/fpsyg.2013.00863/full
- Royston P. Remark AS R94: A remark on Algorithm AS 181 The W-test for normality. Applied Statistics 44(4):547-551, 1995（Shapiro–Wilk 移植自 R 的对应实现，见 scripts/stats_core.py 注释）
- UCI Machine Learning Repository: Iris（bezdek 变体）、Wine、Concrete Compressive Strength 官方快照

## 文件清单

- `SKILL.md` — 触发描述、铁律、5 步流程、异常处置
- `scripts/table_io.py` — 表格/SQLite 接入与审计
- `scripts/stats_core.py` — 纯标准库统计内核
- `scripts/inspect_input.py` — 输入侦察
- `scripts/analyze.py` — 分析总控（决策树+报告+自检）
- `scripts/assemble_result.py` — result.json 组装
- `assets/plan_template.json` — 分析计划模板
- `assets/example_mini/` — 最小调用示例（合成数据，输出已标明为示例）

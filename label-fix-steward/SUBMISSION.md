# SUBMISSION — label-fix-steward（科研绘图 G04：文字修正与中英双语排版）

## 好任务

**面向哪类任务。** 科研位图（数据图、示意图、流程图）上的文字标签修正与语言版本排版：
拼写错误（`Temprature`）、科学符号遗漏（`s-1`→`s⁻¹`、`CO2`→`CO₂`）、单位写法不规范
（`ug/mL`→`µg/mL`、`37C`→`37 °C`）、短标签换长标签，以及按已确认的中英对照表制作
中文版/英文版/中英双语版标签（缺省中文在上、英文在下）。

**典型输入。** 原图（位图）+ 目标标签及其像素框或对象说明 + 已给定的准确替换文字或中英对照 +
目标语言版本（zh/en/bilingual）+ 可选字体要求 + output_contract。对应平台运行时的
`/input/case.json` 与 `task.md`。

**期望产出。** 只改目标标签、其余像素不变的新图；逐标签核对结果（文字/语言/排版/保真四维）；
满足案例 output_contract 的 result.json（契约字段名照抄、契约文件物化）。

**明确不处理。** 不自行翻译术语（对照表没给的不猜）；非中英语言；重绘图形结构、改箭头关系、
修改非目标文字；生成案例未要求的语言版本；把渲染计划或提示词当成成品。

**为什么值得做。** 科研图上的一个负号、一个下标或单位大小写就能改变结论，而生图模型对
`CO₂`、`×10⁻⁵`、`37 °C`、`±SD` 这类符号并不可靠，还容易"顺手"重绘旁边的曲线。
把「文字逐码位准确」与「非目标像素零改动」做成确定性、可复核的构造性保证，
比每次让模型即兴发挥可靠得多；这也是本题四个评分维度里前两项的硬底座。

## 好作品

**入口** `SKILL.md`：四条硬规则（文字只来自输入/语言版本以 case 为准/掩膜外零改动/不伪造）
+ 一条命令最短路径 + 失败修复表 + 需要模型视觉参与的三个决策点 + 核对口径。

**确定性排字引擎为主，生图模型为辅。** 文字由真实字体文件逐字渲染（Pillow + fontTools，
码位覆盖先校验后使用）；旧字背景恢复按确定性阶梯：纯色领口采样 → 四角双线性插值
（线性渐变精确重建）→ 主色填充 →（兜底）模型清字补片（带上下文漂移校验）。
生成模型只出现在复杂背景与缺 CJK 字体两处，且产物须经 `--figure` 模式复核，
文字级判定记 `coarse`，不冒充逐字核验。

**一条命令主路径**：`scripts/run_case.py --case /input/case.json --out /app/output --work /app/work`
编排 prepare → fonts → render（扩边 0/15/30/45% 阶梯）→ verify → deliver；
任一阶段失败不阻断交付——保底路径仍写出合法 result.json（status 诚实为 partial/fail）。

| 文件 | 分工 |
|---|---|
| `scripts/prepare_case.py` | case.json/task.md 多方言归一（labels/targets/label_table、old/original、new/correct、zh/en、bbox/box/rect/归一化框、四类 output_contract 形状、task.md Markdown 表格兜底提取） |
| `scripts/find_fonts.py` | 扫描系统字体，按 cmap 码位覆盖选 latin/cjk 真实字体文件 |
| `scripts/relabel.py` | 擦字 + 排字 + 合成 + 双断言（渲染行逐码位重建批准文字；掩膜外像素零改动）；中英混排按行选字体、数值+单位/化学式/`°C` 不可断行、中文避头尾禁则、同组标签同字号、旋转 90°/-90° |
| `scripts/verify_labels.py` | 独立回读核验（不依赖渲染器自述）：尺寸一致、掩膜外最大通道差 ≤3、SSIM ≥0.995（掩膜外）、逐标签语言集合/字号/槽内/墨迹存在、标签碰撞 |
| `scripts/emit_result.py` | 按 output_contract 逐字段镜像 result.json；契约点名文件自动物化别名；status 枚举嗅探；unfilled_fields 显式留空 |
| `scripts/run_case.py` | 编排器 + 保底交付 + run_summary.json 记录各阶段退出码/耗时/失败项 |
| `scripts/crop_preview.py` | 网格/逐标签裁块，供视觉目测定位（无 bbox 案例的唯一人工环节） |
| `scripts/selftest.py` | 离线端到端自测（26 项断言，全部合成探针） |
| `references/` | 契约方言表、模型提示词（清字/整段改字）、排错手册、交付前核对清单 |
| `assets/typography.json` | 排版参数（字号比、行距、双语顺序、扩边阶梯），案例级可覆盖 |

**复用方式。** 新案例只需跑一条命令；无 bbox 时按 SKILL.md 用 crop_preview 看图写
overrides.json；字体或背景不满足时按 references/edit-prompt.md 调模型并走 `--figure` 验收。

## 好效果

全部验证在本机完成（合成探针，official=false；平台官方 G04-R01～R04 原图与本机模型
均**未**取得，相应结论一律 UNVERIFIED）：

| 验证 | 命令 | 结果 |
|---|---|---|
| 端到端自测 | `python scripts/selftest.py` | **31/31 断言通过**：A 英文三缺陷（错字/上标/下标）rc=0、核对全过、掩膜外 0 像素、符号逐码位一致；B 中英双语+长标签自动扩边换行、双语行序与语言集合正确、契约别名物化；C 对角渐变底四角插值擦字无痕、科学计数法上标精确；E 标签仅从 task.md 表格提取成功；F 无 bbox 案例经 overrides 定位成功；G 真实 organizer-local-v1 结构（契约 `{type,required,value}` 形状、capability_scope/font_rules/terms 边车文件、删除标签、词表回填中文）全过 |
| 负例不谎报 | 同上 D1–D3 | 双语缺英文 → status=partial 且 limitations 记录缺项；重复 label_id → 硬失败；框过小放不下 → partial 且仍交付合法 result.json |
| 契约四类形状 | A/B/E/G 内置 | `{字段:描述}`、`{required_files,fields}`、列表+文件名别名、`{type,required,value}`（organizer-local-v1）均被满足，unfilled_fields 为空 |
| 删除标签 | G 内置 | task.md 明示删除的旧标注被识别为 action=remove：只擦除不写字，labels_check 记 `removed: true`；不误伤同名无删除指令的标签（task.md 上下文定位窗口） |
| 词表回填 | G 内置 | terms.json（dict/list 两形）按 old/en 文本匹配回填缺失 zh/en 目标；词表没有的不自创，仍走 partial |
| 字体规则 | G 内置 | font_rules.json 的 family/字号/颜色等自动接管排版参数；不认识的键写入 warnings 不静默丢弃 |
| 字体覆盖 | 自测实际执行 | find_fonts 在 366 个字体面中选出覆盖全部目标码位的 latin/cjk 字体；缺字形时报具体 U+XXXX |
| 视觉目检 | read_image 逐张查看 A/B/C 成图 | 双语两行顺序正确、符号（µ/×/⁻⁵/₂）正确、渐变补底不可见、轴/曲线/数据点/图例无漂移 |

**仍有限制。** ① 位图输入无 OCR：文字准确靠「渲染自批准文本 + 行重建断言」的构造性保证，
模型改图路径（--figure）的文字级检查为 coarse。② 官方 4 案例的 task.md 与原图不在公开数据集中
（仅 case.json 可下载），真实标签方言以平台 /input 为准；本包对 case.json 的真实结构
（organizer-local-v1 契约与边车文件）已按下载件逐项适配并用合成探针验证。
③ 运行环境若无 CJK 字体且案例要求中文，需走模型路径。④ 穿过旧字的细网格线/纹理底
确定性擦除可能留痕，需模型补片。⑤ 旋转标签与多面板密集排版仅小样本验证。

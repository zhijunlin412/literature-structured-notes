---
name: intro-guardian
description: 引言与相关工作写作（中英文学术论文）。流水线脚本自动发现材料、抽取候选证据句、预填草稿骨架，模型只写散文字句；每条对他人工作的转述逐字绑定该文献原文，研究空白从已引文献缺口推出，每条贡献挂到底稿真实结果锚点，空话套话与材料外数据由脚本拦截，成稿为连贯段落并自动附带 GB/T 7714 文献表与 references.bib。适用：论文引言、相关工作、研究现状综述段落的起草与核对。纯翻译、润色、文献调研任务不要触发本 Skill。
---

# 引言与相关工作写作：立得住、分得清、说得实、对得上

## 运行预算纪律（先读）

平台预算：64 次模型请求、900 秒、单次回复 16384 token。

1. **必读只有本文件**；`assets/draft_schema.json` 是结构契约读一次，`boilerplate_phrases.json`、`zh_phrasing.json` 由脚本使用、不必读。
2. **模型只写 draft.json 的散文字句**（背景句、分组名与比较句、转述句、空白句、贡献句）；骨架、候选证据、成稿排版、引用编号、文献表、报告、契约字段全由脚本生成——不要自己誊写带编号的成稿，不要手写 result.json。
3. **脚本产物只读**：清单、校验报告不许改写；有异议改 draft.json 重跑流水线。
4. 写转述时从骨架的 `candidates` 候选句里**整句照抄** evidence.quote，不从记忆里写。

## 四条硬标准

1. **立得住**：背景必须指向真实研究脉络与具体问题。空话套话（"近年来受到广泛关注"类）单独出现 = error；要么删掉，要么同句带引用或具体对象。
2. **分得清**：相关工作必须按问题/方法路线**分组**；每段有**主题句**（`topic`：该组工作共同回答的问题），组末比较句必须回答两点——这些工作**合起来确立了什么**、**还缺什么**（缺口就是通向研究空白的桥）；不接受逐篇摘要拼接。每条转述必须逐字绑定**被引那一篇**的原文（`evidence.quote` 逐孔子串核验，引错篇也是 error）。

**逻辑链要求（不是连接词，是句间内在关系）**：背景段必须按"**问题→应对→对象→矛盾**"逐层收窄——每句在内容上承接上一句：由宏观问题引出应对路线，由路线收窄到本文对象，由对象引出核心矛盾，矛盾即本文问题。每句背景必须在 draft 里声明 `move`（问题/应对/对象/矛盾），check 校验收窄顺序；动笔前先想好"这句话回答了上一句留下的什么问题"，想不出来就说明这句不该在这里。
3. **说得实**：空白必须 `derived_from` 已引文献的缺口并写明推导依据；属于作者判断的标 `author_judgment`，不许伪装成文献结论。
4. **对得上**：每条贡献挂到底稿锚点（方法/结果/图表），贡献中的**数字必须能在锚点事实中找到**；与他文比较的数字必须在该贡献的 `citations` 中给出文献——材料里没有的数据不许出现。

**用词科学性（脚本按语种自动检查，warning 级）**：性能评价形容词（优异/卓越/显著/excellent/outstanding/remarkable 类）**同句必须有定量数据**支撑，否则改为中性表述；绝对化与首创断言（首次/首创/填补空白/国际领先、for the first time/unprecedented/breakthrough 类）一律告警——必须能在材料中找到依据，否则改为限定表述（如"据我们所知"）。动词强度按证据分级：已证实用"表明/证实"（show/demonstrate），初步证据用"初步表明"（suggest/preliminary），前景用"有望"（hold promise），作者判断标"认为"。

**学术语域要求（任何学科都适用）**：成稿必须是学术书面语——术语锁定（同一概念全篇一个中文名，以材料中的权威用法为准）、动词强度按证据分级（表明/初步表明/有望）、精确动词替代"做/搞/进行"、无口语与填充语、样品代号保留英文。**中英文成稿的规则不同，脚本按语种自动分流**：中文成稿查直译腔（`zh_phrasing.json`）、要求全角标点（中文字符之间夹半角逗号/分号/冒号/括号会被 warning）、文献表按 GB/T 7714 带 [J] 标识；英文成稿查口语与缩写（`en_phrasing.json`：a lot of/big/get/can't 类）、要求半角标点（句中夹全角标点会被 warning）、文献表按英文期刊惯例不带 [J]。**遇到新学科时**：先读事实底稿与文献库，从中提取该领域的规范术语（材料本身就是正确用法的范本），按 `assets/zh_phrasing.json` 的 `domains._template_新学科` 格式补充领域词表再写作。

## 工作流：一条命令 + 一次填空

### 第 1 步：读任务、契约与材料

读 `/input/case.json` 与 `task.md`：体裁、语言、目标期刊、篇幅，记录 `case_id` 与**输出契约**（case.json 中的 `output_contract`/`output_fields`/`outputs` 等字段——脚本会自动镜像进 result.json，无需手写）。全部产物落 `/app/output`。把事实底稿与文献库放进 `/app/work`：事实底稿为含 `anchors` 数组的 JSON（如 `fact_draft.json`），文献库为含 `works` 数组的 JSON 或 `.bib`（BibTeX 由流水线自动转换）。材料是 PDF/纯文本时，先读原文提炼成这两个文件（格式见 `assets/draft_schema.json`）。材料缺什么（如文献库为空、某篇没有摘要文本）记入 uncertainty，不编。

### 第 2 步：跑流水线（第一遍：清点 + 骨架）

```
python /skills/weekly-skill/scripts/intro_pipeline.py --work /app/work --out /app/output --case /input/case.json
```

流水线自动发现材料、清点锚点与文献（外部分母），并生成 `work/draft.skeleton.json`：每篇文献已抽好候选证据句（`evidence.candidates`，逐字摘自原文），每个底稿锚点已开好贡献槽位。

### 第 3 步：填骨架（模型唯一的手工工作）

把 `draft.skeleton.json` 另存为 `work/draft.json`，只填散文：

- `background[i].text`：2-4 句背景，**按"问题→应对→对象→矛盾"逐层收窄**（骨架已按此预排 `move` 字段，保持顺序、不要调换），`citations` 填文献 key；每句内容必须承接上一句留下的问题（见"逻辑链要求"）；
- `related_work.groups`：把"待分组"的文献按问题/方法路线拆成 2-4 组，每组写 `dimension`、**`topic`（主题句：该组工作共同回答的问题，置于组段之首）**与 `comparison`（先答"合起来确立了什么"、再答"还缺什么"）；每篇文献写 `claim` 转述句，`evidence.quote` 从该篇 `candidates` 里**整句照抄**一句；
- `gap[i]`：`statement` 写空白，`derived_from` 填依据的文献 key 与 `basis` 推导说明；属于作者判断的改 `status: author_judgment`；
- `contributions[i].statement`：贡献句，数字必须出自 `anchor_text`（与他文比较的数字须把该文献 key 填入 `citations`）。

`candidates`、`anchor_text`、`_填写说明` 字段留着不影响校验（check 会忽略），也可删。

### 第 4 步：重跑流水线（校验 + 组装，反复到 error=0）

同一条命令重跑：机器校验（转述逐字绑定、空话检测、空白推导链、贡献数字锚定、引用覆盖、分组质量、逻辑链、标点与语种一致性、中英双语语域、科学用词精确性）→ 组装交付。error 必须修到 0；warning 逐条在 draft 的 uncertainty 或报告里说明。**校验一过即为终稿**，不要手工再改成稿。

### 第 5 步：交付物（脚本已生成，核对即可）

`/app/output` 下：`introduction.md`（连贯段落成稿 + 按首现顺序编号的文献表——中文成稿按 GB/T 7714 带 [J] 标识，英文成稿按英文期刊惯例）、`references.bib`、`result.json`（case_id、status、契约字段已自动填入成稿全文/证据映射/版本边界）、`report.md`（转述-证据对照、推导链）。如需覆盖契约字段的自动值，写 `work/contract_fill.json`（字段名→内容）后重跑。

## 异常处理

| 情况 | 处置 |
|---|---|
| 文献库为空 | 不写相关工作，status=partial，在 uncertainty 说明；背景只写有底稿支撑的内容 |
| 某篇文献只有题录没有文本 | 可以引用（编号+题录），但**不许转述其内容**；在 uncertainty 注明"未能核验转述" |
| 底稿没有可挂的结果锚点 | 贡献只写方法层面并注明"结果待补"，不许编数据 |
| 空白推不出来 | 标 author_judgment 并写清是作者判断；不许硬凑 derived_from |
| 目标期刊格式未知 | 文献表按 GB/T 7714 期刊格式，记入 uncertainty |
| 材料与任务冲突（如要求引用库外文献） | 库外文献标"未核验"，列入 human_review |
| draft.json 结构不合法 | 脚本报 FATAL 不崩；按 draft_schema.json 修正重跑 |

## 提交前自查清单

- [ ] 流水线第一遍已生成骨架（防超时白卷）
- [ ] 每条转述的 quote 逐字来自被引那一篇的 candidates（check 通过）
- [ ] 背景无空话句（或已带引用/具体对象）
- [ ] 每条空白有 derived_from 链或标 author_judgment
- [ ] 每条贡献挂锚点，数字全部能在锚点事实中找到
- [ ] 库内文献使用与否都有交代（未引用的在报告说明原因）
- [ ] 没有誊写脚本产物；result.json 的契约字段已自动填好；status 诚实

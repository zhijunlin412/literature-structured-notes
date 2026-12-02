---
name: intro-guardian
description: 引言与相关工作写作（中英文学术论文）。从事实底稿与文献库出发，按"背景—分组相关工作—空白推导—贡献对照"四段成稿。每条对他人工作的转述必须逐字绑定该文献原文，研究空白必须从已引文献缺口推出，每条贡献必须挂到底稿的真实结果锚点，空话套话与材料外数据由脚本拦截。适用：论文引言、相关工作、研究现状综述段落的起草与核对。纯翻译、润色、文献调研任务不要触发本 Skill。
---

# 引言与相关工作写作：立得住、分得清、说得实、对得上

## 运行预算纪律（先读）

平台预算：64 次模型请求、900 秒、单次回复 16384 token。

1. **必读只有本文件**；`assets/draft_schema.json` 是结构契约读一次，`boilerplate_phrases.json` 由脚本使用、不必读。
2. **模型只写 draft.json 一份补丁**（背景句、分组与转述、空白、贡献）；成稿排版、引用编号、文献表、报告全由脚本生成——不要自己誊写带编号的成稿。
3. **脚本产物只读**：清单、校验报告不许改写；有异议改 draft.json 重跑。
4. 写转述时从文献库 text 里**复制**证据句，不从记忆里写。

## 四条硬标准

1. **立得住**：背景必须指向真实研究脉络与具体问题。空话套话（"近年来受到广泛关注"类）单独出现 = error；要么删掉，要么同句带引用或具体对象。
2. **分得清**：相关工作必须按问题/方法路线/技术路线**分组**，每组有同维度比较句（取舍、适用条件、局限）；不接受逐篇摘要拼接。每条转述必须逐字绑定**被引那一篇**的原文（`evidence.quote` 逐孔子串核验，引错篇也是 error）。
3. **说得实**：空白必须 `derived_from` 已引文献的缺口并写明推导依据；属于作者判断的标 `author_judgment`，不许伪装成文献结论。
4. **对得上**：每条贡献挂到底稿锚点（方法/结果/图表），贡献中的**数字必须能在锚点事实中找到**；与他文比较的数字必须在该贡献的 `citations` 中给出文献——材料里没有的数据不许出现。

**学术语域要求（任何学科都适用）**：成稿必须是学术书面语——术语锁定（同一概念全篇一个中文名，以材料中的权威用法为准）、动词强度按证据分级（表明/初步表明/有望）、精确动词替代"做/搞/进行"、无口语与填充语、样品代号保留英文。中文成稿不用直译腔；英文成稿用词必须与材料术语一致。**遇到新学科时**：先读事实底稿与文献库，从中提取该领域的规范术语（材料本身就是正确用法的范本），按 `assets/zh_phrasing.json` 的 `domains._template_新学科` 格式补充领域词表再写作；词表的通用层（general）与已建领域由 check 自动扫描告警。

## 六步工作流（按价值落盘）

### 1. 读任务、契约与材料

读 `/input/case.json` 与 `task.md`：体裁、语言、目标期刊、篇幅，记录 `case_id` 与**输出契约**（case.json 中的 `output_contract`/`output_fields`/`outputs` 等字段声明——有什么算什么，第 6 步要镜像进 result.json）。全部产物落 `/app/output`。把事实底稿与文献库放进 `/app/work`，读实际文件，不凭标签猜内容。材料缺什么（如文献库为空、某篇没有摘要文本）记入 uncertainty，不编。

### 2. 独立清点与术语锁定（外部分母）

```
python /skills/weekly-skill/scripts/parse_materials.py --fact-draft work/fact_draft.json --library work/library.json --out work/inventory.json
```

清点底稿锚点、文献条目、元数据缺失、证据文本为空的篇目。若材料本身缺元数据或文本，列入 human_review，不补造。

同时完成**术语锁定**：从底稿与文献库中摘录该领域的规范术语与材料名写法（如"碱式碳酸钴"而非"碳酸钴氢氧化物"），建立本案术语表；`assets/zh_phrasing.json` 没有该学科条目时，按 `_template_新学科` 补充后再写作。

### 3. 第一批落盘：骨架成稿

先写一版**完整但可粗**的 draft.json：背景 2-3 句、按路线分 2-3 组（每组至少 1 篇、转述带逐字 quote、写比较句）、1-2 条空白、全部贡献挂锚点。立即跑第 5 步的校验+组装，让 `/app/output/result.json` 尽早是完整部分结果。

### 4. 第二批增强：深化比较与覆盖

补充漏引的文献、深化组内比较（同一维度上各工作的取舍）、完善空白推导链与贡献-结果对照。每改一版重跑校验，覆盖 result.json。

### 5. 机器校验

```
python /skills/weekly-skill/scripts/check_intro.py --draft work/draft.json --fact-draft work/fact_draft.json \
    --library work/library.json --phrases /skills/weekly-skill/assets/boilerplate_phrases.json \
    --zh-phrasing /skills/weekly-skill/assets/zh_phrasing.json --out work/check_report.json
```

七类校验：转述逐字绑定（位置级）、空话检测、空白推导链、贡献数字锚定、引用覆盖（分母=库内全部文献）、分组质量、学术语域（通用直译腔+领域词表，warning 级）。error 必须修到 0；warning 逐条在报告里说明。

### 6. 组装交付

```
python /skills/weekly-skill/scripts/assemble_intro.py --case /input/case.json --draft work/draft.json \
    --library work/library.json --check work/check_report.json --out /app/output
```

契约字段由脚本**自动镜像**进 result.json（以 case.json 声明的字段为键；未声明时用默认三键：`目标产物`=成稿全文、`事实与来源映射`=转述证据绑定+空白推导+贡献锚点、`版本与边界`=status+human_review+uncertainty）。需要人工覆盖某字段时，写 `work/contract_fill.json`（字段名→内容）并加 `--contract-fill work/contract_fill.json` 重跑。

产出：`introduction.md`（四段成稿+按首现顺序编号的文献表）、`result.json`（case_id、status、契约字段镜像、evidence_map、gap_derivations、contribution_anchors）、`report.md`（转述-证据对照、推导链）。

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

- [ ] 第一批骨架已落盘过完整 result.json（防超时白卷）
- [ ] 每条转述的 quote 逐字来自被引那一篇（check 通过）
- [ ] 背景无空话句（或已带引用/具体对象）
- [ ] 每条空白有 derived_from 链或标 author_judgment
- [ ] 每条贡献挂锚点，数字全部能在锚点事实中找到
- [ ] 库内文献使用与否都有交代（未引用的在报告说明原因）
- [ ] 没有誊写脚本产物；status 诚实

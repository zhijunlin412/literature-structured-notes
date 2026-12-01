# intro-guardian

引言与相关工作写作 Skill：流水线自动生成草稿骨架（候选证据句+贡献槽位），模型只写散文字句；脚本完成逻辑链校验、双语语域与科学用词检查、连贯段落成稿、引用编号、文献表与契约交付。

## 它解决什么问题

基础 Agent 写引言的典型失败：背景"近年来受到广泛关注"空转、句与句之间缺乏内在逻辑、相关工作逐篇拼接、转述与原文不符、空白凭空而来、贡献写出论文里根本没有的数据、性能形容词（优异/excellent）无定量支撑、首创断言无依据、中英文标点与语域混杂。本 Skill 的分工：Agent 只做语义写作（填 draft.json 的散文字段），骨架、校验、成稿、编号、文献表、result.json 全由脚本确定性完成。

## 组成

| 文件 | 作用 |
|---|---|
| `SKILL.md` | 四条硬标准 + 逻辑链要求 + 一条命令工作流 + 异常处理 + 自查清单 |
| `assets/draft_schema.json` | draft.json / fact_draft / library 结构契约（含 move/topic 逻辑字段） |
| `assets/boilerplate_phrases.json` | 空话套话正则清单（中英文） |
| `assets/zh_phrasing.json` | 中文学术语域（直译腔 + 学科术语，电化学为种子示例） |
| `assets/en_phrasing.json` | 英文学术语域（口语/缩写清单） |
| `assets/scientific_wording.json` | 科学用词精确性（性能形容词定量支撑、绝对化断言） |
| `assets/example_draft.json` | 最小格式示例 |
| `assets/sample_intro_feco.json` | 真实演示记录 |
| `scripts/intro_pipeline.py` | 一条命令：材料发现（.bib 自动转换）→ 清点 → 骨架 → 校验 → 组装 |
| `scripts/parse_materials.py` | 独立清点底稿锚点与文献库（外部分母） |
| `scripts/scaffold_draft.py` | 生成草稿骨架：候选证据句（缩写保护切句）+ 贡献槽位 + 逻辑链字段 |
| `scripts/check_intro.py` | 机器校验：逐字绑定/转述数字锚定/空话/推导链（含 basis）/贡献数字锚定/引用功能 role/综合矩阵字段/空白↔贡献链/元数据合理性与时效/覆盖/分组/逻辑链/标点/双语语域/科学用词 |
| `scripts/assemble_intro.py` | 连贯段落成稿（中英标题与文献表格式自动切换）+ references.bib + result.json（契约字段结构化：转述证据绑定/空白推导/贡献锚点对照/综合矩阵/引用元数据逐条可核对）+ 审计报告（转述对照/推导链/贡献锚点/综合矩阵/空白—贡献对照/元数据核对表/效率与核验量化/复现信息） |

## 最小流程

```bash
# 材料放入 work/（fact_draft.json + library.json 或 .bib），然后：
python scripts/intro_pipeline.py --work work --out output --case case.json
# 第一遍：生成 work/draft.skeleton.json；填写散文字段另存为 draft.json
python scripts/intro_pipeline.py --work work --out output --case case.json
# 第二遍：校验 + 组装；error 修到 0 即为终稿
```

## 适用范围与限制

- 适用：论文引言/相关工作/研究现状的起草与核对；中英文（语域、标点、文献表格式按语种自动分流）；顺序编码制引用。
- 语义判断（分组维度、转述措辞、空白表述、学科归类与文献间关系的准确性）由 Agent 完成并留证据；脚本验证"绑没绑对、数字在不在、空话/绝对化/无定量断言有没有、逻辑链通不通"。
- 畸形 draft（非对象元素、结构缺失）报错不崩；纯 Python 标准库，无第三方依赖；Python ≥ 3.8。

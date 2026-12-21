# 案例契约：字段容忍表与 result.json 形状

平台每个案例的 `case.json` 写法可能不同。本文件说明 run_case.py 认得哪些写法、
认不出时怎么办。原则：**认不出的字段进 `unresolved`/`unfilled_fields`，绝不猜值**。

## 1. 顶层字段

| 语义 | 认得的字段名（按优先级） |
|---|---|
| 案例 ID | `case_id` `caseId` `id` `case` `case_name` `name` |
| 语言版本 | `language` `lang` `target_language` `output_language` `language_version` `languages` `locale` |
| 输入图 | `image` `image_path` `input_image` `figure` `figure_path` `source_image` `original_image` `source`；`input_files[].path` 里的 png/jpg；都没有时取输入目录唯一图片 |
| 标签列表 | `labels` `targets` `edits` `annotations` `items` `replacements` `pairs` `label_table` `corrections`；也可嵌在 `input`/`task`/`data`/`spec`/`request` 下一层 |
| 输出契约 | `output_contract` `outputContract` `contract` `outputs_contract` `deliverables` |
| 字体要求 | `font` `font_requirement` `typography` `fonts`（family/size/size_ratio/color 原样透传） |
| 保护区 | `protect_rects` `protected` `protected_regions` `protect` `keep_regions` |

语言值归一：`zh|中文|汉` → zh；`en|英文` → en；`bilingual|双语|中英|zh+en` → bilingual。
task.md 出现「双语/中英」「中文版/改成中文」「英文版/保持英文」时也可推断，推断会写入 warnings。

## 2. 单个标签的字段

| 语义 | 认得的字段名 |
|---|---|
| id | `id` `label_id` `labelId` `name` `key` `tag`（缺省按序号编 L1..Ln） |
| 旧文字 | `old` `original` `old_text` `source_text` `before` `current` `wrong` `incorrect` `typo` |
| 正确文字 | `new` `correct` `new_text` `target_text` `replacement` `after` `fixed` `target` |
| 中文 | `zh` `zh_text` `target_zh` `zh_label` `chinese` `cn` |
| 英文 | `en` `en_text` `target_en` `en_label` `english` |
| 位置框 | `bbox` `box` `rect` `region` `bounds` `frame` `area`，支持 `[x0,y0,x1,y1]`、`[x,y,w,h]`、`{x,y,w,h}`、`{left,top,right,bottom}`、0–1 归一化 `bbox_norm` |
| 对象说明 | `object` `anchor` `description` `location` `where` |

只给了文字位置说明（如「左侧蓝色柱状图下方」）而无像素框时：位置说明进 `object`，
`bbox=null`，渲染阶段报 `labels without bbox` → 用 crop_preview 看图写 overrides.json。

## 3. task.md 兜底

case.json 无标签列表时，从 task.md 的 Markdown 表格提取列
`id/标签`、`原文/旧文字/original/old`、`改为/正确文字/correct/new`、`中文/zh`、`英文/en`。
提取成功会写 warning（需与图核对）；提取不到 → `unresolved: no_labels_found`。

## 4. output_contract 形状

| 形状 | 处理 |
|---|---|
| `{字段: 中文描述}` | 字段名照抄进 result.json；值按名字语义填充（image 类→figure 路径，label_check 类→核对文件，status/notes/language/typography 类推定）；认不得的写 `null` + `unfilled_fields` |
| `{字段: {type, required, value}}`（organizer-local-v1） | `value` 为文件名时自动物化，`required: true` 记入 required_fields；字段名照抄 |
| `{fields: {...}}` / `{properties: {...}}` / `{outputs: {...}}` | 同上 |
| `["image","labels","case_id","status"]` 列表 | 含扩展名的条目按文件物化（`.png→figure` 复制、`.json→labels_check` 复制），其余进字段 |
| `{required: [...]}` / `{required_files: [...]}` | 文件物化到 /app/output，缺件记 `missing_required_paths` |
| 描述里出现文件名（如「edited_figure.png」） | 自动物化别名并登记 |

status 枚举从契约描述中嗅探（success/completed/ok/pass/error/failed），嗅不到用
`success|partial|failed`；内部状态只有 `ok/partial/fail` 三档，与核对结果联动。

## 4b. organizer-local-v1 边车文件（/input 下与 case.json 同目录）

| 文件 | 处理 |
|---|---|
| `capability_scope.json` | 读入 plan；`constraints` 写入 warnings，运行时须逐条遵守 |
| `font_rules.json` | 自动应用：family/字号/最小字号/颜色/双语顺序/行高/对齐；不认识的键记录到 warnings（不静默丢弃） |
| `terms.json` | 解析为词表（dict/list 均可）；标签缺 zh/en 目标时按 old/en 文本匹配回填，只回填词表已有条目，绝不自创 |

## 5. 保底 result.json（契约完全缺失时）

`case_id, status, figure, labels_check, labels[], language_version,
dimensions{text_accuracy,language_version,layout_readability,structure_preserved},
limitations, image_sha256, image_size, passed, render_path`。

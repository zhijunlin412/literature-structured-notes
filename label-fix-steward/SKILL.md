---
name: label-fix-steward
description: 修正科研图上的文字标签（错字、科学符号、单位写法），并按给定中英对照表完成中文/英文/中英双语排版。输入为原图 + 目标标签及其位置 + 已给定的准确替换文字或中英对照 + 目标语言版本 + 输出契约；输出为只改目标标签的更新图片、逐标签核对结果和满足 output_contract 的 result.json。默认走确定性排字管线（真实字体逐字渲染，掩膜外像素零改动），仅在缺字体或复杂背景时调用生图/图像编辑模型做背景恢复。不处理自行翻译术语、非中英语言、重绘图形结构或修改非目标文字。
---

# 科研绘图 G04：文字修正与中英双语排版

改字要同时过四关：**文字逐码位准确、语言版本严格符合、排版清楚可读、非目标图形像素零改动**。
本 Skill 的默认路径用确定性排字引擎完成这四关（文字由真实字体逐字绘制，掩膜外像素由脚本断言为零），
生图/图像编辑模型只在「复杂背景擦字」和「缺字体」两处兜底。

## 四条不可违反的硬规则

1. **文字只能来自输入**。对照表给什么写什么；缺失就标 `missing_language_fields`，绝不自行翻译、绝不删限定语/单位/数值/上下标。
2. **语言版本以 case 字段为准，与提问语种无关**。中文提问也可以只交英文图；双语就两种都出，不多不少。
3. **除目标标签外一个像素都不许动**。所有改动限制在记录的 mask（旧字擦除区 + 新字墨迹区）内。
4. **不伪造**。检查没做就写 `coarse`/uncertain，失败就 `partial`/`fail`，状态与磁盘实际文件一致。

## 最短路径（默认 1 条命令）

```bash
SKILL_DIR=/skills/weekly-skill
[ -d "$SKILL_DIR/scripts" ] || SKILL_DIR="$(cd "$(dirname "$(readlink -f /app/submission/SKILL.md 2>/dev/null || echo /app/submission/SKILL.md)")" && pwd)"
cd "$SKILL_DIR"
python3 scripts/run_case.py --case /input/case.json --task /input/task.md --out /app/output --work /app/work
# python3 不存在时换 python
```

跑之前先把 `/input` 目录读全：`case.json`、`task.md`，以及可能存在的
`capability_scope.json`（能力边界/约束）、`font_rules.json`（字体规则）、`terms.json`（确认词表）。
prepare_case 会自动读取并遵守：`font_rules` 的字体族/字号/颜色自动接管排版参数（不识别的键进
warnings）；`terms.json` 用来回填缺失的中文/英文目标（只回填词表有的，绝不自创）；
`capability_scope` 的 constraints 写入 plan warnings 并须逐条遵守。
**task.md 是标签的真源**：案例的 labels 列表若在 case.json 缺失，prepare_case 会从 task.md 的
Markdown 表格提取；提取不到时由你按 task.md 原文手工补写 overrides.json（见下表）。
`task.md` 要求删除的标注（删除/移除/去掉某处旧字）会被识别为 remove 标签：只擦除、不写字，
labels_check 里记 `removed: true`。

退出码：`0` 全部核对通过；`2` 部分交付（读 `/app/work/run_summary.json` 的 `failures` 逐项修）；
`1` 硬错误（找不到输入图）。**即使失败也会交付一份诚实的 `result.json`**（status=partial/fail）。

产物：`/app/output/figure.png`（或契约指定文件名）、`labels_check.json`、`labels_check.md`、`result.json`。

## 失败时怎么修（按 run_summary.json 的 failures）

| 现象 | 修法 |
|---|---|
| `labels without bbox` | 案例只给了文字位置说明：先 `python3 scripts/crop_preview.py <原图> /app/work/prev --grid 3`（或 `--plan /app/work/case_plan.json`）看图，写 `/app/work/overrides.json`：`{"labels":[{"id":"L1","bbox":[x0,y0,x1,y1]}]}`，重跑时加 `--overrides /app/work/overrides.json`。框要完整包住旧字（含上下标），四周留 2–4 px。 |
| `cannot fit any approved slot` / `do not fit together` | 长标签放不下：已自动扩边 15%/30%/45% 仍不够 → 在 overrides 里给该标签更大的 `slots`（如 `[[x0,y0,x1,y1]]`，指向旁边空白区），或调低 `size_px`/`min_size_px`，或加 `max_lines`。不得删字。 |
| `no selected font covers ... missing U+xxxx` | 字体缺码位：换 `--sample` 重跑 `scripts/find_fonts.py` 确认；缺 CJK 字体而案例要求中文 → 走下面的模型兜底路径。 |
| `old-text collar is not a uniform background` | 旧字下有网格线/渐变：脚本会自动降级 dominant 填充；仍失败则用模型清字（见下），把干净底图作为 `background: {"kind":"patch", ...}` 补片。 |
| `labels missing en/zh` | 双语缺一侧输入：先查 `terms.json` 词表能否回填；仍缺则不猜译，结果保持 `partial` 并在 `limitations` 记录。 |
| 案例要求删除某处旧标注 | 不改写不替换：该标签 action=remove 只擦除；核对中 `removed: true` 即可。 |
| 渲染成功但 `verify` 某项 fail | 只修失败项后从原图重跑（run_case 每次从原图出发，天然幂等）。 |

## 需要模型/视觉参与的三个决策点

1. **无 bbox 的定位**：用 crop_preview 裁块看图，写坐标进 overrides.json（唯一需要逐像素目测的地方）。
2. **复杂背景擦字**（网格线、照片底纹穿过旧字）：调用环境中的生图/图像编辑模型，用
   `references/edit-prompt.md` 的「清字提示」只清除旧字保留背景，存为补片文件；
   在 overrides 里给该标签写 `"background": {"kind": "patch", "path": "patch_L1.png", "context_box": [...]}`，
   脚本会校验补片与上下文漂移。提示词模板随包附带。
3. **缺 CJK 字体且案例要求中文**：先用模型按「清字提示」清底，再按「排字提示」把给定中文逐字排入——
   随后**必须**用 `--figure` 模式复核（见下）。

## 模型改图后的验收（--figure 模式）

```bash
python3 scripts/run_case.py --case /input/case.json --out /app/output --work /app/work \
  --figure /app/work/model_edited.png
```

此时文字级检查降级为 `coarse`（无 OCR，不冒充逐字核验）：结构检查（尺寸、掩膜外像素一致性、SSIM）
仍然全量执行，核对结果会如实标注 `mode=external_figure`。

## 逐标签核对口径（labels_check.json）

- `char_exact`：渲染行与批准文字逐码位一致（渲染引擎断言，非 OCR 猜测）。
- `language_ok`：行语言集合与案例要求一致（zh 须含汉字、en 禁含汉字行混入）。
- `min_font_size` / `inside_slot` / `ink_visible`：可读性底线。
- `structure.outside_changed_pixels == 0`、`size_match`、`ssim`（掩膜外，numpy 可用时）：非目标保真。
- `collisions`：标签墨迹块两两不重叠。

## 排版默认（assets/typography.json 可覆盖）

起始字号 = 旧框高 × 0.62 ÷ 行数；最小字号 = max(9px, 框高×0.30÷行数)；
行距 1.18；双语中文在上英文在下、同字号；居中；数值+单位、化学式、`±`、`°C` 等不可断行；
中文避头尾标点禁则；扩边最多 45% 且只在放不下时；深色背景自动白字。

## 预算纪律（64 次请求 / 900 秒）

默认路径只花几次请求（读输入 + 看裁块 + 审结果）。把预算留给：无 bbox 案例的目测定位、
复杂背景的模型清字、失败后的定向重试。任一时刻濒临超时：先保证 `/app/output/result.json`
与 figure 已落盘（status 诚实），再追求完美。

## 包内分工

| 文件 | 作用 |
|---|---|
| `scripts/run_case.py` | 一条命令编排：prepare → fonts → render → verify → deliver |
| `scripts/prepare_case.py` | case.json/task.md 多方言归一为 case_plan.json |
| `scripts/find_fonts.py` | 扫描系统字体，按码位覆盖选 latin/cjk 真实字体文件 |
| `scripts/relabel.py` | 擦字 + 真实字体排字 + 合成 + 双断言（文字重建、掩膜外零改动） |
| `scripts/verify_labels.py` | 独立回读核验，产出 labels_check.json/.md |
| `scripts/emit_result.py` | 按 output_contract 逐字段镜像 result.json 并物化契约文件名 |
| `scripts/crop_preview.py` | 网格/逐标签裁块，辅助目测定位 |
| `scripts/selftest.py` | 离线端到端自测（合成探针，official=false） |
| `references/` | 契约方言表、模型提示词、排错手册、核对清单 |

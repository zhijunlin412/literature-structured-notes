---
name: series-figure-steward
description: 系列科研图的素材复用与风格统一。读 case.json 与 style 要求，确定性统一系列 SVG 图稿的画法、配色与字体（文本/几何/节点数逐字保留），按 assets_map 以 defs/symbol 复用素材，产出可复用 style_config、asset_map、读回核验报告与镜像 output_contract 的 result.json。生图模型车道仅在环境明确声明工具时启用，否则如实降级。适用于平台测试案例与新增/替换图稿的增量复用。
---

# 系列图素材与风格统一（series-figure-steward）

一切确定性计算由脚本完成；你（模型）只做语义判断：审改 plan 草案、处理脚本报出的 warning、
在有生图工具时写 prompt。**不要手写 JSON 产物，不要凭记忆改图。**

## 0. 最短路径（先按这个走）

```bash
python /skills/weekly-skill/scripts/series.py run        # doctor→inspect→plan→unify→render→verify→assemble 一键到底
python /skills/weekly-skill/scripts/series.py verify     # 看核验结论（errors 必须为 0）
python /skills/weekly-skill/scripts/series.py assemble   # 刷新 /app/output/result.json
```

（若挂载位置不同，先 `ls /skills/weekly-skill/scripts/` 确认；也可用相对路径定位本包后替换前缀。）

- 默认路径 `--input /input --work /app/work --out /app/output`，无需任何参数。
- `run` 结束后 `/app/output` 已有：统一后 SVG、style_config.json、asset_map.json、
  verification.json、consistency_report.md、result.json；有渲染器时还有 PNG 预览。
- 退出码：0 正常；2 输入缺失（先跑前面的步骤）；3 统一失败；4 核验有 error；
  5 result.json 有必填字段填不出（保持 partial 也是合法交付）。
- **保底**：plan 之后 `/app/output/result.json` 已存在（partial）。此后每一步都在改善它，
  任何时刻预算耗尽都不是零交付。剩余请求 <10 时：直接 `verify && assemble` 收尾，不再返工。

## 1. 输入识别（inspect 已自动完成，你只需读结果）

`inspect` 读 `/input/case.json` 与 `/input/task.md`，识别：case_id（多别名）、
output_contract（方言宽容）、style.json（样式要求）、assets_map.json 与素材 SVG、
terms.csv（术语表）、位图输入。产物 `/app/work/inspection.json` 含逐图样式统计与内容指纹。
读一眼 `doctor.json`：渲染器可用性、resources.yaml 里是否有生图工具声明。

## 2. 车道选择（重要）

1. **SVG 确定性编辑是默认且优先的车道。** 凡输入是可解析 SVG，风格统一一律走
   `unify`（只改白名单展示属性：fill/stroke/stroke-width/font-family/font-size）。
   含精确文字、数值、节点数、拓扑的图**绝不**整图交给生图模型重画——篡改风险最高。
2. **生图模型车道**仅当 case 或 environment/resources.yaml 明确声明了可用工具，
   且任务确实需要生成新位图（如纹理底图、纯插画）时启用：按 `resources/PROMPT_LANE.md`
   的模板，把 style_config 的色值/字体/画法**逐字**拼进 prompt（禁模糊风格词），
   同系列只换内容块；调用记录写进 change_log。没有声明工具就不要虚构调用。
3. **术语表车道**（terms.csv 存在时）：先由脚本判定形态——
   含别名/正名列（variant/alias/old→canonical/preferred/new）即"替换型"，
   替换只改 text 文本载荷：最长别名优先、词边界、跨 tspan 匹配、
   保护科学实体（pH 7.4、37 °C、OD450、PBS、n = 3、剂量单位等）不动、不动 id/属性；
   en/zh 双语表是参考词汇**不翻译**；单列是"必须原样出现"的核对清单。
   替换是 case 授权的变更，verify C3 按"文本恰等于源文+授权规则"核对。
4. **位图输入**（PNG/JPG 图稿）：不做伪矢量化，登记在 inspection.json 的
   raster_figures 并在 result.json 如实说明；需要重绘时走车道 2，无工具则如实 partial。
5. PNG 预览只从最终 SVG 栅格化（render 七级降级链：
   cairosvg→svglib→rsvg-convert→inkscape→magick→chromium→pil-basic 纯 PIL 兜底）；
   pil-basic 保几何与拉丁文字（不支持项记 render notes）；全部不可用时在
   limitations 如实声明，**绝不把别的文件改名冒充 PNG**。
6. **深底画布**：style.json 或满幅 rect 给出深背景时，文本/背景对比度 <4.5 的
   标签自动吸附到白/黑（取对比更高者），verify C8 复核。

## 3. 风格权威与复用协议

- `plan` 把 style.json 归一为 `/app/output/style_config.json`（色板角色、字体族、
  字号档位、线宽档位、背景色、对象类型色、显式 color_map）。style.json 里每个键的
  mapped/UNMAPPED 记入 `style_json_coverage`；task.md 文字里明示的色值/字体/背景
  由脚本确定性并入（优先级：style.json 显式 > task.md 明示 > 观测统计）；
  UNMAPPED 键由你审阅后决定是否补进 color_map。**你也要亲自读一遍 task.md**，
  确认没有脚本提取不到的样式要求（如画法、圆角、排版方向），必要时在
  style_config.json 增补 color_map 后重跑 unify→verify。
- **style_config.json 是系列唯一风格权威。** 新增/替换图稿：把新 SVG 放进输入后
  重跑 `inspect→plan→unify→verify→assemble`，同一配置自动继承，不要另立样式。
- 颜色规则：显式 color_map 优先；彩色按 CIE76 ΔE≤12 吸附最近色板色；
  灰阶（低彩度）按亮度吸附灰阶档；`none` 与 `url(#...)` 不动；吸附不了的如实列为 warning。
- 素材复用：按 assets_map 的**显式绑定**以 `<defs><symbol>+<use>` 插入，内部 id 全部
  加 `asset-<名>-` 前缀防碰撞；素材内部样式永不重着色；放置坐标一律钳制在画布内；
  绑定显式给了 placement 坐标按坐标放，否则放右上角缺省位——**不做自动节点相邻放置**
  （无精确坐标依据的相邻放置会压连线与标签，实测扣分）；绑定带 placement_policy:"node"
  时才按 stage/match_keys 定位相邻放置；count 支持 per_node/per_figure 两种作用域；
  未绑定素材列入 unused_assets 如实上报。图上实例数由 verify C5 与映射对账。
- 术语表（terms.csv）：形态判定与替换纪律见 §2 车道 3；核心是不臆断——
  双语表不翻译、清单不改动、替换只按表执行。

## 4. 分步命令与修复对照表

| 步骤 | 命令（前缀=/skills/weekly-skill/scripts） | 产物 |
|---|---|---|
| 环境探测 | `python /skills/weekly-skill/scripts/series.py doctor` | work/doctor.json |
| 侦察 | `python /skills/weekly-skill/scripts/series.py inspect` | work/inspection.json |
| 草案 | `python /skills/weekly-skill/scripts/series.py plan` | out/style_config.json、out/asset_map.json、work/plan.json、保底 result.json |
| 统一 | `python /skills/weekly-skill/scripts/series.py unify` | out/*.svg、work/change_log.json |
| 预览 | `python /skills/weekly-skill/scripts/series.py render` | out/*.png（有渲染器时） |
| 核验 | `python /skills/weekly-skill/scripts/series.py verify` | out/verification.json、out/consistency_report.md |
| 交付 | `python /skills/weekly-skill/scripts/series.py assemble` | out/result.json |

verify 检查项（读回落盘文件，不是内存自证）：C1 合同必填字段可填充；C2 SVG 可解析；
C3 文本/几何/节点数/viewBox 与源图一致（术语替换按授权期望核对）；C4a 字体族全系列
唯一（error）、C4b 颜色在色板域内、C4c 字号在档位内；C5 素材实例计数；C6 PNG 读回
合法；C7 术语车道落实（replace 模式零替换 = error）；C8 文本/背景对比度 ≥4.5；
C9 同类对象跨图同色；C10 声明素材全部用上。

| 信号 | 处置 |
|---|---|
| C3 FAIL | 内容被改动：检查是否误用了生图车道；重跑 unify（确定性路径不应出现），仍 FAIL 则该图如实 partial |
| C4a FAIL | 有元素字体未统一：多是 `<style>` 规则带 !important（change_log 已记录），在 style_config 里确认 font_family 后重跑 unify |
| C4b/C4c WARN | 有颜色/字号吸附不了：审阅 style_config 的 unmapped 键，补 color_map/档位后重跑 unify→verify（≤2 轮） |
| C5 FAIL | 素材计数不符：核对 asset_map 的 target_figure 与 count，修正后重跑 unify→verify |
| C1 FAIL / 退出码 5 | 合同字段填不出：保持 null+unresolved，status=partial 如实交付，不要编造字段值 |
| C7 FAIL | 替换型术语表未生效：确认 terms.csv 表头含 variant/canonical 类列名后重跑 unify→verify |
| C8/C9 WARN | 对比度/同色告警：审阅 style_config 的背景与色板，修正后重跑 unify→verify（≤2 轮） |
| 合同给精确路径 | assemble 已自动物化（如 exports/xx.svg、style_guide.json）；status 词汇按合同 enum 映射，不要手改 |
| 退出码 2 | 前置产物缺失，按上表顺序补跑 |

修复**最多 2 轮**；仍不通过就带 verification.json 的如实记录交付，不要为通过而关掉检查。

## 5. 核验与证据

- consistency_report.md 含"统一前→统一后"的字体族数、填充色数对照（风格漂移证据），
  由实际文件计算，评审可直接读到增益。
- verification.json 的 derived_status 是 result.json status 的唯一来源：
  errors>0 不许写 success；有 unresolved 必填字段自动降 partial。
- result.json 的 artifacts 逐文件带 sha256；素材源文件 sha256 登记在 inspection.json。

## 6. 禁区

1. 不改科学内容：text/tspan 逐字、几何属性、节点数、viewBox、方向、连接关系一律冻结。
2. 不把位图改扩展名冒充矢量/PNG 预览；不虚构生图模型调用、模型名或检查结果。
3. 不创造科学内容，不替案例决定对象含义；对象与素材的对应以 case 给定为准。
4. 不翻译术语表；不凭记忆给新图重派样式（用 style_config 继承）。
5. 交付前必过 verify 且读 result.json 确认 status 与 unresolved 字段如实。

## 7. 包内资源

- `scripts/series.py`（统一 CLI）、`svgkit.py`（SVG 内核）、`contract.py`（合同/style/terms 方言）、`render_png.py`（渲染七级降级链）、`pil_svg.py`（纯 PIL 栅格化兜底）
- `resources/STYLE_RULES.md`（统一规则细节）、`resources/PROMPT_LANE.md`（生图车道模板）
- `resources/example/`（自备合成样例，非官方材料）：`python /skills/weekly-skill/scripts/series.py selftest` 可端到端自检（含篡改拦截演示）

# SUBMISSION.md — series-figure-steward

## 好任务

本 Skill 面向"系列图的素材与风格统一"中的一类硬任务：**以可解析 SVG 为主的系列科研图稿，
在严格保留科学内容的前提下，统一画法、配色与字体，并按显式映射复用给定素材**。

- 适用对象与场景：同一论文/汇报的多张示意图、流程图、机制图；图稿来自不同绘制者或不同
  时期，字体、色值、线宽漂移；新增或替换一张图时要沿用已确认的风格与素材。
- 典型输入：case.json（含 case_id 与 output_contract）、style.json（色板/字体/线宽要求）、
  若干 SVG 图稿，可选 assets_map.json 与素材 SVG、terms.csv 术语表、位图参考。
- 期望产出：统一后的系列 SVG（及有渲染器时的 PNG 预览）、可继续复用的 style_config.json
  与 asset_map.json、读回核验报告、镜像 output_contract 的 result.json。
- 明确不处理：不创造科学内容；不把位图伪矢量化冒充矢量；不翻译双语术语表；
  不在无显式绑定时猜测素材归属；不处理需要人工艺术判断的版面重设计。
- 为什么值得做：风格统一的本质不是"让图变好看"，而是**把风格固化为机器可核对的令牌并
  强制引用**。这件事一旦靠人眼把关，新增图就会漂移；把它做成"配置一次、读回核验、
  篡改必被拦截"的闭环，系列图的一致性才有可复用的工程保障。

## 好作品

入口 `SKILL.md`（最短路径置顶：`run → verify → assemble` 三条命令），脚本分工：

- `scripts/series.py`：统一 CLI（doctor/inspect/plan/unify/render/verify/assemble/run/selftest）。
- `scripts/svgkit.py`：SVG 内核。CSS 级联（属性/inline/`<style>` 规则/继承）解析；
  颜色 sRGB→CIE Lab 后 ΔE76≤12 吸附色板、低彩度按亮度吸附灰阶；字体族统一、字号/线宽
  吸附档位；统一值双写属性与 inline（`!important` 只告警不硬压）；素材以
  `<defs><symbol>+<use>` 插入并做 id 前缀隔离；文本/几何/节点数指纹。
- `scripts/contract.py`：case_id 多别名、output_contract 方言（list/fields/required/
  properties/dict-spec）归一、style.json 方言归一为风格 IR（每个键的 mapped/UNMAPPED
  记入账）；result.json 组装——填不出的必填字段置 null 并列入
  unresolved_required_fields，状态自动降 partial。
- `scripts/render_png.py`：cairosvg→rsvg-convert→inkscape→magick→chromium 降级链，
  无渲染器如实记录，不冒充。
- `resources/STYLE_RULES.md`：统一规则全文（白名单属性、阈值、素材放置）。
- `resources/PROMPT_LANE.md`：生图模型车道的启用前提与 prompt 模板（默认不启用）。
- `resources/example/` + `tests/edge_suite.py`：自备合成样例与 12 项边界套件。

主要判断规则：SVG 确定性编辑优先于生图模型；显式 color_map 优先于吸附；
显式素材绑定优先于推测；状态由核验派生（errors>0 不许 success）。
复用到新案例：新图放入输入后重跑同一流水线，style_config 自动继承，不凭记忆重派。
预算纪律：plan 完成即落盘保底 result.json（partial），此后增量改善；修复 ≤2 轮；
脚本零模型请求，模型只做草案审阅与 warning 处置。

## 好效果

只用自备合成样例验证过（官方测试案例材料未公开下载，我们不声称任何平台分数）：

1. 端到端样例（resources/example，两张字体/色值/线宽互不一致的示意图 + style.json）：
   `run` 一键完成后，fig2 的 Helvetica→Arial、#1f78b5→#1f77b4（ΔE 吸附）、
   字号 12.3/13.8→档位 12/14、线宽 1.6→1.5，文本逐字保留；verify 结论 success，
   result.json 全部必填字段填满。
2. 边界套件 12/12 PASS（tests/edge_suite.py 实跑）：素材插入×2 且 id 前缀隔离与
   C5 计数对账；`<style>` 级联统一；`!important` 告警；灰阶亮度吸附；位图与术语表
   如实登记；三种合同方言填满；缺 case.json 退出码 2；plan 后即存在保底 result.json；
   篡改文本→verify 退出码 4；篡改几何→退出码 4；一键 run 完成。
3. 自检（series.py selftest）：流水线全绿后注入文本篡改，verify 必须拦截——已拦截，
   证明检查不是恒真。

仍会失败或有限制的情况（如实声明）：带组合选择器的复杂 CSS 不参与统一；
生图模型车道未经真实工具验证（本包开发环境无此工具，按 PROMPT_LANE.md 的前提启用）；
素材与文字的自动避让未实现（需 placement 显式坐标）；无渲染器时 PNG 预览缺失
（SVG 仍为有效交付）；位图图稿不做内容级统一。

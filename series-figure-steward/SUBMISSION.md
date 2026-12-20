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
  properties/dict-spec/精确路径型）归一、style.json 方言归一为风格 IR（嵌套与扁平、
  背景色、字号层级、color_map 与对象类型色消歧、每个键的 mapped/UNMAPPED 入账）、
  terms.csv 三形态判定（替换型/双语词汇/核对清单）、status 词汇按合同 enum 映射、
  合同精确路径自动物化；result.json 组装——填不出的必填字段置 null 并列入
  unresolved_required_fields，状态自动降 partial。
- `scripts/render_png.py` + `scripts/pil_svg.py`：cairosvg→svglib→rsvg-convert→
  inkscape→magick→chromium→pil-basic（纯 PIL 子集栅格化）七级降级链；
  pil-basic 保几何与拉丁文字、不支持项记 notes；无渲染器如实记录，不冒充。
- 三个案例车道内置在流水线：术语替换车道（替换型 terms.csv：最长优先、词边界、
  跨 tspan、保护 pH/温度/OD/剂量等科学实体、不动 id；verify C3 按"源文+授权规则"
  期望核对）；深底对比度车道（style.json 或满幅 rect 深背景时文本自动吸附白/黑，
  WCAG 对比度 ≥4.5，verify C8 复核）；素材 stage 感知放置（绑定带 match_keys 时
  按节点位置相邻放置，count 分 per_node/per_figure 作用域）。
- `resources/STYLE_RULES.md`：统一规则全文（白名单属性、阈值、素材放置）。
- `resources/PROMPT_LANE.md`：生图模型车道的启用前提与 prompt 模板（默认不启用）。
- `resources/example/` + `tests/edge_suite.py`：自备合成样例与 17 项边界套件。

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
2. 边界套件 21/21 PASS（tests/edge_suite.py 实跑）：素材插入×2 且 id 前缀隔离与
   C5 计数对账；裸词干目标（target=series_a、asset=sample_tube）插入；`<style>`
   级联统一；`!important` 告警；灰阶亮度吸附；位图与术语表登记；合同方言三种 +
   精确路径物化与 status 枚举映射；缺 case.json 退出码 2；plan 后即存在保底
   result.json；篡改文本/几何→verify 退出码 4；一键 run；术语替换+保护词
   （Leucocyte→leukocyte 且 PBS buffer 不动，跨 tspan 别名按语义层核对）；
   深底 #1E3A5F 文本自动调白（C8 通过）；PIL 兜底渲染产出合法 PNG；同类对象跨图
   同色（C9 通过）；对象类型色应用；style.json 背景色改写+联动白字；task.md
   明示色值/字体确定性并入（优先级 style.json > task.md > 观测统计）。
3. 集成样例（仿 01-03 结构：嵌套 style.json + 2 图 + 素材绑定带 stage/count）：
   端到端 run 通过，素材按节点相邻放置（产物图已目检），类型色落到节点，
   before/after 对照图随 verification.json 一并交付。
4. 自检（series.py selftest）：流水线全绿后注入文本篡改，verify 必须拦截——已拦截，
   证明检查不是恒真。
5. 平台实测：v1（仅基础车道）73.75；v2（+术语/深底/路径物化/PIL 兜底）74.0；
   v3（+裸词干素材绑定修复）78.5；v4（+类型色/背景改写/task.md 提示/节点相邻放置/
   对照图）74.75——节点相邻放置在真实图上压连线被扣分，本版（v5）回退为显式坐标
   优先、缺省右上角（画布内钳制），类型色限定专用键驱动，背景改写限定第一个绘制
   图元，其余 v4 能力保留。

仍会失败或有限制的情况（如实声明）：带组合选择器的复杂 CSS 不参与统一；
生图模型车道未经真实工具验证（本包开发环境无此工具，按 PROMPT_LANE.md 的前提启用）；
素材与文字的自动避让未实现（无坐标信息时退回右上角缺省位）；
pil-basic 兜底渲染不支持渐变（退化为纯色）、旋转文字与 CJK 字体（缺字形时记 notes），
其 PNG 供预览核对用，SVG 始终是权威交付；位图图稿不做内容级统一；
术语替换依赖表头可判定（无法判定形态时按词汇表只登记，不臆改）。

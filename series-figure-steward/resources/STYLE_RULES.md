# STYLE_RULES.md — 统一规则细节（unify 执行的规范）

本文件是 `svgkit.unify` 的规则说明，供审阅 plan 草案时对照。修改 style_config.json
即可调整行为，不需要改代码。

## 1. 白名单属性

只允许改：`fill`、`stroke`、`stroke-width`、`font-family`、`font-size`。
其余一切（几何、文本、结构、id、class、渐变定义、裁切路径、不透明度）不动。

## 2. 颜色

- 优先级：显式 `color_map`（style.json 或你补的）> 色板吸附。
- 彩色吸附：计算 sRGB→CIE Lab，ΔE76 ≤ 12 才吸附到最近色板色；超过阈值的保持原值，
  由 verify C4b 记为 warning（可接受的真实决策点，不要硬拉）。
- 灰阶：Lab 彩度 sqrt(a²+b²) < 12 判定为灰，按亮度差最近吸附 `grays` 档。
- `none`、`transparent`、`url(#...)`（渐变/图案引用）一律不改。
- 素材（asset）内部颜色永不改（data-asset-instance 子树跳过）。

## 3. 字体

- `font-family`：全系列统一为 style_config 的 font_family（含回退栈写法原样写入）。
  粗细（font-weight）、样式（font-style）保留。
- `font-size`：吸附到 style_config 的档位（font_sizes），吸附窗口 = max(0.6px, 15%)，
  避免大改版面。
- 层级关系（标题>标签>刻度）由档位表维持；不要为统一而压平层级。

## 4. 线宽

- `stroke-width` 吸附到 stroke_widths 档位，窗口 = max(0.4px, 20%)。

## 5. CSS 处理

- 统一值同时写入元素属性与 inline style（inline 优先于 `<style>` 规则，保证读回一致）。
- `<style>` 里带 `!important` 的目标属性：不覆盖，记入 change_log 的
  `important_rules_present` 警告，由你决定是否在 style_config 调整目标值。
- 不支持组合选择器（后代/子代/兄弟）——出现时不参与统一，保持原样。

## 6. 内容保留的判定（verify C3）

- 文本：text/tspan 逐字内容的多重集与序列完全相等（defs/symbol 内部不计）。
- 几何：path@d、rect@x/y/width/height/rx、circle@cx/cy/r、ellipse、line、poly 的
  属性哈希序列完全相等。
- 节点数：可见图元（几何元素+text）计数相等（defs 内部与素材实例不计）。
- viewBox/width/height 相等。
- 任一不等 → C3 FAIL，该交付不许标 success。

## 7. 素材放置

- 位置：placement 显式坐标优先；绑定带 stage/match_keys 时按匹配节点右侧相邻放置；
  缺省放 viewBox 右上角（宽 12% 图宽，距边 3%）。
- 多实例：count>1 时横向依次排开（1.2 倍宽度间距）；count 分 per_node（每节点）
  与 per_figure（整图总数）两种作用域，以绑定字段为准。
- 冲突：素材与图上文字重叠目前不做自动避让；如 verify 后目视发现重叠，
  在 asset_map 的 placement 里显式给坐标后重跑 unify。

## 8. 术语替换（terms.csv 为替换型时）

- 规则：别名→正名，按别名长度降序、词边界匹配；只改 text/tspan 文本载荷，
  不动 id/class/data-* 与属性。
- 跨 tspan：按 text 元素的拼接文本匹配；长度不变时按原分段回写，长度变化时
  合并进首段、清空后续段（不改变文档结构）。
- 保护：pH 值、温度（°C/°F）、OD 值、PBS、n = 数、剂量与浓度单位等科学实体
  不被替换；terms.csv 的 protected 列可追加保护词。
- 核验：verify C3 要求"交付文本 = 源文本 + 授权规则"逐字相等；多改少改都是 error。

## 9. 深底画布对比度

- 背景判定：style.json 的 background/canvas.background > 满幅 rect 的 fill > 白。
- 深底（亮度 <140）时：文本填充与背景的 WCAG 对比度 <4.5 的，吸附到白 #ffffff
  或近黑 #111111（取对比更高者）；verify C8 对交付图全量复核。

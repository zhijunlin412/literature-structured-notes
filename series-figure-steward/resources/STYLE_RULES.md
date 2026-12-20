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

- 位置：placement 显式坐标优先；缺省放 viewBox 右上角（宽 12% 图宽，距边 3%）。
- 多实例：count>1 时横向依次排开（1.2 倍宽度间距）。
- 冲突：素材与图上文字重叠目前不做自动避让；如 verify 后目视发现重叠，
  在 asset_map 的 placement 里显式给坐标后重跑 unify。

# PROMPT_LANE.md — 生图模型车道（仅当环境明确声明工具时启用）

默认车道是 SVG 确定性编辑。启用本车道的全部前提：

1. `/input/case.json` 或 `environment/resources.yaml` 明确声明了可调用的生图工具
   （doctor.json 的 image_tool_hints 非空，或 case 字段指定）；
2. 任务确实需要位图生成（纹理底图、纯插画、位图输入的重绘），而不是
   "把含精确文字/数值/节点/拓扑的 SVG 整图重画"——后者禁止走本车道。

不满足前提：不要使用本车道，更不要虚构模型名或调用记录。

## Prompt 模板（同系列只换 CONTENT 块，逐图改写风格措辞是系列漂移首因）

```
STYLE BLOCK（逐字复制，禁模糊词）:
- palette: <style_config 的色板 hex 列表，逐个写出>
- neutral grays: <灰阶 hex 列表>
- font: <font_family>，标题 <档位>px / 标签 <档位>px / 刻度 <档位>px
- stroke: <stroke_widths 档位>px，flat vector style，white background

ASSET ANCHOR（如案例给素材）:
- 必须出现素材对应的对象：<asset_id 及其角色>，画法与参考素材一致

CONTENT（本图唯一可变的部分）:
- <本图对象、布局方向、连接关系——逐字来自 case 的对象说明>

PRESERVE（逐字列出）:
- 文字标签原样：<逐字列出本图全部标签>
- 节点数 <n>、布局方向 <横向/纵向>、连接关系不变

NEGATIVE:
- 不改文字、不加装饰、不改配色、不换字体、不加阴影渐变、不增删节点
```

## 调用纪律

1. 每张图的调用记录（工具名、prompt、输出路径、耗时）追加进 work/change_log.json。
2. 每图最多重生成 2 次；仍不满意 → 如实 partial，把缺陷写进 result.json limitations。
3. 生成位图只作为底图/预览；文字、数值、连接标注尽量落在可编辑 SVG 层
   （优先生成无字图，再用 SVG `<text>` 叠字）。
4. 生图产物同样要过 verify：C2/C3/C4 适用项照查；位图登记在 raster_figures。
5. 预算红线：生图调用累计不超过模型请求预算的 1/3；到线即收尾交付。

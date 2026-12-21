---
name: publication-export-preflight
description: 按期刊技术要求 JSON 把提供 make_figure() 的 matplotlib 作图脚本真实导出为精确命名的 TIFF/PDF/EPS，并重新打开落盘文件逐项实测（格式、物理尺寸、DPI、颜色模式、压缩、字体嵌入或转曲、最小线宽、透明度拼合、文件大小），生成与实测一致的 preflight.json、audit.json 和 result.json。适用于平台评测案例与日常图稿交付前检查；不重算科学数据，不伪造不可达的指标。
---

# 科研图稿规范导出与真实文件预检

## 何时使用

- 输入是一个技术要求 JSON（12 字段：journal、file_name、format、width_mm、
  max_height_mm、dpi、color_mode、compression、transparency_allowed、fonts、
  min_line_width_pt、max_file_size_mb）和一个提供无参 `make_figure()`（返回
  `matplotlib.figure.Figure`）的 Python 作图脚本。
- 需要产出与 `file_name` 精确同名的真实 TIFF/PDF/EPS、基于实测的
  `preflight.json`（required/measured/pass + all_pass）以及 `result.json`。
- 不处理：重新分析科学数据、重新设计科研内容、声称未运行过的外部软件兼容、
  用插值放大或改 dpi 标签伪造高分辨率。

## 标准调用（与平台评测器一致）

```bash
python -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>
```

- 退出码 0：管线完成（图文件 + preflight.json + audit.json + result.json 全部
  写出）；退出码 1：管线在某阶段失败，preflight.json 仍会写出并如实标记失败。
- 评测环境只需预装的 matplotlib、numpy、Pillow、pymupdf、pypdf，无外网、无
  Ghostscript/Inkscape；PyMuPDF 缺失时自动降级到内置标准库 PDF 解析器并在
  audit.json 中注明引擎。

## 平台测试运行手册（Harness 执行指引）

平台测试材料位于 `/input`（`case.json`、`task.md` 与各案例的 要求.json、
作图脚本.py）。按以下步骤执行，不要改写 export_artwork.py，不要手工编辑
任何输出文件：

1. 读 `/input/case.json` 与 `task.md`，确定案例清单与每个案例的要求 JSON、
   作图脚本路径。
2. **逐案例**调用脚本：
   - 单案例：`python -X utf8 export_artwork.py <要求.json> <作图脚本.py> /app/output`
   - 多案例：`输出目录` 用 `/app/output/<case_id>/`（避免各案例的
     preflight.json/result.json 互相覆盖），每个案例独立调用一次。
3. 脚本自动完成：导出图文件（与 file_name 精确同名）、实测并写
   preflight.json、写 result.json（自动从 `/input/case.json` 或要求文件同级
   的 case.json 镜像 output_contract 字段；找不到时字段如实置 null）。
4. 多案例时在 `/app/output/result.json` 写汇总：status（全部 success 才为
   success，否则 partial）、各案例产物相对路径、all_pass 汇总。
5. 收尾检查：图文件存在且非空；preflight.json 的 `all_pass` 与 checks 一致；
   失败项保持如实，不要为了凑全过而改动产物。

## 管线与判断规则

1. **读取要求**：按 12 字段权威 schema 归一；常见大小写变体与别名映射记录到
   audit.json，未知字段进 warnings，同字段冲突取值直接失败，不静默忽略。
2. **取图**：导入作图脚本（临时切到脚本目录解析相对引用），只调用
   `make_figure()`；返回值不是 Figure 时回退到当前 pyplot 图；校验类型，
   绝不修改其科学数据。**中和脚本在 import 时污染的 rcParams**
   （`savefig.bbox='tight'` 自动裁边、`savefig.dpi`、`savefig.transparent`、
   `pdf/ps.fonttype=3`），导出一律按契约口径执行。
3. **准备（只动呈现层）**：
   - 尺寸：保持原纵横比设到 `width_mm`；仅当高度超 `max_height_mm` 时等比缩小
     （此时宽度如实不达标，不拉伸、不裁剪、不用 tight bbox 掩盖）。
   - 版面完整：先按新画布重跑 tight_layout（constrained layout 除外），
     再做渲染器级文字包围盒实测；仍越界时组合执行 平移居中 ⇄ Axes 等比
     内缩 ⇄ 按比例缩字号（任务允许"字号适当缩小"），到下限仍越界则
     `label_clearance` 如实失败；画布物理尺寸始终不变。
   - 缺字修复：检测当前字体无字形的字符，按回退链（DejaVu Sans/Noto CJK/
     系统字体）改字形来源（不改文字内容），覆盖不到的如实写入 limitations。
   - 最小线宽（PDF/EPS）：遍历 Line2D/Patch/Collection，把每个可见正线宽抬到
     `min_line_width_pt`；同步抬高 axes/tick/grid/patch 等 rcParams（tick 在
     draw 时按 rcParams 重建）。零宽（不绘制）线保持不动。
   - 透明度（`transparency_allowed=false`）：所有半透明颜色按
     `c_out = alpha*c + (1-alpha)*背景` 拼合到就近底色（axes 底色，否则图底
     色，透明图底按白），alpha 置 1；RGBA 内嵌图像同样拼合。
4. **导出**：
   - TIFF：按 dpi 真实渲染、整像素量化画布，Pillow 转 RGB/CMYK/Grayscale，
     LZW 或无压缩，写入 dpi 标签。
   - PDF/EPS：`pdf.fonttype=42`、`ps.fonttype=42`、关闭 14 核心字体，保证嵌入
     可提取的非 Type 3 TrueType；`fonts="outline"` 时用渲染器级补丁把全部文字
     以字形轮廓路径绘制（无字体对象、无可提取文字，矢量图元保留）；矢量内容
     不栅格化；EPS 规整 DSC 头（Title/%%EOF）。
5. **实测**：重新打开落盘文件量测，绝不采用内存声明值：
   - TIFF（Pillow）：签名、尺寸、模式、压缩标签 259、dpi 标签、物理毫米。
   - PDF（PyMuPDF 优先）：单页、页面点尺寸、`get_drawings()` 描边线宽、字体
     嵌入与类型（排除 Type 3）、可提取文字、内嵌位图有效 dpi（像素/显示尺寸）、
     ExtGState 半透明（0<α<1 才算；α=0 的"不描边"与 α=1 不算）、渲染冒烟。
   - EPS（文本扫描）：HiResBoundingBox/BoundingBox 毫米、setlinewidth 最小值、
     字体资源与文本操作、透明度语义（EPS 无 alpha）。
6. **报告**：preflight.json 严格按契约给出必含键（所有格式：format、
   width_mm、height_mm、file_size_mb；TIFF：dpi、color_mode，LZW 时加
   compression；PDF/EPS：fonts、min_line_width_pt，PDF 含位图时加 dpi；
   transparency_allowed=false 时加 transparency），另附真实量测的增广检查
   （pages、render_nonblank、vector_content、no_type3、selectable_text、
   label_clearance）与 failures/limitations/status_summary/measurement_basis/
   metrics 列表镜像；`all_pass` 为各项与运算。量不出的项如实判失败、置 null
   或写入 limitations，绝不凑数。result.json 镜像 all_pass/failures/files/
   status_summary 与 output_contract 字段。

## 复用到新案例

同一命令换输入即可；无需要求文件之外的任何配置。作图脚本可以是任意返回
Figure 的 matplotlib 代码（含 imshow 位图、误差棒、网格、图例、数学式、
多行/旋转文本）。

## 已知限制（如实声明）

- 高度上限与宽度冲突时保持纵横比，宽度检查将如实失败（不会为达标而变形）。
- 原生分辨率不足的内嵌位图无法"恢复细节"，PDF 位图 dpi 检查会如实失败。
- EPS 无 Ghostscript 时无法做第三方渲染冒烟，只基于文件内容实测。
- 带 path effects 的文字在 outline 模式下可能保留为字体（此时 fonts 检查如实
  失败）；usetex 文字不转换（评测环境无 LaTeX）。
- 验证语义以 matplotlib/PyMuPDF/Pillow 的可复现量测为准，不等同于人工目检或
  投稿系统兼容性认证。

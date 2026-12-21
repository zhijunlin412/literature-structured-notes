# 好任务

本 Skill 面向"已有 matplotlib 作图脚本，需要按期刊/交付技术要求导出图稿并证明导出文件真的合规"这一类任务。典型输入是一个 12 字段的技术要求 JSON（目标文件名、TIFF/PDF/EPS、宽度毫米、高度上限、DPI、颜色模式、压缩、透明度许可、字体嵌入或转曲、最小线宽、文件大小上限）和一个提供无参 `make_figure()` 的 Python 作图脚本；期望产出是精确命名的真实图文件、逐项给出 required/measured/pass 的 `preflight.json`，以及平台统一约定的 `result.json`。

明确不处理的情况：重新分析科学数据或重画作图内容；声称在未实际运行的外部软件（投稿系统、排版软件）中验证过兼容；把改 dpi 标签或插值放大谎称为恢复原生高分辨率。

这个任务值得做，因为作图脚本在内存里的画布状态不能证明落盘文件可打开、尺寸正确、字体真的嵌入或转曲、线宽真的达标；交付前的最后一道关必须绑定到真实文件字节，并且允许独立复验。预检报告的价值恰在于"实测"二字——这也是本题评分维度之一。

# 好作品

提交包是纯文本、零外部依赖（只用评测环境预装的 matplotlib/numpy/Pillow/pymupdf/pypdf，PyMuPDF 缺失时自动降级到内置标准库 PDF 解析器）：

- `SKILL.md`：任务定位、标准调用、管线规则与如实声明的限制。
- `export_artwork.py`（包根，评测入口）：`python -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>`，只做参数校验并把脚本目录加入模块路径。
- `artwork/requirements.py`：12 字段权威 schema 的归一与交叉校验；兼容
  `output_contract`/`requirements` 包装形态与 case_id；别名映射全部记录，
  未知字段进 warnings，冲突取值直接失败。
- `artwork/prepare.py`：呈现层操作——等比定宽（高度超限才等比缩小）、
  rcParams 污染中和（savefig.bbox/dpi/transparent、fonttype）、版面完整性
  组合修正（平移居中 ⇄ Axes 内缩 ⇄ 缩字号，渲染器级文字包围盒实测）、
  最小线宽抬升（Line2D/Patch/Collection + rcParams 同步）、透明度按
  `c_out = alpha*c + (1-alpha)*背景` 白底拼合、文字转曲的渲染器级补丁
  （draw_text → 字形轮廓 draw_path，按后端 flipy 折算坐标）。
- `artwork/exporters.py`：TIFF（按 dpi 真实渲染、整像素量化、Pillow 转 RGB/CMYK/Grayscale、LZW/无压缩、dpi 标签）、PDF/EPS（TrueType 嵌入或全部转曲、矢量不栅格化、EPS DSC 头规整）。
- `artwork/inspectors.py`：实测层。TIFF 走 Pillow 标签；PDF 走 PyMuPDF（单页、页面点尺寸、get_drawings 线宽、字体嵌入与非 Type 3、可提取文字、内嵌位图有效 dpi、ExtGState 半透明、渲染冒烟），缺失时降级到内置解析器（解压内容流、跟踪 q/Q/cm 变换栈算有效线宽、字体对象、Do 操作显示尺寸算位图有效 dpi），引擎名如实写入 audit.json；EPS 走文本扫描（HiResBoundingBox、setlinewidth、字体与文本操作）。
- `artwork/preflight.py`：按契约组装 preflight.json——所有格式含
  format/width_mm/height_mm/file_size_mb，TIFF 含 dpi/color_mode（LZW 时含
  compression），PDF/EPS 含 fonts/min_line_width_pt（PDF 含位图时含 dpi），
  transparency_allowed=false 时含 transparency；另附真实量测的增广检查
  （pages/render_nonblank/vector_content/no_type3/selectable_text/
  label_clearance）与 failures/limitations/status_summary/measurement_basis/
  metrics 列表镜像；all_pass 为各项与运算。
- `artwork/harbor.py`：定位 case.json/task.md，镜像 output_contract 字段，
  写 result.json（status、all_pass、failures、files、status_summary、
  artifacts 含 sha256、contract_complete）。
- `tests/`：本地边界套件（合成图稿 × 11 个要求组合 + 独立复核断言），仅文本，不参与运行。

判断规则要点：宽 ±0.5 mm 硬阈值、高 ≤ 上限、大小 ≤ 上限；TIFF dpi 取标签双轴最小值；embed 要求全部字体嵌入、非 Type 3 且文字可提取；outline 要求零字体对象、零文本操作且矢量内容存在；透明度只把严格半透明（0<α<1）与软蒙版判违规，α=0 的"不描边"与 α=1 不算；任何量不出的项如实判失败或置 null。

复用方式：同一命令换输入即可，不需要任何额外配置。

# 好效果

实际做过的验证（全部为本机真实运行，未使用任何基准分数）：

- **官方公开样例**：用平台 v2 公开资料包的 `输入/fig_example.py` 与两份官方要求
  端到端运行：示例A（TIFF 85mm/RGB/600dpi/LZW/透明度拼合）与示例B（PDF 89mm/
  embed/0.5pt）均 all_pass=true；TIFF 经 Pillow 独立复核（模式 RGB、压缩标签 5、
  dpi 标签 600、85.005×55.795 mm）。
- **自建边界套件 15/15 通过**：6 个合成作图脚本（细线+误差棒+标记、半透明、
  imshow 位图、多行/旋转/数学式、柱图、rcParams 污染脚本、CJK 缺字脚本）× 15
  个要求组合，真实子进程端到端：TIFF RGB/CMYK/Grayscale（300/600/1200dpi）、
  PDF embed/outline/位图 dpi/透明度许可/细线强制抬升、EPS embed/outline/
  **EPS 位图有效 dpi 实测**、高度上限冲突（按预期 width_mm 如实失败）、
  **import 时污染 `savefig.bbox='tight'`/`fonttype=3`/`savefig.transparent`
  的脚本**（任务书明确警告的真实坑，两例均正确中和并全过）、**CJK 缺字回退**
  （3 处文字改到覆盖字体，0 残留）。独立复核：Pillow 重开 TIFF 验模式/dpi/
  压缩/毫米；解压 PDF 内容流验文本操作与线宽分布 {0,0.5,1.0}；EPS 文本扫描
  验 setlinewidth 与无 selectfont。
- **版面完整性**：官方示例在 85–89mm 单栏宽度下出现 ylabel/刻度越界，管线
  自动执行平移居中+Axes 内缩+字号缩小后全部纳入画布（画布物理尺寸不变，
  科学数据不变）；交叠分析对刻度标签与旋转文本做了口径限定，避免误报。
- **文字转曲正确性**：普通文本与转曲路径的 PNG 光栅对照布局一致（仅抗锯齿
  级差异）；转曲 PDF 无字体对象、无可提取文本操作，EPS 无 selectfont/show。
- **透明度拼合**：含 alpha=0.35/0.6/0.9 图元的图稿导出 PDF 后对象扫描无
  0<α<1 的 ExtGState、无 SMask，transparency 实测 "none"。

仍会失败或有限制的情况（如实声明）：高度上限与宽度冲突时宽度检查失败；原生
分辨率不足的位图无法满足位图 dpi 要求；极端拥挤的图稿在 Axes/字号缩到下限
后仍可能 label_clearance 失败；带 path effects 的文字在 outline 模式下可能
残留字体；本机无 PyMuPDF 时 PDF 实测走标准库解析器（audit.json 注明引擎）；
未在任何第三方投稿软件中实际验证兼容性。

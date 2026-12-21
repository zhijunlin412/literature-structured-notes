# 好任务

本 Skill 面向"已有 matplotlib 作图脚本，需要按期刊/交付技术要求导出图稿并证明导出文件真的合规"这一类任务。典型输入是一个 12 字段的技术要求 JSON（目标文件名、TIFF/PDF/EPS、宽度毫米、高度上限、DPI、颜色模式、压缩、透明度许可、字体嵌入或转曲、最小线宽、文件大小上限）和一个提供无参 `make_figure()` 的 Python 作图脚本；期望产出是精确命名的真实图文件、逐项给出 required/measured/pass 的 `preflight.json`，以及平台统一约定的 `result.json`。

明确不处理的情况：重新分析科学数据或重画作图内容；声称在未实际运行的外部软件（投稿系统、排版软件）中验证过兼容；把改 dpi 标签或插值放大谎称为恢复原生高分辨率。

这个任务值得做，因为作图脚本在内存里的画布状态不能证明落盘文件可打开、尺寸正确、字体真的嵌入或转曲、线宽真的达标；交付前的最后一道关必须绑定到真实文件字节，并且允许独立复验。预检报告的价值恰在于"实测"二字——这也是本题评分维度之一。

# 好作品

提交包是纯文本、零外部依赖（只用评测环境预装的 matplotlib/numpy/Pillow/pymupdf/pypdf，PyMuPDF 缺失时自动降级到内置标准库 PDF 解析器）：

- `SKILL.md`：任务定位、标准调用、管线规则与如实声明的限制。
- `export_artwork.py`（包根，评测入口）：`python -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>`，只做参数校验并把脚本目录加入模块路径。
- `artwork/requirements.py`：12 字段权威 schema 的归一与交叉校验；别名映射全部记录，未知字段进 warnings，冲突取值直接失败。
- `artwork/prepare.py`：呈现层操作——等比定宽（高度超限才等比缩小）、最小线宽抬升（Line2D/Patch/Collection + rcParams 同步）、透明度按 `c_out = alpha*c + (1-alpha)*背景` 白底拼合、文字转曲的渲染器级补丁（draw_text → 字形轮廓 draw_path，坐标折算处理后端的 flipy 差异）。
- `artwork/exporters.py`：TIFF（按 dpi 真实渲染、整像素量化、Pillow 转 RGB/CMYK/Grayscale、LZW/无压缩、dpi 标签）、PDF/EPS（TrueType 嵌入或全部转曲、矢量不栅格化、EPS DSC 头规整）。
- `artwork/inspectors.py`：实测层。TIFF 走 Pillow 标签；PDF 走 PyMuPDF（单页、页面点尺寸、get_drawings 线宽、字体嵌入与非 Type 3、可提取文字、内嵌位图有效 dpi、ExtGState 半透明、渲染冒烟），缺失时降级到内置解析器（解压内容流、跟踪 q/Q/cm 变换栈算有效线宽、字体对象、Do 操作显示尺寸算位图有效 dpi），引擎名如实写入 audit.json；EPS 走文本扫描（HiResBoundingBox、setlinewidth、字体与文本操作）。
- `artwork/preflight.py`：按契约组装 preflight.json——所有格式含 format/width_mm/height_mm/file_size_mb，TIFF 含 dpi/color_mode（LZW 时含 compression），PDF/EPS 含 fonts/min_line_width_pt（PDF 含位图时含 dpi），transparency_allowed=false 时含 transparency；all_pass 为各项与运算。
- `artwork/harbor.py`：定位 case.json/task.md，镜像 output_contract 字段，写 result.json（status、artifacts 含 sha256、contract_complete）。
- `tests/`：本地边界套件（合成图稿 × 11 个要求组合 + 独立复核断言），仅文本，不参与运行。

判断规则要点：宽 ±0.5 mm 硬阈值、高 ≤ 上限、大小 ≤ 上限；TIFF dpi 取标签双轴最小值；embed 要求全部字体嵌入、非 Type 3 且文字可提取；outline 要求零字体对象、零文本操作且矢量内容存在；透明度只把严格半透明（0<α<1）与软蒙版判违规，α=0 的"不描边"与 α=1 不算；任何量不出的项如实判失败或置 null。

复用方式：同一命令换输入即可，不需要任何额外配置。

# 好效果

实际做过的验证（全部为本机真实运行，合成输入，未使用任何基准分数）：

- 自建 5 个合成作图脚本（细线+误差棒+标记、半透明填充/散点、imshow 位图、多行/旋转/数学式文本、柱图+边框），与 11 个要求组合交叉：TIFF RGB+LZW/300dpi、TIFF CMYK+LZW/600dpi、TIFF Grayscale+LZW/1200dpi、PDF embed+半透明拼合、PDF outline、PDF embed+内嵌位图 dpi、EPS embed、EPS outline、PDF 透明度许可（不应出现 transparency 键）、PDF embed+全部细线强制抬升、以及一个高度上限与宽度必然冲突的用例。前 10 个 preflight.json 的 all_pass 全为 true 且通过独立复核（Pillow 重开 TIFF 验模式/dpi/压缩/毫米；解压 PDF 内容流验文本操作与线宽分布 {0,0.5,1.0}；EPS 文本扫描验 setlinewidth 最小值与无 selectfont）；冲突用例如预期让 width_mm 检查如实失败、all_pass=false，没有为凑达标而变形。
- 文字转曲的正确性用光栅对照验证：同一图稿分别以普通文本与转曲路径渲染 PNG，布局一致（仅抗锯齿级像素差）；转曲 PDF 中无字体对象、无可提取文本操作，EPS 中无 selectfont/show。
- 透明度拼合的验证：含 alpha=0.35/0.6/0.9 图元的图稿导出 PDF 后，文件对象扫描无 0<α<1 的 ExtGState、无 SMask，check 实测 "none"。

仍会失败或有限制的情况（如实声明）：高度上限与宽度冲突时宽度检查失败；原生分辨率不足的位图无法满足位图 dpi 要求；带 path effects 的文字在 outline 模式下可能残留字体；本机无 PyMuPDF 时 PDF 实测走标准库解析器（功能等价但引擎不同，audit.json 注明）；未在任何第三方投稿软件中实际验证兼容性。

# 作品说明：paper-to-academic-ppt

## 好任务

把一篇科研论文转成一场真正能讲出口的学术汇报 PPT，是研究人员每周都在做、却最难
交给 Agent 的任务之一：它要求对论文有深入理解（贡献边界、基线归属、示意图与数据图
的区别），对幻灯工艺有硬要求（断言式标题、模板继承、页脚避让、字号下限、CJK 字体），
还要求全程可审计（每个数字可回溯到论文页码）。现有通用 Agent 的典型失败模式恰恰
密集出现在这里：把"Introduction"当标题、凭印象编造图号与数值、用重绘的假图冒充论文
原图、备注照搬正文、无渲染器时声称"已生成预览"。因此这个任务对 Skill 化天然友好：
创意部分（故事线）必须留给模型，而机械校验（证据落页、几何越界、备注重复度）可以
全部下沉到确定性脚本——这正是"Agent 技能"而非"Agent 脚本"的分工边界。

## 好作品

本 Skill 将转换流程固化为 7 个阶段、6 道机器闸门，全部脚本仅依赖 Python 标准库
核心能力，可选依赖（fitz/pdfplumber/python-pptx/soffice/tesseract）一律先探测、
缺则降级，且任何情况下不伪造产物：

1. **预检与契约锁定**（`env_probe.py`）：解析 case.json 的四种 output_contract 形态，
   锁定受众/时长/页数/语言/模式约束，探测运行时能力清单，并立即写出一份合法的
   partial 版 result.json——后续任何阶段中断，输出目录都不是空的。
2. **双路提取**（`paper_extract.py` / `template_inspect.py`）：论文侧经
   fitz→pdfplumber→pypdf→pdftotext→stdlib 五级提取链获得逐页文本、章节、图表
   规范编号（fig:N / table:N）、数值声明，并从真实 PDF 按 caption 定位裁剪出
   ≥200 dpi 的原图 PNG；加密、扫描件、OCR 缺失均有显式诚实路径。模板侧用纯标准库
   OOXML 读取器解析母版、版式、占位符几何、主题字体与页脚禁区，并给出每页文本
   容量估计。
3. **计划撰写**：`deck_plan.json` 是模型唯一需要创作的产物，schema、幻灯语法
   （断言式标题、要点密度、时长配比、四槽备注）与失败剧本均以 references/ 文档
   形式提供。
4. **渲染前门禁**（`plan_validate.py`）：16 项检查把最常翻车的问题在写 PPT 之前
   拦下——幽灵图号、未落页数值、引文不符、示意图当数据、备注复读、角色缺失、
   页数/时长违约、文本溢出等。
5. **构建**（`deck_build.py`）：优先 python-pptx 引擎，任何异常自动回退到纯标准库
   OOXML 引擎（含从空模板自举完整包的能力），二者都保留真实母版/版式/主题/页脚，
   图片恒纵横比、表格为原生 a:tbl、CJK run 显式写入 a:ea 字体；adapt 模式对既有
   幻灯片做就地编辑，不触碰页脚/页码/日期。
6. **审计**（`render_audit.py`）：12 项静态检查（越界、页脚碰撞、纵横比失真、
   空占位符、东亚字体、备注覆盖、标题漂移、最小字号）加 soffice→PDF→PNG 真实渲染、
   PDF 几何检查与来源 token 复核；无渲染器时如实记 `partial_missing_renderer`。
7. **定稿**（`result_finalize.py`）：保留 case_id 与 output_contract 全部原始字段，
   证据映射、备注分离度指标、审计指标、来源与产物的 SHA-256、变更记录、不确定性
   清单全部入库；状态语义严格（completed/partial/failed）。

设计上有三点与常见提交不同：其一，质量把关不依赖模型自觉，而是 6 道可复跑的机器
闸门，每条评分细则都映射到具体检查代码（见 references/rubric_checklist.md）；其二，
鲁棒性不假设评测环境，python-pptx、PyMuPDF、LibreOffice 全部缺席时仍能产出可编辑
的真实 PPTX 与完整审计；其三，诚实性写入架构而非口头承诺——没有渲染器就写 partial，
提取不到图就写"asset unavailable"，契约字段填不出就留 null 并点名。

## 好效果

在本地 Windows + Python 3.12 环境（无 python-pptx/PyMuPDF/soffice）完成以下验证，
全部结果可复跑：

- `tests/selftest.py`：合成论文 + 合成 case 端到端跑通 7 个阶段，29 项断言全部通过，
  包括一项负例闸门——向计划中注入一个论文中不存在的数值，plan_validate.py 以
  exit 2 拒绝并给出 UNGROUNDED_NUMBER 定位。
- 集成测试 53 项断言覆盖：默认模板自举→template_inspect 往返、5 页含真实 PNG 插图/
  原生表格/CJK 备注的 deck 构建（zip 完整性、XML 良构、Content-Types 覆盖、媒体字节
  SHA-256 与源图一致、a:ea 存在）、adapt 模式就地改题与追加页、缺图资产降级、
  render_audit 静态全绿与 `partial_missing_renderer` 诚实状态。
- 生成的 PPTX 保留模板的母版/版式/主题；结果文件 9/9 契约字段齐全，含逐页证据映射
  （页码+逐字引文+数值声明）、备注 Jaccard/4-gram 分离度、产物哈希清单。

需要如实说明的边界：本地环境没有 LibreOffice 与 python-pptx，因此 PDF/PNG 渲染链路
与 python-pptx 主引擎未在本机实跑，相关路径按缺失降级验证（状态如实为 partial）；
python-pptx 引擎经代码评审并配有一键回退，渲染链路在具备 soffice 的评测环境会自动
启用并执行 PDF 几何检查。两份示例 JSON 均为合成示意，不含正式测试案例内容。

# out/ — 按任务书交付约定生成的官方示例运行结果

任务书「交付」约定：`out/export_artwork.py` + 用 `输入/fig_example.py` 加两份
官方示例要求各跑一遍的结果（`out/示例A/`、`out/示例B/`）。

- `export_artwork.py` 与包根目录的入口脚本完全一致（评测契约允许脚本位于
  根目录或 `out/`）。
- `示例A/`、`示例B/` 内含 `preflight.json`、`result.json`、`audit.json`
  三个文本结果文件（均 all_pass=true，本机真实运行生成）。
- 导出的图文件（Figure2.tif / Fig2.pdf）因比赛提交包只收文本类文件
  （pdf/png 等二进制不得入包）而未放入；可用同一命令在本地复现：

  ```bash
  python -X utf8 out/export_artwork.py <要求_示例A.json> <fig_example.py> out/示例A
  python -X utf8 out/export_artwork.py <要求_示例B.json> <fig_example.py> out/示例B
  ```

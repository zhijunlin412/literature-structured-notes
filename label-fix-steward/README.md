# label-fix-steward

科研绘图 G04（文字修正与中英双语排版）参赛 Skill：修正科研位图上的标签错字/符号/单位，
按给定中英对照表完成中文/英文/中英双语排版，非目标图形像素零改动。

## 设计要点

- **确定性排字为主，生图模型为辅**。文字由真实字体文件逐字渲染（Pillow + fontTools），
  渲染后断言「渲染行逐码位重建批准文字」且「授权 mask 外像素零改动」；
  生图/图像编辑模型只在复杂背景擦字（产漂移校验过的补片）与缺 CJK 字体两处兜底。
- **一条命令主路径**：`python3 scripts/run_case.py --case /input/case.json --out /app/output --work /app/work`。
- **契约镜像交付**：`emit_result.py` 按 case.json 的 `output_contract` 逐字段生成 result.json，
  并自动物化契约点名的文件名（如 `edited_figure.png`）。
- **诚实降级**：失败时仍交付合法 result.json（status=partial/fail），限制写入 `limitations`。

## 依赖

Python 3.9+；Pillow、fontTools（运行时按 `environment/resources.yaml` 探测，缺失时走模型兜底路径并记录）。

## 本地自测

```bash
python scripts/selftest.py
```

26 项断言，全部基于本机合成探针（`official=false`），不依赖平台数据、不联网。

## 许可

MIT（见 LICENSE）。排字引擎的早期骨架参考了公开作品 mizu191/scientific-figure-label-fix
（MIT 许可）的设计思路并做了实质改写与扩展。

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""规范导出与文件检查：入口脚本（评测契约入口）。

用法（平台评测器直接调用）：
    python -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>

行为概述：
  1. 读取 12 字段技术要求（允许大小写/常见别名，未知键记入告警不静默丢弃）；
  2. 导入作图脚本，调用其 make_figure() 取得 matplotlib Figure（不改科学数据）；
  3. 按要求导出真实 TIFF/PDF/EPS 文件（精确文件名、物理尺寸、DPI、颜色模式、
     压缩、字体嵌入或转曲、最小线宽、透明度拼合、文件大小上限）；
  4. 重新打开导出的文件，逐项实测并写出 preflight.json（required/measured/pass
     与 all_pass），再按平台统一约定写 result.json，附 audit.json 审计证据。

本文件只负责命令行与装配，全部实现位于 artwork/ 包内。
"""
from __future__ import annotations

import os
import sys

# 评测器以任意工作目录调用本脚本；把脚本所在目录加入模块搜索路径。
_HERE = os.path.dirname(os.path.abspath(__file__))
if os.path.isdir(os.path.join(_HERE, "artwork")):
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
else:
    # 兼容“脚本被单独复制到案例目录运行”的情形：在约定位置寻找 artwork/ 包
    for _cand in (
        os.getcwd(), os.path.join(_HERE, os.pardir),
        "/app/submission", "/app/skills", "/skills", "/input",
    ):
        try:
            if os.path.isdir(os.path.join(_cand, "artwork")) and _cand not in sys.path:
                sys.path.insert(0, _cand)
                break
        except Exception:
            continue


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 3:
        print(
            "usage: python export_artwork.py <要求.json> <作图脚本.py> <输出目录>",
            file=sys.stderr,
        )
        return 2
    req_arg, script_arg, out_arg = argv
    # 容错：前两个参数顺序颠倒时按扩展名互换（.json 为要求，.py 为脚本）
    if req_arg.lower().endswith(".py") and script_arg.lower().endswith(".json"):
        req_arg, script_arg = script_arg, req_arg
    from artwork.pipeline import run_export

    return run_export(req_arg, script_arg, out_arg)


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""技术要求 JSON 的严格读取、别名归一与交叉校验。

只使用标准库。评测契约的 12 个字段为本模块的权威 schema；为稳妥起见接受
常见大小写变体与少量同义键，但每一次映射都记录在 mapping 中，未知键进入
warnings 而不被静默丢弃，同一字段的冲突取值直接报错。
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path


class RequirementError(ValueError):
    """要求文件无效、冲突或包含无法支持的组合。"""


_FORMATS = {"tiff": "TIFF", "tif": "TIFF", "pdf": "PDF", "eps": "EPS", "ps": "EPS"}
_COLOR_MODES = {
    "rgb": "RGB", "rgba": "RGB", "color": "RGB", "colour": "RGB",
    "cmyk": "CMYK",
    "grayscale": "Grayscale", "greyscale": "Grayscale", "gray": "Grayscale",
    "grey": "Grayscale", "mono": "Grayscale", "monochrome": "Grayscale",
    "l": "Grayscale",
}
_COMPRESSION = {"lzw": "LZW", "none": None, "null": None, "raw": None, "": None}
_FONTS = {"embed": "embed", "embedded": "embed", "outline": "outline",
          "curves": "outline", "paths": "outline", "path": "outline"}

# 规范键 -> 接受的别名（全部小写、去下划线比较）
_ALIASES = {
    "journal": {"journal", "journalname", "venue"},
    "file_name": {"filename", "outputfile", "outputfilename", "outputname",
                  "targetfile", "targetname", "outfile"},
    "format": {"fileformat", "outputformat", "exportformat", "fmt"},
    "width_mm": {"figurewidthmm", "width", "sizewidthmm", "widthmm"},
    "max_height_mm": {"maxheightmm", "heightmaxmm", "maxhmm",
                      "heightlimitmm", "maxfigureheightmm"},
    "dpi": {"resolution", "resolutiondpi", "dpi"},
    "color_mode": {"colormode", "colourmode", "colorspace", "colourspace", "mode"},
    "compression": {"compress", "tiffcompression", "compressionmode"},
    "transparency_allowed": {"transparencyallowed", "allowtransparency",
                             "allowalpha", "alphaallowed", "transparency"},
    "fonts": {"fonts", "fontmode", "fonthandling", "fontembedding",
              "fonttreatment", "fontstyle"},
    "min_line_width_pt": {"minlinewidthpt", "linewidthminpt",
                          "minlinewidpt", "minimumlinewidthpt",
                          "minlinewidth", "minstrokewidthpt"},
    "max_file_size_mb": {"maxfilesize", "filesize", "sizelimitmb",
                         "maxsize", "maxfilesize", "sizecapmb", "maxsizemb"},
}

_TRUE_WORDS = {"true", "yes", "1", "y", "on"}
_FALSE_WORDS = {"false", "no", "0", "n", "off"}


def _norm_key(key: str) -> str:
    return re.sub(r"[_\s\-]+", "", str(key).strip().lower())


def _find_alias(raw_key: str):
    """返回规范字段名；raw_key 本身优先，其次按去下划线小写匹配别名表。"""
    key = str(raw_key)
    if key in _ALIASES or key in {
        "journal", "file_name", "format", "width_mm", "max_height_mm", "dpi",
        "color_mode", "compression", "transparency_allowed", "fonts",
        "min_line_width_pt", "max_file_size_mb",
    }:
        return key
    folded = _norm_key(key)
    for canonical, aliases in _ALIASES.items():
        if folded in {_norm_key(a) for a in aliases}:
            return canonical
    return None


def _as_bool(value, field: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        word = value.strip().lower()
        if word in _TRUE_WORDS:
            return True
        if word in _FALSE_WORDS:
            return False
    raise RequirementError(f"{field}: 无法解释为布尔值: {value!r}")


def _as_positive_float(value, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        # 容错：接受带单位的数值字符串（"85 mm" / "0.5 pt" / "600 dpi"）
        number = _UNIT_STRIP(value, field)
    if not math.isfinite(number) or number <= 0:
        raise RequirementError(f"{field}: 必须是正的有限数值: {value!r}")
    return number


_UNIT_FACTORS = {
    "mm": 1.0, "millimeter": 1.0, "millimeters": 1.0, "毫米": 1.0,
    "cm": 10.0, "centimeter": 10.0, "厘米": 10.0,
    "in": 25.4, "inch": 25.4, "inches": 25.4, "英寸": 25.4,
    "pt": 1.0, "point": 1.0, "points": 1.0, "px": 1.0,
    "dpi": 1.0, "mb": 1.0, "mib": 1.0,
}


def _UNIT_STRIP(value, field: str) -> float:
    match = re.match(
        r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*([A-Za-z\u4e00-\u9fff]*)\s*$",
        str(value),
    )
    if not match:
        raise RequirementError(f"{field}: 不是数值: {value!r}") from None
    number = float(match.group(1))
    unit = match.group(2).lower()
    if not unit:
        return number
    # 长度单位只在长度字段换算；其余单位按 1:1 接受
    factor = _UNIT_FACTORS.get(unit)
    if factor is None:
        raise RequirementError(f"{field}: 无法识别的单位: {value!r}") from None
    if field in ("width_mm", "max_height_mm") or "width" in field or "height" in field:
        return number * factor
    return number


def load_requirements(path):
    """读取并归一要求 JSON，返回字段字典（含 _mapping/_warnings）。"""
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise RequirementError(f"要求文件无法读取或不是合法 JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise RequirementError("要求文件顶层必须是 JSON 对象")

    # 包装形态容错：{"case_id": ..., "output_contract": {12 字段}} 或
    # {"case_id": ..., "requirements": {12 字段}} —— 按合同内层取值，保留 case_id
    case_id = raw.get("case_id", raw.get("id"))
    for wrapper in ("output_contract", "requirements"):
        inner = raw.get(wrapper)
        if isinstance(inner, dict) and any(
            _find_alias(k) == "file_name" for k in inner
        ):
            raw = dict(inner)
            break

    values = {}
    mapping = []
    warnings = []
    if case_id is not None:
        values["case_id"] = str(case_id)
    for key, value in raw.items():
        canonical = _find_alias(key)
        if canonical is None:
            warnings.append(f"未知字段被忽略（未静默采纳）: {key!r} = {value!r}")
            continue
        if canonical in values:
            raise RequirementError(
                f"字段 {canonical!r} 出现冲突的重复取值: {values[canonical]!r} vs {value!r}"
            )
        values[canonical] = value
        mapping.append({"source_key": key, "canonical": canonical})

    missing = [
        name for name in (
            "file_name", "format", "width_mm", "max_height_mm", "dpi",
            "transparency_allowed", "max_file_size_mb",
        )
        if name not in values
    ]
    if missing:
        raise RequirementError(f"要求文件缺少必填字段: {', '.join(missing)}")

    req = {
        "journal": str(values.get("journal", "")) or None,
        "file_name": str(values["file_name"]).strip(),
        "format": _parse_format(values["format"]),
        "width_mm": _as_positive_float(values["width_mm"], "width_mm"),
        "max_height_mm": _as_positive_float(values["max_height_mm"], "max_height_mm"),
        "dpi": _parse_dpi(values["dpi"]),
        "color_mode": _parse_color_mode(values.get("color_mode")),
        "compression": _parse_compression(values.get("compression")),
        "transparency_allowed": _as_bool(
            values["transparency_allowed"], "transparency_allowed"
        ),
        "fonts": _parse_fonts(values.get("fonts")),
        "min_line_width_pt": (
            _as_positive_float(values["min_line_width_pt"], "min_line_width_pt")
            if values.get("min_line_width_pt") is not None else None
        ),
        "max_file_size_mb": _as_positive_float(
            values["max_file_size_mb"], "max_file_size_mb"
        ),
        "_mapping": mapping,
        "_warnings": warnings,
        "_raw": raw,
    }
    _cross_check(req)
    return req


def _parse_format(value) -> str:
    key = str(value).strip().lower().lstrip(".")
    if key not in _FORMATS:
        raise RequirementError(f"format 必须是 TIFF/PDF/EPS 之一: {value!r}")
    return _FORMATS[key]


def _parse_dpi(value) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        try:
            number = int(round(_as_positive_float(value, "dpi")))
        except RequirementError:
            raise RequirementError(f"dpi 必须是整数: {value!r}") from None
    if number < 10 or number > 10000:
        raise RequirementError(f"dpi 超出可支持范围 10..10000: {value!r}")
    return number


def _parse_color_mode(value):
    if value is None:
        return None
    key = str(value).strip().lower()
    if key not in _COLOR_MODES:
        raise RequirementError(
            f"color_mode 必须是 RGB/CMYK/Grayscale 之一: {value!r}"
        )
    return _COLOR_MODES[key]


def _parse_compression(value):
    if value is None:
        return None
    key = str(value).strip().lower()
    if key not in _COMPRESSION:
        raise RequirementError(f"compression 只支持 LZW 或 null: {value!r}")
    return _COMPRESSION[key]


def _parse_fonts(value):
    if value is None:
        return None
    key = str(value).strip().lower()
    if key not in _FONTS:
        raise RequirementError(f"fonts 只支持 embed/outline/null: {value!r}")
    return _FONTS[key]


def _cross_check(req) -> None:
    name = req["file_name"]
    # 允许良性相对子路径（figs/Fig2.pdf），拒绝绝对路径与 .. 逃逸
    pure = Path(name)
    unsafe = (
        not name or name in (".", "..") or pure.is_absolute()
        or ".." in pure.parts or "\x00" in name or name.startswith("~")
    )
    if unsafe:
        raise RequirementError(f"file_name 必须是不含路径逃逸的安全文件名: {name!r}")
    ext = Path(name).suffix.lower()
    expected = {"TIFF": {".tif", ".tiff"}, "PDF": {".pdf"}, "EPS": {".eps"}}[req["format"]]
    if ext and ext not in expected:
        req["_warnings"].append(
            f"file_name 扩展名 {ext} 与 format={req['format']} 不一致；"
            "以 format 字段为准导出实际字节。"
        )
    if req["format"] == "TIFF":
        if req["fonts"] is not None:
            req["_warnings"].append("fonts 仅对 PDF/EPS 生效，TIFF 已忽略")
            req["fonts"] = None
        if req["min_line_width_pt"] is not None:
            req["_warnings"].append("min_line_width_pt 仅对 PDF/EPS 生效，TIFF 已忽略")
            req["min_line_width_pt"] = None
    else:
        if req["compression"] is not None:
            req["_warnings"].append("compression 仅对 TIFF 生效，矢量格式已忽略")
        if req["color_mode"] is not None:
            req["_warnings"].append("color_mode 仅对 TIFF 生效，矢量格式已忽略")
        if req["fonts"] is None:
            req["fonts"] = "embed"
    if req["dpi"] < 300 or req["dpi"] > 1200:
        req["_warnings"].append(
            f"dpi={req['dpi']} 超出契约示例范围 300–1200，仍按给定值真实渲染"
        )

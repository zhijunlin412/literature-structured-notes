# -*- coding: utf-8 -*-
"""chart_select.py — 图型选择决策：数据类型 × 分析目的 → 推荐/备选/不推荐。

输入变量角色（连续/分类/时间/有序）、分析目的与样本特征，输出结构化建议：
- recommended: 推荐图型及理由；
- alternatives: 可接受备选及适用条件；
- rejected: 明确不推荐的图型及原因（对应"把无序比较画成饼图"等典型失败）；
- warnings: 类别过多、样本过少、量纲差异等需要编码层面处理的情形。

规则依据图形感知研究的保守共识：位置/长度编码优于角度/面积；
分布展示优先于仅汇总数；时间/有序 x 用线不用并列柱。
"""
from datetime import datetime

_DT_FMTS = ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
            "%d/%m/%Y", "%m/%d/%Y", "%Y%m%d")


def looks_datetime(values, max_probe=50):
    """抽样判断一列文本值是否像日期时间。"""
    probe = [v for v in values if v][:max_probe]
    if len(probe) < 3:
        return False
    hit = 0
    for v in probe:
        for f in _DT_FMTS:
            try:
                datetime.strptime(str(v).strip(), f)
                hit += 1
                break
            except ValueError:
                pass
    return hit / len(probe) >= 0.8


def infer_purpose(x_type, y_type, has_group):
    """plan 未给 purpose 时按变量类型推断分析目的。"""
    if x_type == "none" and y_type == "continuous":
        return "distribution"
    if x_type in ("time", "ordered") and y_type == "continuous":
        return "trend"
    if x_type == "continuous" and y_type == "continuous":
        return "correlation"
    if x_type == "categorical" and y_type == "continuous":
        return "compare"
    if x_type == "categorical" and y_type in ("count", "proportion"):
        return "composition"
    return "compare"


def select_chart(purpose, n_groups=0, n_points=0, y_type="continuous",
                 x_type="categorical", per_group_n=None):
    """返回 {"recommended": {...}, "alternatives": [...], "rejected": [...],
    "warnings": [...]}。per_group_n: 各组样本量列表（可选）。"""
    rec, alts, rej, warn = None, [], [], []
    per_group_n = per_group_n or []

    if purpose == "compare":
        if n_groups < 2:
            warn.append("比较目的需要 ≥2 个组，当前组数=%d；退化为分布图" % n_groups)
            rec = {"chart": "histogram",
                   "reason": "仅 1 组时无比较对象，直方图展示该连续变量的分布"}
        else:
            rec = {"chart": "boxplot",
                   "reason": ("箱线图+原始散点同时展示中位数、离散度、异常值与每组样本量，"
                              "避免仅用均值±误差棒掩盖分布形态（双雄/偏态时均值概括会误导）")}
            alts.append({"chart": "bar",
                         "reason": ("当读者只关心均值及其不确定性（SE/95%CI）时可用均值柱+误差棒；"
                                    "必须同时给出每组 n 并说明误差线含义")})
            if per_group_n and min(per_group_n) < 5:
                warn.append("最小组 n=%d<5，均值/误差棒不稳定，箱线图也难估计四分位，"
                            "图上必须标注每组 n" % min(per_group_n))
        rej.append({"chart": "pie",
                    "reason": "无序分组的连续量比较用饼图会以角度/面积夸大差异，且无法表达不确定性"})
        rej.append({"chart": "stacked_bar",
                    "reason": "堆叠柱中非基线分段没有公共基线，组间比较不可靠"})
        if n_groups > 12:
            warn.append("类别数 %d>12，单图难以分辨，建议按语义合并或分面；"
                        "颜色已不足区分，需借助填充图案/标签" % n_groups)

    elif purpose == "distribution":
        rec = {"chart": "histogram",
               "reason": "直方图是连续变量分布的标准编码：区间位置+长度，面积与计数成比例"}
        alts.append({"chart": "boxplot",
                     "reason": "样本量大或需并排比较多组分布时，箱线图更紧凑"})
        rej.append({"chart": "pie", "reason": "饼图表达构成比，不适合展示连续变量的分布形态"})
        if n_points and n_points < 20:
            warn.append("n=%d<20，直方图分箱极不稳定，建议改用带抖动的散点/箱线" % n_points)

    elif purpose == "correlation":
        rec = {"chart": "scatter",
               "reason": "两连续变量的关系用位置编码的散点最直接，可叠加最小二乘回归线与 r"}
        alts.append({"chart": "scatter_hexbin",
                     "reason": "n 很大时过绘制严重，可用透明度或分箱密度；当前实现用 alpha 兜底"})
        rej.append({"chart": "dual_axis_line",
                    "reason": "双 y 轴折线暗示并不存在的时序/因果对齐，且两轴比例可任意操纵视觉相关"})
        rej.append({"chart": "line",
                    "reason": "x 无序时点间连线会伪造趋势"})
        if n_points and n_points > 5000:
            warn.append("n=%d 点过多，散点启用透明度 alpha=0.3 并叠加回归线" % n_points)

    elif purpose == "trend":
        rec = {"chart": "line",
               "reason": "时间/有序 x 的连续测量用折线+点表达趋势，x 轴保持真实间隔"}
        alts.append({"chart": "scatter",
                     "reason": "测量点稀疏或不规则时只画散点，避免连线暗示未测量的中间值"})
        rej.append({"chart": "bar",
                    "reason": "并列柱把时间/有序轴当无序类别，切断趋势的连续感知"})

    elif purpose == "composition":
        rec = {"chart": "stacked_bar",
               "reason": "构成比用堆叠条（长度编码），各部分与总量同时可见"}
        if n_groups and n_groups <= 5:
            alts.append({"chart": "pie",
                         "reason": "类别 ≤5 且无需精确比较时饼图可接受；超过则用堆叠条"})
        else:
            rej.append({"chart": "pie",
                        "reason": "类别 %d 个，角度编码过多切片不可读且无法精确比较" % n_groups})
    else:
        rec = {"chart": "scatter", "reason": "未知目的，默认散点并提示人工确认"}
        warn.append("purpose=%r 未识别，请人工确认图型" % purpose)

    return {"purpose": purpose, "recommended": rec, "alternatives": alts,
            "rejected": rej, "warnings": warn}


def decide(purpose, chart_req, x_type, y_type, n_groups, n_points, per_group_n):
    """主入口：返回 {final_chart, selection, overridden}。

    chart_req != "auto" 时校验用户指定图型是否与数据结构冲突：
    冲突 → 仍执行（尊重用户）但在 warnings 中写明风险。
    """
    sel = select_chart(purpose, n_groups=n_groups, n_points=n_points,
                       y_type=y_type, x_type=x_type, per_group_n=per_group_n)
    final = sel["recommended"]["chart"]
    overridden = False
    if chart_req and chart_req != "auto":
        ok_set = {sel["recommended"]["chart"]} | {a["chart"] for a in sel["alternatives"]}
        if chart_req not in ok_set:
            sel["warnings"].append(
                "用户指定图型 %r 不在推荐/备选集合内，仍按要求绘制；"
                "请确认其编码与数据结构匹配" % chart_req)
        final = chart_req
        overridden = True
    return {"final_chart": final, "selection": sel, "overridden": overridden}

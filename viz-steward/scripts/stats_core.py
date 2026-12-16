#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stats_core.py — 纯标准库统计内核（无 numpy/scipy 依赖）。

分布函数：正则化不完全 beta/gamma（Numerical Recipes）→ t/F/χ² CDF；
正态分布用 statistics.NormalDist（Python 3.8+ 标准库，高精度实现）。
Shapiro–Wilk：逐行移植 R 的 swilk.c（AS 181 + AS R94, Royston 1995），
与 R/scipy 的 shapiro.test 输出一致（含 n==3 精确 p 值与 ifault 语义）。

所有检验返回 dict，含 stat/df/p 与计算口径说明；不做任何数据修改。
"""
import math
from statistics import NormalDist

_NORM = NormalDist()

MAXIT = 300
EPS = 3.0e-14
FPMIN = 1.0e-300


# ---------------------------------------------------------------- 分布函数

def _betacf(a, b, x):
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    if abs(d) < FPMIN:
        d = FPMIN
    d = 1.0 / d
    h = d
    for m in range(1, MAXIT + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN:
            d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < EPS:
            break
    return h


def betai(a, b, x):
    """正则化不完全 beta I_x(a,b)。"""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                  + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def gammainc_p(a, x):
    """正则化下不完全 gamma P(a,x)（NR gammp）。"""
    if x <= 0.0:
        return 0.0
    if x < a + 1.0:
        ap, s, delta = a, 1.0 / a, 1.0 / a
        for _ in range(MAXIT):
            ap += 1.0
            delta *= x / ap
            s += delta
            if abs(delta) < abs(s) * EPS:
                break
        return s * math.exp(-x + a * math.log(x) - math.lgamma(a))
    b, c, d = x + 1.0 - a, 1.0 / FPMIN, 1.0 / (x + 1.0 - a)
    h = d
    for i in range(1, MAXIT + 1):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < FPMIN:
            d = FPMIN
        c = b + an / c
        if abs(c) < FPMIN:
            c = FPMIN
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < EPS:
            break
    return 1.0 - math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def norm_cdf(x):
    return _NORM.cdf(x)


def norm_ppf(p):
    return _NORM.inv_cdf(p)


def t_cdf(t, df):
    """学生 t 分布 CDF。"""
    if df <= 0:
        return float("nan")
    x = df / (df + t * t)
    ib = betai(df / 2.0, 0.5, x)
    return 1.0 - 0.5 * ib if t >= 0 else 0.5 * ib


def t_sf(t, df):
    """右尾概率；用不完全 beta 的互补形式，极端 t 下不损失小 p 精度。"""
    if df <= 0:
        return float("nan")
    x = df / (df + t * t)
    ib = betai(df / 2.0, 0.5, x)
    return 0.5 * ib if t >= 0 else 1.0 - 0.5 * ib


def t_ppf(p, df):
    """二分法求 t 分位数（稳健优先，精度 1e-12）。"""
    if p <= 0.0:
        return -float("inf")
    if p >= 1.0:
        return float("inf")
    if p == 0.5:
        return 0.0
    lo, hi = -1.0, 1.0
    while t_cdf(lo, df) > p:
        lo *= 2.0
    while t_cdf(hi, df) < p:
        hi *= 2.0
    for _ in range(200):
        mid = (lo + hi) / 2.0
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
        if hi - lo < 1e-12 * max(1.0, abs(mid)):
            break
    return (lo + hi) / 2.0


def f_cdf(f, d1, d2):
    if f <= 0:
        return 0.0
    return betai(d1 / 2.0, d2 / 2.0, d1 * f / (d1 * f + d2))


def f_sf(f, d1, d2):
    """右尾概率；用互补形式直接计算，极端 F 下不损失小 p 精度。"""
    if f <= 0:
        return 1.0
    return betai(d2 / 2.0, d1 / 2.0, d2 / (d2 + d1 * f))


def chi2_cdf(x, k):
    return gammainc_p(k / 2.0, x / 2.0)


def chi2_sf(x, k):
    return 1.0 - chi2_cdf(x, k)


# ---------------------------------------------------------------- 基础量

def mean(xs):
    return math.fsum(xs) / len(xs)


def variance(xs, ddof=1):
    n = len(xs)
    if n <= ddof:
        return float("nan")
    m = mean(xs)
    return math.fsum((x - m) ** 2 for x in xs) / (n - ddof)


def quantile_type7(xs, p):
    """R/NumPy 默认的第 7 类分位数。"""
    xs = sorted(xs)
    n = len(xs)
    if n == 1:
        return xs[0]
    h = (n - 1) * p
    lo = int(math.floor(h))
    frac = h - lo
    if lo + 1 < n:
        return xs[lo] + frac * (xs[lo + 1] - xs[lo])
    return xs[lo]


def ranks(values):
    """平均秩（1 起），返回 (ranks, tie_groups_sizes)。"""
    order = sorted(range(len(values)), key=lambda i: values[i])
    r = [0.0] * len(values)
    ties = []
    i = 0
    n = len(values)
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + 1 + j + 1) / 2.0
        for k in range(i, j + 1):
            r[order[k]] = avg
        if j > i:
            ties.append(j - i + 1)
        i = j + 1
    return r, ties


# ---------------------------------------------------------------- Shapiro–Wilk
# 逐行移植 R src/library/stats/src/swilk.c（AS 181 + AS R94, Royston 1995）

_SW_G = [-2.273, .459]
_SW_C1 = [0., .221157, -.147981, -2.07119, 4.434685, -2.706056]
_SW_C2 = [0., .042981, -.293762, -1.752461, 5.682633, -3.582633]
_SW_C3 = [.544, -.39978, .025054, -6.714e-4]
_SW_C4 = [1.3822, -.77857, .062767, -.0020322]
_SW_C5 = [-1.5861, -.31082, -.083751, .0038915]
_SW_C6 = [-.4803, -.082676, .0030302]


def _poly(cc, x):
    ret = cc[0]
    if len(cc) > 1:
        p = x * cc[-1]
        for j in range(len(cc) - 2, 0, -1):
            p = (p + cc[j]) * x
        ret += p
    return ret


def shapiro_wilk(x):
    """返回 (W, p, ifault)。x 任意顺序，内部排序。ifault: 0 正常, 1 n<3, 2 n>5000,
    6 全等值（零极差）。p 在 n==3 时为精确值，否则 Royston 近似。"""
    x = sorted(float(v) for v in x)
    n = len(x)
    small = 1e-19
    if n < 3:
        return float("nan"), 1.0, 1
    nn2 = n // 2
    a = [0.0] * (nn2 + 1)  # 1-based
    an = float(n)
    if n == 3:
        a[1] = 0.70710678
    else:
        an25 = an + .25
        summ2 = 0.0
        for i in range(1, nn2 + 1):
            a[i] = norm_ppf((i - 0.375) / an25)
            summ2 += a[i] * a[i]
        summ2 *= 2.0
        ssumm2 = math.sqrt(summ2)
        rsn = 1.0 / math.sqrt(an)
        a1 = _poly(_SW_C1, rsn) - a[1] / ssumm2
        if n > 5:
            i1 = 3
            a2 = -a[2] / ssumm2 + _poly(_SW_C2, rsn)
            fac = math.sqrt((summ2 - 2.0 * a[1] * a[1] - 2.0 * a[2] * a[2])
                            / (1.0 - 2.0 * a1 * a1 - 2.0 * a2 * a2))
            a[2] = a2
        else:
            i1 = 2
            fac = math.sqrt((summ2 - 2.0 * a[1] * a[1]) / (1.0 - 2.0 * a1 * a1))
        a[1] = a1
        for i in range(i1, nn2 + 1):
            a[i] /= -fac
    rng = x[n - 1] - x[0]
    if rng < small:
        return float("nan"), 1.0, 6
    ifault = 0
    xx = x[0] / rng
    sx = xx
    sa = -a[1]
    j = n - 1
    for i in range(1, n):
        xi = x[i] / rng
        if xx - xi > small:
            ifault = 7  # 排序数值噪声，不影响结果（与 R 一致）
        sx += xi
        j -= 1
        ii = i + 1  # C 代码在比较前 i++，此处 ii 为 1-based 位置
        jj = j + 1
        if ii != jj:
            sa += (1.0 if ii > jj else -1.0) * a[min(ii, jj)]
        xx = xi
    if n > 5000:
        ifault = 2
    sa /= n
    sx /= n
    ssa = ssx = sax = 0.0
    for i in range(n):
        j = n - 1 - i
        if i != j:
            asa = (1.0 if i > j else -1.0) * a[1 + min(i, j)] - sa
        else:
            asa = -sa
        xsx = x[i] / rng - sx
        ssa += asa * asa
        ssx += xsx * xsx
        sax += asa * xsx
    ssassx = math.sqrt(ssa * ssx)
    w1 = (ssassx - sax) * (ssassx + sax) / (ssa * ssx)
    w = 1.0 - w1
    if n == 3:
        pi6, stqr = 1.90985931710274, 1.04719755119660
        pw = pi6 * (math.asin(math.sqrt(max(0.0, min(1.0, w)))) - stqr)
        return w, max(0.0, pw), ifault
    y = math.log(w1)
    xx = math.log(an)
    if n <= 11:
        gamma = _poly(_SW_G, an)
        if y >= gamma:
            return w, 1e-99, ifault
        y = -math.log(gamma - y)
        m = _poly(_SW_C3, an)
        s = math.exp(_poly(_SW_C4, an))
    else:
        m = _poly(_SW_C5, xx)
        s = math.exp(_poly(_SW_C6, xx))
    pw = 1.0 - norm_cdf((y - m) / s)
    return w, pw, ifault


# ---------------------------------------------------------------- 描述统计

def describe(xs, alpha=0.05):
    """xs: 有效数值列表（缺失已剔除）。返回描述统计 dict。"""
    n = len(xs)
    out = {"n": n, "n_missing_excluded": None}
    if n == 0:
        out["status"] = "no_data"
        return out
    m = mean(xs)
    out.update(n=n, mean=m, min=min(xs), max=max(xs),
               median=quantile_type7(xs, 0.5),
               q1=quantile_type7(xs, 0.25),
               q3=quantile_type7(xs, 0.75))
    out["iqr"] = out["q3"] - out["q1"]
    out["range"] = out["max"] - out["min"]
    if n >= 2:
        v = variance(xs)
        sd = math.sqrt(v)
        out.update(sd=sd, se=sd / math.sqrt(n), variance=v,
                   cv=(sd / m if m != 0 else None))
        tcrit = t_ppf(1.0 - alpha / 2.0, n - 1)
        out["mean_ci"] = [m - tcrit * out["se"], m + tcrit * out["se"]]
        out["mean_ci_level"] = 1.0 - alpha
    if n >= 3:
        m2 = math.fsum((x - m) ** 2 for x in xs) / n
        m3 = math.fsum((x - m) ** 3 for x in xs) / n
        g1 = m3 / (m2 ** 1.5) if m2 > 0 else 0.0
        out["skewness"] = (math.sqrt(n * (n - 1)) / (n - 2)) * g1  # 调整 Fisher-Pearson G1
        out["skewness_se"] = math.sqrt(6.0 * n * (n - 1) / ((n - 2) * (n + 1) * (n + 3))) if n > 2 else None
    if n >= 4:
        m2 = math.fsum((x - m) ** 2 for x in xs) / n
        m4 = math.fsum((x - m) ** 4 for x in xs) / n
        g2 = m4 / (m2 * m2) - 3.0 if m2 > 0 else 0.0
        out["kurtosis_excess"] = ((n + 1) * g2 + 6.0) * (n - 1) / ((n - 2) * (n - 3)) if n > 3 else None
        out["kurtosis_se"] = math.sqrt(24.0 * n * (n - 1) ** 2 /
                                       ((n - 3) * (n - 2) * (n + 3) * (n + 5))) if n > 3 else None
    if 3 <= n <= 5000:
        w, p, ifault = shapiro_wilk(xs)
        out["shapiro"] = {"W": w, "p": p, "ifault": ifault,
                          "method": "Shapiro-Wilk (AS R94, 与 R shapiro.test 同算法)"}
    else:
        out["shapiro"] = None
    out["status"] = "ok"
    return out


# ---------------------------------------------------------------- 假设检验

def levene_test(groups, center="median"):
    """Brown–Forsythe（中位数中心化）方差齐性检验。groups: list of lists。"""
    k = len(groups)
    zs = []
    for g in groups:
        if len(g) < 2:
            return {"status": "skipped", "reason": "存在 n<2 的组，无法计算 Levene"}
        c = quantile_type7(g, 0.5)
        zs.append([abs(v - c) for v in g])
    res = _anova_sums(zs)
    F = res["F"]
    df1, df2 = res["df_between"], res["df_within"]
    return {"status": "ok", "statistic": F, "df": [df1, df2], "p": f_sf(F, df1, df2),
            "method": "Levene (Brown-Forsythe, 中位数中心化)"}


def welch_ttest(a, b, alpha=0.05):
    n1, n2 = len(a), len(b)
    if n1 < 2 or n2 < 2:
        return {"status": "invalid",
                "reason": f"组内 n（{n1}, {n2}）< 2，t 检验无定义"}
    m1, m2 = mean(a), mean(b)
    v1, v2 = variance(a), variance(b)
    q1, q2 = v1 / n1, v2 / n2
    se = math.sqrt(q1 + q2)
    if se == 0:
        return {"status": "invalid", "reason": "两组组内方差均为零，t 统计量无定义"}
    t = (m1 - m2) / se
    df = (q1 + q2) ** 2 / (q1 * q1 / (n1 - 1) + q2 * q2 / (n2 - 1))
    p = 2.0 * t_sf(abs(t), df)
    tcrit = t_ppf(1.0 - alpha / 2.0, df)
    diff = m1 - m2
    return {"status": "ok", "method": "Welch 双样本 t 检验", "statistic": t,
            "df": df, "p": p, "diff": diff, "diff_se": se,
            "diff_ci": [diff - tcrit * se, diff + tcrit * se], "ci_level": 1.0 - alpha}


def student_ttest(a, b, alpha=0.05):
    n1, n2 = len(a), len(b)
    if n1 < 2 or n2 < 2:
        return {"status": "invalid",
                "reason": f"组内 n（{n1}, {n2}）< 2，t 检验无定义"}
    m1, m2 = mean(a), mean(b)
    v1, v2 = variance(a), variance(b)
    df = n1 + n2 - 2
    sp2 = ((n1 - 1) * v1 + (n2 - 1) * v2) / df
    if sp2 == 0:
        return {"status": "invalid", "reason": "合并方差为零，t 统计量无定义"}
    se = math.sqrt(sp2 * (1.0 / n1 + 1.0 / n2))
    t = (m1 - m2) / se
    p = 2.0 * t_sf(abs(t), df)
    tcrit = t_ppf(1.0 - alpha / 2.0, df)
    diff = m1 - m2
    return {"status": "ok", "method": "Student 双样本 t 检验", "statistic": t,
            "df": df, "p": p, "diff": diff, "diff_se": se,
            "diff_ci": [diff - tcrit * se, diff + tcrit * se], "ci_level": 1.0 - alpha}


def mann_whitney(a, b, alpha=0.05):
    if len(a) < 2 or len(b) < 2:
        return {"status": "invalid",
                "reason": f"组内 n（{len(a)}, {len(b)}）< 2，U 检验不稳定"}
    """Wilcoxon 秩和（Mann–Whitney U），正态近似 + 连续性校正 + 结校正。"""
    n1, n2 = len(a), len(b)
    combined = list(a) + list(b)
    r, ties = ranks(combined)
    R1 = math.fsum(r[:n1])
    U1 = R1 - n1 * (n1 + 1) / 2.0
    N = n1 + n2
    mu = n1 * n2 / 2.0
    tie_term = sum(t ** 3 - t for t in ties)
    var = n1 * n2 / 12.0 * ((N + 1) - tie_term / (N * (N - 1)))
    if var <= 0:
        return {"status": "invalid", "reason": "全部取值并列，秩方差为零"}
    cc = 0.5 if U1 > mu else (-0.5 if U1 < mu else 0.0)
    z = (U1 - mu - cc) / math.sqrt(var)
    p = 2.0 * (1.0 - norm_cdf(abs(z)))
    rbc = 1.0 - 2.0 * U1 / (n1 * n2)  # rank-biserial，符号：组1 越大越正
    med_a, med_b = quantile_type7(a, 0.5), quantile_type7(b, 0.5)
    return {"status": "ok", "method": "Mann–Whitney U（正态近似+连续性+结校正）",
            "U": U1, "z": z, "p": p, "rank_biserial_r": rbc,
            "median_group1": med_a, "median_group2": med_b,
            "median_diff": med_a - med_b,
            "note": "p 为正态近似；样本量小时建议精确检验，本实现不含精确分布"}


def _anova_sums(groups):
    ns = [len(g) for g in groups]
    means = [mean(g) for g in groups]
    N = sum(ns)
    grand = math.fsum(n * m for n, m in zip(ns, means)) / N
    ssb = math.fsum(n * (m - grand) ** 2 for n, m in zip(ns, means))
    ssw = math.fsum(math.fsum((x - m) ** 2 for x in g) for g, m in zip(groups, means))
    df1, df2 = len(groups) - 1, N - len(groups)
    msw = ssw / df2 if df2 > 0 else float("nan")
    F = (ssb / df1) / msw if df1 > 0 and msw > 0 else float("nan")
    return {"SS_between": ssb, "SS_within": ssw, "SS_total": ssb + ssw,
            "df_between": df1, "df_within": df2, "MS_within": msw, "F": F,
            "grand_mean": grand, "group_means": means, "group_ns": ns}


def anova_oneway(groups, alpha=0.05):
    res = _anova_sums(groups)
    F, df1, df2 = res["F"], res["df_between"], res["df_within"]
    if math.isnan(F):
        return {"status": "invalid", "reason": "组内均方为零或自由度不足，F 无定义"}
    p = f_sf(F, df1, df2)
    eta2 = res["SS_between"] / res["SS_total"] if res["SS_total"] > 0 else float("nan")
    omega2 = ((res["SS_between"] - df1 * res["MS_within"]) /
              (res["SS_total"] + res["MS_within"]))
    return {"status": "ok", "method": "单因素方差分析 (ANOVA)", "statistic": F,
            "df": [df1, df2], "p": p, "eta_squared": eta2, "omega_squared": omega2,
            **{k: res[k] for k in ("group_means", "group_ns", "grand_mean")}}


def welch_anova(groups, alpha=0.05):
    """Welch 异方差单因素 ANOVA。"""
    k = len(groups)
    ns = [len(g) for g in groups]
    means = [mean(g) for g in groups]
    vs = [variance(g) for g in groups]
    ws = [n / v if v > 0 else float("inf") for n, v in zip(ns, vs)]
    if any(math.isinf(w) for w in ws):
        return {"status": "invalid", "reason": "存在组内方差为零的组，Welch ANOVA 权重无定义"}
    W = sum(ws)
    yw = sum(w * m for w, m in zip(ws, means)) / W
    adj = sum((1.0 / (n - 1)) * (1 - w / W) ** 2 for n, w in zip(ns, ws))
    num = sum(w * (m - yw) ** 2 for w, m in zip(ws, means)) / (k - 1)
    den = 1.0 + 2.0 * (k - 2) / (k ** 2 - 1) * adj
    F = num / den
    df1 = k - 1
    df2 = (k ** 2 - 1) / (3.0 * adj) if adj > 0 else float("inf")
    p = f_sf(F, df1, df2)
    return {"status": "ok", "method": "Welch 异方差单因素 ANOVA", "statistic": F,
            "df": [df1, df2], "p": p, "group_means": means, "group_ns": ns,
            "note": "异方差设计下优先于经典 ANOVA；效应量请参照事后比较的标准化均值差"}


def kruskal_wallis(groups, alpha=0.05):
    ns = [len(g) for g in groups]
    N = sum(ns)
    combined = [x for g in groups for x in g]
    r, ties = ranks(combined)
    H = 0.0
    pos = 0
    group_rank_means = []
    for n in ns:
        Ri = math.fsum(r[pos:pos + n])
        group_rank_means.append(Ri / n)
        H += Ri * Ri / n
        pos += n
    H = 12.0 / (N * (N + 1)) * H - 3.0 * (N + 1)
    C = 1.0 - sum(t ** 3 - t for t in ties) / (N ** 3 - N)
    if C <= 0:
        return {"status": "invalid", "reason": "全部取值并列，无法计算"}
    H /= C
    df = len(groups) - 1
    p = chi2_sf(H, df)
    eps2 = max(0.0, (H - df) / (N - len(groups))) if N > len(groups) else 0.0
    return {"status": "ok", "method": "Kruskal–Wallis 秩和检验", "statistic": H,
            "df": df, "p": p, "epsilon_squared": eps2,
            "group_rank_means": group_rank_means, "tie_correction": C}


def dunn_posthoc(groups, names, alpha=0.05):
    """Dunn 事后两两比较（合并秩 + 结校正），返回 Holm 校正前后的 p。"""
    ns = [len(g) for g in groups]
    N = sum(ns)
    combined = [x for g in groups for x in g]
    r, ties = ranks(combined)
    pos = 0
    rmeans = []
    for n in ns:
        rmeans.append(math.fsum(r[pos:pos + n]) / n)
        pos += n
    tie_term = sum(t ** 3 - t for t in ties)
    sigma_base = (N * (N + 1) / 12.0) - tie_term / (12.0 * (N - 1))
    pairs = []
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            se = math.sqrt(sigma_base * (1.0 / ns[i] + 1.0 / ns[j]))
            if se == 0:
                pairs.append({"pair": [names[i], names[j]], "status": "invalid",
                              "reason": "标准误为零"})
                continue
            z = (rmeans[i] - rmeans[j]) / se
            p = 2.0 * (1.0 - norm_cdf(abs(z)))
            pairs.append({"pair": [names[i], names[j]], "z": z, "p_raw": p,
                          "status": "ok", "method": "Dunn 检验（合并秩+结校正）"})
    holm_adjust_inplace(pairs)
    return pairs


def hedges_g(a, b, alpha=0.05):
    """标准化均值差：Cohen's d（合并 SD）与 Hedges' g（小样本校正）+ 近似 CI。"""
    n1, n2 = len(a), len(b)
    m1, m2 = mean(a), mean(b)
    v1, v2 = variance(a), variance(b)
    df = n1 + n2 - 2
    sp = math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / df)
    if sp == 0:
        return {"status": "invalid", "reason": "合并标准差为零"}
    d = (m1 - m2) / sp
    J = 1.0 - 3.0 / (4.0 * df - 1.0)
    g = J * d
    se_g = math.sqrt((n1 + n2) / (n1 * n2) + g * g / (2.0 * df))
    z = norm_ppf(1.0 - alpha / 2.0)
    return {"status": "ok", "cohen_d": d, "hedges_g": g,
            "correction_J": J, "se_g": se_g,
            "g_ci": [g - z * se_g, g + z * se_g], "ci_level": 1.0 - alpha,
            "method": "Hedges g（合并SD + 小样本校正J；CI 为 Hedges–Olkin 近似）"}


def holm_adjust_inplace(pairs, pkey="p_raw"):
    """Holm–Bonferroni 校正，原地写入 p_holm。"""
    ok = [q for q in pairs if q.get("status") == "ok" and q.get(pkey) is not None]
    m = len(ok)
    order = sorted(ok, key=lambda q: q[pkey])
    running = 0.0
    for rank, q in enumerate(order):
        adj = min(1.0, (m - rank) * q[pkey])
        running = max(running, adj)
        q["p_holm"] = running
    for q in pairs:
        q.setdefault("p_holm", None)


def pearson_r(x, y, alpha=0.05):
    """Pearson 相关：r、t 检验（df=n-2）、Fisher z 置信区间。"""
    n = len(x)
    if n < 4:
        return {"status": "invalid", "reason": f"n={n} < 4，相关估计不稳定"}
    mx, my = mean(x), mean(y)
    sxx = math.fsum((v - mx) ** 2 for v in x)
    syy = math.fsum((v - my) ** 2 for v in y)
    if sxx == 0 or syy == 0:
        return {"status": "invalid", "reason": "某一变量零方差，相关系数无定义"}
    sxy = math.fsum((a - mx) * (b - my) for a, b in zip(x, y))
    r = sxy / math.sqrt(sxx * syy)
    r = max(-1.0, min(1.0, r))
    if abs(r) >= 1.0:
        return {"status": "ok", "method": "Pearson 相关", "r": r, "n": n,
                "p": 0.0, "note": "|r|=1，完全线性相关"}
    t = r * math.sqrt((n - 2) / (1 - r * r))
    p = 2.0 * t_sf(abs(t), n - 2)
    z = math.atanh(r)
    se = 1.0 / math.sqrt(n - 3)
    zc = norm_ppf(1.0 - alpha / 2.0)
    ci = [math.tanh(z - zc * se), math.tanh(z + zc * se)]
    return {"status": "ok", "method": "Pearson 相关", "r": r, "n": n,
            "statistic": t, "df": n - 2, "p": p,
            "r_ci": ci, "ci_level": 1.0 - alpha,
            "ci_method": "Fisher z 变换"}


def spearman_r(x, y, alpha=0.05):
    """Spearman 秩相关：对秩做 Pearson；p 用 t 近似（结存在时为近似值）。"""
    n = len(x)
    if n < 4:
        return {"status": "invalid", "reason": f"n={n} < 4"}
    rx, tx = ranks(x)
    ry, ty = ranks(y)
    res = pearson_r(rx, ry, alpha)
    if res.get("status") != "ok":
        return res
    res["method"] = "Spearman 秩相关（t 近似）"
    res["ties"] = {"x": len(tx), "y": len(ty)}
    res["note"] = ("存在并列秩，p 为 t 近似" if (tx or ty)
                   else "无并列，p 为 t 近似")
    return res


def paired_ttest(a, b, alpha=0.05):
    """配对 t 检验：对差值 d=a-b 做单样本 t。要求等长配对。"""
    if len(a) != len(b):
        return {"status": "invalid", "reason": "配对数据长度不一致"}
    d = [x - y for x, y in zip(a, b)]
    n = len(d)
    if n < 2:
        return {"status": "invalid", "reason": f"有效对子 n={n} < 2"}
    md = mean(d)
    sd = math.sqrt(variance(d))
    if sd == 0:
        return {"status": "invalid", "reason": "差值零方差，t 统计量无定义"}
    se = sd / math.sqrt(n)
    t = md / se
    p = 2.0 * t_sf(abs(t), n - 1)
    tcrit = t_ppf(1.0 - alpha / 2.0, n - 1)
    dz = md / sd  # 差值标准化效应量
    return {"status": "ok", "method": "配对 t 检验", "statistic": t,
            "df": n - 1, "p": p, "diff": md, "diff_se": se,
            "diff_ci": [md - tcrit * se, md + tcrit * se],
            "ci_level": 1.0 - alpha, "dz": dz, "n_pairs": n}


def wilcoxon_signed_rank(a, b, alpha=0.05):
    """Wilcoxon 符号秩检验：非零差值按 |d| 排秩，正态近似+结校正+连续性校正。"""
    if len(a) != len(b):
        return {"status": "invalid", "reason": "配对数据长度不一致"}
    pairs = [(x, y) for x, y in zip(a, b) if x != y]
    n0 = len(a) - len(pairs)  # 零差值剔除数
    d = [x - y for x, y in pairs]
    n = len(d)
    if n < 5:
        return {"status": "invalid",
                "reason": f"非零差值 n={n} < 5，正态近似不可靠（零差值 {n0} 对已剔除）"}
    absd = [abs(v) for v in d]
    r, ties = ranks(absd)
    Wp = math.fsum(ri for ri, di in zip(r, d) if di > 0)
    Wm = math.fsum(ri for ri, di in zip(r, d) if di < 0)
    mu = n * (n + 1) / 4.0
    var = n * (n + 1) * (2 * n + 1) / 24.0
    tie_term = sum(t ** 3 - t for t in ties)
    var -= tie_term / 48.0
    if var <= 0:
        return {"status": "invalid", "reason": "秩方差为零"}
    W = min(Wp, Wm)
    cc = -0.5 if W < mu else (0.5 if W > mu else 0.0)
    z = (W - mu - cc) / math.sqrt(var)
    p = 2.0 * (1.0 - norm_cdf(abs(z)))
    rbc = (Wp - Wm) / (Wp + Wm) if (Wp + Wm) > 0 else 0.0  # matched-pairs rank-biserial
    return {"status": "ok", "method": "Wilcoxon 符号秩检验（正态近似+结校正）",
            "W_plus": Wp, "W_minus": Wm, "z": z, "p": p,
            "rank_biserial_r": rbc, "n_pairs": n, "n_zero_excluded": n0,
            "median_diff": quantile_type7(sorted(d), 0.5),
            "note": "p 为正态近似；小样本建议精确检验"}


def chi2_contingency(table):
    """二维列联表 Pearson χ² + Cramér's V。table: list of rows (list of counts)。"""
    r, c = len(table), len(table[0])
    n = sum(sum(row) for row in table)
    rowsum = [sum(row) for row in table]
    colsum = [sum(table[i][j] for i in range(r)) for j in range(c)]
    if n == 0 or min(rowsum) == 0 or min(colsum) == 0:
        return {"status": "invalid", "reason": "存在全零边际或空表"}
    chi2 = 0.0
    min_expected = float("inf")
    for i in range(r):
        for j in range(c):
            e = rowsum[i] * colsum[j] / n
            min_expected = min(min_expected, e)
            if e > 0:
                chi2 += (table[i][j] - e) ** 2 / e
    df = (r - 1) * (c - 1)
    p = chi2_sf(chi2, df)
    V = math.sqrt(chi2 / (n * (min(r, c) - 1))) if min(r, c) > 1 else float("nan")
    return {"status": "ok", "method": "Pearson χ² 独立性检验", "statistic": chi2,
            "df": df, "p": p, "cramers_v": V, "n": n,
            "min_expected": min_expected,
            "warning": ("存在期望频数 < 5 的格子，χ² 近似可能不准，建议 Fisher 精确检验"
                        if min_expected < 5 else None)}

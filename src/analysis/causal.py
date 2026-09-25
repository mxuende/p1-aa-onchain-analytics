"""代付 vs 留存（问题 5）：按观察性研究处理——分层、精确匹配、固定效应回归。

背景：
    "首笔被代付的新账户 30 天回访率更高"，能不能推出"Aurora 代付 gas 就能提高留存"？
    不能直接推：代付是 App 自己决定的，做代付的 App 可能本来就产品更好、用户本来就更活跃（混杂因素）。
    这里做三件事：
    1. 比较口径：treated = 首笔 sponsored（paymaster 代付）；control = 用户明确自己付了 gas（token_paid / self_paid）；
       bundler_sponsored（gas 由 bundler 垫付、用户付没付看不清）主分析里剔除，稳健性检验里并入对照组。
    2. 共同支撑：代付比例按 factory 两极分化，只在"代付比例 10%–90%、两组各 ≥30 人"的 factory 内部比较；
    3. 估计：朴素差 → 按 factory 分层 → 按 factory × 队列周 × 首日操作数 分层（= 精确匹配的 ATT）→ 固定效应线性概率模型
       （加法固定效应、以及 factory × 队列周 交互固定效应两种）。分层/匹配的置信区间用自助法（bootstrap）。
       首日操作数发生在处理（首笔代付）之后，可能是中介变量（bad control），所以同时报告不控制它的规格。
       注意：效应在不同 factory 之间方向不一（异质性）时，分层 ATT（按代付人数加权）和回归（按"代付比例接近一半的层"加权）
       会给出不同的数，这本身就说明"代付的平均效应"在这份数据里不稳健。
    方法先在已知效应的合成数据上验证能还原效应（tests/test_analysis.py）。
    结论只能是"相关"，剩下的混杂因素（同一 factory 里的不同 App、活动、用户意图、仍未识别的机器人）写在 notebook 里。
"""
import numpy as np
import pandas as pd
import statsmodels.formula.api as smf

from config import SEED

Z95 = 1.959964  # 正态分布 97.5% 分位数，95% 置信区间用

Q5_FRAME_SQL = """
WITH obs AS (SELECT MAX(date) AS last_day FROM day_meta),
acc AS (
    SELECT f.sender, f.factory, f.first_op_payment_mode, f.cohort_date,
           COALESCE(SUM(a.n_userops) FILTER (WHERE a.date = f.cohort_date), 0)                 AS d0_ops,
           MAX(CASE WHEN a.date > f.cohort_date AND a.n_success > 0 THEN 1 ELSE 0 END)        AS r30,
           MAX(CASE WHEN a.date = f.cohort_date + 7 AND a.n_success > 0 THEN 1 ELSE 0 END)    AS d7
    FROM account_flags f
    LEFT JOIN account_daily a ON a.sender = f.sender AND a.date BETWEEN f.cohort_date AND f.cohort_date + 30
    WHERE f.account_class = 'smart_new' AND NOT f.is_bot
      AND f.cohort_date + 30 <= (SELECT last_day FROM obs)
    GROUP BY ALL
)
SELECT sender, factory, CAST(DATE_TRUNC('week', cohort_date) AS DATE) AS cohort_week,
       first_op_payment_mode, d0_ops, r30, d7
FROM acc ORDER BY sender
"""


def load_q5_frame(con) -> pd.DataFrame:
    """每个账户一行：factory、队列周、首笔付费方式、首日操作数（分桶）、30 天回访 r30、D7。"""
    df = con.execute(Q5_FRAME_SQL).df()
    df["treated"] = (df["first_op_payment_mode"] == "sponsored").astype(int)
    # 首日操作数分桶：首日做了很多笔的人更"投入"。注意它发生在结果之前、但在处理（首笔代付）之后，
    # 可能本身就受代付影响（中介变量）——所以 estimate_all 同时报告控制和不控制它的两套规格
    df["d0_bucket"] = pd.cut(df["d0_ops"], [0, 1, 2, 5, np.inf], labels=["1", "2", "3-5", "6+"],
                             include_lowest=True).astype(str)
    df["cohort_week"] = df["cohort_week"].astype(str)
    return df


def mixed_factories(df, treat="treated", lo=0.1, hi=0.9, min_arm=30) -> list:
    """共同支撑：代付比例在 [lo, hi] 之间、两组各至少 min_arm 人的 factory。"""
    g = df.groupby("factory")[treat].agg(["mean", "sum", "count"])
    ok = (g["mean"].between(lo, hi)) & (g["sum"] >= min_arm) & (g["count"] - g["sum"] >= min_arm)
    return sorted(g.index[ok])


def _result(est, se, **extra):
    return {"estimate": est, "se": se, "ci_low": est - Z95 * se, "ci_high": est + Z95 * se, **extra}


def naive_diff(df, treat="treated", outcome="r30") -> dict:
    """朴素差：两组均值直接相减（混杂因素全都没控制，只作对照）。"""
    t, c = df.loc[df[treat] == 1, outcome], df.loc[df[treat] == 0, outcome]
    se = np.sqrt(t.var(ddof=0) / len(t) + c.var(ddof=0) / len(c))
    return _result(t.mean() - c.mean(), se, n_accounts=len(df), n_treated=len(t), n_strata=1,
                   share_treated_supported=1.0)


def stratified_att(df, strata, treat="treated", outcome="r30") -> dict:
    """分层 / 精确匹配估计 ATT（被代付者的平均效应）。

    做法：在每个层（strata 各列取值完全相同的一组账户）里算"代付组均值 − 对照组均值"，
    再按层内代付人数加权平均。只有两组都有人的层才能比较；没有对照的代付者被丢掉
    （share_treated_supported 告诉你丢了多少——丢得越多，结论越只代表一部分人）。
    """
    g = df.groupby(strata + [treat])[outcome].agg(["mean", "count", "var"]).unstack(treat)
    g = g.dropna(subset=[("count", 0), ("count", 1)])          # 只留两组都有人的层
    n1, n0 = g[("count", 1)], g[("count", 0)]
    diff = g[("mean", 1)] - g[("mean", 0)]
    # 每层差值的方差 = 两组均值的方差之和；样本方差用 ddof=0（二元变量即 p(1-p)）
    v1 = (g[("var", 1)].fillna(0) * (n1 - 1) / n1) / n1
    v0 = (g[("var", 0)].fillna(0) * (n0 - 1) / n0) / n0
    w = n1 / n1.sum()
    est = float((w * diff).sum())
    se = float(np.sqrt((w ** 2 * (v1 + v0)).sum()))
    return _result(est, se, n_accounts=int(n1.sum() + n0.sum()), n_treated=int(n1.sum()), n_strata=len(g),
                   share_treated_supported=float(n1.sum() / df[treat].sum()))


def bootstrap_att(df, strata, n_boot=300, seed=SEED, treat="treated", outcome="r30") -> dict:
    """分层 ATT 的自助法（bootstrap）置信区间：整行有放回重抽 n_boot 次，取 2.5% / 97.5% 分位数。

    为什么不用解析公式：很多层里某一组只有 1 个人，样本方差按 0 算，解析标准误会偏小；
    自助法把"哪些层有对照、各层人数"的随机性也算进去。种子固定（config.SEED），重跑结果一样。
    """
    rng = np.random.default_rng(seed)
    point = stratified_att(df, strata, treat, outcome)
    d = df.reset_index(drop=True)
    ests = [stratified_att(d.iloc[rng.integers(0, len(d), len(d))], strata, treat, outcome)["estimate"]
            for _ in range(n_boot)]
    lo, hi = np.percentile(ests, [2.5, 97.5])
    return {**point, "se_analytic": point["se"], "se": float(np.std(ests, ddof=1)), "ci_low": float(lo),
            "ci_high": float(hi), "ci_method": f"bootstrap_{n_boot}"}


def regression_effect(df, controls=("factory", "cohort_week", "d0_bucket"), treat="treated", outcome="r30") -> dict:
    """线性概率模型 + 固定效应：outcome ~ treated + C(factory) + C(cohort_week) + C(d0_bucket)，稳健标准误 HC1。

    为什么用线性概率模型而不是 logistic：系数直接就是"概率差几个百分点"，和分层结果可以直接比较；
    代价是预测值可能超出 [0,1]，这里只关心系数，影响不大。
    """
    formula = f"{outcome} ~ {treat}" + "".join(f" + C({c})" for c in controls)
    fit = smf.ols(formula, data=df).fit(cov_type="HC1")
    return _result(float(fit.params[treat]), float(fit.bse[treat]), n_accounts=int(fit.nobs),
                   n_treated=int(df[treat].sum()), n_strata=np.nan, share_treated_supported=np.nan)


def make_synthetic(n=40_000, effect=0.05, seed=SEED) -> pd.DataFrame:
    """造一份"已知真实效应"的数据：factory 同时影响代付概率和回访率（混杂），首日操作数也影响回访率。

    朴素差会被混杂拉偏；好的方法应该还原出 effect。
    """
    rng = np.random.default_rng(seed)
    n_f = 10
    p_treat = np.linspace(0.1, 0.9, n_f)          # 有的 factory 很少代付、有的几乎全代付
    base = 0.05 + 0.30 * p_treat                  # 越爱代付的 factory，用户本来就越容易回来（混杂）
    f = rng.integers(0, n_f, n)
    week = rng.integers(0, 8, n)
    d0 = rng.choice(["1", "2", "3-5", "6+"], n, p=[0.5, 0.25, 0.15, 0.10])
    d0_eff = pd.Series(d0).map({"1": 0.0, "2": 0.03, "3-5": 0.06, "6+": 0.10}).to_numpy()
    treated = (rng.random(n) < p_treat[f]).astype(int)
    p = np.clip(base[f] + d0_eff + 0.01 * (week - 4) + effect * treated, 0, 1)
    return pd.DataFrame({"factory": f.astype(str), "cohort_week": week.astype(str), "d0_bucket": d0,
                         "treated": treated, "r30": (rng.random(n) < p).astype(int)})


def estimate_all(df) -> pd.DataFrame:
    """在真实数据上跑全部估计，返回结果表（每行一种方法 × 样本 × 结果变量）。"""
    main = df[df["first_op_payment_mode"].isin(["sponsored", "token_paid", "self_paid"])]
    mixed = mixed_factories(main)
    mm = main[main["factory"].isin(mixed)]
    cells = ["factory", "cohort_week", "d0_bucket"]
    # 稳健性：把 bundler_sponsored 并进对照组
    alt = df[df["factory"].isin(mixed_factories(df))]
    # 首日操作数（d0）发生在"首笔被代付"之后：代付可能让人首日多做几笔，它可能是中介变量（bad control）。
    # 所以主规格控制 d0（比较"首日投入程度相同的人"），同时报告不控制 d0 的规格；两者结论一致才算稳健。
    no_d0 = ["factory", "cohort_week"]
    rows = [
        ("naive", "all_factories", "r30", naive_diff(main)),
        ("naive", "mixed_factories", "r30", naive_diff(mm)),
        ("stratified_factory", "mixed_factories", "r30", bootstrap_att(mm, ["factory"])),
        ("matched_factory_week_d0", "mixed_factories", "r30", bootstrap_att(mm, cells)),
        ("matched_factory_week", "mixed_factories", "r30", bootstrap_att(mm, no_d0)),
        ("regression_fe", "mixed_factories", "r30", regression_effect(mm)),
        ("regression_fe_no_d0", "mixed_factories", "r30", regression_effect(mm, controls=tuple(no_d0))),
        # factory × 队列周 的交互固定效应：允许每个 factory 有自己的时间趋势（更接近精确匹配的比较方式）
        ("regression_fe_factory_x_week", "mixed_factories", "r30",
         regression_effect(mm.assign(fw=mm["factory"] + "|" + mm["cohort_week"]), controls=("fw", "d0_bucket"))),
        ("regression_fe", "all_factories", "r30", regression_effect(main)),
        ("matched_factory_week_d0", "mixed_factories_control_incl_bundler_sponsored", "r30",
         bootstrap_att(alt, cells)),
        ("matched_factory_week_d0", "mixed_factories", "d7", bootstrap_att(mm, cells, outcome="d7")),
    ]
    out = pd.DataFrame([{"method": m, "sample": s, "outcome": o, **r} for m, s, o, r in rows])
    out["n_mixed_factories"] = len(mixed)
    return out


def factory_weights(df, treat="treated", outcome="r30") -> pd.DataFrame:
    """解释"为什么匹配和回归给出不同的数"：每个 factory 内部的差，以及两种估计各给它多大权重。

    分层 ATT 按代付人数加权（代付的人多的 factory 说了算）；
    固定效应回归近似按 n × p × (1 − p) 加权（p = 该 factory 代付比例，越接近一半的 factory 权重越大）。
    """
    g = df.groupby("factory").apply(lambda x: pd.Series({
        "n_accounts": len(x), "n_treated": int(x[treat].sum()), "share_treated": x[treat].mean(),
        "rate_treated": x.loc[x[treat] == 1, outcome].mean(), "rate_control": x.loc[x[treat] == 0, outcome].mean()}),
        include_groups=False).reset_index()
    g["diff"] = g["rate_treated"] - g["rate_control"]
    g["att_weight"] = g["n_treated"] / g["n_treated"].sum()
    v = g["n_accounts"] * g["share_treated"] * (1 - g["share_treated"])
    g["ols_weight"] = v / v.sum()
    return g.sort_values("factory").reset_index(drop=True)


def policy_change_scan(con, min_n=100, min_jump=0.4) -> pd.DataFrame:
    """找"代付政策在时间上突变"的 factory（可以当自然实验的候选）：相邻两个月的代付比例变化 ≥ 40 个百分点。

    同时列出首笔付费方式的构成——如果"代付"只是换成了 bundler_sponsored（gas 仍然不由用户在 EntryPoint 层面支付），
    那是付费机制变了，用户感受到的价格未必变了，不能当作"取消代付"的自然实验。
    """
    df = con.execute("""
        SELECT factory, strftime(cohort_date, '%Y-%m') AS month, COUNT(*) AS n,
               AVG(CASE WHEN first_op_payment_mode = 'sponsored' THEN 1 ELSE 0 END) AS share_sponsored,
               AVG(CASE WHEN first_op_payment_mode = 'bundler_sponsored' THEN 1 ELSE 0 END) AS share_bundler_sponsored,
               AVG(CASE WHEN first_op_payment_mode IN ('token_paid', 'self_paid') THEN 1 ELSE 0 END) AS share_user_paid
        FROM account_flags WHERE account_class = 'smart_new' AND NOT is_bot
        GROUP BY ALL HAVING COUNT(*) >= ? ORDER BY factory, month""", [min_n]).df()
    df["prev_share_sponsored"] = df.groupby("factory")["share_sponsored"].shift()
    df["jump"] = df["share_sponsored"] - df["prev_share_sponsored"]
    flagged = df.loc[df["jump"].abs() >= min_jump, "factory"].unique()
    return df[df["factory"].isin(flagged)].reset_index(drop=True)

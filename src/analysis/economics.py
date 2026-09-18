"""Gas 代付的单位经济模型（问题 4）。

背景：
    "如果 Aurora Wallet 给每个新用户代付前 N 笔操作，每留住一个用户要花多少 gas 钱？"
    每个留存用户成本 = 每个新用户的代付成本 ÷ 留存率。
    - 每个新用户的代付成本：真实数据里新账户前 N 笔 UserOp 的 gas 成本均值（sql/06，剔除疑似机器人；
      用得少的人不到 N 笔，成本也低）；
    - 留存率：同一批新账户观察到的 D7 / D30（点留存）和 30 天内回访率 r30（sql/09）；
    - 敏感性：N 取 1/3/5/10/20；gas 价格取窗口内每日 UserOp 实付 gas 价格中位数的 P10 / P50 / P90
      （低、中、高三种行情），ETH 价格固定为窗口中位数，只看 gas 价格的影响。
    为什么主口径用"gas 用量 × 情景价格"而不是链上记录的实际成本（regime = observed）：实际成本的均值被两头扭曲——
    (1) bundler_sponsored 的 UserOp（actualGasCost = 0，gas 由 bundler 垫付）记录成本是 0，但 gas 照样消耗了，
        Aurora 若自己代付这部分也要付钱（往低拉）；
    (2) 少数操作付了远高于常态的 gas 单价，成本最高的 1% 账户占了总成本的很大一块（往高拉，见 observed_price_check）。
    所以 observed 只作参考；主口径 = 中位数 gas 价格情景（median_gas_p50），代表"按常态价格给同样的 gas 用量买单"。
    假设与局限：用的是"观察到的留存"，没有假设代付能提高留存（Q5 证实不了因果）；
    不含 paymaster 服务商加价、7702 授权交易（type-4，不在 UserOp 里）的成本。
"""
import pandas as pd

from config import UNIT_ECON_N

RETENTION_DEFS = ("d7", "d30", "r30")
EP_SPLITS = ("ALL", "v0.6", "v0.7", "v0.8")      # ALL = 不分版本；其余 = 首笔 UserOp 的 EntryPoint 版本
POPULATION = {"d7": "d7_observable", "d30": "d30_observable", "r30": "d30_observable"}


def cost_per_retained(cost_per_new_user, retention):
    """每个留存用户的成本；留存率为 0 时没有意义，返回 NaN。"""
    return cost_per_new_user / retention if retention and retention > 0 else float("nan")


def scenario_cost(gas_used, gwei, eth_usd):
    """换一个 gas 价格情景重算成本：gas 用量 × 价格（gwei = 1e-9 ETH）× ETH 美元价。"""
    return gas_used * gwei * 1e-9 * eth_usd


def gas_regimes(con) -> pd.DataFrame:
    """三种 gas 行情：每日 UserOp 实付 gas 价格中位数（gwei）在窗口内的 P10 / P50 / P90；ETH 价取窗口中位数。"""
    row = con.execute("""
        SELECT QUANTILE_CONT(g.userop_median_gwei, 0.1) AS low, QUANTILE_CONT(g.userop_median_gwei, 0.5) AS median,
               QUANTILE_CONT(g.userop_median_gwei, 0.9) AS high, MEDIAN(e.eth_usd) AS eth_usd
        FROM daily_gas_price g JOIN eth_price_daily e USING (date)""").df().iloc[0]
    return pd.DataFrame({"regime": ["low_gas_p10", "median_gas_p50", "high_gas_p90"],
                         "gwei": [row["low"], row["median"], row["high"]], "eth_usd": row["eth_usd"]})


def unit_economics(first_n: pd.DataFrame, segments: pd.DataFrame, regimes: pd.DataFrame,
                   version="excl_bots") -> pd.DataFrame:
    """组合 sql_06（前 N 笔成本）、sql_09（留存）和 gas 情景，输出长表。

    regime = observed 时用真实成本；其余用 gas 用量 × 情景价格重算。
    """
    rows = []
    for seg in ("smart_new", "eoa_7702"):
        for ep in EP_SPLITS:
            # 留存率：ALL 用 sql_09 的"全部"行；按版本时用 first_op_entry_point 维度的同版本行（同口径）
            dim = "all" if ep == "ALL" else "first_op_entry_point"
            ret = segments[(segments.dimension == dim) & (segments.segment == seg) & (segments.version == version)
                           & (segments.key == ep)]
            if ret.empty:
                continue
            for n in UNIT_ECON_N:
                for rdef in RETENTION_DEFS:
                    # 成本和留存率用同一批人：D7 → 可观察 D7 的账户；D30、r30 → 可观察 D30 的账户
                    pop = POPULATION[rdef]
                    fn = first_n[(first_n.account_class == seg) & (first_n.version == version) & (first_n.n == n)
                                 & (first_n.population == pop) & (first_n.first_op_ep == ep)]
                    if fn.empty:
                        continue
                    fn = fn.iloc[0]
                    costs = [("observed", float("nan"), float("nan"), fn.cost_usd_mean)]
                    costs += [(r.regime, r.gwei, r.eth_usd, scenario_cost(fn.gas_used_mean, r.gwei, r.eth_usd))
                              for r in regimes.itertuples()]
                    rate = float(ret[rdef].iloc[0])
                    for regime, gwei, eth, cost in costs:
                        rows.append({"segment": seg, "first_op_ep": ep, "version": version, "n": n, "regime": regime,
                                     "gwei": gwei, "eth_usd": eth, "population": pop, "cost_per_new_user_usd": cost,
                                     "retention_def": rdef, "retention": rate,
                                     "cost_per_retained_usd": cost_per_retained(cost, rate)})
    return pd.DataFrame(rows)


def observed_price_check(con, n=5, median_regime=None) -> pd.DataFrame:
    """解释 observed 和情景成本的差距：前 n 笔的"实付单价"（美元 / 10 亿 gas）分布、零成本账户比例、头部账户的成本占比。

    人群与主口径一致：可观察 D30 的队列账户、剔除疑似机器人。
    """
    df = con.execute(f"""
        WITH a AS (
            SELECT f.account_class AS segment, o.cost_usd_n{n} AS cost, o.gas_used_n{n} AS gas
            FROM account_first_ops o JOIN account_flags f USING (sender)
            WHERE f.cohort_date IS NOT NULL AND NOT f.is_bot
              AND f.cohort_date + 30 <= (SELECT MAX(date) FROM day_meta)
        ), q AS (SELECT segment, QUANTILE_CONT(cost, 0.99) AS p99 FROM a GROUP BY segment)
        SELECT segment, COUNT(*) AS n_accounts,
               SUM(cost) / SUM(gas) * 1e9                                       AS usd_per_gigagas_aggregate,
               MEDIAN(cost / NULLIF(gas, 0)) * 1e9                              AS usd_per_gigagas_median_account,
               AVG((cost = 0)::INT)                                             AS share_accounts_zero_cost,
               SUM(cost) FILTER (WHERE cost > q.p99) / SUM(cost)                AS top1pct_accounts_cost_share
        FROM a JOIN q USING (segment) GROUP BY segment ORDER BY segment""").df()
    df.insert(0, "n_first_ops", n)
    if median_regime is not None:   # 情景单价 = gwei × 1e-9 × ETH 价 × 1e9 = gwei × ETH 价
        df["usd_per_gigagas_scenario_median"] = median_regime["gwei"] * median_regime["eth_usd"]
    return df

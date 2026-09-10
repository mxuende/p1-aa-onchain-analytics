"""机器人 / 脚本流量识别（问题 8，网安视角）→ 表 account_bot。

背景：
    链上"新增账户""日活"很容易被脚本灌水。Aurora Wallet 拿这些数字做竞品对标或定目标之前，
    必须先把疑似机器人剔掉。这里用三条**通用**规则（不写死任何地址），每条都对应一种"人做不出来"的行为：

    规则 1 突发批量开户簇（burst_cluster）：同一 (账户实现, 开户 paymaster, 开户日) 一天开出 ≥300 个账户、
           是这个组合平时日开户数的 ≥5 倍，而且这批账户 7 天内回来的比例 ≤10%。整簇标记。
           证据由 sql/14_bot_burst_clusters.sql 计算，本文件只负责套阈值。
    规则 2 高频（high_frequency）：某一天发出 ≥100 笔 UserOp。人工逐笔确认做不到，通常是服务/做市/中继脚本。
    规则 3 节拍器（metronome）：≥10 个不同时间点、相邻间隔的变异系数（标准差/均值）<0.1，像定时任务一样准。

    为什么规则 1 要看"簇"而不是单个账户：单个新账户"开完就不动"太常见了（真实用户的回访率本来就低），
    单看一个账户分不出人和脚本；但几千个账户同一天、同一配置、几乎全都不再回来，就不是巧合了。
    局限：规则只能抓"笨"脚本；分散开户、模拟人类节奏的女巫账户抓不到；被标记的簇里也可能混着少量真人。
"""
import pandas as pd

from config import (BOT_BURST_MAX_RETURN, BOT_BURST_MIN_ACCOUNTS, BOT_BURST_MULTIPLE, BOT_BURST_RETURN_DAYS,
                    BOT_HF_MIN_OPS_PER_DAY, BOT_METRONOME_MAX_CV, BOT_METRONOME_MIN_GAPS, SQL_DIR)

BURST_SQL_FILE = SQL_DIR / "14_bot_burst_clusters.sql"
RETURN_COL = f"return_share_{BOT_BURST_RETURN_DAYS}d"   # 必须和 SQL 14 的列名一致（测试会检查）


def burst_clusters(con) -> pd.DataFrame:
    """执行 SQL 14，返回每个（≥100 个账户的）开户簇的证据。"""
    return con.execute(BURST_SQL_FILE.read_text(encoding="utf-8")).df()


def flag_burst(clusters: pd.DataFrame, min_accounts=BOT_BURST_MIN_ACCOUNTS, multiple=BOT_BURST_MULTIPLE,
               max_return=BOT_BURST_MAX_RETURN) -> pd.Series:
    """规则 1 的判定：三个条件同时满足，且开户后 7 天都在观察窗口内。"""
    return ((clusters["n_accounts"] >= min_accounts) & (clusters["multiple"] >= multiple)
            & (clusters[RETURN_COL] <= max_return) & clusters["observable_7d"].astype(bool))


def build_bot_flags(con, min_accounts=BOT_BURST_MIN_ACCOUNTS, multiple=BOT_BURST_MULTIPLE,
                    max_return=BOT_BURST_MAX_RETURN, hf_ops=BOT_HF_MIN_OPS_PER_DAY,
                    metro_gaps=BOT_METRONOME_MIN_GAPS, metro_cv=BOT_METRONOME_MAX_CV) -> pd.DataFrame:
    """建表 account_bot（只含被任一规则标记的账户），返回带 is_burst 列的开户簇明细。

    需要连接里已有 account_class（accounts.py 建）、account_daily、account_op_gaps、day_meta。
    """
    clusters = burst_clusters(con)
    clusters["is_burst"] = flag_burst(clusters, min_accounts, multiple, max_return)
    flagged = clusters.loc[clusters["is_burst"], ["impl", "onboarding_paymaster", "onboard_date"]]
    con.register("burst_keys", flagged)
    con.execute(f"""
        CREATE OR REPLACE TABLE account_bot AS
        WITH burst AS (      -- 规则 1：属于被判定的开户簇（用和 SQL 14 一样的分组键匹配回账户）
            SELECT c.sender FROM account_class c
            JOIN burst_keys k ON k.impl = c.impl AND k.onboarding_paymaster = COALESCE(c.onboarding_paymaster, '')
                             AND CAST(k.onboard_date AS DATE) = c.onboard_date),
        hf AS (              -- 规则 2：某一天 UserOp 数 ≥ 阈值
            SELECT sender FROM account_daily GROUP BY sender HAVING MAX(n_userops) >= {hf_ops}),
        metro AS (           -- 规则 3：间隔足够多、而且变异系数很小
            SELECT sender FROM account_op_gaps
            WHERE n_gaps >= {metro_gaps} AND mean_gap_s > 0 AND sd_gap_s / mean_gap_s < {metro_cv}),
        allb AS (SELECT sender FROM burst UNION SELECT sender FROM hf UNION SELECT sender FROM metro)
        SELECT a.sender,
               a.sender IN (SELECT sender FROM burst) AS flag_burst,
               a.sender IN (SELECT sender FROM hf)    AS flag_high_freq,
               a.sender IN (SELECT sender FROM metro) AS flag_metronome,
               true AS is_bot,
               -- 一个账户命中多条规则时，按 突发簇 > 高频 > 节拍器 的顺序记一个主因（各规则的布尔列都保留）
               CASE WHEN a.sender IN (SELECT sender FROM burst) THEN 'burst_cluster'
                    WHEN a.sender IN (SELECT sender FROM hf) THEN 'high_frequency'
                    ELSE 'metronome' END AS bot_rule
        FROM allb a ORDER BY a.sender""")
    con.unregister("burst_keys")
    return clusters


def threshold_sensitivity(clusters: pd.DataFrame) -> pd.DataFrame:
    """规则 1 的阈值敏感性：换一组阈值，被标记的簇数 / 账户数会变多少（回答"阈值是不是拍脑袋"）。"""
    grid = [(m, k, r) for m in (100, 300, 1000) for k in (3.0, 5.0, 10.0) for r in (0.05, 0.10, 0.20)]
    rows = []
    for m, k, r in grid:
        hit = flag_burst(clusters, m, k, r)
        rows.append({"min_accounts": m, "multiple": k, "max_return": r, "n_clusters": int(hit.sum()),
                     "n_accounts": int(clusters.loc[hit, "n_accounts"].sum()),
                     "is_default": (m, k, r) == (BOT_BURST_MIN_ACCOUNTS, BOT_BURST_MULTIPLE, BOT_BURST_MAX_RETURN)})
    return pd.DataFrame(rows)

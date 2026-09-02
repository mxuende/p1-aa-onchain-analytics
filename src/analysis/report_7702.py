"""7702 口径的敏感性对照+ 各类账户的 EntryPoint 版本构成 + 7702 突发簇规则的盲区。

背景：
    7702 识别规则从"只认 v0.8+"放宽为"v0.8+ 或 首笔 UserOp 在 type-4 交易里"后，7702 用户规模大了一倍多。
    结论会不会因为口径而变？这里把主要指标在两套规则下各算一遍（每套规则各自重建账户分类和机器人标记）：
    7702 账户数、7 月起 7702 与新部署智能账户之比、11 月日活占比、D1/D7/D30、失败率。
    另外回答两个跟着口径变的问题：
    - v0.7 EntryPoint 的流量到底来自谁（新的 7702 账户，还是存量账户）——决定 Aurora 要不要支持 v0.7；
    - 7702 账户看不到"委托给了哪个实现合约"（没有抽取 type-4 交易的 authorization_list），突发簇规则只能把所有
      7702 账户放进同一个"实现"里比较，平时基数大，"倍数"条件更难满足——列出因此没被标记的低回访簇。
"""
import pandas as pd

from config import BOT_BURST_MAX_RETURN, BOT_BURST_MIN_ACCOUNTS, BOT_BURST_MULTIPLE, TABLES
from src.analysis.bots import RETURN_COL
from src.analysis.db import connect_analysis
from src.analysis.run_sql import read_table, write_table
from src.common.key_numbers import kn

SRC = "outputs/tables/"

METRICS_SQL = """
WITH last AS (SELECT MAX(date) AS ld FROM day_meta),
f AS (SELECT * FROM account_flags WHERE NOT is_bot),
c AS (SELECT sender, cohort_date FROM f WHERE account_class = 'eoa_7702' AND cohort_date IS NOT NULL),
ns AS (SELECT * FROM (VALUES (1), (7), (30)) t(n)),
ret AS (
    SELECT ns.n, COUNT(*) AS n_eligible, COUNT(a.sender) AS n_retained
    FROM c CROSS JOIN ns CROSS JOIN last
    LEFT JOIN account_daily a ON a.sender = c.sender AND a.date = c.cohort_date + ns.n AND a.n_success > 0
    WHERE c.cohort_date + ns.n <= last.ld
    GROUP BY ns.n
),
nov AS (
    SELECT SUM((f.account_class = 'eoa_7702')::INT) * 1.0 / COUNT(*) AS dau_share
    FROM account_daily a JOIN f USING (sender)
    WHERE a.n_success > 0 AND a.date >= DATE '2026-11-01' AND a.date < DATE '2026-12-01'
),
fail AS (
    SELECT SUM(a.n_userops - a.n_success) * 1.0 / SUM(a.n_userops) AS failure_rate
    FROM account_daily a JOIN f USING (sender) WHERE f.account_class = 'eoa_7702'
)
SELECT
    (SELECT COUNT(*) FROM account_flags WHERE account_class = 'eoa_7702')                      AS n_7702_senders,
    (SELECT COUNT(*) FROM c)                                                                   AS n_7702_cohort_excl_bots,
    (SELECT COUNT(*) FROM c WHERE cohort_date >= DATE '2026-07-01') * 1.0
      / (SELECT COUNT(*) FROM f WHERE account_class = 'smart_new' AND cohort_date >= DATE '2026-07-01')
                                                                                               AS ratio_7702_to_smart_new_from_jul,
    (SELECT dau_share FROM nov)                                                                AS dau_7702_share_2026_11,
    (SELECT n_retained * 1.0 / n_eligible FROM ret WHERE n = 1)                                AS retention_d1,
    (SELECT n_retained * 1.0 / n_eligible FROM ret WHERE n = 7)                                AS retention_d7,
    (SELECT n_retained * 1.0 / n_eligible FROM ret WHERE n = 30)                               AS retention_d30,
    (SELECT failure_rate FROM fail)                                                            AS failure_rate,
    (SELECT COUNT(*) FROM account_flags WHERE account_class = 'existing_unverified')           AS n_existing_unverified,
    (SELECT AVG(is_bot::INT) FROM account_flags WHERE account_class = 'eoa_7702')              AS bot_share_7702
"""


def classification_metrics(con) -> pd.Series:
    """当前连接里 account_flags 口径下的 7702 主要指标（除账户数外都剔除疑似机器人）。"""
    return con.execute(METRICS_SQL).df().iloc[0]


def rule_sensitivity(con) -> pd.DataFrame:
    """两套规则并排：v08_only（原规则）vs widened（主口径）。v08_only 单独建一个连接、重建分类和机器人标记。"""
    alt = connect_analysis(rule_7702="v08_only")
    out = pd.DataFrame({"v08_only": classification_metrics(alt), "widened": classification_metrics(con)})
    alt.close()
    out.index.name = "metric"
    return out.reset_index()


def ep_by_class(con) -> pd.DataFrame:
    """每月 × 账户类别 × EntryPoint 版本的 UserOp 数（版本 = account_daily 当天用过的最高版本），以及在当月该版本中的占比。"""
    df = con.execute("""
        SELECT strftime(a.date, '%Y-%m') AS month, a.entry_point_version, f.account_class, SUM(a.n_userops) AS n_userops
        FROM account_daily a JOIN account_flags f USING (sender) GROUP BY ALL ORDER BY ALL""").df()
    df["share_of_version"] = df["n_userops"] / df.groupby(["month", "entry_point_version"])["n_userops"].transform("sum")
    df["share_of_class"] = df["n_userops"] / df.groupby(["month", "account_class"])["n_userops"].transform("sum")
    return df


def missed_7702_bursts(clusters: pd.DataFrame) -> pd.DataFrame:
    """满足"规模、低回访、可观察"三条、只因"倍数"不够而没被标记的突发簇（按 7702 / 智能账户分开汇总）。"""
    m = ((clusters["n_accounts"] >= BOT_BURST_MIN_ACCOUNTS) & (clusters[RETURN_COL] <= BOT_BURST_MAX_RETURN)
         & clusters["observable_7d"].astype(bool) & (clusters["multiple"] < BOT_BURST_MULTIPLE))
    c = clusters[m].assign(segment=lambda d: (d["impl"] == "eoa_7702").map({True: "eoa_7702", False: "smart_new"}))
    out = c.groupby("segment").agg(n_clusters=("n_accounts", "size"), n_accounts=("n_accounts", "sum")).reindex(
        ["eoa_7702", "smart_new"], fill_value=0)
    return out.reset_index()


def run(con) -> list[dict]:
    write_table(rule_sensitivity(con), TABLES / "q1_7702_rule_sensitivity.csv")
    write_table(ep_by_class(con), TABLES / "q1_ep_by_class.csv")
    write_table(missed_7702_bursts(read_table("sql_14_bot_burst_clusters.csv")), TABLES / "q8_missed_low_return_clusters.csv")
    sens, ep, miss = (read_table(n) for n in ("q1_7702_rule_sensitivity.csv", "q1_ep_by_class.csv",
                                              "q8_missed_low_return_clusters.csv"))
    fs, fe, fm = (SRC + n for n in ("q1_7702_rule_sensitivity.csv", "q1_ep_by_class.csv",
                                    "q8_missed_low_return_clusters.csv"))
    rows = []
    for metric in sens["metric"]:
        unit = "个账户" if metric.startswith("n_") else ("倍" if metric.startswith("ratio") else "比例")
        for rule in ("v08_only", "widened"):
            rows.append(kn(f"sens7702_{metric}_{rule}", sens, rule, unit, fs,
                           f"7702 规则 {rule} 下的 {metric}（除账户数外剔除疑似机器人）", metric=metric))
    for v, cls, col, tag in (("v0.7", "eoa_7702", "share_of_version", "v07_userops_from_7702"),
                             ("v0.7", "smart_new", "share_of_version", "v07_userops_from_smart_new"),
                             ("v0.7", "eoa_7702", "share_of_class", "7702_userops_on_v07"),
                             ("v0.8", "eoa_7702", "share_of_class", "7702_userops_on_v08")):
        rows.append(kn(f"ep_{tag}_2026_11", ep, col, "比例", fe, f"2026-11：{v} × {cls} 的 {col}（按 UserOp 笔数，含疑似机器人）",
                       month="2026-11", entry_point_version=v, account_class=cls))
    for seg in ("eoa_7702", "smart_new"):
        for col in ("n_clusters", "n_accounts"):
            rows.append(kn(f"bots_missed_low_return_{seg}_{col}", miss, col, "个", fm,
                           f"{seg}：规模、低回访、可观察都满足、只因倍数不够没被标记的簇（{col}）", segment=seg))
    return rows

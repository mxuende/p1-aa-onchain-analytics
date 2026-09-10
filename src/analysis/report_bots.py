"""问题 8（先做）：疑似机器人有多少、规则抓到了什么、阈值换一换结论变不变 → 表、图、关键数字。

背景：
    所有核心指标都要先剔除机器人再算。这里回答三件事：
    1. 规模：每类账户里疑似机器人占多少，各规则各抓了多少；
    2. 检验：事前已知 factory 0x5c328f3b… 在 6 月 3–5 日批量开户（数据检查发现）。规则里没有写这个地址，
       看规则能不能"自己"把它抓出来——这是对检测器的一次外部检验（地址只在这里用于事后核对）；
    3. 稳健性：阈值敏感性表（阈值放宽/收紧，标记的账户数怎么变）。
"""
import matplotlib.pyplot as plt
import pandas as pd

from config import TABLES
from src.analysis.bots import burst_clusters, flag_burst, threshold_sensitivity
from src.analysis.charts import BLUE, GRAY, ORANGE, finish, labeler, pct, save, setup, weekly
from src.analysis.run_sql import read_table, write_table
from src.common.key_numbers import kn

VALIDATION_FACTORY = "0x5c328f3b5f117ffc693378a2c5b16c4f80f86295"   # 只用于事后检验，检测规则里没有它
VALIDATION_DAYS = ("2026-06-03", "2026-06-05")
SRC = "outputs/tables/"


def bot_summary(con) -> pd.DataFrame:
    """每类账户：账户数、疑似机器人数和占比、各规则命中数（一个账户可命中多条规则）。"""
    return con.execute("""
        SELECT COALESCE(account_class, 'ALL') AS account_class, COUNT(*) AS n_accounts,
               SUM(is_bot::INT) AS n_bots, ROUND(AVG(is_bot::INT), 6) AS share_bots,
               SUM(flag_burst::INT) AS n_burst, SUM(flag_high_freq::INT) AS n_high_freq,
               SUM(flag_metronome::INT) AS n_metronome
        FROM account_flags GROUP BY ROLLUP (account_class)
        ORDER BY account_class = 'ALL', n_accounts DESC""").df()


def detector_validation(con) -> pd.DataFrame:
    """已知批量开户 factory 在 6/3–6/5 的账户：被规则标记的比例；以及它占这几天全部新部署的比例。"""
    return con.execute("""
        SELECT COUNT(*) FILTER (WHERE factory = ?) AS n_known_factory,
               SUM((factory = ? AND is_bot)::INT) AS n_known_factory_flagged,
               ROUND(SUM((factory = ? AND is_bot)::INT) * 1.0 / COUNT(*) FILTER (WHERE factory = ?), 6)
                   AS share_known_factory_flagged,
               COUNT(*) AS n_all_deployments,
               ROUND(COUNT(*) FILTER (WHERE factory = ?) * 1.0 / COUNT(*), 6) AS share_of_deployments,
               ROUND(AVG(CASE WHEN factory = ? THEN (first_op_payment_mode = 'sponsored')::INT END), 6)
                   AS known_factory_share_sponsored,
               ROUND(AVG(CASE WHEN factory = ? THEN (n_active_days > 1)::INT END), 6)
                   AS known_factory_share_active_after_deploy_day
        FROM account_flags
        WHERE account_class = 'smart_new' AND deploy_date BETWEEN ? AND ?""",
        [VALIDATION_FACTORY] * 7 + list(VALIDATION_DAYS)).df()


def plot_new_accounts(daily: pd.DataFrame):
    """上下两张小图：智能账户 / 7702 账户的每周新增，疑似机器人用橙色、其余蓝色（堆叠）。"""
    w = weekly(daily, "date", ["new_smart_raw", "new_smart_excl_bots", "new_7702_first_seen_raw",
                               "new_7702_first_seen_excl_bots"])
    fig, axes = plt.subplots(2, 1, figsize=(10, 6.4), sharex=True)
    share = 1 - daily["new_smart_excl_bots"].sum() / daily["new_smart_raw"].sum()
    for ax, raw, real, name in ((axes[0], "new_smart_raw", "new_smart_excl_bots", "新部署的智能账户"),
                                (axes[1], "new_7702_first_seen_raw", "new_7702_first_seen_excl_bots",
                                 "EOA + 7702 账户（首次出现；6 月含老地址）")):
        ax.bar(w["week"], w[real], width=5.5, color=BLUE, label="其余账户")
        ax.bar(w["week"], w[raw] - w[real], bottom=w[real], width=5.5, color=ORANGE, label="疑似机器人")
        ax.set_ylabel("每周新增账户数")
        ax.text(0.12, 0.88, name, transform=ax.transAxes, fontsize=10)
        ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    axes[0].legend(loc="upper right", frameon=False)
    finish(fig, axes[0], f"窗口内新部署的智能账户中 {pct(share)} 是疑似机器人，集中在 6–7 月的几次突发开户",
           "按开户周汇总；疑似机器人 = 三条通用规则任一命中（src/analysis/bots.py）。来源：sql_02_daily_active_and_new.csv")
    return fig


def plot_clusters(clusters: pd.DataFrame, name):
    """散点：每个开户簇的规模 vs 7 天回访率，被判为突发簇的标橙色（规则阈值画成参考线）。"""
    c = clusters[clusters["observable_7d"].astype(bool)]
    fig, ax = plt.subplots(figsize=(9, 5.4))
    for hit, color, label in ((False, GRAY, "未标记的簇"), (True, ORANGE, "判为突发批量开户簇")):
        s = c[c["is_burst"] == hit]
        ax.scatter(s["n_accounts"], s["return_share_7d"], s=24, color=color, edgecolor="white", linewidth=1,
                   label=label, zorder=3)
    ax.set_xscale("log")
    ax.axvline(300, color="#666666", ls=(0, (6, 4)), lw=1.2)
    ax.axhline(0.10, color="#666666", ls=(0, (6, 4)), lw=1.2)
    ax.text(310, ax.get_ylim()[1] * 0.96, "≥300 个账户", fontsize=9, color="#666666")
    ax.text(c["n_accounts"].max(), 0.105, "7 天回访率 ≤10%", fontsize=9, color="#666666", ha="right", va="bottom")
    top = c.sort_values("n_accounts").iloc[-1]
    ax.annotate(f"{name(top['impl'])}\n{str(top['onboard_date'])[:10]}：{int(top['n_accounts']):,} 个",
                (top["n_accounts"], top["return_share_7d"]), xytext=(-230, 110), textcoords="offset points",
                fontsize=9, arrowprops={"arrowstyle": "-", "color": "#666666"})
    ax.set_xlabel("簇的规模：同一 (账户实现, paymaster, 开户日) 的新账户数（对数轴）")
    ax.set_ylabel("开户后 7 天内回访的比例")
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: pct(v, 0)))
    ax.legend(loc="upper right", frameon=False)
    n_hit = int(c["is_burst"].sum())
    finish(fig, ax, f"{n_hit} 个开户簇同时满足：规模大、是平时的 5 倍以上、7 天内几乎没人回来",
           "每个点是一个 ≥100 个账户、开户后 7 天都在观察期内的簇；判定还要求规模 ≥ 平时日开户中位数的 5 倍"
           "（图中未画出）。来源：q8_burst_clusters.csv")
    return fig


def run(con) -> list[dict]:
    setup()
    clusters = burst_clusters(con)
    clusters["is_burst"] = flag_burst(clusters)
    write_table(clusters, TABLES / "q8_burst_clusters.csv")
    write_table(threshold_sensitivity(clusters), TABLES / "q8_threshold_sensitivity.csv")
    write_table(bot_summary(con), TABLES / "q8_bot_summary.csv")
    write_table(detector_validation(con), TABLES / "q8_detector_validation.csv")

    daily = read_table("sql_02_daily_active_and_new.csv")
    save(plot_new_accounts(daily), "q8_new_accounts_bots.png")
    save(plot_clusters(read_table("q8_burst_clusters.csv"), labeler(con, "factory")), "q8_burst_clusters.png")

    s, v, t = (read_table(n) for n in ("q8_bot_summary.csv", "q8_detector_validation.csv",
                                       "q8_threshold_sensitivity.csv"))
    f_s, f_v, f_t = SRC + "q8_bot_summary.csv", SRC + "q8_detector_validation.csv", SRC + "q8_threshold_sensitivity.csv"
    return [
        kn("bots_smart_new_n", s, "n_bots", "个账户", f_s, "窗口内新部署智能账户中的疑似机器人", account_class="smart_new"),
        kn("bots_smart_new_share", s, "share_bots", "比例", f_s, "窗口内新部署智能账户中疑似机器人的占比",
           account_class="smart_new"),
        kn("bots_7702_n", s, "n_bots", "个账户", f_s, "EOA+7702 账户中的疑似机器人", account_class="eoa_7702"),
        kn("bots_7702_share", s, "share_bots", "比例", f_s, "EOA+7702 账户中疑似机器人的占比", account_class="eoa_7702"),
        kn("bots_all_n", s, "n_bots", "个账户", f_s, "全部 sender 中的疑似机器人（任一规则）", account_class="ALL"),
        kn("bots_rule_burst_n", s, "n_burst", "个账户", f_s, "规则 1 突发批量开户簇命中的账户", account_class="ALL"),
        kn("bots_rule_high_freq_n", s, "n_high_freq", "个账户", f_s, "规则 2 高频（某天 ≥100 笔）命中的账户",
           account_class="ALL"),
        kn("bots_rule_metronome_n", s, "n_metronome", "个账户", f_s, "规则 3 节拍器（间隔变异系数 <0.1）命中的账户",
           account_class="ALL"),
        kn("bots_burst_clusters_n", t, "n_clusters", "个簇", f_t, "默认阈值下判定的突发批量开户簇数", is_default=True),
        kn("validation_known_factory_n", v, "n_known_factory", "个账户", f_v,
           "已知批量开户 factory 0x5c328f3b… 在 6/3–6/5 部署的账户数"),
        kn("validation_known_factory_flagged_share", v, "share_known_factory_flagged", "比例", f_v,
           "其中被通用规则标记为疑似机器人的比例（规则未写死该地址）"),
        kn("validation_known_factory_share_of_deployments", v, "share_of_deployments", "比例", f_v,
           "该 factory 占 6/3–6/5 全部新部署智能账户的比例"),
        kn("validation_known_factory_share_sponsored", v, "known_factory_share_sponsored", "比例", f_v,
           "该 factory 这几天的账户首笔被 paymaster 代付的比例"),
        kn("validation_known_factory_share_active_after_deploy", v, "known_factory_share_active_after_deploy_day",
           "比例", f_v, "该 factory 这几天的账户在窗口内有 ≥2 个活跃日（有成功 UserOp 的日子）的比例"),
    ]

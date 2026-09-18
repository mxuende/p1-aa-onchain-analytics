"""问题 1 市场概览 + 问题 2 账户实现格局 → 汇总表、图、关键数字。

背景：
    Q1：盘子多大（UserOp、日活、新账户），EntryPoint 版本迁移多快，7702 账户涨得怎么样、type-4 交易数能不能代表它；
    Q2：智能账户的"账户实现"（factory）市场集中不集中，剔除机器人后格局变不变。
    所有数都从 sql_01/02/03/07 的结果表里取（这里只做汇总和画图，不另算口径）。
"""
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from config import START_DATE, TABLES
from src.analysis.charts import BLUE, GRAY, ORANGE, finish, labeler, pct, save, setup, weekly
from src.analysis.run_sql import read_table, write_table
from src.common.key_numbers import kn
from src.common.plot_style import SERIES_COLORS

SRC = "outputs/tables/"
VERSIONS = ["v0.6", "v0.7", "v0.8", "v0.9"]


def entrypoint_monthly(ep: pd.DataFrame) -> pd.DataFrame:
    """每月各 EntryPoint 版本的 UserOp 份额（月 × 版本），以及 v0.8+ 合计。"""
    ep = ep.assign(month=ep["date"].str[:7])
    m = ep.pivot_table(index="month", columns="entry_point_version", values="n_userops", aggfunc="sum").fillna(0)
    share = m.div(m.sum(axis=1), axis=0)
    share["v08_plus"] = share[[v for v in ("v0.8", "v0.9") if v in share]].sum(axis=1)
    return share.reset_index().rename_axis(columns=None)


def q1_summary(ep, daily, classes) -> pd.DataFrame:
    """Q1 的全窗口汇总，长表：metric, value, note。"""
    d = daily.assign(month=daily["date"].str[:7])
    first, last = d[d.month == START_DATE[:7]], d[d.month == "2026-11"]
    jul = d[d["date"] >= "2026-07-01"]
    cohort = classes.groupby("account_class")["n_in_cohort"].sum()
    rows = [
        ("userops_total", ep["n_userops"].sum(), "窗口内白名单 EntryPoint 的 UserOp 总数"),
        ("userop_success_rate", ep["n_success"].sum() / ep["n_userops"].sum(), "success=true 的比例（按笔）"),
        ("senders_total", classes["n_senders"].sum(), "窗口内发过 UserOp 的 sender 数"),
        ("dau_mean_raw", d["dau_raw"].mean(), "日活（当天有成功 UserOp 的 sender）日均，原始"),
        ("dau_mean_excl_bots", d["dau_excl_bots"].mean(), "日活日均，剔除疑似机器人"),
        ("dau_bot_share", d["dau_bots"].sum() / d["dau_raw"].sum(), "疑似机器人占日活（按天加总）的比例"),
        ("dau_mean_excl_bots_2026_06", first["dau_excl_bots"].mean(), "6 月日活日均（剔除机器人）"),
        ("dau_mean_excl_bots_2026_11", last["dau_excl_bots"].mean(), "11 月日活日均（剔除机器人）"),
        ("dau_7702_share_excl_bots_2026_11", last["dau_7702_excl_bots"].sum() / last["dau_excl_bots"].sum(),
         "11 月日活中 7702 账户的占比（剔除机器人）"),
        ("new_smart_raw", d["new_smart_raw"].sum(), "窗口内新部署的智能账户（原始）"),
        ("new_smart_excl_bots", d["new_smart_excl_bots"].sum(), "窗口内新部署的智能账户（剔除机器人）"),
        ("new_smart_excl_bots_from_jul", jul["new_smart_excl_bots"].sum(), "7 月起新部署的智能账户（剔除机器人）"),
        ("new_7702_excl_bots_from_jul", jul["new_7702_first_seen_excl_bots"].sum(),
         "7 月起首次出现的 7702 账户（剔除机器人，即 7702 队列）"),
        ("ratio_7702_to_smart_new_from_jul", jul["new_7702_first_seen_excl_bots"].sum()
         / jul["new_smart_excl_bots"].sum(), "7 月起 7702 新账户 ÷ 新部署智能账户（都剔除机器人）"),
        ("type4_txs_total", d["type4_txs"].sum(), "全网 EIP-7702 type-4 交易总数（窗口内）"),
        ("ratio_type4_to_new_7702", d["type4_txs"].sum() / d["new_7702_first_seen_raw"].sum(),
         "type-4 交易数 ÷ 首次出现的 7702 账户数（原始，含 6 月）"),
        ("eoa_7702_senders", classes.loc[classes.account_class == "eoa_7702", "n_senders"].sum(),
         "按放宽后的规则（v0.8+ 或首笔在 type-4 交易里）识别的 EOA + 7702 sender 数"),
        ("eoa_7702_cohort_accounts", cohort.get("eoa_7702", 0), "能进留存队列的 7702 账户（7 月起首次出现）"),
        ("contract_table_miss_rate", classes.loc[classes.account_class == "smart_new", "n_not_in_contract_table"].sum()
         / classes.loc[classes.account_class == "smart_new", "n_senders"].sum(),
         "有 AccountDeployed 却不在合约部署表里的比例（合约表漏记率，7702 识别的误差来源之一）"),
    ]
    return pd.DataFrame(rows, columns=["metric", "value", "note"])


def unit_of(metric: str) -> str:
    """按指标名推断单位（q1_summary 是长表，单位写在 key_numbers 里）。"""
    if "ratio" in metric:
        return "倍"
    if "share" in metric or "rate" in metric:
        return "比例"
    if metric.startswith("dau"):
        return "个账户/天"
    if "userops" in metric or "txs" in metric:
        return "笔"
    return "个账户"


def q2_hhi_summary(fs: pd.DataFrame, name) -> pd.DataFrame:
    """每个 (口径, 版本, 月) 一行：HHI、账户总数、第一名账户实现及份额。"""
    top = fs[fs["rank"] == 1].drop_duplicates(["scope", "version", "month"])
    out = top[["scope", "version", "month", "hhi", "total", "factory", "share"]].rename(
        columns={"factory": "top_factory", "share": "top_share"})
    out["top_name"] = out["top_factory"].map(name)
    return out.reset_index(drop=True)


def plot_entrypoint(ep):
    w = ep.pivot_table(index="date", columns="entry_point_version", values="n_userops", aggfunc="sum").fillna(0)
    w = weekly(w.reset_index(), "date", [c for c in VERSIONS if c in w.columns]).set_index("week")
    share = w.div(w.sum(axis=1), axis=0)
    m = entrypoint_monthly(ep).set_index("month")
    fig, ax = plt.subplots(figsize=(10, 5))
    ax.stackplot(share.index, *[share[v] for v in share.columns], colors=SERIES_COLORS[:len(share.columns)],
                 labels=list(share.columns), edgecolor="white", linewidth=1)
    for i, v in enumerate(share.columns):        # 在最后一周的色块中间直接标版本名
        mid = share.iloc[-1, :i].sum() + share.iloc[-1, i] / 2
        if share.iloc[-1, i] > 0.04:
            ax.text(share.index[-1], mid, f" {v}", va="center", fontsize=10)
    ax.set_ylim(0, 1)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: pct(x, 0)))
    ax.set_ylabel("每周 UserOp 占比")
    ax.legend(loc="upper left", ncol=4, frameon=False, bbox_to_anchor=(0, -0.08))
    a, b = m.loc["2026-06", "v08_plus"], m.loc["2026-11", "v08_plus"]
    finish(fig, ax, f"v0.7 仍是主力（11 月占 {pct(m.loc['2026-11', 'v0.7'])}）；v0.8+ 份额 6 月 {pct(a)} → 11 月 {pct(b)}，"
                    f"{'没有加速迁移' if b <= a else '在缓慢上升'}",
           "按周汇总，含疑似机器人（按笔统计）。来源：sql_01_daily_userops_by_entrypoint.csv")
    return fig


def plot_dau_new(daily, summary):
    w = weekly(daily, "date", ["dau_raw", "dau_excl_bots", "new_smart_excl_bots", "new_7702_first_seen_excl_bots"],
               how="mean")
    s = summary.set_index("metric")["value"]
    fig, axes = plt.subplots(2, 1, figsize=(10, 6.4), sharex=True)
    axes[0].plot(w["week"], w["dau_raw"], color=GRAY, label="原始")
    axes[0].plot(w["week"], w["dau_excl_bots"], color=BLUE, label="剔除疑似机器人")
    axes[0].set_ylabel("日活（周内日均）")
    axes[1].plot(w["week"], w["new_7702_first_seen_excl_bots"], color=SERIES_COLORS[2], label="EOA + 7702 账户（首次出现）")
    axes[1].plot(w["week"], w["new_smart_excl_bots"], color=BLUE, label="新部署的智能账户")
    axes[1].set_ylabel("每日新账户（周内日均）")
    axes[1].axvspan(w["week"].min(), pd.Timestamp("2026-06-29"), color="#f2f2f2", zorder=0)
    axes[1].text(pd.Timestamp("2026-06-02"), axes[1].get_ylim()[1] * 0.9, "6 月：7702 首次出现\n含老地址（缓冲期）",
                 fontsize=8.5, color="#666666", va="top")
    for ax, loc in zip(axes, ("upper left", "upper right")):
        ax.legend(loc=loc, frameon=False)
        ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:,.0f}"))
        ax.set_ylim(bottom=0)
    finish(fig, axes[0], f"剔除机器人后日活日均 {s['dau_mean_excl_bots']:,.0f}；7 月起 7702 新账户是新部署智能账户的 "
                         f"{s['ratio_7702_to_smart_new_from_jul']:.1f} 倍",
           "日活 = 当天至少一笔成功 UserOp 的 sender；新账户均已剔除疑似机器人。来源：sql_02_daily_active_and_new.csv")
    return fig


def plot_type4(daily, summary):
    w = weekly(daily, "date", ["type4_txs", "new_7702_first_seen_raw"])
    s = summary.set_index("metric")["value"]
    fig, ax = plt.subplots(figsize=(10, 4.6))
    ax.plot(w["week"], w["type4_txs"], color=GRAY, label="全网 type-4（7702 设置代码）交易数")
    ax.plot(w["week"], w["new_7702_first_seen_raw"], color=SERIES_COLORS[2], label="通过 ERC-4337 首次出现的 7702 账户数")
    ax.set_ylabel("每周数量")
    ax.set_ylim(bottom=0)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.legend(loc="center left", frameon=False, bbox_to_anchor=(0.01, 0.4))
    finish(fig, ax, f"type-4 交易数是 4337 上 7702 新账户的 {s['ratio_type4_to_new_7702']:.1f} 倍：交易数不能代表钱包采用量",
           "一笔 type-4 交易可带多个授权，很多指向清扫合约；7702 账户也不一定走 ERC-4337。来源：sql_02_daily_active_and_new.csv")
    return fig


def plot_factory_share(fs, name, hs):
    """哑铃图：每个账户实现的新账户份额，原始（灰）→ 剔除机器人（蓝）。"""
    sel = fs[(fs.scope == "new_accounts") & (fs.month == "ALL")]
    raw, excl = (sel[sel.version == v].set_index("factory")["share"] for v in ("raw", "excl_bots"))
    top = raw.add(excl, fill_value=0).sort_values(ascending=False).index[:10]
    raw, excl = raw.reindex(top).fillna(0), excl.reindex(top).fillna(0)
    y = np.arange(len(top))[::-1]
    fig, ax = plt.subplots(figsize=(10, 5.6))
    ax.hlines(y, raw, excl, color="#d9d9d9", lw=2, zorder=1)
    ax.scatter(raw, y, s=60, color=GRAY, edgecolor="white", lw=2, zorder=3, label="原始")
    ax.scatter(excl, y, s=60, color=BLUE, edgecolor="white", lw=2, zorder=3, label="剔除疑似机器人")
    ax.set_yticks(y, [name(f) for f in top], fontsize=9)
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: pct(v, 0)))
    ax.grid(axis="x", visible=True)
    ax.set_xlim(0, max(raw.max(), excl.max()) * 1.08)
    ax.set_xlabel("窗口内新部署智能账户的份额")
    ax.legend(loc="lower right", frameon=False)
    h = hs.set_index(["scope", "version", "month"])["hhi"]
    finish(fig, ax, f"剔除机器人后，新账户的账户实现集中度 HHI 从 {h[('new_accounts', 'raw', 'ALL')]:,.0f} "
                    f"变为 {h[('new_accounts', 'excl_bots', 'ALL')]:,.0f}",
           "factory = 账户实现，不等于 App（Safe、Coinbase Smart Wallet 等被很多 App 共用）。来源：sql_07_factory_share_hhi.csv")
    return fig


def run(con) -> list[dict]:
    setup()
    ep, daily = read_table("sql_01_daily_userops_by_entrypoint.csv"), read_table("sql_02_daily_active_and_new.csv")
    classes, fs = read_table("sql_03_account_classes_7702.csv"), read_table("sql_07_factory_share_hhi.csv")
    name = labeler(con, "factory")
    write_table(entrypoint_monthly(ep), TABLES / "q1_entrypoint_monthly_share.csv")
    write_table(q1_summary(ep, daily, classes), TABLES / "q1_summary.csv")
    write_table(q2_hhi_summary(fs, name), TABLES / "q2_hhi_summary.csv")
    summary, em, hs = (read_table(n) for n in ("q1_summary.csv", "q1_entrypoint_monthly_share.csv",
                                               "q2_hhi_summary.csv"))
    save(plot_entrypoint(ep), "q1_entrypoint_share.png")
    save(plot_dau_new(daily, summary), "q1_dau_new_accounts.png")
    save(plot_type4(daily, summary), "q1_7702_vs_type4.png")
    save(plot_factory_share(fs, name, hs), "q2_factory_share.png")

    f1, fm, f2 = SRC + "q1_summary.csv", SRC + "q1_entrypoint_monthly_share.csv", SRC + "q2_hhi_summary.csv"
    rows = [kn(m, summary, "value", unit_of(m), f1, note, metric=m) for m, note in zip(summary["metric"], summary["note"])]
    rows += [kn(f"ep_share_v08plus_{mo.replace('-', '_')}", em, "v08_plus", "比例", fm, f"{mo} v0.8+ 的 UserOp 份额",
                month=mo) for mo in ("2026-06", "2026-11")]
    rows += [kn(f"ep_share_v07_{mo.replace('-', '_')}", em, "v0.7", "比例", fm, f"{mo} v0.7 的 UserOp 份额", month=mo)
             for mo in ("2026-06", "2026-11")]
    for scope in ("new_accounts", "monthly_active"):
        for version in ("raw", "excl_bots"):
            where = {"scope": scope, "version": version, "month": "ALL"}
            rows.append(kn(f"hhi_{scope}_{version}", hs, "hhi", "0–10000", f2,
                           f"账户实现 HHI（{scope}，{version}，全窗口）", **where))
            rows.append(kn(f"top_factory_share_{scope}_{version}", hs, "top_share", "比例", f2,
                           f"第一名账户实现的份额（{scope}，{version}，全窗口）", **where))
    return rows

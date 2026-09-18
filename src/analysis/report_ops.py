"""问题 6（可靠性：失败率与失败原因）和问题 7（bundler 市场与链上利润）→ 表、图、关键数字。

背景：
    Q6：Aurora 选账户实现 / paymaster 时，哪种的 UserOp 失败率高？失败主要是什么原因？做监控告警时"正常失败率"是多少？
    Q7：bundler 市场有多集中？打包在链上赚不赚钱？Aurora 应该自建 bundler 还是用第三方？
    注意：
    - bundler 地址几乎都没有公开标签，图里显示为 unlabeled 0x1234…abcd；
    - 很多 bundler 地址共用同一个"靓号"前缀（例如几十个地址都以同样的 6 位开头），这通常说明是同一运营方的地址池。
      这里用一条通用规则把它们归成"前缀簇"（同一 6 位前缀 ≥ 5 个地址），只作提示，不当作身份证明；
    - 链上利润只算 EntryPoint 付给 bundler 的 actualGasCost 减去交易手续费，不含链下收入；
      bundler 和 paymaster 可能属于同一家公司，此时链上盈亏只是"左口袋到右口袋"。
"""
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from config import TABLES
from src.analysis.charts import BLUE, GRAY, ORANGE, finish, labeler, pct, save, setup
from src.analysis.concentration import hhi
from src.analysis.run_sql import read_table, write_table
from src.common.key_numbers import kn

SRC = "outputs/tables/"
PREFIX_LEN, PREFIX_MIN_ADDRESSES = 6, 5     # "0x" + 4 位十六进制；≥ 5 个地址才算一个前缀簇
SEQ_MIN_RUN = 10                            # 顺序编号子簇：前缀后 3 位十进制编号连续 ≥ 10 个
KIND_NAMES = {"profit_paid_eth": "每笔都付了 gas 的打包", "profit_mixed_eth": "混合打包",
              "profit_zero_fee_eth": "全部 bundler 垫付的打包", "loss_failed_eth": "失败交易（只付手续费）"}


def bundler_rows(market: pd.DataFrame) -> pd.DataFrame:
    """sql_13 里的 bundler 明细行（去掉小计/总计和只发过失败交易的地址）。"""
    return market[(market["bundler_type"] == "bundler") & (market["bundler"] != "ALL")].copy()


def sequential_run(indices) -> set:
    """一组整数编号里最长的连续段（例如 0,1,2,…,40）。地址池按顺序编号生成时会出现这种连续段。"""
    best, cur = [], []
    for i in sorted(set(indices)):
        cur = cur + [i] if cur and i == cur[-1] + 1 else [i]
        best = cur if len(cur) > len(best) else best
    return set(best)


def label_bundlers(b: pd.DataFrame, prefix_len=PREFIX_LEN, min_addresses=PREFIX_MIN_ADDRESSES,
                   min_run=SEQ_MIN_RUN) -> pd.DataFrame:
    """给每个 bundler 地址标上前缀簇（cluster）和是否属于"顺序编号子簇"（in_seq_fleet）。

    注意：0x4337（ERC 编号）、0x0000（前导零，省 gas 的靓号）都是很常见的靓号前缀，不同运营方都可能用。
    - 前导零前缀（0x00 开头）不参与归簇；
    - 佐证：前缀后面紧跟 3 位十进制编号、且编号连续（≥ min_run 个）的地址 = "顺序编号子簇"
      （同一运营方批量生成地址池的典型特征）。
    """
    b = b.copy()
    b["prefix"] = b["bundler"].str[:prefix_len]
    big = (b["prefix"].map(b["prefix"].value_counts()) >= min_addresses) & ~b["prefix"].str.startswith("0x00")
    b["cluster"] = np.where(big, b["prefix"] + "…", b["bundler"])
    idx = b["bundler"].str[prefix_len:prefix_len + 3]
    b["seq_idx"] = pd.to_numeric(idx.where(big & idx.str.fullmatch(r"\d{3}")), errors="coerce")
    b["in_seq_fleet"] = False
    for c in b.loc[big, "cluster"].unique():
        m = b["cluster"] == c
        run = sequential_run(b.loc[m, "seq_idx"].dropna().astype(int))
        if len(run) >= min_run:
            b.loc[m & b["seq_idx"].isin(run), "in_seq_fleet"] = True
    return b


def bundler_clusters(lb: pd.DataFrame) -> pd.DataFrame:
    """每个前缀簇（或独立地址）一行，附佐证：paymaster 分布、顺序编号子簇的规模和 paymaster 一致程度。"""
    def profile(s):
        return "; ".join(f"{k[:6]}…:{v}" for k, v in s.value_counts().head(4).items())
    out = lb.groupby("cluster").agg(
        n_addresses=("bundler", "size"), n_userops=("n_userops", "sum"), share_userops=("share_userops", "sum"),
        profit_eth=("profit_eth", "sum"), profit_paid_eth=("profit_paid_eth", "sum"),
        profit_zero_fee_eth=("profit_zero_fee_eth", "sum"),
        top_paymaster=("top_paymaster", lambda s: s.mode().iloc[0]),
        n_distinct_top_paymaster=("top_paymaster", "nunique"), paymaster_profile=("top_paymaster", profile),
        median_top_paymaster_share=("top_paymaster_share", "median"), n_seq_fleet=("in_seq_fleet", "sum")).reset_index()
    fleet = lb[lb["in_seq_fleet"]].groupby("cluster").agg(
        seq_fleet_share=("share_userops", "sum"), seq_fleet_profit_eth=("profit_eth", "sum"),
        seq_fleet_paymaster_agreement=("top_paymaster", lambda s: s.value_counts(normalize=True).iloc[0])).reset_index()
    out = out.merge(fleet, on="cluster", how="left")
    out["is_prefix_cluster"] = out["n_addresses"] >= PREFIX_MIN_ADDRESSES
    return out.sort_values(["n_userops", "cluster"], ascending=[False, True]).reset_index(drop=True)


def bundler_summary(market: pd.DataFrame, lb: pd.DataFrame, clusters: pd.DataFrame) -> pd.DataFrame:
    """Q7 的汇总指标（长表：metric, value, note）。

    HHI 三个口径：按地址（主口径）；只合并有佐证的顺序编号子簇；合并整个前缀簇（上限，仅作提示）。
    """
    b = bundler_rows(market)
    fleet_units = pd.concat([lb.loc[lb["in_seq_fleet"]].groupby("cluster")["n_userops"].sum(),
                             lb.loc[~lb["in_seq_fleet"], "n_userops"]])
    tot = market[market["bundler_type"] == "ALL"].iloc[0]
    failed_only = market[(market["bundler_type"] == "failed_only") & (market["bundler"] == "ALL")].iloc[0]
    by_share = b.sort_values("share_userops", ascending=False)
    top_cluster = clusters.iloc[0]
    rows = [
        ("n_bundlers", len(b), "窗口内至少成功打包过一次的地址数"),
        ("n_failed_only_addresses", int(failed_only["n_addresses"]), "只发过失败 handleOps 交易的地址数"),
        ("n_failed_txs", int(tot["n_failed"]), "失败的 handleOps 交易数（含 failed_only 地址）"),
        ("hhi_bundler_address", hhi(b["n_userops"]), "按地址算的 bundler HHI（UserOp 笔数，0–10000）"),
        ("hhi_bundler_seq_fleet", hhi(fleet_units), "只把有佐证的顺序编号子簇合并成一个单位后的 HHI"),
        ("hhi_bundler_cluster", hhi(clusters["n_userops"]), "把同前缀地址全部合并成簇后的 HHI（上限，仅作提示）"),
        ("top10_address_share", by_share["share_userops"].head(10).sum(), "前 10 个 bundler 地址的 UserOp 份额"),
        ("top_cluster_n_addresses", int(top_cluster["n_addresses"]), f"最大簇（{top_cluster['cluster']}）的地址数"),
        ("top_cluster_share", top_cluster["share_userops"], "最大簇的 UserOp 份额"),
        ("top_cluster_profit_eth", top_cluster["profit_eth"], "最大簇的链上利润（ETH）"),
        ("top_cluster_profit_zero_fee_eth", top_cluster["profit_zero_fee_eth"], "最大簇在全部 bundler 垫付的打包上的链上利润"),
        ("top_cluster_median_top_paymaster_share", top_cluster["median_top_paymaster_share"],
         "最大簇各地址'来自同一 paymaster 的 UserOp 占比'的中位数"),
        ("top_cluster_n_distinct_top_paymaster", int(top_cluster["n_distinct_top_paymaster"]),
         "最大簇各地址最常合作的 paymaster 有几种（越多越不像同一家）"),
        ("top_cluster_seq_fleet_n_addresses", int(top_cluster["n_seq_fleet"]), "最大簇里顺序编号子簇的地址数"),
        ("top_cluster_seq_fleet_share", top_cluster["seq_fleet_share"], "顺序编号子簇的 UserOp 份额"),
        ("top_cluster_seq_fleet_paymaster_agreement", top_cluster["seq_fleet_paymaster_agreement"],
         "顺序编号子簇里最常合作 paymaster 相同的地址比例"),
        ("share_bundlers_profitable", (b["profit_eth"] > 0).mean(), "链上利润为正的 bundler 地址比例"),
        ("share_userops_by_profitable_bundlers", b.loc[b["profit_eth"] > 0, "share_userops"].sum(),
         "链上利润为正的 bundler 打包的 UserOp 份额"),
        ("share_bundlers_single_paymaster", (b["top_paymaster_share"] >= 0.9).mean(),
         "≥90% 的 UserOp 来自同一个 paymaster（含'无 paymaster'）的 bundler 地址比例"),
        ("profit_eth_total", tot["profit_eth"], "全部地址链上利润合计（ETH，含失败交易）"),
        ("profit_usd_total", tot["profit_usd"], "全部地址链上利润合计（美元，按当日 ETH 价格）"),
    ]
    rows += [(k.replace("_eth", "") + "_eth_total", tot[k], f"按打包类型拆分：{v}") for k, v in KIND_NAMES.items()]
    return pd.DataFrame(rows, columns=["metric", "value", "note"])


CLASS_NAMES = {"eoa_7702": "EOA + 7702", "smart_new": "新部署智能账户", "contract_pre_window": "窗口前创建的合约账户",
               "existing_unverified": "无法判定", "contract_no_deploy_event": "无部署事件的合约"}


def plot_failure(fail, overall_rate):
    """同口径比较：账户类别 × EntryPoint 版本，剔除疑似机器人。"""
    d = fail[(fail["dimension"] == "class_x_ep") & (fail["version"] == "excl_bots")].copy()
    d[["cls", "ep"]] = d["key"].str.split(" | ", expand=True, regex=False)
    d = d.sort_values(["cls", "ep"], ascending=[False, False])
    fig, ax = plt.subplots(figsize=(10, 5.6))
    ax.barh([f"{CLASS_NAMES.get(c, c)} · {e}" for c, e in zip(d["cls"], d["ep"])], d["failure_rate"], height=0.6,
            color=[ORANGE if c == "eoa_7702" else (GRAY if c == "existing_unverified" else BLUE) for c in d["cls"]])
    for i, (r, n) in enumerate(zip(d["failure_rate"], d["n_userops"])):
        ax.text(r, i, f"  {pct(r, 2 if r < 0.01 else 1)}（{n:,} 笔）", va="center", fontsize=8.5)
    ax.axvline(1 - overall_rate, color="#666666", lw=1, ls="--")
    ax.text(1 - overall_rate, len(d) - 0.4, f" 全部 UserOp：{pct(1 - overall_rate, 1)}", fontsize=8.5, color="#666666")
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: pct(v, 0)))
    ax.set_xlim(0, d["failure_rate"].max() * 1.4)
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x", visible=True)
    e = d.set_index("key")["failure_rate"]
    k8, k7, s7 = "eoa_7702 | v0.8", "eoa_7702 | v0.7", "smart_new | v0.7"
    title = (f"7702 账户的失败率取决于 EntryPoint 版本：v0.8 上 {pct(e[k8], 1)}，v0.7 上 {pct(e[k7], 1)}"
             f"（同为 v0.7 的新部署智能账户 {pct(e[s7], 1)}）" if {k8, k7, s7} <= set(e.index) else "各类账户的 UserOp 失败率")
    finish(fig, ax, title, "失败 = 执行回滚（gas 照付）；剔除疑似机器人；EntryPoint 版本 = 当天用过的最高版本；只列 ≥ 1000 笔的组。"
                           "来源：sql_11_failure_rates.csv")
    return fig


def plot_reasons(reasons):
    d = reasons[reasons["reason_type"] == "UserOperationRevertReason"].sort_values("rank", ascending=False)
    fig, ax = plt.subplots(figsize=(10, 5.2))
    colors = [GRAY if r == "其他" else BLUE for r in d["reason"]]
    colors[-1] = ORANGE                                     # 第一名单独强调
    ax.barh(d["reason"], d["share_in_type"], color=colors, height=0.6)
    for i, s in enumerate(d["share_in_type"]):
        ax.text(s, i, f"  {pct(s, 1)}", va="center", fontsize=8.5)
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: pct(v, 0)))
    ax.set_xlim(0, d["share_in_type"].max() * 1.15)
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x", visible=True)
    top = d.iloc[-1]
    finish(fig, ax, f"一个合约自定义错误（{top['reason']}）占执行回滚原因的 {pct(top['share_in_type'], 0)}：先追查它来自哪个合约",
           "UserOperationRevertReason 事件解码：Error(string) 显示原文，自定义错误只显示 4 字节选择器（不猜名字）。"
           "来源：sql_12_revert_reasons.csv")
    return fig


def plot_bundlers(lb, summary, market, name):
    fig, axes = plt.subplots(1, 2, figsize=(13, 5.4), gridspec_kw={"width_ratios": [1.3, 1]})
    fig.subplots_adjust(left=0.2, right=0.97, wspace=0.55, top=0.82, bottom=0.12)
    ax = axes[0]
    # 主口径按地址：前 15 个地址；属于"顺序编号子簇"（很可能同一运营方）的用橙色
    c = lb.sort_values(["share_userops", "bundler"], ascending=[False, True]).head(15).iloc[::-1]
    ax.barh([name(k) for k in c["bundler"]], c["share_userops"], height=0.6,
            color=[ORANGE if f else BLUE for f in c["in_seq_fleet"]])
    for i, s_ in enumerate(c["share_userops"]):
        ax.text(s_, i, f"  {pct(s_, 1)}", va="center", fontsize=8)
    ax.tick_params(axis="y", labelsize=8)
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: pct(v, 1)))
    ax.set_xlim(0, c["share_userops"].max() * 1.25)
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x", visible=True)
    ax.set_xlabel("UserOp 份额（前 15 个 bundler 地址；橙色 = 顺序编号子簇）")
    ax2 = axes[1]
    tot = market[market["bundler_type"] == "ALL"].iloc[0]
    vals = [tot[k] for k in KIND_NAMES]
    ax2.barh(list(KIND_NAMES.values())[::-1], vals[::-1], color=[BLUE if v > 0 else ORANGE for v in vals[::-1]], height=0.6)
    for i, v in enumerate(vals[::-1]):
        ax2.text(v, i, f" {v:+,.1f} ", va="center", ha="left" if v > 0 else "right", fontsize=8.5)
    ax2.axvline(0, color="#666666", lw=1)
    lim = max(abs(v) for v in vals) * 1.35
    ax2.set_xlim(-lim, lim * 0.6)
    ax2.grid(axis="y", visible=False)
    ax2.grid(axis="x", visible=True)
    ax2.set_xlabel("链上利润（ETH）= 收到的 actualGasCost 减 交易手续费")
    m = summary.set_index("metric")["value"]
    finish(fig, ax, f"按地址看 bundler 很分散（HHI {m['hhi_bundler_address']:,.0f}），但 {m['top_cluster_seq_fleet_n_addresses']:.0f} 个"
                    f"顺序编号的 0x4337… 地址合计 {pct(m['top_cluster_seq_fleet_share'], 0)}；全部 bundler 链上合计 "
                    f"{tot['profit_eth']:+,.0f} ETH",
           "顺序编号子簇 = 同一前缀后 3 位编号连续（同一运营方的主要证据，不是证明；共用的 paymaster 是公开服务，只算弱佐证）；"
           "利润不含链下收入。来源：sql_13、q7_*", tight=False)
    return fig


def run(con) -> list[dict]:
    setup()
    fail, reasons, market = (read_table(n) for n in ("sql_11_failure_rates.csv", "sql_12_revert_reasons.csv",
                                                     "sql_13_bundler_market.csv"))
    q1 = read_table("q1_summary.csv").set_index("metric")["value"]
    lb = label_bundlers(bundler_rows(market))
    write_table(bundler_clusters(lb), TABLES / "q7_bundler_clusters.csv")
    clusters = read_table("q7_bundler_clusters.csv")
    write_table(bundler_summary(market, lb, clusters), TABLES / "q7_bundler_summary.csv")
    bs = read_table("q7_bundler_summary.csv")
    save(plot_failure(fail, float(q1["userop_success_rate"])), "q6_failure_rates.png")
    save(plot_reasons(reasons), "q6_revert_reasons.png")
    save(plot_bundlers(lb, bs, market, labeler(con, "bundler")), "q7_bundler_market.png")

    f11, f12, f7 = SRC + "sql_11_failure_rates.csv", SRC + "sql_12_revert_reasons.csv", SRC + "q7_bundler_summary.csv"
    rows = []
    for key in ("eoa_7702 | v0.8", "eoa_7702 | v0.7", "smart_new | v0.7", "smart_new | v0.6",
                "contract_pre_window | v0.7", "existing_unverified | v0.7"):
        tag = key.replace(" | ", "_").replace(".", "")
        rows.append(kn(f"failure_rate_{tag}_excl_bots", fail, "failure_rate", "比例", f11,
                       f"UserOp 失败率（{key}，剔除机器人）", dimension="class_x_ep", version="excl_bots", key=key))
    rows.append(kn("failure_rate_no_paymaster", fail, "failure_rate", "比例", f11, "不用 paymaster 的 UserOp 失败率（含机器人）",
                   dimension="paymaster", version="raw", key="0x0000000000000000000000000000000000000000"))
    rows.append(kn("revert_top_reason_share_in_type", reasons, "share_in_type", "比例", f12,
                   "执行回滚原因第一名在 UserOperationRevertReason 中的占比", reason_type="UserOperationRevertReason", rank=1))
    for m, note in zip(bs["metric"], bs["note"]):
        u = ("ETH" if m.endswith("_eth") or "_eth_" in m else "美元" if "_usd" in m else "0–10000" if m.startswith("hhi")
             else "个" if m.startswith("n_") or m.endswith("_n_addresses") else "比例")
        rows.append(kn(f"q7_{m}", bs, "value", u, f7, note, metric=m))
    return rows

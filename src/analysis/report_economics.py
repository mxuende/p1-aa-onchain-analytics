"""问题 4 Gas 代付经济学 + 问题 5 代付 vs 留存 → 表、图、关键数字。

背景：
    Q4：谁在付 gas、每笔/每个活跃账户多少钱；如果 Aurora 代付新用户前 N 笔，每留住一个用户要花多少（单位经济）；
    Q5：首笔代付和留存的关系——按观察性研究处理（src/analysis/causal.py），只能说相关。
"""
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from config import TABLES
from src.analysis.causal import estimate_all, factory_weights, load_q5_frame, mixed_factories, policy_change_scan
from src.analysis.charts import BLUE, GRAY, finish, labeler, pct, save, setup
from src.analysis.economics import gas_regimes, observed_price_check, unit_economics
from src.analysis.run_sql import read_table, write_table
from src.common.key_numbers import kn
from src.common.plot_style import SERIES_COLORS

SRC = "outputs/tables/"
MODES = {"sponsored": "paymaster 代付", "token_paid": "用户用代币付", "self_paid": "账户自付（ETH）",
         "bundler_sponsored": "bundler 垫付（actualGasCost=0）"}


def receiver_dependency(con) -> pd.DataFrame:
    """token_paid 判定依赖的"paymaster 指定收款地址"：每个地址撑起了全部 UserOp 的多少（集中度风险）。"""
    return con.execute("""
        WITH t AS (SELECT SUM(n_userops) AS total FROM daily_entrypoint)
        SELECT r.paymaster, r.receiver, r.n_senders, r.n_userops,
               ROUND(r.n_userops * 1.0 / t.total, 6) AS share_of_all_ops,
               ROUND(SUM(r.n_userops) OVER (ORDER BY r.n_userops DESC, r.receiver) * 1.0 / t.total, 6) AS cum_share,
               ROW_NUMBER() OVER (ORDER BY r.n_userops DESC, r.receiver) AS rank
        FROM paymaster_receivers r CROSS JOIN t ORDER BY rank""").df()


def plot_payment_mix(mix):
    m = mix[mix.month != "ALL"].pivot(index="month", columns="payment_mode", values="share_of_ops")[list(MODES)]
    fig, ax = plt.subplots(figsize=(10, 5.2))
    bottom = np.zeros(len(m))
    for i, mode in enumerate(MODES):
        ax.bar(m.index, m[mode], bottom=bottom, width=0.6, color=SERIES_COLORS[i], label=MODES[mode],
               edgecolor="white", linewidth=2)
        for x, b, v in zip(m.index, bottom, m[mode]):
            if v > 0.07:                                  # 色块够大才在里面写数字（写不下的看图例和表格）
                ax.text(x, b + v / 2, pct(v, 0), ha="center", va="center", fontsize=8.5,
                        color="#0b0b0b" if i == 3 else "white")
        bottom += m[mode].to_numpy()
    ax.set_ylim(0, 1)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: pct(v, 0)))
    ax.set_ylabel("UserOp 笔数占比")
    ax.legend(loc="upper left", bbox_to_anchor=(1, 1), frameon=False)
    a = mix[mix.month == "ALL"].set_index("payment_mode")["share_of_ops"]
    finish(fig, ax, f"真正由 paymaster 代付的只占 {pct(a['sponsored'])} 的 UserOp；{pct(a['token_paid'])} 是用户用代币付 gas",
           "按笔统计、含疑似机器人；12 月只到 12 日。付费方式判定见 docs/methodology.md。来源：sql_04_payment_mode_mix.csv")
    return fig


def plot_unit_economics(ue):
    ue = ue[ue["first_op_ep"] == "ALL"]          # 图只画不分版本的总口径；同版本对比见 q4_unit_economics 的 first_op_ep 列
    fig, axes = plt.subplots(1, 2, figsize=(12, 5.2), sharey=True)
    titles = {"smart_new": "新部署的智能账户", "eoa_7702": "EOA + 7702 账户"}
    for ax, seg in zip(axes, titles):
        for rdef, color, label in (("d30", BLUE, "D30 当天仍活跃（严格）"), ("r30", SERIES_COLORS[2], "30 天内回访过（宽松）")):
            sub = ue[(ue.segment == seg) & (ue.retention_def == rdef)]
            obs = sub[sub.regime == "median_gas_p50"].sort_values("n")      # 主口径：gas 用量 × 中位数价格
            lo = sub[sub.regime == "low_gas_p10"].sort_values("n")
            hi = sub[sub.regime == "high_gas_p90"].sort_values("n")
            ax.fill_between(obs["n"], lo["cost_per_retained_usd"], hi["cost_per_retained_usd"], color=color, alpha=0.12,
                            linewidth=0)
            ax.plot(obs["n"], obs["cost_per_retained_usd"], color=color, marker="o", ms=5, label=label)
            ax.text(obs["n"].iloc[-1], obs["cost_per_retained_usd"].iloc[-1], f"  {obs['cost_per_retained_usd'].iloc[-1]:,.1f} 美元",
                    va="center", fontsize=9)
        ax.set_yscale("log")
        ax.set_xticks(sorted(ue["n"].unique()))
        ax.set_xlabel("Aurora 代付新用户的前 N 笔")
        ax.text(0, 1.01, titles[seg], transform=ax.transAxes, fontsize=10, va="bottom")
        ax.set_xlim(0, 24)
    axes[0].set_ylabel("每个留存用户的 gas 成本（美元，对数轴）")
    axes[0].yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{v:,.2f}" if v < 1 else f"{v:,.0f}"))
    axes[0].yaxis.set_minor_formatter(plt.NullFormatter())
    axes[0].legend(loc="upper left", frameon=False)
    k = ue[(ue.regime == "median_gas_p50") & (ue.n == 5)].set_index(["segment", "retention_def"])["cost_per_retained_usd"]
    fig.suptitle(f"代付前 5 笔：每个 D30 留存用户约 {k[('smart_new', 'd30')]:,.0f} 美元（智能账户）/ "
                 f"{k[('eoa_7702', 'd30')]:,.0f} 美元（7702）；按宽松口径约 {k[('smart_new', 'r30')]:,.1f} / "
                 f"{k[('eoa_7702', 'r30')]:,.1f} 美元", x=0.06, ha="left", fontsize=13)
    fig.text(0.06, 0.905, "实线 = gas 用量 × 窗口内每日 UserOp gas 价格中位数的中位数；色带 = P10–P90 价格；ETH 价固定为窗口中位数。"
                          "剔除疑似机器人。来源：q4_unit_economics.csv", fontsize=9, color="#666666")
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    return fig


def plot_effects(eff, within, name):
    order = [("naive", "all_factories", "r30", "朴素差（全部 factory）"),
             ("naive", "mixed_factories", "r30", "朴素差（混合代付的 factory）"),
             ("stratified_factory", "mixed_factories", "r30", "同一 factory 内分层"),
             ("matched_factory_week_d0", "mixed_factories", "r30", "精确匹配：factory×队列周×首日操作数"),
             ("matched_factory_week", "mixed_factories", "r30", "精确匹配：factory×队列周（不控制首日）"),
             ("regression_fe", "mixed_factories", "r30", "回归：factory + 队列周 + 首日操作数固定效应"),
             ("regression_fe_no_d0", "mixed_factories", "r30", "回归：factory + 队列周（不控制首日）"),
             ("regression_fe_factory_x_week", "mixed_factories", "r30", "回归：factory×队列周 + 首日操作数固定效应"),
             ("matched_factory_week_d0", "mixed_factories_control_incl_bundler_sponsored", "r30", "稳健性：对照组含 bundler 垫付")]
    rows = [eff[(eff.method == m) & (eff["sample"] == s) & (eff.outcome == o)].iloc[0] for m, s, o, _ in order]
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 6.2), gridspec_kw={"width_ratios": [1.25, 1]})
    fig.subplots_adjust(left=0.27, right=0.97, wspace=0.75, top=0.83, bottom=0.12)
    ax = axes[0]
    y = np.arange(len(rows))[::-1]
    for yi, r, (m, *_r) in zip(y, rows, order):
        color = GRAY if m == "naive" else BLUE
        ax.errorbar(r["estimate"], yi, xerr=[[r["estimate"] - r["ci_low"]], [r["ci_high"] - r["estimate"]]],
                    fmt="o", color=color, ms=7, capsize=3, lw=1.5)
        ax.text(r["ci_high"], yi, f"  {100 * r['estimate']:+.1f}pp", va="center", fontsize=8.5)
    ax.axvline(0, color="#666666", lw=1)
    ax.set_xlim(right=max(r["ci_high"] for r in rows) + 0.03)   # 给最右侧的数值标签留位置
    ax.xaxis.set_major_locator(plt.MultipleLocator(0.02))       # 刻度取整 2pp，避免 2.5pp 被四舍五入成“3pp”
    ax.set_yticks(y, [o[3] for o in order], fontsize=9)
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{100 * v:+.0f}pp"))
    ax.grid(axis="x", visible=True)
    ax.set_xlabel("首笔代付 减 用户自付：30 天内回访率之差（95% 置信区间）")
    w = within[within.is_mixed.astype(str) == "True"].sort_values("diff")
    ax2 = axes[1]
    y2 = np.arange(len(w))
    ax2.scatter(w["diff"], y2, s=np.clip(w["n_accounts"] / 40, 20, 300), color=BLUE, edgecolor="white", lw=2, zorder=3)
    ax2.axvline(0, color="#666666", lw=1)
    ax2.set_yticks(y2, [name(f) for f in w["factory"]], fontsize=8.5)
    ax2.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{100 * v:+.0f}pp"))
    ax2.xaxis.set_major_locator(plt.MultipleLocator(0.2))       # 刻度少一点，避免标签重叠
    ax2.grid(axis="x", visible=True)
    ax2.set_xlabel("各 factory 内部的差（点越大样本越多）")
    m = eff.set_index(["method", "sample", "outcome"])["estimate"]
    adj = eff[(eff.method != "naive") & (eff["sample"] == "mixed_factories") & (eff.outcome == "r30")]["estimate"]
    finish(fig, ax, f"朴素差 {100 * m[('naive', 'all_factories', 'r30')]:+.1f}pp；控制混杂后估计在 {100 * adj.min():+.1f} 到 "
                    f"{100 * adj.max():+.1f}pp 之间、各 factory 方向不一：没有稳健证据说明代付提高留存",
           "剔除疑似机器人的新部署智能账户，D30 已可观察；只在代付比例 10%–90% 的 factory 内比较。来源：q5_sponsorship_effect.csv、"
           "sql_10_sponsorship_within_factory.csv", tight=False)
    return fig


def run(con) -> list[dict]:
    setup()
    mix, first_n, seg = (read_table(n) for n in ("sql_04_payment_mode_mix.csv", "sql_06_first_n_ops_cost.csv",
                                                  "sql_09_retention_by_segment.csv"))
    regimes = gas_regimes(con)
    write_table(regimes, TABLES / "q4_gas_regimes.csv")
    write_table(unit_economics(first_n, seg, regimes), TABLES / "q4_unit_economics.csv")
    med = regimes.set_index("regime").loc["median_gas_p50"]
    write_table(observed_price_check(con, 5, med), TABLES / "q4_observed_vs_scenario.csv")
    write_table(receiver_dependency(con), TABLES / "q4_receiver_dependency.csv")
    q5 = load_q5_frame(con)
    write_table(estimate_all(q5), TABLES / "q5_sponsorship_effect.csv")
    main = q5[q5["first_op_payment_mode"].isin(["sponsored", "token_paid", "self_paid"])]
    write_table(factory_weights(main[main["factory"].isin(mixed_factories(main))]), TABLES / "q5_factory_weights.csv")
    write_table(policy_change_scan(con), TABLES / "q5_policy_change_scan.csv")
    ue, eff, rd = (read_table(n) for n in ("q4_unit_economics.csv", "q5_sponsorship_effect.csv",
                                            "q4_receiver_dependency.csv"))
    save(plot_payment_mix(mix), "q4_payment_mix.png")
    save(plot_unit_economics(ue), "q4_unit_economics.png")
    save(plot_effects(eff, read_table("sql_10_sponsorship_within_factory.csv"), labeler(con, "factory")),
         "q5_sponsorship_effect.png")

    f4, f5, f6, fu, fe, fr = (SRC + n for n in ("sql_04_payment_mode_mix.csv", "sql_05_gas_cost_per_active_account.csv",
                                                "sql_06_first_n_ops_cost.csv", "q4_unit_economics.csv",
                                                "q5_sponsorship_effect.csv", "q4_receiver_dependency.csv"))
    c5 = read_table("sql_05_gas_cost_per_active_account.csv")
    rows = [kn(f"payment_share_{m}", mix, "share_of_ops", "比例", f4, f"全窗口 {MODES[m]} 的 UserOp 占比（按笔）",
               month="ALL", payment_mode=m) for m in MODES]
    rows += [kn(f"avg_cost_usd_per_op_{m}", mix, "avg_cost_usd", "美元/笔", f4, f"全窗口 {MODES[m]} 每笔平均 gas 成本",
                month="ALL", payment_mode=m) for m in ("sponsored", "token_paid", "self_paid")]
    rows.append(kn("token_paid_top2_receivers_share_of_all_ops", rd, "cum_share", "比例", fr,
                   "token_paid 判定依赖的前 2 个 paymaster 指定收款地址（均为 Pimlico singleton paymaster v0.7）撑起的 UserOp 占全部的比例",
                   rank=2))
    for col, note in (("gas_usd_per_active_mean", "每个活跃账户当月 gas 成本均值"),
                      ("gas_usd_per_active_median", "每个活跃账户当月 gas 成本中位数"),
                      ("share_sponsored", "当月活跃账户的 UserOp 中 paymaster 代付的占比")):
        rows.append(kn(f"{col}_2026_11_excl_bots", c5, col, "美元" if "usd" in col else "比例", f5,
                       f"2026-11，剔除疑似机器人：{note}", month="2026-11", version="excl_bots"))
    for s in ("smart_new", "eoa_7702"):
        rows.append(kn(f"first_op_cost_usd_mean_{s}", first_n, "cost_usd_mean", "美元", f6,
                       f"新账户第 1 笔 UserOp 的平均 gas 成本（{s}，剔除机器人；智能账户含部署）",
                       account_class=s, version="excl_bots", population="all", first_op_ep="ALL", n=1))
        rows.append(kn(f"first_op_cost_usd_median_{s}", first_n, "cost_usd_median", "美元", f6,
                       f"新账户第 1 笔 UserOp 的 gas 成本中位数（{s}，剔除机器人）", account_class=s, version="excl_bots", population="all", first_op_ep="ALL", n=1))
        for n in (1, 5, 20):
            for rdef in ("d30", "r30"):
                rows.append(kn(f"cost_per_retained_{rdef}_n{n}_{s}", ue, "cost_per_retained_usd", "美元/留存用户", fu,
                               f"代付前 {n} 笔、中位数 gas 价格情景下每个留存用户（{rdef}）的成本（{s}）",
                               segment=s, first_op_ep="ALL", n=n, regime="median_gas_p50", retention_def=rdef))
            rows.append(kn(f"cost_per_new_user_n{n}_{s}", ue, "cost_per_new_user_usd", "美元/新用户", fu,
                           f"代付前 {n} 笔、中位数 gas 价格情景下每个新用户的成本（{s}）",
                           segment=s, first_op_ep="ALL", n=n, regime="median_gas_p50", retention_def="d30"))
        rows.append(kn(f"cost_per_retained_d30_n5_{s}_observed", ue, "cost_per_retained_usd", "美元/留存用户", fu,
                       f"代付前 5 笔、按链上记录的实际成本（bundler 垫付记为 0，会低估）每个 D30 留存用户的成本（{s}）",
                       segment=s, first_op_ep="ALL", n=5, regime="observed", retention_def="d30"))
        ov, fo = read_table("q4_observed_vs_scenario.csv"), SRC + "q4_observed_vs_scenario.csv"
        for col, unit, note in (("usd_per_gigagas_aggregate", "美元/10亿gas", "前 5 笔实付 gas 单价（总成本 ÷ 总 gas）"),
                                ("usd_per_gigagas_median_account", "美元/10亿gas", "前 5 笔实付 gas 单价的账户中位数"),
                                ("usd_per_gigagas_scenario_median", "美元/10亿gas", "主口径情景单价（中位数 gwei × ETH 中位价）"),
                                ("share_accounts_zero_cost", "比例", "前 5 笔链上记录成本为 0 的账户比例（bundler 垫付）"),
                                ("top1pct_accounts_cost_share", "比例", "成本最高的 1% 账户占前 5 笔总成本的比例")):
            rows.append(kn(f"q4_{col}_{s}", ov, col, unit, fo, f"{note}（{s}，剔除机器人）", segment=s))
        for ep in ("v0.6", "v0.7", "v0.8"):        # 同 EntryPoint 版本对比：只在该版本有足够样本时输出
            big = seg[(seg.dimension == "first_op_entry_point") & (seg.segment == s) & (seg.version == "excl_bots")
                      & (seg.key == ep) & (seg.n_d30 >= 1000)]                # 和留存图同一门槛：样本太小的组不报
            if not big.empty:
                rows.append(kn(f"cost_per_retained_d30_n5_{s}_{ep.replace('.', '')}", ue, "cost_per_retained_usd", "美元/留存用户",
                               fu, f"代付前 5 笔、中位数 gas 价格、首笔在 {ep} 上的 {s} 每个 D30 留存用户的成本",
                               segment=s, first_op_ep=ep, n=5, regime="median_gas_p50", retention_def="d30"))
        for regime in ("low_gas_p10", "high_gas_p90"):
            rows.append(kn(f"cost_per_retained_d30_n5_{s}_{regime}", ue, "cost_per_retained_usd", "美元/留存用户", fu,
                           f"代付前 5 笔、gas 价格情景 {regime} 下每个 D30 留存用户的成本（{s}）",
                           segment=s, first_op_ep="ALL", n=5, regime=regime, retention_def="d30"))
    for m, smp, o, tag in (("naive", "all_factories", "r30", "naive_all"), ("naive", "mixed_factories", "r30", "naive_mixed"),
                           ("stratified_factory", "mixed_factories", "r30", "stratified"),
                           ("matched_factory_week_d0", "mixed_factories", "r30", "matched"),
                           ("regression_fe", "mixed_factories", "r30", "regression"),
                           ("matched_factory_week", "mixed_factories", "r30", "matched_no_d0"),
                           ("regression_fe_no_d0", "mixed_factories", "r30", "regression_no_d0"),
                           ("regression_fe_factory_x_week", "mixed_factories", "r30", "regression_fxw"),
                           ("matched_factory_week_d0", "mixed_factories", "d7", "matched_d7")):
        for col in ("estimate", "ci_low", "ci_high"):
            rows.append(kn(f"q5_{tag}_{col}", eff, col, "比例差", fe, f"首笔代付 vs 用户自付的 {o} 差（{m}，{smp}）",
                           method=m, sample=smp, outcome=o))
    rows.append(kn("q5_n_mixed_factories", eff, "n_mixed_factories", "个", fe, "代付比例 10%–90% 且两组各 ≥30 人的 factory 数",
                   method="naive", sample="all_factories"))
    rows.append(kn("q5_matched_share_treated_supported", eff, "share_treated_supported", "比例", fe,
                   "精确匹配中找得到对照的代付账户比例（共同支撑）", method="matched_factory_week_d0",
                   sample="mixed_factories", outcome="r30"))
    # 解释匹配和回归的分歧：分别找出两种估计里权重最大的 factory，记下它的内部差和权重
    fw, fwn = read_table("q5_factory_weights.csv"), SRC + "q5_factory_weights.csv"
    for wcol, tag, label in (("att_weight", "att", "匹配（按代付人数加权）"), ("ols_weight", "ols", "回归（按 n·p·(1−p) 加权）")):
        top = fw.loc[fw[wcol].idxmax(), "factory"]
        for col, unit in ((wcol, "比例"), ("diff", "比例差")):
            rows.append(kn(f"q5_top_{tag}_weight_factory_{'weight' if col == wcol else 'diff'}", fw, col, unit, fwn,
                           f"{label}中权重最大的 factory（{top}）的{'权重' if col == wcol else '内部 r30 差'}", factory=top))
    return rows

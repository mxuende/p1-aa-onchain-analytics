"""问题 3（核心）留存：队列热力图、留存曲线、按账户实现分组 → 图和关键数字。

背景：
    新账户第 1/7/30 天还有多少在用？剔除机器人前后差多少？7702 账户和新部署的智能账户哪种留得住？
    口径（sql/08、sql/09）：队列日 = 部署日（7702 = 窗口内第一笔 UserOp 日，6 月缓冲期不进队列）；
    活跃 = 当天至少一笔成功 UserOp；Dn = 第 n 天当天活跃（点留存）；只对第 n 天已能观察到的账户计算（右删失）。
"""
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.colors import LinearSegmentedColormap

from config import COHORT_7702_START, RETENTION_DAYS, START_DATE
from src.analysis.charts import BLUE, GRAY, ORANGE, finish, labeler, pct, save, setup
from src.analysis.run_sql import read_table
from src.common.key_numbers import kn
from src.common.plot_style import SEQUENTIAL_BLUE, SERIES_COLORS

SRC = "outputs/tables/"
SEGMENTS = {"smart_new": "新部署的智能账户", "eoa_7702": "EOA + 7702 账户"}


def heatmap_matrix(ret: pd.DataFrame, segment, version="excl_bots") -> pd.DataFrame:
    """队列周 × n 的留存矩阵；第 n 天还观察不到的格子是 NaN（右删失，不画）。"""
    r = ret[(ret.segment == segment) & (ret.version == version) & (ret.cohort_week != "ALL")]
    return r.pivot(index="cohort_week", columns="day_n", values="retention").reindex(columns=list(RETENTION_DAYS))


# 每类账户队列的第一天：智能账户从窗口第一天起，7702 从缓冲期结束起（7 月 1 日是周三）
COHORT_START = {"smart_new": START_DATE, "eoa_7702": COHORT_7702_START}


def cohort_week_labels(weeks, segment):
    """队列周的行标签（MM-DD）。队列周按周一对齐；如果队列的第一天不是周一，第一行只含"第一天到周日"，
    这时标签写第一天而不是周一（否则 7702 的第一行会显示成 06-29，看起来像含了 6 月的账户）。"""
    start = COHORT_START[segment]
    return [max(str(w), start)[5:10] for w in weeks]


def plot_heatmaps(ret):
    cmap = LinearSegmentedColormap.from_list("seq_blue", ["#f4f9ff"] + SEQUENTIAL_BLUE)
    mats = {s: heatmap_matrix(ret, s) for s in SEGMENTS}
    vmax = np.nanpercentile(np.concatenate([m.to_numpy().ravel() for m in mats.values()]), 98)
    fig, axes = plt.subplots(1, 2, figsize=(12, 8.2), gridspec_kw={"wspace": 0.35})
    for ax, (seg, m) in zip(axes, mats.items()):
        im = ax.imshow(m.to_numpy(), cmap=cmap, vmin=0, vmax=vmax, aspect="auto")
        ax.set_xticks(range(m.shape[1]), [f"D{n}" for n in m.columns])
        ax.set_yticks(range(m.shape[0]), cohort_week_labels(m.index, seg), fontsize=8)
        ax.grid(False)
        for (i, j), v in np.ndenumerate(m.to_numpy()):      # 静态图没有悬停，用格内数字代替表格视图
            if not np.isnan(v):
                ax.text(j, i, f"{100 * v:.1f}", ha="center", va="center", fontsize=6.5,
                        color="white" if v > vmax * 0.55 else "#191919")
        ax.set_xlabel("队列日之后第 n 天")
        ax.text(0, 1.01, SEGMENTS[seg], transform=ax.transAxes, fontsize=10, va="bottom")
    axes[0].set_ylabel("队列周（周一，MM-DD）")
    cb = fig.colorbar(im, ax=axes, fraction=0.025, pad=0.02)
    cb.set_label("当天留存率（格内数字单位：%）")
    cb.ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: pct(v, 0)))
    allrow = ret[(ret.cohort_week == "ALL") & (ret.version == "excl_bots")].set_index(["segment", "day_n"])["retention"]
    fig.suptitle(f"剔除机器人后，D7 留存：智能账户 {pct(allrow[('smart_new', 7)])}、7702 账户 "
                 f"{pct(allrow[('eoa_7702', 7)])}；大部分账户第二天就不再回来", x=0.06, ha="left", y=0.99, fontsize=13)
    fig.text(0.06, 0.945, f"剔除疑似机器人；空白 = 第 n 天还在观察期之外（右删失）；7702 只含 7 月起的队列，"
                          f"第一行从 {COHORT_7702_START[5:]} 开始（不满一周）。来源：sql_08_cohort_retention.csv",
             fontsize=9, color="#666666")
    return fig


def plot_curves(ret):
    a = ret[ret.cohort_week == "ALL"]
    fig, ax = plt.subplots(figsize=(10, 5.2))
    styles = {("smart_new", "raw"): (GRAY, "智能账户（原始）"), ("smart_new", "excl_bots"): (BLUE, "智能账户（剔除机器人）"),
              ("eoa_7702", "raw"): ("#d9d9d9", "7702 账户（原始）"),
              ("eoa_7702", "excl_bots"): (SERIES_COLORS[2], "7702 账户（剔除机器人）")}
    for (seg, ver), (color, label) in styles.items():
        r = a[(a.segment == seg) & (a.version == ver)].sort_values("day_n")
        ax.plot(r["day_n"], r["retention"], color=color, marker="o", ms=4, label=label)
    ax.set_xscale("log")
    ax.set_xticks(list(RETENTION_DAYS), [f"D{n}" for n in RETENTION_DAYS])
    ax.minorticks_off()
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: pct(v, 0)))
    ax.set_ylim(bottom=0)
    ax.set_ylabel("当天留存率（全部队列合计）")
    ax.legend(frameon=False, loc="upper right")
    s = a.set_index(["segment", "version", "day_n"])["retention"]
    finish(fig, ax, f"剔除机器人让智能账户的 D7 留存从 {pct(s[('smart_new', 'raw', 7)])} 变为 "
                    f"{pct(s[('smart_new', 'excl_bots', 7)])}：不剔除会严重低估真实用户的留存",
           "点留存；横轴为对数刻度。来源：sql_08_cohort_retention.csv")
    return fig


def plot_by_factory(seg_tbl, name, min_n=300):
    f = seg_tbl[(seg_tbl.dimension == "factory") & (seg_tbl.version == "excl_bots") & (seg_tbl.n_d30 >= min_n)]
    f = f.nlargest(12, "n_accounts").sort_values("d7")       # 取账户数最多的 12 个，再按 D7 排序（不只挑表现好的）
    allv = seg_tbl[(seg_tbl.dimension == "all") & (seg_tbl.segment == "smart_new") & (seg_tbl.version == "excl_bots")]
    fig, ax = plt.subplots(figsize=(10, 5.8))
    y = np.arange(len(f))
    ax.barh(y, f["d7"], height=0.6, color=BLUE)
    for yi, v, n in zip(y, f["d7"], f["n_accounts"]):
        ax.text(v, yi, f" {pct(v)}（n={n:,}）", va="center", fontsize=8.5, zorder=4,
                bbox={"facecolor": "white", "edgecolor": "none", "pad": 0.3})
    avg = float(allv["d7"].iloc[0])
    ax.axvline(avg, color="#666666", ls=(0, (6, 4)), lw=1.5, zorder=2)
    ax.text(avg, len(f) - 0.4, f" 全部智能账户 {pct(avg)}", fontsize=9, color="#666666")
    ax.set_yticks(y, [name(k) for k in f["key"]], fontsize=9)
    ax.set_xlim(0, f["d7"].max() * 1.35)
    ax.xaxis.set_major_locator(plt.MultipleLocator(0.02))
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: pct(v, 0)))
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("D7 留存（剔除疑似机器人）")
    best, worst = f.iloc[-1], f.iloc[0]
    finish(fig, ax, f"账户数最多的 12 个账户实现，D7 留存从 {pct(worst['d7'])} 到 {pct(best['d7'])}（{name(best['key'])}）",
           f"剔除疑似机器人；D30 已可观察的账户数 ≥ {min_n}；factory 被多个 App 共用，差异反映的是用户群和 App，"
           "不只是钱包技术。来源：sql_09_retention_by_segment.csv")
    return fig


def ep_rows(seg_tbl, min_n=1000):
    """同口径比较：账户类别 × 首笔 EntryPoint 版本，剔除机器人，只留可观察 D30 的样本 ≥ min_n 的组。"""
    d = seg_tbl[(seg_tbl.dimension == "first_op_entry_point") & (seg_tbl.version == "excl_bots") & (seg_tbl.n_d30 >= min_n)]
    return d.sort_values(["key", "segment"]).reset_index(drop=True)


def plot_by_entrypoint(seg_tbl):
    d = ep_rows(seg_tbl)
    labels = [f"{'7702' if s == 'eoa_7702' else '智能账户'} · {k}" for s, k in zip(d["segment"], d["key"])]
    colors = [ORANGE if s == "eoa_7702" else BLUE for s in d["segment"]]
    fig, axes = plt.subplots(1, 3, figsize=(12, 4.6), sharey=True)
    fig.subplots_adjust(left=0.13, right=0.97, wspace=0.25, top=0.78, bottom=0.12)
    for ax, col in zip(axes, ("d1", "d7", "d30")):
        y = np.arange(len(d))[::-1]
        ax.barh(y, d[col], color=colors, height=0.6)
        for yi, v in zip(y, d[col]):
            ax.text(v, yi, f" {pct(v)}", va="center", fontsize=8.5)
        ax.set_yticks(y, labels, fontsize=9)
        ax.set_xlim(0, d[col].max() * 1.35)
        # 每个面板单独定刻度步长，避免 2.5% 被四舍五入成“2%”、D30 出现重复的“0%”
        step, dec = {"d1": (0.04, 0), "d7": (0.01, 0), "d30": (0.005, 1)}[col]
        ax.xaxis.set_major_locator(plt.MultipleLocator(step))
        ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _, dec=dec: pct(v, dec)))
        ax.grid(axis="y", visible=False)
        ax.grid(axis="x", visible=True)
        ax.set_xlabel(col.upper())
    e = d.set_index(["segment", "key"])["d30"]
    title = "按“账户类别 × 首笔 EntryPoint 版本”同口径比较留存"
    if ("eoa_7702", "v0.7") in e.index and ("smart_new", "v0.7") in e.index:
        title = (f"同在 v0.7 上，7702 账户 D30 {pct(e[('eoa_7702', 'v0.7')])}，新部署智能账户 {pct(e[('smart_new', 'v0.7')])}："
                 "版本不同的账户不能直接比")
    finish(fig, axes[0], title, "剔除疑似机器人；版本 = 首笔 UserOp 的 EntryPoint；只列可观察 D30 的账户 ≥ 1000 的组。"
                                "来源：sql_09_retention_by_segment.csv", tight=False)
    return fig


def run(con) -> list[dict]:
    setup()
    ret, seg = read_table("sql_08_cohort_retention.csv"), read_table("sql_09_retention_by_segment.csv")
    save(plot_heatmaps(ret), "q3_retention_heatmap.png")
    save(plot_curves(ret), "q3_retention_curves.png")
    save(plot_by_factory(seg, labeler(con, "factory")), "q3_retention_by_factory.png")
    save(plot_by_entrypoint(seg), "q3_retention_by_entrypoint.png")
    f8, f9 = SRC + "sql_08_cohort_retention.csv", SRC + "sql_09_retention_by_segment.csv"
    rows = []
    for s in SEGMENTS:
        for v in ("raw", "excl_bots"):
            for n in (1, 7, 30):
                rows.append(kn(f"retention_d{n}_{s}_{v}", ret, "retention", "比例", f8,
                               f"D{n} 点留存，{SEGMENTS[s]}，{v}，全部队列", segment=s, version=v, cohort_week="ALL",
                               day_n=n))
            rows.append(kn(f"cohort_size_{s}_{v}", ret, "cohort_size", "个账户", f8, f"留存队列账户数，{SEGMENTS[s]}，{v}",
                           segment=s, version=v, cohort_week="ALL", day_n=1))
            rows.append(kn(f"r30_{s}_{v}", seg, "r30", "比例", f9, f"30 天内回访率（第 1–30 天任意一天活跃），{SEGMENTS[s]}，{v}",
                           dimension="all", segment=s, version=v, key="ALL"))
    for r in ep_rows(seg).itertuples():          # 同口径：账户类别 × 首笔 EntryPoint 版本（剔除机器人）
        tag = f"{r.segment}_{r.key.replace('.', '')}_excl_bots"
        for col in ("d1", "d7", "d30", "r30"):
            rows.append(kn(f"retention_{col}_{tag}", seg, col, "比例", f9,
                           f"{col.upper()}，{SEGMENTS[r.segment]}，首笔在 {r.key} 上，剔除机器人",
                           dimension="first_op_entry_point", segment=r.segment, version="excl_bots", key=r.key))
        rows.append(kn(f"cohort_size_{tag}", seg, "n_accounts", "个账户", f9,
                       f"留存队列账户数，{SEGMENTS[r.segment]}，首笔在 {r.key} 上，剔除机器人",
                       dimension="first_op_entry_point", segment=r.segment, version="excl_bots", key=r.key))
    return rows

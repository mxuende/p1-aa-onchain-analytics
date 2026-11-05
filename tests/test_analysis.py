"""分析口径的测试：都在手工构造、能笔算答案的小例子上跑（不需要真实数据）。

1. 留存 SQL（sql/08）在手工小库上得到笔算的 Dn；
2. HHI（Python 函数和 sql/07）与手算一致；
3. 分层/匹配/回归在"已知真实效应"的合成数据上能还原效应，朴素差会被混杂拉偏；
4. 机器人规则在构造样例上判对（突发簇、活动拉新、量大但稳定、观察期不足、7702 簇、高频、节拍器）；
5. 7702 分类规则（accounts.py 与 sql/03 结果一致）；
6. 单位经济模型的换算。
"""
import pandas as pd
import pytest

from config import SQL_DIR
from src.analysis.accounts import build_account_flags
from src.analysis.causal import factory_weights, make_synthetic, naive_diff, regression_effect, stratified_att
from src.analysis.concentration import hhi
from src.analysis.economics import cost_per_retained, scenario_cost
from src.analysis.run_sql import run_sql_file
from tests.analysis_fixtures import ZERO, account, activity, bot_example_db, calendar, make_db


# ---------------------------------------------------------------- 1. 留存
def retention_db():
    """8 个账户的小库（观察期 2026-06-01 ~ 07-15）。预期值见 test_retention_sql_hand_example。"""
    con = make_db([], [], calendar("2026-06-01", "2026-07-15"))
    flags = pd.DataFrame([
        # sender, account_class, cohort_date, is_bot
        ("A", "smart_new", "2026-06-01", False), ("B", "smart_new", "2026-06-01", False),
        ("C", "smart_new", "2026-06-03", False), ("D", "smart_new", "2026-06-20", False),
        ("E", "smart_new", "2026-07-14", False), ("F", "smart_new", "2026-06-01", True),
        ("G", "eoa_7702", "2026-06-10", False), ("H", "existing_unverified", None, False),
    ], columns=["sender", "account_class", "cohort_date", "is_bot"])
    con.register("_f", flags)
    con.execute("CREATE TABLE account_flags AS SELECT sender, account_class, CAST(cohort_date AS DATE) AS cohort_date, "
                "is_bot FROM _f")
    rows = [activity(s, d) for s, d in [("A", "2026-06-02"), ("A", "2026-06-08"), ("A", "2026-07-01"),
                                        ("B", "2026-06-03"), ("D", "2026-06-21"), ("D", "2026-06-27"),
                                        ("E", "2026-07-15"), ("F", "2026-06-02"), ("G", "2026-06-11"),
                                        ("H", "2026-06-02")]]
    rows.append(activity("B", "2026-06-02", n_userops=2, n_success=0))   # 只有失败操作的一天不算活跃
    con.register("_d", pd.DataFrame(rows))
    con.execute("INSERT INTO account_daily SELECT * FROM _d")
    return con


def test_retention_sql_hand_example():
    r = run_sql_file(retention_db(), SQL_DIR / "08_cohort_retention.sql")

    def cell(segment, version, week, n):
        row = r[(r.segment == segment) & (r.version == version) & (r.cohort_week == week) & (r.day_n == n)]
        assert len(row) == 1
        return row.iloc[0]

    # 原始：D1 分母 A,B,C,D,E,F=6（E 的第 1 天 07-15 正好是最后一天），回来 A,D,E,F=4；B 的 06-02 只有失败操作
    assert cell("smart_new", "raw", "ALL", 1).retention == pytest.approx(4 / 6)
    # D7 分母去掉 E（07-21 超出观察期）=5，回来 A(06-08)、D(06-27)=2
    assert cell("smart_new", "raw", "ALL", 7).retention == pytest.approx(2 / 5)
    # D30 分母 A,B,C,F=4（D 的第 30 天 07-20 超出），回来 A(07-01)=1
    d30 = cell("smart_new", "raw", "ALL", 30)
    assert (d30.n_eligible, d30.n_retained, d30.retention) == (4, 1, pytest.approx(0.25))
    # 剔除机器人 F 后
    assert cell("smart_new", "excl_bots", "ALL", 1).retention == pytest.approx(3 / 5)
    assert cell("smart_new", "excl_bots", "ALL", 7).retention == pytest.approx(2 / 4)
    assert cell("smart_new", "excl_bots", "ALL", 30).retention == pytest.approx(1 / 3)
    # 周队列：06-01 这一周（A,B,C,F）D1 = 2/4；07-13 这一周第 7 天还看不到 → 分母 0、留存为空
    assert cell("smart_new", "raw", "2026-06-01", 1).retention == pytest.approx(0.5)
    late = cell("smart_new", "raw", "2026-07-13", 7)
    assert late.n_eligible == 0 and pd.isna(late.retention)
    # 7702 是单独的一条线；存量账户 H 不进任何队列
    assert cell("eoa_7702", "raw", "ALL", 1).retention == 1.0
    assert set(r.segment) == {"smart_new", "eoa_7702"}


def test_retention_split_by_first_op_entrypoint():
    """sql/09 必须能按"账户类别 × 首笔 EntryPoint 版本"拆开，7702 和智能账户才能同版本比较。

    构造：7702·v0.7 200 人第 30 天回来 50 人（25%）；7702·v0.8 100 人回来 10 人（10%）；智能账户·v0.7 100 人回来 20 人（20%）。
    只看总数，7702（60/300 = 20%）和智能账户（20%）一样；按版本拆开后，同在 v0.7 上 7702 更高。
    """
    con = make_db([], [], calendar("2026-06-01", "2026-07-15"))
    groups = [("eoa_7702", "v0.7", 200, 50), ("eoa_7702", "v0.8", 100, 10), ("smart_new", "v0.7", 100, 20)]
    flags, rows = [], []
    for cls, ep, n, back in groups:
        for i in range(n):
            s = f"{cls}{ep}{i}"
            flags.append((s, cls, None, "self_paid", ep, "2026-06-01", False))
            if i < back:
                rows.append(activity(s, "2026-07-01", version=ep))
    con.register("_f", pd.DataFrame(flags, columns=["sender", "account_class", "factory", "first_op_payment_mode",
                                                    "first_op_entry_point_version", "cohort_date", "is_bot"]))
    con.execute("CREATE TABLE account_flags AS SELECT * EXCLUDE (cohort_date), CAST(cohort_date AS DATE) AS cohort_date FROM _f")
    con.register("_d", pd.DataFrame(rows))
    con.execute("INSERT INTO account_daily SELECT * FROM _d")
    r = run_sql_file(con, SQL_DIR / "09_retention_by_segment.sql")
    r = r[r.version == "excl_bots"].set_index(["dimension", "segment", "key"])["d30"]
    assert r[("all", "eoa_7702", "ALL")] == pytest.approx(0.2) and r[("all", "smart_new", "ALL")] == pytest.approx(0.2)
    assert r[("first_op_entry_point", "eoa_7702", "v0.7")] == pytest.approx(0.25)
    assert r[("first_op_entry_point", "eoa_7702", "v0.8")] == pytest.approx(0.10)
    assert r[("first_op_entry_point", "smart_new", "v0.7")] == pytest.approx(0.20)


# ---------------------------------------------------------------- 2. HHI
def test_hhi_matches_hand_calculation():
    # 份额 0.5 / 0.3 / 0.2 → 10000 × (0.25 + 0.09 + 0.04) = 3800
    assert hhi([50, 30, 20]) == pytest.approx(3800)
    assert hhi([1]) == pytest.approx(10000)            # 垄断
    assert hhi([1] * 4) == pytest.approx(2500)         # 4 家平分
    assert hhi(pd.Series([0, 3, 1])) == pytest.approx(6250)


def test_hhi_sql_matches_hand_calculation():
    accts = [account("x1", "2026-06-02", "2026-06-02", "0xX"), account("x2", "2026-06-03", "2026-06-03", "0xX"),
             account("x3", "2026-06-04", "2026-06-04", "0xX"), account("y1", "2026-06-05", "2026-06-05", "0xY")]
    con = make_db(accts, [activity(a["sender"], str(a["first_op_date"])) for a in accts],
                  calendar("2026-06-01", "2026-06-30"))
    build_account_flags(con)
    con.execute("UPDATE account_flags SET is_bot = true WHERE sender = 'x3'")   # 假装 x3 是机器人
    r = run_sql_file(con, SQL_DIR / "07_factory_share_hhi.sql")
    raw = r[(r.scope == "new_accounts") & (r.version == "raw") & (r.month == "2026-06")]
    assert raw.hhi.iloc[0] == pytest.approx(6250)                  # 0.75² + 0.25²
    excl = r[(r.scope == "new_accounts") & (r.version == "excl_bots") & (r.month == "2026-06")]
    assert excl.hhi.iloc[0] == pytest.approx(10000 * 5 / 9, abs=0.01)   # (2/3)² + (1/3)²
    assert set(excl.factory) == {"0xX", "0xY"} and excl.share.sum() == pytest.approx(1)


# ---------------------------------------------------------------- 3. 匹配 / 回归还原已知效应
def test_estimators_recover_known_effect_on_synthetic_data():
    df = make_synthetic(n=40_000, effect=0.05)
    assert naive_diff(df)["estimate"] > 0.10                           # 混杂把朴素差拉偏一倍以上
    matched = stratified_att(df, ["factory", "cohort_week", "d0_bucket"])
    reg = regression_effect(df)
    for res in (matched, reg):
        assert res["estimate"] == pytest.approx(0.05, abs=0.015)
        assert res["ci_low"] < 0.05 < res["ci_high"]
    null = make_synthetic(n=40_000, effect=0.0)
    assert abs(stratified_att(null, ["factory", "cohort_week", "d0_bucket"])["estimate"]) < 0.015


def test_stratified_att_hand_example():
    # 层 a：代付 2 人回访率 1.0，对照 2 人 0.5 → 差 0.5；层 b：代付 1 人 0，对照 1 人 1 → 差 −1；
    # 层 c 只有代付者（没有对照）→ 丢弃。ATT = (2×0.5 + 1×(−1)) / 3 = 0
    df = pd.DataFrame({"s": list("aaaabbc"), "treated": [1, 1, 0, 0, 1, 0, 1], "r30": [1, 1, 1, 0, 0, 1, 1]})
    res = stratified_att(df, ["s"])
    assert res["estimate"] == pytest.approx(0.0)
    assert res["n_strata"] == 2 and res["share_treated_supported"] == pytest.approx(3 / 4)


def test_factory_weights_hand_example():
    # factory a：4 人里 1 人代付（p=1/4）；factory b：4 人里 2 人代付（p=1/2）
    # 匹配权重按代付人数：a=1/3, b=2/3；回归权重 ∝ n·p·(1−p)：a=0.75, b=1.0 → a=3/7, b=4/7
    df = pd.DataFrame({"factory": list("aaaabbbb"), "treated": [1, 0, 0, 0, 1, 1, 0, 0],
                       "r30": [1, 0, 0, 1, 0, 1, 1, 1]})
    w = factory_weights(df).set_index("factory")
    assert w.loc["a", "att_weight"] == pytest.approx(1 / 3) and w.loc["b", "att_weight"] == pytest.approx(2 / 3)
    assert w.loc["a", "ols_weight"] == pytest.approx(3 / 7) and w.loc["b", "ols_weight"] == pytest.approx(4 / 7)
    assert w.loc["a", "diff"] == pytest.approx(1 - 1 / 3) and w.loc["b", "diff"] == pytest.approx(0.5 - 1)


# ---------------------------------------------------------------- 4. 机器人规则
@pytest.fixture(scope="module")
def bot_flags():
    con = bot_example_db()
    clusters = build_account_flags(con)
    return con.execute("SELECT * FROM account_flags").df().set_index("sender"), clusters


def _flagged(flags, prefix):
    sub = flags[flags.index.str.startswith(prefix)]
    assert len(sub) > 0
    return sub


def test_burst_rule_on_constructed_examples(bot_flags):
    flags, clusters = bot_flags
    assert _flagged(flags, "bot0").flag_burst.all()                  # 突发 400 个、不回来 → 标记
    assert _flagged(flags, "e7702burst").flag_burst.all()            # 7702 的突发簇同样能抓到
    assert (_flagged(flags, "e7702burst").account_class == "eoa_7702").all()
    for prefix in ("camp0", "late0", "steady", "e7702_base"):
        assert not _flagged(flags, prefix).is_bot.any(), prefix     # 活动拉新 / 观察期不足 / 稳定大量 / 平时
    base = _flagged(flags, "bot_base")                                # 同一 factory 平时开的号：只有突发当天的被连带标记
    assert base.is_bot.sum() == 2
    assert set(clusters.loc[clusters.is_burst, "impl"]) == {"0xfacbot", "eoa_7702"}


def test_high_frequency_and_metronome_rules(bot_flags):
    flags, _ = bot_flags
    assert flags.loc["hf_yes"].bot_rule == "high_frequency" and not flags.loc["hf_no"].is_bot
    assert flags.loc["metro_yes"].bot_rule == "metronome"
    assert not flags.loc["metro_noisy"].is_bot and not flags.loc["metro_few"].is_bot
    assert flags.loc["hf_yes"].account_class == "existing_unverified"


# ---------------------------------------------------------------- 5. 7702 分类
def test_7702_classification_rule_and_sql_agree():
    """数据检查后放宽的规则：无部署、不是合约，并且（用过 v0.8+ 或 首笔在 type-4 交易里）→ eoa_7702。"""
    accts = [account("S1", "2026-06-02", deploy="2026-06-02", factory="0xF"),          # smart_new
             account("S2", "2026-06-10", version="v0.8"),                               # eoa_7702（v08plus），6 月 → 不进队列
             account("S3", "2026-07-05", version="v0.8"),                               # eoa_7702（v08plus），队列日 07-05
             account("S4", "2026-07-06", version="v0.8"),                               # 是合约（2025 年部署）
             account("S5", "2026-07-07", version="v0.7"),                               # 两条证据都没有 → 无法判定
             account("S6", "2026-07-08"),                                               # 窗口内创建但无部署事件
             account("S7", "2026-07-09", version="v0.7"),                               # 首笔在 type-4 → eoa_7702（type4_only）
             account("S8", "2026-07-10", version="v0.7"),                               # 首笔在 type-4，但是合约 → 合约优先
             account("S9", "2026-07-11", deploy="2026-07-11", factory="0xF"),           # 首笔在 type-4，但有部署 → smart_new
             account("S10", "2026-06-12", version="v0.6")]                              # v0.6 + type-4，6 月 → 不进队列
    daily = [activity(a["sender"], str(a["first_op_date"]), version=a["first_op_entry_point_version"]) for a in accts]
    contracts = [("S4", pd.Timestamp("2025-05-01"), 1), ("S6", pd.Timestamp("2026-07-08"), 2),
                 ("S8", pd.Timestamp("2025-04-01"), 3)]
    con = make_db(accts, daily, calendar("2026-06-01", "2026-07-31"), contracts=contracts,
                  type4=("S7", "S8", "S9", "S10"))
    build_account_flags(con)
    f = con.execute("SELECT * FROM account_flags").df().set_index("sender")
    assert f.account_class.to_dict() == {"S1": "smart_new", "S2": "eoa_7702", "S3": "eoa_7702",
                                         "S4": "contract_pre_window", "S5": "existing_unverified",
                                         "S6": "contract_no_deploy_event", "S7": "eoa_7702",
                                         "S8": "contract_pre_window", "S9": "smart_new", "S10": "eoa_7702"}
    assert f.rule_7702.dropna().to_dict() == {"S2": "v08plus", "S3": "v08plus", "S7": "type4_only",
                                              "S10": "type4_only"}
    assert pd.isna(f.loc["S2", "cohort_date"]) and str(f.loc["S3", "cohort_date"])[:10] == "2026-07-05"
    assert str(f.loc["S7", "cohort_date"])[:10] == "2026-07-09" and pd.isna(f.loc["S10", "cohort_date"])
    sql = run_sql_file(con, SQL_DIR / "03_account_classes_7702.sql").groupby("account_class")
    assert sql.n_senders.sum().to_dict() == f.account_class.value_counts().to_dict()
    assert sql.n_in_cohort.sum().to_dict()["eoa_7702"] == 2
    # 原规则（只认 v0.8+）做敏感性对照：只有 type-4 证据的 S7、S10 退回"无法判定"
    build_account_flags(con, rule_7702="v08_only")
    g = con.execute("SELECT sender, account_class FROM account_flags").df().set_index("sender").account_class
    assert g["S7"] == g["S10"] == "existing_unverified" and g["S3"] == "eoa_7702"


# ---------------------------------------------------------------- 6. 单位经济
def test_unit_economics_arithmetic():
    # 每个新用户代付成本 0.5 美元、留存率 2% → 每个留存用户 25 美元
    assert cost_per_retained(0.5, 0.02) == pytest.approx(25.0)
    assert pd.isna(cost_per_retained(0.5, 0.0))
    # 30 万 gas × 1 gwei × 3000 美元/ETH = 3e5 × 1e-9 × 3000 = 0.9 美元
    assert scenario_cost(300_000, 1.0, 3000.0) == pytest.approx(0.9)

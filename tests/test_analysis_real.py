"""在真实 processed 数据上的一致性检查（没有 data/processed 时整体跳过）。

解决什么问题：小例子测的是"口径写对了"；这里测的是"真实结果之间互相对得上"——
同一个数在不同 SQL / 不同模块里算出来必须一样，否则报告里的数字会自相矛盾。
1. 检测器在没写死地址的情况下抓到了已知批量开户的 factory；
2. sql/03 的独立分类和 account_flags 的账户数一致；
3. sql/09 的"全部"行和 sql/08 的 ALL 队列一致（D1/D7/D30）；
4. 每个 SQL 文件头都有"业务问题 / SQL 知识点 / 结果怎么读"，且 01–14 编号连续；
5. bots.py 里取的列名和 sql/14 的输出列一致。
"""
import re

import pandas as pd
import pytest

from config import PROCESSED, SQL_DIR, TABLES
from src.analysis.bots import RETURN_COL
from src.analysis.report_bots import VALIDATION_FACTORY

needs_data = pytest.mark.skipif(not any((PROCESSED / "account_first_ops").glob("*.parquet")),
                                reason="没有 data/processed（分析小表由 src.analysis.build_extra_processed 生成）")


def test_sql_headers_and_numbering():
    files = sorted(SQL_DIR.glob("*.sql"))
    assert [int(f.name[:2]) for f in files] == list(range(1, 15))
    for f in files:
        head = f.read_text(encoding="utf-8")[:3000]
        for key in ("业务问题", "SQL 知识点", "结果怎么读"):
            assert key in head, f"{f.name} 缺少 {key}"


def test_sql_14_has_return_column():
    assert re.search(rf"\b{RETURN_COL}\b", (SQL_DIR / "14_bot_burst_clusters.sql").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def con():
    from src.analysis.db import connect_analysis
    return connect_analysis()


@needs_data
def test_detector_catches_known_factory_without_hardcoding():
    v = pd.read_csv(TABLES / "q8_detector_validation.csv").iloc[0]
    assert v["share_known_factory_flagged"] >= 0.95
    rules = "".join(p.read_text(encoding="utf-8") for p in
                    [SQL_DIR / "14_bot_burst_clusters.sql", *(SQL_DIR.parent / "src" / "analysis").glob("bots.py")])
    assert VALIDATION_FACTORY not in rules.lower()   # 注释里提到前缀可以，规则里不能有完整地址


@needs_data
def test_sql03_matches_account_flags(con):
    s03 = pd.read_csv(TABLES / "sql_03_account_classes_7702.csv").groupby("account_class")["n_senders"].sum()
    flags = con.execute("SELECT account_class, COUNT(*) AS n FROM account_flags GROUP BY 1").df()
    assert s03.to_dict() == dict(zip(flags["account_class"], flags["n"]))


@needs_data
def test_sql09_all_rows_match_sql08():
    s08 = pd.read_csv(TABLES / "sql_08_cohort_retention.csv")
    s09 = pd.read_csv(TABLES / "sql_09_retention_by_segment.csv")
    for _, r in s09[s09["dimension"] == "all"].iterrows():
        for d in (1, 7, 30):
            x = s08[(s08.segment == r.segment) & (s08.version == r.version) & (s08.cohort_week == "ALL") & (s08.day_n == d)]
            assert x["retention"].iloc[0] == pytest.approx(r[f"d{d}"], abs=1e-6)
        assert x["cohort_size"].iloc[0] == r["n_accounts"]


@pytest.mark.skipif(not (TABLES / "key_numbers.csv").exists(), reason="尚未生成 key_numbers.csv")
def test_conclusions_only_use_existing_key_numbers():
    from src.analysis.conclusions import COLUMNS, conclusions
    c = conclusions()        # 引用了不存在的关键数字会 KeyError
    assert list(c.columns) == COLUMNS and len(c) == 8 and c.notna().all().all()


@needs_data
def test_7702_sensitivity_widened_matches_main_tables():
    """敏感性表里 widened 一列就是主口径：必须和 sql_08 / q1_summary 一致；原规则下 7702 只是放宽后的子集。"""
    sens = pd.read_csv(TABLES / "q1_7702_rule_sensitivity.csv").set_index("metric")
    s08 = pd.read_csv(TABLES / "sql_08_cohort_retention.csv")
    for d in (1, 7, 30):
        r = s08[(s08.segment == "eoa_7702") & (s08.version == "excl_bots") & (s08.cohort_week == "ALL") & (s08.day_n == d)]
        assert sens.loc[f"retention_d{d}", "widened"] == pytest.approx(r["retention"].iloc[0], abs=1e-6)
    q1 = pd.read_csv(TABLES / "q1_summary.csv").set_index("metric")["value"]
    assert sens.loc["ratio_7702_to_smart_new_from_jul", "widened"] == pytest.approx(q1["ratio_7702_to_smart_new_from_jul"])
    assert sens.loc["n_7702_senders", "v08_only"] < sens.loc["n_7702_senders", "widened"]


@needs_data
def test_type4_evidence_separates_7702_from_contracts():
    """放宽规则的依据要在数据里成立：真正的存量合约首笔几乎不在 type-4 交易里，type4_only 的 7702 全部在。"""
    s03 = pd.read_csv(TABLES / "sql_03_account_classes_7702.csv")
    pre = s03[s03.account_class == "contract_pre_window"]
    assert (pre.share_first_op_type4 * pre.n_senders).sum() / pre.n_senders.sum() < 0.01
    assert (s03.loc[s03.rule_7702 == "type4_only", "share_first_op_type4"] == 1).all()

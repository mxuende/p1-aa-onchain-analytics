"""
测试：DuckDB 仓库构建。
- 用两天半"假链上数据"（手工编码）构建一个小仓库，检查主键唯一、白名单、bundle 利润、增量、完整性校验；
- 如果本机已经构建过真实仓库（data/warehouse.duckdb），再对真实数据做同样的主键和合理性检查（否则跳过）。
"""
import duckdb
import pandas as pd
import pytest

from config import ENTRYPOINTS, UNISWAP_USDC_WETH_POOL, WAREHOUSE, ZERO_ADDRESS
from src.warehouse import build_warehouse as bw
from fake_chain import (addr, before_execution, deployed, h32, log_rows, revert, swap, transfer,
                        uoe, write_day)
from test_price import sqrt_price_for

EP06, EP07 = "0x5ff137d4b0fdcd49dca30c7cf57e578a026d2789", "0x0000000071727de22e5e9d8baf0edac6f37da032"
FAKE_EP = "0x7529abff0f8665a4e7fcd532d0f528090435d10e"
BUNDLER1, BUNDLER2 = addr(0xB1), addr(0xB2)
S1, S2, S3 = addr(0x51), addr(0x52), addr(0x53)
P_SPONSOR, P_TOKEN, FACTORY = addr(0xF0), addr(0xF1), addr(0xFAC)
USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
TX = {k: "0x" + k * 64 for k in "abcdef"}
GWEI = 10 ** 9
WINDOW = ("2026-06-01", "2026-06-02")     # 假数据的分析窗口（第 3 天没抽取完，不在窗口内）


def tx_row(h, frm, to, gas, price, status, block, ts):
    return {"hash": h, "from_address": frm, "to_address": to, "receipt_gas_used": gas,
            "receipt_effective_gas_price": price, "receipt_status": status, "transaction_type": 2,
            "block_number": block, "block_timestamp": ts}


def meta(day, lo, hi):
    return {"date": day, "log_rows": 1000, "log_min_block": lo, "log_max_block": hi,
            "tx_rows": 500, "tx_min_block": lo, "tx_max_block": hi}


def make_raw(raw, day2_min_block=200):
    """第 1 天：区块 100–199；第 2 天：区块 200–299；第 3 天：文件写了一半（没有 day_meta）。"""
    ts1, ts2, ts3 = (pd.Timestamp(f"2026-06-0{d} 12:00:00") for d in (1, 2, 3))
    logs1 = log_rows([
        (TX["a"], before_execution(EP07)),
        (TX["a"], deployed(EP07, h32(1), S1, FACTORY, P_SPONSOR)),
        (TX["a"], uoe(EP07, h32(1), S1, P_SPONSOR, 0, True, 3 * 10 ** 15, 150_000)),
        (TX["a"], revert(EP07, h32(2), S2, 5, "0x08c379a0" + "22" * 40)),
        (TX["a"], uoe(EP07, h32(2), S2, ZERO_ADDRESS, 5, False, 2 * 10 ** 15, 100_000)),
        (TX["b"], uoe(FAKE_EP, h32(9), S2, ZERO_ADDRESS, 6, True, 10 ** 18, 1)),     # 伪造：要被丢弃
        (TX["e"], uoe(EP06, h32(3), S3, P_TOKEN, 1, True, 10 ** 15, 90_000)),
        (TX["f"], swap(UNISWAP_USDC_WETH_POOL, -3_000_000_000, 10 ** 18, sqrt_price_for(3000), 1, 0)),
        (TX["f"], swap(UNISWAP_USDC_WETH_POOL, 9_300_000_000, -3 * 10 ** 18, sqrt_price_for(3100), 1, 0)),
    ], 150, ts1)
    transfers1 = log_rows([(TX["e"], transfer(USDC, S3, P_TOKEN, 2_000_000))], 150, ts1)
    txs1 = [tx_row(TX["a"], BUNDLER1, EP07, 200_000, 10 * GWEI, 1, 150, ts1),   # 手续费 2e15
            tx_row(TX["b"], BUNDLER2, FAKE_EP, 50_000, 10 * GWEI, 1, 150, ts1),
            tx_row(TX["c"], BUNDLER1, EP07, 30_000, 10 * GWEI, 0, 150, ts1),    # 失败的打包交易
            tx_row(TX["d"], addr(0xDD), EP06, 40_000, 10 * GWEI, 1, 150, ts1),  # 充值等非打包调用
            tx_row(TX["e"], BUNDLER2, EP06, 50_000, 10 * GWEI, 1, 150, ts1)]
    write_day(raw, "2026-06-01", logs1, transfers1, txs1,
              [{"date": "2026-06-01", "transaction_type": 2, "n_tx": 1000},
               {"date": "2026-06-01", "transaction_type": 4, "n_tx": 10}], meta("2026-06-01", 100, 199))

    logs2 = log_rows([
        (TX["a"].replace("a", "7"), uoe(EP07, h32(4), S1, P_SPONSOR, 1, True, 10 ** 15, 80_000)),
        (TX["a"].replace("a", "7"), uoe(EP06, h32(6), S2, ZERO_ADDRESS, 7, True, 10 ** 15, 80_000)),  # 同一笔交易里另一个 EntryPoint
        (TX["a"].replace("a", "7"), revert(EP07, h32(4), S1, 1, "", event="UserOperationPrefundTooLow")),
        (TX["f"].replace("f", "8"), swap(UNISWAP_USDC_WETH_POOL, -3_200_000_000, 10 ** 18,
                                         sqrt_price_for(3200), 1, 0)),
    ], 250, ts2)
    txs2 = [tx_row(TX["a"].replace("a", "7"), BUNDLER1, EP07, 100_000, 5 * GWEI, 1, 250, ts2)]
    write_day(raw, "2026-06-02", logs2, [], txs2, [{"date": "2026-06-02", "transaction_type": 2,
                                                    "n_tx": 900}], meta("2026-06-02", day2_min_block, 299))
    logs3 = log_rows([(TX["a"].replace("a", "9"), uoe(EP07, h32(5), S1, P_SPONSOR, 2, True, 1, 1))],
                     350, ts3)
    write_day(raw, "2026-06-03", logs3, [], [tx_row(TX["a"].replace("a", "9"), BUNDLER1, EP07, 1, 1, 1,
                                                    350, ts3)],
              [{"date": "2026-06-03", "transaction_type": 2, "n_tx": 1}], meta("2026-06-03", 300, 399),
              with_meta=False)


@pytest.fixture
def built(tmp_path):
    raw = tmp_path / "raw"
    make_raw(raw)
    db = tmp_path / "w.duckdb"
    summary = bw.build_warehouse(raw_dir=raw, db_path=db, processed_dir=tmp_path / "processed",
                                 sample_dir=tmp_path / "sample", tables_dir=tmp_path / "tables",
                                 window=WINDOW)
    con = duckdb.connect(str(db))
    yield con, summary, raw, db, tmp_path
    con.close()


def q(con, sql):
    return con.execute(sql).fetchall()


def assert_primary_keys_unique(con):
    for table, cols in bw.PRIMARY_KEYS.items():
        key = ", ".join(cols)
        dup = q(con, f"SELECT count(*) FROM (SELECT {key} FROM {table} GROUP BY {key} HAVING count(*) > 1)")
        nulls = q(con, f"SELECT count(*) FROM {table} WHERE " + " OR ".join(f"{c} IS NULL" for c in cols))
        assert dup[0][0] == 0, f"{table} 主键重复"
        assert nulls[0][0] == 0, f"{table} 主键有空值"


def test_warehouse_pk_unique(built):
    con, summary, *_ = built
    assert_primary_keys_unique(con)
    assert summary["days_loaded"] == ["2026-06-01", "2026-06-02"]   # 第 3 天没有 day_meta，不处理
    assert q(con, "SELECT count(*) FROM userops") == [(5,)]          # 第 1 天 3 个 + 第 2 天 2 个
    assert q(con, "SELECT count(*) FROM account_deployments") == [(1,)]
    assert q(con, "SELECT reason_type, count(*) FROM revert_reasons GROUP BY 1 ORDER BY 1") == [
        ("UserOperationPrefundTooLow", 1), ("UserOperationRevertReason", 1)]


def test_only_whitelisted_entrypoints_in_warehouse(built):
    con, *_ = built
    eps = {r[0] for r in q(con, "SELECT DISTINCT entry_point FROM userops")}
    assert eps <= set(ENTRYPOINTS) and h32(9) not in {r[0] for r in q(con, "SELECT user_op_hash FROM userops")}


def test_userop_big_numbers_and_types(built):
    con, *_ = built
    row = q(con, f"SELECT success, actual_gas_cost_wei, typeof(actual_gas_cost_wei), entry_point_version, "
                 f"date FROM userops WHERE user_op_hash = '{h32(2)}'")[0]
    assert row[0] is False and row[1] == 2 * 10 ** 15 and row[2] == "HUGEINT" and row[3] == "v0.7"
    assert str(row[4]) == "2026-06-01"


def test_bundle_economics(built):
    con, *_ = built
    rows = {r[0]: r[1:] for r in q(con, "SELECT tx_hash, n_userops, tx_fee_wei, bundler_profit_wei, status "
                                        "FROM bundles")}
    assert rows[TX["a"]] == (2, 2 * 10 ** 15, 3 * 10 ** 15, 1)      # 收入 5e15 − 手续费 2e15
    assert rows[TX["c"]] == (0, 3 * 10 ** 14, -3 * 10 ** 14, 0)     # 失败交易：n_userops=0，纯亏手续费
    assert TX["b"] not in rows and TX["d"] not in rows               # 伪造 EntryPoint / 非打包调用
    # 一笔交易里有两个 EntryPoint 的 UserOp：仍然只算一个 bundle，entry_point 标为 multiple
    multi = q(con, "SELECT n_userops, n_entry_points, entry_point FROM bundles WHERE tx_hash = '0x" + "7" * 64 + "'")
    assert multi == [(2, 2, "multiple")]


def test_eth_price_and_tx_types(built):
    con, *_ = built
    prices = dict(q(con, "SELECT strftime(date, '%Y-%m-%d'), eth_usd FROM eth_price_daily"))
    assert prices["2026-06-01"] == pytest.approx(3075.0) and prices["2026-06-02"] == pytest.approx(3200.0)
    assert q(con, "SELECT sum(n_tx) FROM tx_type_daily") == [(1910,)]


def test_paymaster_types(built):
    con, *_ = built
    types = {r[0]: r[1:] for r in q(con, "SELECT paymaster, paymaster_type, "
                                         "share_with_sender_to_paymaster_transfer FROM paymaster_types")}
    assert types[P_TOKEN] == ("token_paid", 1.0)
    assert types[P_SPONSOR] == ("sponsored", 0.0)
    modes = dict(q(con, "SELECT user_op_hash, payment_mode FROM userop_payment"))
    assert modes == {h32(1): "sponsored", h32(2): "self_paid", h32(3): "token_paid", h32(4): "sponsored",
                     h32(6): "self_paid"}


def test_zero_gas_price_is_bundler_sponsored():
    """没有 paymaster、但 actualGasCost = 0 的 UserOp（账户把 gas 价格设成 0）：账户没有通过 EntryPoint 支付 gas，
    打包交易的 gas 由 bundler 先垫付 → 不能算"账户自付"，单独归为 bundler_sponsored
    （账户可能在执行过程中另外给 bundler/收费地址转了钱，见 bundler_sponsored_check）。"""
    from src.warehouse.derived import build_payment_tables
    con = duckdb.connect()
    con.execute(bw.SCHEMA_SQL.read_text(encoding="utf-8"))
    for h, wei in (("h_zero", 0), ("h_paid", 10 ** 15)):
        con.execute("INSERT INTO userops (user_op_hash, sender, paymaster, actual_gas_cost_wei, tx_hash, date) "
                    f"VALUES ('{h}', '{S1}', '{ZERO_ADDRESS}', {wei}, '{TX['a']}', DATE '2026-06-01')")
    build_payment_tables(con)
    modes = dict(q(con, "SELECT user_op_hash, payment_mode FROM userop_payment"))
    assert modes == {"h_zero": "bundler_sponsored", "h_paid": "self_paid"}


def test_incremental_rebuild_is_idempotent(built):
    con, summary, raw, db, tmp = built
    before = {t: q(con, f"SELECT count(*) FROM {t}")[0][0] for t in bw.PRIMARY_KEYS}
    con.close()
    again = bw.build_warehouse(raw_dir=raw, db_path=db, processed_dir=tmp / "processed",
                               sample_dir=tmp / "sample", window=WINDOW)
    assert again["days_loaded"] == []                                    # 没有新的一天，不重复加载
    # 第 3 天抽取完成（day_meta 出现）→ 只增量加载第 3 天
    pd.DataFrame([meta("2026-06-03", 300, 399)]).to_parquet(raw / "day_meta" / "date=2026-06-03.parquet")
    third = bw.build_warehouse(raw_dir=raw, db_path=db, processed_dir=tmp / "processed",
                               sample_dir=tmp / "sample", window=("2026-06-01", "2026-06-03"))
    assert third["days_loaded"] == ["2026-06-03"]
    con2 = duckdb.connect(str(db))
    after = {t: q(con2, f"SELECT count(*) FROM {t}")[0][0] for t in bw.PRIMARY_KEYS}
    assert after["userops"] == before["userops"] + 1
    assert_primary_keys_unique(con2)
    con2.close()


def test_processed_exports(built):
    con, summary, raw, db, tmp = built
    files = {p.relative_to(tmp / "processed").as_posix() for p in (tmp / "processed").rglob("*.parquet")}
    assert {"daily_entrypoint.parquet", "daily_paymaster.parquet", "daily_bundler.parquet",
            "daily_factory.parquet", "accounts.parquet", "account_daily/month=2026-06.parquet"} <= files
    acc = pd.read_parquet(tmp / "processed" / "account_daily" / "month=2026-06.parquet")
    assert len(acc) == q(con, "SELECT count(DISTINCT (sender, date)) FROM userops")[0][0]
    assert (tmp / "sample" / "userops.csv").exists()


def test_processed_gas_sums_are_exact():
    """汇总表里的 gas 费要先按整数 wei 求和、再换算成 ETH。
    如果先换成小数再相加（0.1 + 0.2 = 0.30000000000000004），并行求和时相加顺序不同，
    每次导出的结果在最后几位会不一样，提交到 git 的 processed 文件就无法逐字节复现。"""
    from src.warehouse.export_processed import ACCOUNT_DAILY_SQL, DAILY_SQL
    con = duckdb.connect()
    con.execute(bw.SCHEMA_SQL.read_text(encoding="utf-8"))
    con.execute("CREATE TABLE userop_payment (user_op_hash VARCHAR, payment_mode VARCHAR)")
    for i, wei in enumerate([10 ** 17, 2 * 10 ** 17]):
        con.execute("INSERT INTO userops (user_op_hash, sender, paymaster, success, actual_gas_cost_wei, "
                    "entry_point_version, block_number, log_index, block_ts, date) VALUES "
                    f"('h{i}', '{S1}', '{ZERO_ADDRESS}', true, {wei}, 'v0.7', 1, {i}, "
                    "TIMESTAMP '2026-06-01 01:00:00', DATE '2026-06-01')")
        con.execute(f"INSERT INTO userop_payment VALUES ('h{i}', 'self_paid')")
    con.execute("INSERT INTO eth_price_daily (date, eth_usd) VALUES (DATE '2026-06-01', 3000.0)")
    for sql in (DAILY_SQL["daily_entrypoint"], ACCOUNT_DAILY_SQL.format(month="2026-06")):
        eth, usd = con.execute(f"SELECT gas_cost_eth, gas_cost_usd FROM ({sql})").fetchone()
        assert eth == 0.3 and usd == 900.0


def test_completeness_gap_raises(tmp_path):
    raw = tmp_path / "raw"
    make_raw(raw, day2_min_block=210)          # 第 1 天到 199，第 2 天从 210 开始 → 缺了 200–209
    kwargs = dict(raw_dir=raw, db_path=tmp_path / "w.duckdb", processed_dir=tmp_path / "p",
                  sample_dir=tmp_path / "s", window=WINDOW)
    with pytest.raises(bw.CompletenessError, match="2026-06-01"):
        bw.build_warehouse(**kwargs)
    summary = bw.build_warehouse(**kwargs, allow_gaps=True)
    gaps = summary["block_gaps"]                # 交易和日志的区块范围各报一次
    assert {g["kind"] for g in gaps} == {"tx", "log"} and {g["after_date"] for g in gaps} == {"2026-06-01"}
    assert gaps[0]["expected_min_block"] == 200 and gaps[0]["actual_min_block"] == 210


# ------------------------------------------------------------ 真实仓库（存在时才检查）
@pytest.mark.skipif(not WAREHOUSE.exists(), reason="还没有构建真实仓库 data/warehouse.duckdb")
def test_real_warehouse_sanity():
    con = duckdb.connect(str(WAREHOUSE), read_only=True)
    assert_primary_keys_unique(con)
    eps = {r[0] for r in q(con, "SELECT DISTINCT entry_point FROM userops")}
    assert eps <= set(ENTRYPOINTS)
    lo, hi = q(con, "SELECT min(eth_usd), max(eth_usd) FROM eth_price_daily")[0]
    assert 1000 < lo <= hi < 10000                                   # ETH 价格在合理区间
    # 两种算法交叉验证：成交量加权均价 vs sqrtPriceX96 中位数。币种顺序或小数位搞错会差好几个数量级；
    # 大额冲击成交会把加权均价拉偏几个百分点 —— 差 > 2% 时改用中位数，所以最终价格与中位数的差异必须 ≤ 2%
    worst, typical = q(con, "SELECT max(abs(eth_usd / eth_usd_sqrt_median - 1)), "
                            "median(abs(eth_usd_vwap / eth_usd_sqrt_median - 1)) FROM eth_price_daily")[0]
    assert worst <= 0.02 + 1e-12 and typical < 0.01
    assert q(con, "SELECT count(*) FROM userops WHERE CAST(block_ts AS DATE) <> date") == [(0,)]
    con.close()


def test_designated_receiver_rule(tmp_path):
    """ERC-20 paymaster 把代币收进另一个金库地址：金额≈gas 费 → token_paid；
    被代付的应用里用户给商户付 100 USDC（金额远大于 gas 费）→ 仍然是 sponsored。"""
    p_treasury, treasury = addr(0xE1), addr(0xE2)
    p_app, merchant = addr(0xA1), addr(0xA2)
    ts = pd.Timestamp("2026-06-01 08:00:00")
    gas_wei = 10 ** 15                          # 0.001 ETH × 3000 美元 = 3 美元
    entries, transfers, txs = [], [], []
    for i in range(25):
        for pm, to, usdc in ((p_treasury, treasury, 3_210_000), (p_app, merchant, 100_000_000)):
            tx = "0x" + format(i * 2 + (pm == p_app), "064x")
            sender = addr(0x1000 + i * 2 + (pm == p_app))
            entries.append((tx, uoe(EP07, tx.replace("0x0", "0x9"), sender, pm, i, True, gas_wei, 1)))
            transfers.append((tx, transfer(USDC, sender, to, usdc)))
            txs.append(tx_row(tx, BUNDLER1, EP07, 1, 1, 1, 150, ts))
    entries.append((TX["f"], swap(UNISWAP_USDC_WETH_POOL, -3_000_000_000, 10 ** 18, sqrt_price_for(3000), 1, 0)))
    raw = tmp_path / "raw"
    write_day(raw, "2026-06-01", log_rows(entries, 150, ts), log_rows(transfers, 150, ts), txs,
              [{"date": "2026-06-01", "transaction_type": 2, "n_tx": 1}], meta("2026-06-01", 100, 199))
    bw.build_warehouse(raw_dir=raw, db_path=tmp_path / "w.duckdb", processed_dir=None, sample_dir=None,
                       window=("2026-06-01", "2026-06-01"))
    con = duckdb.connect(str(tmp_path / "w.duckdb"))
    assert q(con, "SELECT paymaster, receiver FROM paymaster_receivers") == [(p_treasury, treasury)]
    types = dict(q(con, "SELECT paymaster, paymaster_type FROM paymaster_types"))
    assert types == {p_treasury: "token_paid", p_app: "sponsored"}
    con.close()

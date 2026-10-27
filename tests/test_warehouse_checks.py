"""
测试：仓库构建的"防御性检查"（自查复盘后补充的问题）。
- 完整性闸门：窗口内缺任何一天（包括首尾两端）、或某天的转账还是旧版抽取器抽的 → 报错，而且不导出 processed / sample；
- 超过 int64 的 actualGasUsed 不能让整天加载失败；新版抽取器的 day_meta 多了 n_transfers 列；
- data/sample 是"同一天、能互相关联"的切片；
- 付费方式汇总表（outputs/tables）和 bundler_sponsored 的转账核查；
- 真实仓库（存在时才检查）：转账补抽之后，ERC-20 paymaster 的付费方式要判对。
"""
import duckdb
import pandas as pd
import pytest

from config import WAREHOUSE, ZERO_ADDRESS
from src.warehouse import build_warehouse as bw
from src.warehouse.derived import build_payment_tables, payment_summaries
from fake_chain import addr, h32, log_rows, uoe, write_day
from test_warehouse import BUNDLER1, EP07, S1, USDC, built, meta, q, tx_row  # noqa: F401（built 是 fixture）


def one_day(raw, day, lo, gas_used=80_000, transfers_v2=True, **meta_extra):
    """写一天只有 1 个 UserOp 的假数据，区块号 lo … lo+99。"""
    ts = pd.Timestamp(f"{day} 12:00:00")
    tx = "0x" + format(lo, "064x")
    logs = log_rows([(tx, uoe(EP07, h32(lo), S1, ZERO_ADDRESS, lo, True, 10 ** 15, gas_used))], lo + 50, ts)
    write_day(raw, day, logs, [], [tx_row(tx, BUNDLER1, EP07, 100_000, 10 ** 9, 1, lo + 50, ts)],
              [{"date": day, "transaction_type": 2, "n_tx": 1}], {**meta(day, lo, lo + 99), **meta_extra},
              transfers_v2=transfers_v2)


def build(tmp_path, window, **kwargs):
    return bw.build_warehouse(raw_dir=tmp_path / "raw", db_path=tmp_path / "w.duckdb",
                              processed_dir=tmp_path / "processed", sample_dir=tmp_path / "sample",
                              window=window, **kwargs)


def test_gas_used_above_int64_and_new_day_meta_column(tmp_path):
    """真实数据里有 actualGasUsed = 7.5e16 的 UserOp（gas 价格为 0 时数值不受约束）；超过 2^63 也不能让整天加载失败。
    新版抽取器：day_meta 多了 n_transfers 列、不写 transfers_v2_done 标记（转账本来就是完整的）。"""
    huge = 2 ** 64 + 7
    one_day(tmp_path / "raw", "2026-06-01", 100, gas_used=huge, transfers_v2=False, n_transfers=0)
    build(tmp_path, ("2026-06-01", "2026-06-01"))
    con = duckdb.connect(str(tmp_path / "w.duckdb"))
    assert q(con, "SELECT CAST(actual_gas_used AS VARCHAR) FROM userops") == [(str(huge),)]
    assert q(con, "SELECT n_transfers FROM day_meta") == [(0,)]
    con.close()


def test_missing_day_raises_before_export(tmp_path):
    raw = tmp_path / "raw"
    one_day(raw, "2026-06-01", 100)
    one_day(raw, "2026-06-03", 300)            # 缺 2026-06-02
    with pytest.raises(bw.CompletenessError, match="2026-06-02"):
        build(tmp_path, ("2026-06-01", "2026-06-03"))
    assert not (tmp_path / "processed").exists() and not (tmp_path / "sample").exists()
    summary = build(tmp_path, ("2026-06-01", "2026-06-03"), allow_gaps=True)
    assert summary["missing_days"] == ["2026-06-02"]
    assert (tmp_path / "processed" / "daily_entrypoint.parquet").exists()


def test_window_ends_are_checked(tmp_path):
    one_day(tmp_path / "raw", "2026-06-01", 100)
    with pytest.raises(bw.CompletenessError, match="2026-05-31"):
        build(tmp_path, ("2026-05-31", "2026-06-02"))
    summary = build(tmp_path, ("2026-05-31", "2026-06-02"), allow_gaps=True)
    assert summary["missing_days"] == ["2026-05-31", "2026-06-02"]


def test_old_transfer_extraction_raises(tmp_path):
    """旧版抽取器漏了大部分转账；这一天既没有补抽标记、day_meta 里也没有 n_transfers → 不能用。"""
    raw = tmp_path / "raw"
    one_day(raw, "2026-06-01", 100, transfers_v2=False)
    with pytest.raises(bw.CompletenessError, match="转账"):
        build(tmp_path, ("2026-06-01", "2026-06-01"))
    # 补抽完成（标记出现）→ 原始文件指纹变化，这一天重新加载，检查通过
    (raw / "transfers_v2_done").mkdir()
    pd.DataFrame({"date": ["2026-06-01"], "n_transfers": [0]}).to_parquet(
        raw / "transfers_v2_done" / "date=2026-06-01.parquet")
    summary = build(tmp_path, ("2026-06-01", "2026-06-01"))
    assert summary["days_loaded"] == ["2026-06-01"] and summary["stale_transfer_days"] == []


def test_samples_are_one_coherent_day(built):
    """样例取同一天、按区块顺序的一段完整交易：各表的行能互相关联（JOIN 得上）。"""
    con, summary, raw, db, tmp = built
    s = {p.stem: pd.read_csv(p, dtype=str) for p in (tmp / "sample").glob("*.csv")}
    assert all(len(df) <= 1000 for df in s.values())
    dates = {d for df in s.values() if "date" in df.columns for d in df["date"]}
    assert dates == {"2026-06-01"}                 # 假数据里没有 SAMPLE_DATE → 取 UserOp 最多的一天
    ops, bundles = s["userops"], s["bundles"]
    assert set(ops["tx_hash"]) <= set(bundles["tx_hash"])
    per_tx = ops.groupby("tx_hash").size()
    with_ops = bundles[bundles["n_userops"].astype(int) > 0]
    assert all(per_tx[t] == int(n) for t, n in zip(with_ops["tx_hash"], with_ops["n_userops"]))
    for table in ("account_deployments", "revert_reasons"):
        assert len(s[table]) and set(s[table]["user_op_hash"]) <= set(ops["user_op_hash"])
    assert len(s["token_transfers"]) and set(s["token_transfers"]["tx_hash"]) <= set(bundles["tx_hash"])
    assert set(s["userop_payment"]["user_op_hash"]) == set(ops["user_op_hash"])
    assert set(s["paymaster_types"]["paymaster"]) <= set(ops["paymaster"])
    assert len(s["eth_price_daily"]) == 1 and (bundles["status"] == "0").any()   # 失败的打包交易也在切片里


def test_payment_summaries():
    """bundler_sponsored 的核查：账户在同一笔交易里有没有另外给 bundler / 其他地址转 ERC-20。"""
    con = duckdb.connect()
    con.execute(bw.SCHEMA_SQL.read_text(encoding="utf-8"))
    merchant = addr(0xA2)
    for i, to in enumerate([BUNDLER1, merchant, None]):
        tx = "0x" + format(i + 1, "064x")
        con.execute("INSERT INTO userops (user_op_hash, sender, paymaster, actual_gas_cost_wei, tx_hash, date) "
                    f"VALUES ('h{i}', '{S1}', '{ZERO_ADDRESS}', 0, '{tx}', DATE '2026-06-01')")
        con.execute("INSERT INTO bundles (tx_hash, bundler, n_userops, tx_fee_wei, date) "
                    f"VALUES ('{tx}', '{BUNDLER1}', 1, {10 ** 15}, DATE '2026-06-01')")
        if to:
            con.execute("INSERT INTO token_transfers (tx_hash, log_index, token, from_addr, to_addr, amount_raw, "
                        f"date) VALUES ('{tx}', 0, '{USDC}', '{S1}', '{to}', 3000000, DATE '2026-06-01')")
    build_payment_tables(con)
    out = payment_summaries(con)
    mix = out["payment_mode_mix"]
    assert mix.loc[mix["payment_mode"] == "bundler_sponsored", "n_userops"].tolist() == [3]
    check = out["bundler_sponsored_check"].set_index("metric")["n_userops"].to_dict()
    assert check["bundler_sponsored_userops"] == 3
    assert check["sender_erc20_out_same_tx"] == 2
    assert check["sender_erc20_to_bundler"] == 1
    assert check["sender_stablecoin_to_fee_collector"] == 0      # 只有 1 个账户，达不到"收费地址"的门槛


# ------------------------------------------------------------ 真实仓库（存在时才检查）
PIMLICO_V07 = "0x777777777777aec03fd955926dbf81597e66834c"
ERC20_PM = "0x7a956fd329d0c616f2d1dde98bb35694f397df46"
USDC_PM = "0x0578cfb241215b77442a541325d6a4e6dfe700ec"
REFUND_WITHOUT_PULL_SQL = f"""
    WITH x AS (
        SELECT u.user_op_hash,
               bool_or(t.from_addr = u.paymaster AND t.to_addr = u.sender) AS refund,
               bool_or(t.from_addr = u.sender AND t.to_addr = u.paymaster) AS pull
        FROM userops u JOIN token_transfers t ON t.tx_hash = u.tx_hash
        WHERE u.paymaster = '{USDC_PM}' GROUP BY 1)
    SELECT count(*) FILTER (WHERE refund AND NOT pull) / count(*) FILTER (WHERE refund) FROM x"""


@pytest.mark.skipif(not WAREHOUSE.exists(), reason="还没有构建真实仓库 data/warehouse.duckdb")
def test_real_token_transfers_complete():
    """旧版抽取器只在同一个 row group 里匹配转账，漏掉约 70–80%。补抽之后：
    ① USDC paymaster 的"退款"（paymaster → 账户）一定伴随同一笔交易里的"扣款"（账户 → paymaster），
       "只有退款、没有扣款"的比例应≈0（旧数据约 12%，说明扣款那笔转账漏了）；
    ② 纯 ERC-20 paymaster 判为 token_paid（旧数据只抓到约 21% 的扣款，被误判成 mixed）。"""
    con = duckdb.connect(str(WAREHOUSE), read_only=True)
    assert q(con, REFUND_WITHOUT_PULL_SQL)[0][0] < 0.01
    types = dict(q(con, "SELECT paymaster, paymaster_type FROM paymaster_types "
                        f"WHERE paymaster IN ('{PIMLICO_V07}', '{ERC20_PM}')"))
    assert types == {PIMLICO_V07: "token_paid", ERC20_PM: "token_paid"}
    con.close()

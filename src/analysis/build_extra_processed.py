"""从仓库（和 data/raw/sender_contracts）导出 分析额外需要的小汇总表到 data/processed/。

背景：
    导出的 日×实体 汇总表和 账户×日 活跃表，回答不了几个需要"逐笔"明细的问题：
    - 7702 识别：哪些 sender 是合约（需要合约部署表）→ sender_contracts
    - 机器人识别：每个账户相邻两笔操作的时间间隔有多规律 → account_op_gaps
    - 单位经济：每个账户前 N 笔操作的真实 gas 成本；7702 判定：首笔 UserOp 是否在 type-4 交易里
      → account_first_ops/month=YYYY-MM.parquet（按首笔月份拆分）
    - 付费方式结构：按付费方式拆分的 gas 成本 → daily_payment_mode
    - gas 价格情景：每日 gas 价格分位数 → daily_gas_price
    - bundler 利润拆解、bundler 和 paymaster 是否"同一家" → bundler_kind_daily、bundler_paymaster
    - 失败原因：把 Error(string) / Panic 解码成文字 → revert_messages
    这些表都很小（每个 < 50MB），提交 git 后，没有原始数据的人也能复现全部分析。

可复现：金额先按整数（wei、纳美元）求和再换算，所有导出 ORDER BY，重复导出内容一致。
用法（需要 data/warehouse.duckdb 和 data/raw/sender_contracts/）：
    python -m src.analysis.build_extra_processed
"""
import duckdb
import pandas as pd

from config import (DUCKDB_MEMORY_LIMIT, MAX_VALID_GAS_USED, PROCESSED, SENDER_CONTRACTS_RAW,
                    UNIT_ECON_N, WAREHOUSE)
from src.decode.abi import read_dynamic_bytes, split_words, word_to_uint
from src.warehouse.export_processed import copy_to_parquet

GAS_OK = f"actual_gas_used <= {MAX_VALID_GAS_USED}"   # 离谱的 gas 用量（见 config）不参与 gas 用量求和

# 每笔 UserOp 的美元成本，先换成"纳美元"整数：整数求和与相加顺序无关，导出结果逐字节可复现
OP_COST_NANO_USD = "CAST(round(u.actual_gas_cost_wei / 1e9 * e.eth_usd) AS BIGINT)"


def cumulative_cols():
    """前 N 笔的累计成本 / 累计 gas 用量，N 取 config.UNIT_ECON_N（1,3,5,10,20）。"""
    cols = []
    for n in UNIT_ECON_N:
        cols.append(f"sum(cost_nano_usd) FILTER (WHERE k <= {n}) / 1e9 AS cost_usd_n{n}")
    for n in UNIT_ECON_N:
        cols.append(f"sum(gas_used) FILTER (WHERE k <= {n}) AS gas_used_n{n}")
    return ",\n               ".join(cols)


EXTRA_SQL = {
    # 合约部署记录：同一地址理论上只部署一次（极少数 CREATE2 自毁后重部署），取最早一次
    "sender_contracts": """
        SELECT address, min(block_timestamp)::TIMESTAMP AS created_ts, min(block_number) AS created_block
        FROM read_parquet('{contracts}') GROUP BY address ORDER BY address""",
    # 相邻两笔操作（不同时间戳）的间隔：均值、标准差（用整数平方和算，结果确定）、中位数。
    # 只保留至少 5 个间隔的账户：间隔太少谈不上"规律"，也让文件小很多
    "account_op_gaps": """
        WITH t AS (SELECT DISTINCT sender, block_ts FROM userops),
        g AS (SELECT sender, date_diff('second', lag(block_ts) OVER (PARTITION BY sender ORDER BY block_ts),
                                       block_ts) AS gap FROM t),
        s AS (SELECT sender, count(gap) AS n_gaps, sum(gap) AS sum_gap, sum(gap::HUGEINT * gap) AS sum_sq,
                     median(gap) AS median_gap_s
              FROM g WHERE gap IS NOT NULL GROUP BY sender HAVING count(gap) >= 5)
        SELECT sender, n_gaps, sum_gap / n_gaps AS mean_gap_s,
               sqrt(greatest((sum_sq - sum_gap::HUGEINT * sum_gap / n_gaps) / (n_gaps - 1), 0)) AS sd_gap_s,
               median_gap_s
        FROM s ORDER BY sender""",
    "daily_payment_mode": f"""
        SELECT u.date, u.entry_point_version, p.payment_mode, count(*) AS n_userops,
               count(*) FILTER (WHERE u.success) AS n_success, count(DISTINCT u.sender) AS n_senders,
               sum(u.actual_gas_cost_wei) / 1e18 AS gas_cost_eth,
               sum(u.actual_gas_cost_wei) / 1e18 * max(e.eth_usd) AS gas_cost_usd,
               sum(CAST(u.actual_gas_used AS BIGINT)) FILTER (WHERE {GAS_OK}) AS gas_used_valid,
               count(*) FILTER (WHERE {GAS_OK}) AS n_gas_valid
        FROM userops u JOIN userop_payment p USING (user_op_hash)
        LEFT JOIN eth_price_daily e ON e.date = u.date GROUP BY ALL ORDER BY ALL""",
    # gas 价格：打包交易实际支付的价格（分位数）+ UserOp 实际被收取的价格（actualGasCost / actualGasUsed）
    "daily_gas_price": f"""
        WITH b AS (SELECT date, count(*) AS n_bundles,
                          quantile_cont(effective_gas_price_wei, 0.1) / 1e9 AS bundle_p10_gwei,
                          quantile_cont(effective_gas_price_wei, 0.5) / 1e9 AS bundle_median_gwei,
                          quantile_cont(effective_gas_price_wei, 0.9) / 1e9 AS bundle_p90_gwei
                   FROM bundles WHERE status = 1 GROUP BY date),
        u AS (SELECT date, quantile_cont(actual_gas_cost_wei / actual_gas_used, 0.5) / 1e9 AS userop_median_gwei
              FROM userops WHERE actual_gas_cost_wei > 0 AND actual_gas_used > 0 AND {GAS_OK} GROUP BY date)
        SELECT b.*, u.userop_median_gwei FROM b LEFT JOIN u USING (date) ORDER BY date""",
    # 打包交易分类：paid（每个 UserOp 都付了 gas）/ zero_fee（全部 actualGasCost=0）/ mixed / failed（失败交易）
    "bundler_kind_daily": """
        WITH k AS (SELECT u.tx_hash, count(*) AS n,
                          count(*) FILTER (WHERE p.payment_mode = 'bundler_sponsored') AS n_zero
                   FROM userops u JOIN userop_payment p USING (user_op_hash) GROUP BY 1)
        SELECT b.date, b.bundler,
               CASE WHEN b.status = 0 OR k.n IS NULL THEN 'failed' WHEN k.n_zero = 0 THEN 'paid'
                    WHEN k.n_zero = k.n THEN 'zero_fee' ELSE 'mixed' END AS bundle_kind,
               count(*) AS n_bundles, sum(b.n_userops) AS n_userops,
               sum(b.userop_gas_paid_wei) / 1e18 AS revenue_eth, sum(b.tx_fee_wei) / 1e18 AS fee_eth,
               sum(b.bundler_profit_wei) / 1e18 AS profit_eth,
               sum(b.bundler_profit_wei) / 1e18 * any_value(e.eth_usd) AS profit_usd
        FROM bundles b LEFT JOIN k USING (tx_hash) LEFT JOIN eth_price_daily e ON e.date = b.date
        GROUP BY ALL ORDER BY ALL""",
    "bundler_paymaster": """
        SELECT b.bundler, u.paymaster, count(*) AS n_userops, sum(u.actual_gas_cost_wei) / 1e18 AS revenue_eth
        FROM userops u JOIN bundles b USING (tx_hash) GROUP BY ALL ORDER BY ALL""",
}

# 每个 sender 一行（全部 sender，用于单位经济和 7702 判定）：前 N 笔的成本 / gas 用量 + 首笔 UserOp 的两个"证据"标记：
# - first_op_in_type4_tx：首笔 UserOp 所在的打包交易是 type-4（SetCode，EIP-7702 授权交易）→ 7702 放宽规则用；
# - first_op_nonce_zero：首笔 UserOp 的 nonce 序号是 0（这个账户有史以来的第一笔）→ 判断"新账户还是存量账户"的旁证。
# 行数约等于 sender 总数，按首笔月份拆成多个文件（每个 < 50MB）
ACCOUNT_FIRST_OPS_SQL = f"""
    WITH o AS (SELECT u.sender, u.tx_hash, u.nonce_seq, u.date, {OP_COST_NANO_USD} AS cost_nano_usd,
                      CASE WHEN {GAS_OK} THEN CAST(u.actual_gas_used AS BIGINT) END AS gas_used,
                      row_number() OVER (PARTITION BY u.sender ORDER BY u.block_number, u.log_index) AS k
               FROM userops u LEFT JOIN eth_price_daily e ON e.date = u.date),
    f AS (SELECT o.sender, strftime(o.date, '%Y-%m') AS month, coalesce(b.transaction_type = 4, false) AS first_op_in_type4_tx,
                 o.nonce_seq = 0 AS first_op_nonce_zero
          FROM o LEFT JOIN bundles b USING (tx_hash) WHERE o.k = 1)
    SELECT o.sender, any_value(f.month) AS month, count(*) AS n_ops,
           {cumulative_cols()},
           count(*) FILTER (WHERE k <= {max(UNIT_ECON_N)} AND gas_used IS NULL) AS n_invalid_gas,
           any_value(f.first_op_in_type4_tx) AS first_op_in_type4_tx, any_value(f.first_op_nonce_zero) AS first_op_nonce_zero
    FROM o JOIN f USING (sender) GROUP BY o.sender"""

# Solidity 内置 Panic(uint256) 的错误码含义（来自 Solidity 文档）
PANIC_CODES = {0x01: "assert 失败", 0x11: "算术溢出", 0x12: "除以 0", 0x21: "枚举越界",
               0x31: "空数组 pop", 0x32: "数组越界", 0x41: "内存分配过大", 0x51: "调用未初始化函数"}


def decode_revert(selector: str, hex_str) -> str | None:
    """把失败原因解码成文字：Error(string) → 字符串；Panic(uint256) → 错误码含义；其他自定义错误返回 None。"""
    if not isinstance(hex_str, str):
        return None
    try:
        if selector == "0x08c379a0":           # Error(string)：去掉 4 字节选择器后，是一个动态 string
            raw = read_dynamic_bytes("0x" + hex_str[10:], 0)
            return bytes.fromhex(raw[2:]).decode("utf-8", "replace").strip() or "(空字符串)"
        if selector == "0x4e487b71":           # Panic(uint256)
            code = word_to_uint(split_words("0x" + hex_str[10:])[0])
            return f"Panic 0x{code:02x}：{PANIC_CODES.get(code, '未知错误码')}"
    except (ValueError, IndexError):
        return "(解码失败)"
    return None


def revert_messages(con) -> pd.DataFrame:
    df = con.execute("""SELECT reason_type, revert_selector, revert_reason_hex, count(*) AS n
                        FROM revert_reasons GROUP BY ALL""").df()
    df["message"] = [decode_revert(s, h) for s, h in zip(df["revert_selector"], df["revert_reason_hex"])]
    out = (df.groupby(["reason_type", "revert_selector", "message"], dropna=False, as_index=False)["n"].sum()
             .sort_values(["reason_type", "revert_selector", "message"], na_position="last"))
    return out.reset_index(drop=True)


def build_extra_processed(warehouse=WAREHOUSE, contracts_dir=SENDER_CONTRACTS_RAW, out_dir=PROCESSED) -> dict:
    con = duckdb.connect(str(warehouse), read_only=True)   # 只读：TEMP 表放在内存里，不改仓库
    con.execute(f"SET memory_limit = '{DUCKDB_MEMORY_LIMIT}'")
    con.execute("SET enable_progress_bar = false")
    sizes = {}
    for name, sql in EXTRA_SQL.items():
        sql = sql.format(contracts=(contracts_dir / "*.parquet").as_posix())
        sizes[name] = copy_to_parquet(con, sql, out_dir / f"{name}.parquet")
    con.execute(f"CREATE TEMP TABLE afo AS {ACCOUNT_FIRST_OPS_SQL}")
    for (month,) in con.execute("SELECT DISTINCT month FROM afo ORDER BY month").fetchall():
        sizes[f"account_first_ops/month={month}"] = copy_to_parquet(
            con, f"SELECT * EXCLUDE (month) FROM afo WHERE month = '{month}' ORDER BY sender",
            out_dir / "account_first_ops" / f"month={month}.parquet")
    msgs = revert_messages(con)
    con.register("msgs", msgs)
    sizes["revert_messages"] = copy_to_parquet(con, "SELECT * FROM msgs ORDER BY ALL",
                                               out_dir / "revert_messages.parquet")
    con.close()
    return sizes


if __name__ == "__main__":
    for k, v in build_extra_processed().items():
        print(f"  {k}.parquet  {v:.1f} MB")

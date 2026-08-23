"""
从仓库导出 data/processed/（汇总表，提交 git）和 data/sample/（每张表 ≤1000 行的样例）。

解决什么问题：原始数据有几个 GB、抽取要几个小时，别人 clone 仓库后不可能都重跑一遍。
- 日 × 实体 的汇总表：市场概览、厂商/paymaster/bundler 格局、失败原因都能直接从这里画图；
- 账户 × 日 的活跃表（按月拆成多个文件，每个 < 50MB）：留存队列、匹配、机器人识别都要用到"每个账户哪天活跃"；
- accounts：每个账户一行（部署信息 + 首笔 UserOp 信息），用于分队列、分组。
所有导出都 ORDER BY，保证同样的数据导出的文件内容完全一致（可复现）。
"""
import warnings

MAX_FILE_MB = 50

# 每个 UserOp 带上付费方式和当天 ETH 价格，后面几张表都基于它
OPS = """(SELECT u.*, p.payment_mode, e.eth_usd
          FROM userops u JOIN userop_payment p USING (user_op_hash)
          LEFT JOIN eth_price_daily e ON e.date = u.date)"""

COUNTS = """count(*) AS n_userops, count(*) FILTER (WHERE success) AS n_success,
    count(*) FILTER (WHERE payment_mode = 'sponsored') AS n_sponsored,
    count(*) FILTER (WHERE payment_mode = 'token_paid') AS n_token_paid,
    count(*) FILTER (WHERE payment_mode = 'self_paid') AS n_self_paid,
    count(*) FILTER (WHERE payment_mode = 'bundler_sponsored') AS n_bundler_sponsored,
    sum(actual_gas_cost_wei) / 1e18 AS gas_cost_eth,
    sum(actual_gas_cost_wei) / 1e18 * max(eth_usd) AS gas_cost_usd"""
# 为什么先按整数 wei 求和再换算：小数相加有舍入误差，并行求和时相加顺序每次不同，最后几位会变，
# 导出的文件就不能逐字节复现。整数求和是精确的。用到 COUNTS 的表都按 date 分组，组内 eth_usd 只有一个值。

DAILY_SQL = {
    "daily_entrypoint": f"""
        SELECT date, entry_point_version, {COUNTS}, count(DISTINCT sender) AS n_senders,
               count(DISTINCT sender) FILTER (WHERE success) AS n_active_senders
        FROM {OPS} GROUP BY ALL ORDER BY ALL""",
    "daily_paymaster": f"""
        SELECT date, paymaster, {COUNTS}, count(DISTINCT sender) AS n_senders
        FROM {OPS} GROUP BY ALL ORDER BY ALL""",
    "daily_factory": """
        SELECT date, factory, entry_point_version, count(*) AS n_deployments,
               count(*) FILTER (WHERE paymaster <> '0x0000000000000000000000000000000000000000')
                   AS n_deployments_with_paymaster
        FROM account_deployments GROUP BY ALL ORDER BY ALL""",
    "daily_bundler": """
        SELECT b.date, b.bundler, count(*) FILTER (WHERE status = 1) AS n_bundles,
               count(*) FILTER (WHERE status = 0) AS n_failed_bundles, sum(n_userops) AS n_userops,
               sum(userop_gas_paid_wei) / 1e18 AS revenue_eth, sum(tx_fee_wei) / 1e18 AS fee_eth,
               sum(bundler_profit_wei) / 1e18 AS profit_eth,
               sum(bundler_profit_wei) / 1e18 * any_value(e.eth_usd) AS profit_usd
        FROM bundles b LEFT JOIN eth_price_daily e ON e.date = b.date GROUP BY ALL ORDER BY ALL""",
    "daily_revert_reasons": """
        SELECT date, reason_type, entry_point, revert_selector, count(*) AS n
        FROM revert_reasons GROUP BY ALL ORDER BY ALL""",
    # 账户维度表：部署信息（若窗口内部署）+ 首笔 UserOp + 活跃天数
    "accounts": f"""
        WITH ops AS (
            SELECT *, row_number() OVER (PARTITION BY sender ORDER BY block_number, log_index) AS rn
            FROM {OPS}),
        agg AS (SELECT sender, count(*) AS n_userops, max(date) AS last_op_date,
                       count(DISTINCT date) FILTER (WHERE success) AS n_active_days
                FROM ops GROUP BY sender),
        dep AS (SELECT sender, min(date) AS deploy_date, arg_min(factory, block_number) AS factory,
                       arg_min(paymaster, block_number) AS deploy_paymaster,
                       arg_min(entry_point_version, block_number) AS deploy_entry_point_version
                FROM account_deployments GROUP BY sender)
        SELECT o.sender, d.deploy_date, d.factory, d.deploy_paymaster, d.deploy_entry_point_version,
               o.date AS first_op_date, o.block_ts AS first_op_ts,
               o.entry_point_version AS first_op_entry_point_version, o.paymaster AS first_op_paymaster,
               o.payment_mode AS first_op_payment_mode, o.success AS first_op_success,
               a.n_userops, a.n_active_days, a.last_op_date
        FROM ops o JOIN agg a USING (sender) LEFT JOIN dep d USING (sender)
        WHERE o.rn = 1 ORDER BY o.sender""",
}

# 直接整表复制的小表
COPY_TABLES = ("eth_price_daily", "tx_type_daily", "day_meta", "entity_labels", "paymaster_types",
               "paymaster_receivers")

ACCOUNT_DAILY_SQL = f"""
    SELECT date, sender, {COUNTS},
           min(block_ts) AS first_ts, max(block_ts) AS last_ts,
           arg_min(paymaster, block_number * 100000 + log_index) AS first_paymaster,
           max(entry_point_version) AS entry_point_version
    FROM {OPS} WHERE strftime(date, '%Y-%m') = '{{month}}'
    GROUP BY ALL ORDER BY date, sender"""


def copy_to_parquet(con, sql, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY ({sql}) TO '{path.as_posix()}' (FORMAT parquet, COMPRESSION zstd)")
    size_mb = path.stat().st_size / 1e6
    if size_mb > MAX_FILE_MB:
        warnings.warn(f"{path.name} 有 {size_mb:.1f}MB，超过 GitHub 单文件建议上限 {MAX_FILE_MB}MB")
    return size_mb


def export_processed(con, processed_dir) -> dict:
    """导出全部汇总表，返回 {相对路径: 文件大小 MB}。"""
    sizes = {}
    for name, sql in DAILY_SQL.items():
        sizes[f"{name}.parquet"] = copy_to_parquet(con, sql, processed_dir / f"{name}.parquet")
    for table in COPY_TABLES:
        sizes[f"{table}.parquet"] = copy_to_parquet(con, f"SELECT * FROM {table} ORDER BY ALL",
                                                    processed_dir / f"{table}.parquet")
    months = [r[0] for r in con.execute(
        "SELECT DISTINCT strftime(date, '%Y-%m') FROM userops ORDER BY 1").fetchall()]
    for month in months:
        rel = f"account_daily/month={month}.parquet"
        sizes[rel] = copy_to_parquet(con, ACCOUNT_DAILY_SQL.format(month=month), processed_dir / rel)
    return sizes


# 样例切片：同一天里按区块顺序取一段"完整的"打包交易（交易里的 UserOp、部署、失败原因、转账全部带上），
# 直到行数接近 1000。这样各张样例表的行能互相 JOIN 上，比"每张表各取前 1000 行"更适合理解表之间的关系。
SAMPLE_ROWS = 1000
SAMPLE_FILTERS = {
    "userops": "tx_hash IN (SELECT tx_hash FROM sample_tx)",
    "account_deployments": "tx_hash IN (SELECT tx_hash FROM sample_tx)",
    "revert_reasons": "tx_hash IN (SELECT tx_hash FROM sample_tx)",
    "bundles": "tx_hash IN (SELECT tx_hash FROM sample_tx)",
    "token_transfers": "tx_hash IN (SELECT tx_hash FROM sample_tx)",
    "userop_payment": "user_op_hash IN (SELECT user_op_hash FROM userops WHERE tx_hash IN (SELECT tx_hash FROM sample_tx))",
    "paymaster_types": "paymaster IN (SELECT paymaster FROM userops WHERE tx_hash IN (SELECT tx_hash FROM sample_tx))",
    "paymaster_receivers": "paymaster IN (SELECT paymaster FROM userops WHERE tx_hash IN (SELECT tx_hash FROM sample_tx))",
    "entity_labels": "true",
}
# 样例里不导出的列：加载时间、原始文件的"大小 + 修改时间"指纹——每台机器、每次重建都不一样，
# 导出到 data/sample 会让 git 每次都显示改动，而且对理解表结构没有帮助（完整列见 docs/data_dictionary.md）
SAMPLE_EXCLUDE_COLUMNS = {"load_log": ["raw_signature", "loaded_at"]}


def pick_sample_day(con, preferred):
    """优先用配置的 SAMPLE_DATE；仓库里没有这一天（例如测试数据）时，用 UserOp 最多的一天。"""
    has = con.execute("SELECT count(*) FROM userops WHERE date = CAST($d AS DATE)", {"d": preferred}).fetchone()[0]
    if has:
        return preferred
    row = con.execute("SELECT strftime(date, '%Y-%m-%d') FROM userops GROUP BY date "
                      "ORDER BY count(*) DESC, date LIMIT 1").fetchone()
    return row[0] if row else preferred


def export_samples(con, sample_dir, primary_keys: dict, preferred_day=None):
    """导出 data/sample/<表名>.csv：同一天的一段连续打包交易（各表 ≤ 1000 行，且能互相关联）。"""
    sample_dir.mkdir(parents=True, exist_ok=True)
    day = pick_sample_day(con, preferred_day)
    # 每笔交易贡献的行数 = UserOp 数 + 转账数；按区块顺序累加，不超过 SAMPLE_ROWS
    con.execute("""
        CREATE OR REPLACE TEMP TABLE sample_tx AS
        WITH tr AS (SELECT tx_hash, count(*) AS n FROM token_transfers WHERE date = CAST($d AS DATE) GROUP BY 1),
        per_tx AS (
            SELECT b.tx_hash, b.block_number, b.n_userops + coalesce(tr.n, 0) AS n_rows
            FROM bundles b LEFT JOIN tr USING (tx_hash) WHERE b.date = CAST($d AS DATE))
        SELECT tx_hash FROM per_tx
        QUALIFY sum(n_rows) OVER (ORDER BY block_number, tx_hash) <= $n""", {"d": day, "n": SAMPLE_ROWS})
    for table, keys in primary_keys.items():
        where = SAMPLE_FILTERS.get(table, f"date = CAST('{day}' AS DATE)")
        path = (sample_dir / f"{table}.csv").as_posix()
        exclude = SAMPLE_EXCLUDE_COLUMNS.get(table)
        cols = f"* EXCLUDE ({', '.join(exclude)})" if exclude else "*"
        con.execute(f"COPY (SELECT {cols} FROM {table} WHERE {where} ORDER BY {', '.join(keys)} LIMIT {SAMPLE_ROWS}) "
                    f"TO '{path}' (HEADER, DELIMITER ',')")
    con.execute("DROP TABLE sample_tx")
    return day

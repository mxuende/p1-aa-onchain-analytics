"""分析层的数据库连接：把 data/processed/*.parquet 注册成 DuckDB 视图。

背景：
    原始数据（几 GB）和完整仓库（data/warehouse.duckdb）不提交 git，别人 clone 后没有。
    所以全部分析（sql/*.sql、src/analysis/*.py）都只读 data/processed/ 里的汇总表：
    这里把每个 parquet 注册成一个同名视图（accounts、account_daily、daily_bundler……），
    SQL 里直接写表名即可。有没有原始数据，跑出来的结果都一样——这就是 `run_all.py --from-processed`。

为什么用"内存库 + 视图"而不是把 parquet 导入一个新库：视图不复制数据，打开只要零点几秒；
parquet 是列式存储，DuckDB 只读查询用到的列。
"""
from pathlib import Path

import duckdb

from config import DUCKDB_MEMORY_LIMIT, PROCESSED

# 视图名 → data/processed 下的相对路径（支持通配符）
# 前 13 个由 src/warehouse/export_processed.py 导出；后 8 个由 build_extra_processed.py 导出
PROCESSED_VIEWS = {
    "accounts": "accounts.parquet",
    "account_daily": "account_daily/*.parquet",
    "daily_entrypoint": "daily_entrypoint.parquet",
    "daily_paymaster": "daily_paymaster.parquet",
    "daily_factory": "daily_factory.parquet",
    "daily_bundler": "daily_bundler.parquet",
    "daily_revert_reasons": "daily_revert_reasons.parquet",
    "eth_price_daily": "eth_price_daily.parquet",
    "tx_type_daily": "tx_type_daily.parquet",
    "day_meta": "day_meta.parquet",
    "entity_labels": "entity_labels.parquet",
    "paymaster_types": "paymaster_types.parquet",
    "paymaster_receivers": "paymaster_receivers.parquet",
    # ---- 新增（每个文件的含义见 docs/data_dictionary.md 第三节）
    "sender_contracts": "sender_contracts.parquet",
    "account_op_gaps": "account_op_gaps.parquet",
    "account_first_ops": "account_first_ops/*.parquet",
    "daily_payment_mode": "daily_payment_mode.parquet",
    "daily_gas_price": "daily_gas_price.parquet",
    "bundler_kind_daily": "bundler_kind_daily.parquet",
    "bundler_paymaster": "bundler_paymaster.parquet",
    "revert_messages": "revert_messages.parquet",
}


def new_connection():
    """内存 DuckDB 连接：限制内存、关掉进度条（notebook 输出更干净）。"""
    con = duckdb.connect()
    con.execute(f"SET memory_limit = '{DUCKDB_MEMORY_LIMIT}'")
    con.execute("SET enable_progress_bar = false")
    return con


def connect_processed(processed_dir: Path = PROCESSED, require_all: bool = True):
    """打开一个内存库，把 processed_dir 下的 parquet 注册成视图。

    require_all=True 时缺任何一个文件就报错（避免"少了一张表、某张图悄悄变空"）。
    """
    processed_dir = Path(processed_dir)
    con = new_connection()
    missing = []
    for view, rel in PROCESSED_VIEWS.items():
        # 有通配符时检查目录里有没有匹配的文件；没有通配符时检查文件本身
        found = list(processed_dir.glob(rel))
        if not found:
            missing.append(rel)
            continue
        path = (processed_dir / rel).as_posix()   # as_posix：Windows 路径的反斜杠在 SQL 字符串里会出问题
        con.execute(f"CREATE OR REPLACE VIEW {view} AS SELECT * FROM read_parquet('{path}')")
    if missing and require_all:
        raise FileNotFoundError(f"data/processed 缺少：{missing}（新增的文件由 "
                                "python -m src.analysis.build_extra_processed 从仓库生成）")
    return con


def connect_analysis(processed_dir: Path = PROCESSED, rule_7702: str = "widened"):
    """分析用的连接：processed 视图 + 账户分类/机器人标记表 account_flags。

    rule_7702：widened（主口径）或 v08_only（原规则，只用于敏感性对照）。
    """
    from src.analysis.accounts import build_account_flags
    con = connect_processed(processed_dir)
    build_account_flags(con, rule_7702=rule_7702)
    return con

"""
构建（或增量更新）DuckDB 数据仓库 data/warehouse.duckdb，并导出 data/processed/ 与 data/sample/。

解决什么问题：把抽取器写出的原始 parquet（十六进制日志）变成可以直接写 SQL 分析的表。
流程：
  1. 找出"抽取完整"的日期：data/raw/day_meta/date=*.parquet 存在（抽取器最后才写它）；
  2. 只加载新日期、或原始文件有变化的日期（按天"先删后插"，可以反复运行）；
  3. 重算派生表（实体标注、paymaster 付费方式分类）；
  4. 检查完整性：分析窗口内每一天都已加载、相邻两天区块号首尾相接、转账由新版抽取器抽取；
     不完整就报错（--allow-gaps 时只警告），而且在导出 processed / sample 之前报错，避免提交不完整的汇总表；
  5. 导出汇总表、样例和 outputs/tables 下的小表。

用法（在仓库根目录）：
  python src/warehouse/build_warehouse.py            # 增量：只处理新的日期
  python src/warehouse/build_warehouse.py --full     # 删掉旧仓库文件，全部重建（表结构变化后必须用）
  python src/warehouse/build_warehouse.py --allow-gaps   # 抽取还没完成时：数据不完整也继续（只警告）
"""
import argparse
import sys
import time
from pathlib import Path

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import (DUCKDB_MEMORY_LIMIT, END_DATE, ENTRYPOINTS, LABELS_CSV, PROCESSED, RAW,  # noqa: E402
                    SAMPLE, SAMPLE_DATE, START_DATE, TABLES, WAREHOUSE)
from src.labels.build_labels import all_labels  # noqa: E402
from src.warehouse.derived import (CompletenessError, build_payment_tables,  # noqa: E402
                                   check_completeness, payment_summaries)
from src.warehouse.export_processed import export_processed, export_samples  # noqa: E402
from src.warehouse.load_day import load_day, raw_signature  # noqa: E402

SCHEMA_SQL = Path(__file__).with_name("schema.sql")

# 每张表的主键（DuckDB 里没有声明约束，由构建后的检查和测试保证唯一）
PRIMARY_KEYS = {
    "userops": ["user_op_hash"],
    "account_deployments": ["user_op_hash"],
    "revert_reasons": ["tx_hash", "log_index"],
    "bundles": ["tx_hash"],
    "token_transfers": ["tx_hash", "log_index"],
    "eth_price_daily": ["date"],
    "tx_type_daily": ["date", "transaction_type"],
    "day_meta": ["date"],
    "entity_labels": ["address", "role"],
    "userop_payment": ["user_op_hash"],
    "paymaster_receivers": ["paymaster", "receiver"],
    "paymaster_types": ["paymaster"],
    "load_log": ["date"],
}

__all__ = ["build_warehouse", "CompletenessError", "PRIMARY_KEYS"]


def complete_days(raw_dir) -> list[str]:
    """day_meta 文件存在 = 这一天抽取完整。还在抽取中的日期没有这个文件，先跳过。"""
    return sorted(p.stem.removeprefix("date=") for p in (raw_dir / "day_meta").glob("date=*.parquet"))


def days_to_load(con, raw_dir, full: bool) -> list[str]:
    """增量规则：没加载过的日期，或原始文件指纹变了（被重新抽取）的日期。"""
    loaded = dict(con.execute("SELECT strftime(date, '%Y-%m-%d'), raw_signature FROM load_log").fetchall())
    return [d for d in complete_days(raw_dir)
            if full or loaded.get(d) != raw_signature(raw_dir, d)]


def duplicate_keys(con) -> dict:
    """返回主键有重复的表及重复的组数（正常应为空）。"""
    bad = {}
    for table, cols in PRIMARY_KEYS.items():
        key = ", ".join(cols)
        n = con.execute(f"SELECT count(*) FROM (SELECT {key} FROM {table} GROUP BY {key} "
                        f"HAVING count(*) > 1)").fetchone()[0]
        if n:
            bad[table] = n
    return bad


def label_coverage(con) -> pd.DataFrame:
    """标注覆盖率：有多少比例的 UserOp / 部署 / 打包交易，其 paymaster / factory / bundler 有标注。"""
    return con.execute("""
        SELECT 'paymaster' AS role, 'userops（有 paymaster 的）' AS base, count(*) AS n_total,
               count(l.address) AS n_labeled
        FROM userops u LEFT JOIN entity_labels l ON l.address = u.paymaster AND l.role = 'paymaster'
        WHERE u.paymaster <> '0x0000000000000000000000000000000000000000'
        UNION ALL
        SELECT 'factory', 'account_deployments', count(*), count(l.address)
        FROM account_deployments d LEFT JOIN entity_labels l ON l.address = d.factory AND l.role = 'factory'
        UNION ALL
        SELECT 'bundler', 'bundles', count(*), count(l.address)
        FROM bundles b LEFT JOIN entity_labels l ON l.address = b.bundler AND l.role = 'bundler'
    """).fetchdf().assign(share_labeled=lambda d: d["n_labeled"] / d["n_total"].where(d["n_total"] > 0))


def incompleteness_message(c: dict) -> str:
    """把完整性检查的结果写成一句话（空字符串 = 完整）。"""
    parts = []
    if c["missing_days"]:
        parts.append(f"窗口内缺 {len(c['missing_days'])} 天：{c['missing_days'][:10]}")
    if c["block_gaps"]:
        parts.append(f"相邻日期的区块号不连续：{c['block_gaps'][:4]}")
    if c["stale_transfer_days"]:
        parts.append(f"{len(c['stale_transfer_days'])} 天的转账还是旧版抽取器抽的（漏了大部分转账，需先运行 "
                     f"extract_onchain.py --transfers-only 补抽）：{c['stale_transfer_days'][:10]}")
    return "；".join(parts)


def build_warehouse(raw_dir=RAW, db_path=WAREHOUSE, processed_dir=PROCESSED, sample_dir=SAMPLE,
                    tables_dir=None, labels_csv=LABELS_CSV, full=False, allow_gaps=False,
                    window=(START_DATE, END_DATE), sample_day=SAMPLE_DATE, verbose=False) -> dict:
    """构建/更新仓库，返回本次运行的摘要。
    数据不完整（见 check_completeness）时抛出 CompletenessError，且不导出任何文件；allow_gaps=True 时只记录。"""
    t0 = time.time()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if full:   # 全部重建 = 删掉旧仓库文件从零开始（表结构有变化时也必须这样做）
        for old in (db_path, db_path.with_name(db_path.name + ".wal")):
            old.unlink(missing_ok=True)
    con = duckdb.connect(str(db_path))
    con.execute(f"SET memory_limit = '{DUCKDB_MEMORY_LIMIT}'")
    try:
        con.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
        todo = days_to_load(con, raw_dir, full)
        stats = []
        for i, day in enumerate(todo, 1):
            stats.append(load_day(con, raw_dir, day, ENTRYPOINTS))
            if verbose:
                print(f"[{i}/{len(todo)}] {day} userops={stats[-1]['n_userops']} "
                      f"丢弃非白名单事件={stats[-1]['dropped_unknown_emitter']}", flush=True)
        labels = all_labels(labels_csv)
        con.register("df_labels", labels)
        con.execute("CREATE OR REPLACE TABLE entity_labels AS SELECT * FROM df_labels ORDER BY role, address")
        con.unregister("df_labels")
        build_payment_tables(con)
        completeness = check_completeness(con, window)
        problem = incompleteness_message(completeness)
        if problem and not allow_gaps:
            raise CompletenessError(problem)
        dup = duplicate_keys(con)
        if dup:
            raise RuntimeError(f"主键重复：{dup}")
        sizes = export_processed(con, processed_dir) if processed_dir else {}
        if sample_dir:
            export_samples(con, sample_dir, PRIMARY_KEYS, sample_day)
        row_counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in PRIMARY_KEYS}
        coverage = label_coverage(con)
        dropped_total = con.execute("SELECT coalesce(sum(dropped_unknown_emitter), 0) FROM load_log").fetchone()[0]
        if tables_dir:
            tables_dir.mkdir(parents=True, exist_ok=True)
            pd.Series(row_counts, name="n_rows").rename_axis("table").to_csv(
                tables_dir / "warehouse_row_counts.csv", encoding="utf-8", lineterminator="\n")
            coverage.to_csv(tables_dir / "label_coverage.csv", index=False, encoding="utf-8", lineterminator="\n")
            for name, df in payment_summaries(con).items():
                df.to_csv(tables_dir / f"{name}.csv", index=False, encoding="utf-8", lineterminator="\n")
    finally:
        con.close()
    summary = {"days_loaded": todo, "row_counts": row_counts, "label_coverage": coverage,
               "processed_sizes_mb": sizes, "dropped_unknown_emitter": sum(s["dropped_unknown_emitter"]
                                                                          for s in stats),
               "dropped_unknown_emitter_total": int(dropped_total),
               "seconds": round(time.time() - t0, 1), "incomplete": problem, **completeness}
    return summary


def main():
    ap = argparse.ArgumentParser(description="构建/增量更新 DuckDB 仓库")
    ap.add_argument("--full", action="store_true", help="删掉旧仓库文件，全部日期重新加载")
    ap.add_argument("--allow-gaps", action="store_true",
                    help="数据不完整（缺日期、区块缺口、旧版转账）时只警告不报错")
    args = ap.parse_args()
    s = build_warehouse(tables_dir=TABLES, full=args.full, allow_gaps=args.allow_gaps, verbose=True)
    print(f"\n本次加载 {len(s['days_loaded'])} 天，用时 {s['seconds']} 秒；被白名单丢弃的非官方 EntryPoint 事件："
          f"本次 {s['dropped_unknown_emitter']} 条，仓库累计 {s['dropped_unknown_emitter_total']} 条")
    print("各表行数：", s["row_counts"])
    print("标注覆盖率：\n", s["label_coverage"].to_string(index=False))
    print("完整性：", s["incomplete"] or f"完整（{START_DATE} – {END_DATE} 每一天都已加载，区块连续，转账为新版）")
    big = {k: round(v, 1) for k, v in s["processed_sizes_mb"].items() if v > 5}
    print("processed 中 >5MB 的文件：", big or "无")


if __name__ == "__main__":
    main()

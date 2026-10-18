"""分析的总入口：SQL 01–14 → 各问题的表和图 → outputs/tables/key_numbers.csv。

解决什么问题：
    让任何人只靠仓库里提交的 data/processed/*.parquet（不需要 S3 原始数据、不需要 warehouse.duckdb）
    就能一条命令重跑出全部表、图和关键数字，结果逐字节可复现。

用法：
    python -m src.analysis.run_analysis                  # 默认 = 从 data/processed/ 读
    python -m src.analysis.run_analysis --build-extra    # 先从 warehouse 重新导出 分析需要的 8 个 processed 小表
"""
import argparse
import time

from config import KEY_NUMBERS_PATH, SQL_DIR, TABLES
from src.analysis import report_7702, report_bots, report_economics, report_market, report_ops, report_retention
from src.analysis.db import connect_analysis
from src.analysis.run_sql import run_all_sql
from src.common.key_numbers import upsert_key_numbers

# 顺序有讲究：先机器人（后面所有"剔除机器人"的口径都依赖它），再市场、留存、经济学、可靠性
REPORTS = (("Q8 机器人", report_bots), ("7702 口径敏感性", report_7702), ("Q1–Q2 市场与集中度", report_market), ("Q3 留存", report_retention),
           ("Q4–Q5 成本与代付", report_economics), ("Q6–Q7 可靠性与 bundler", report_ops))


def main(argv=None) -> list[dict]:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from-processed", action="store_true", help="从 data/processed/ 读（默认行为，保留此参数便于脚本统一）")
    parser.add_argument("--build-extra", action="store_true", help="先从 warehouse 重新导出 分析的 processed 小表")
    args = parser.parse_args(argv)
    if args.build_extra:
        from src.analysis.build_extra_processed import build_extra_processed   # 需要 warehouse，按需才导入
        for name, mb in build_extra_processed().items():
            print(f"[run_analysis] processed/{name}.parquet  {mb:.1f} MB")
    t0 = time.time()
    con = connect_analysis()
    print(f"[run_analysis] account_flags 就绪（{time.time() - t0:.0f}s）")
    for path in run_all_sql(con, SQL_DIR, TABLES):
        print(f"[run_analysis] {path.name}")
    rows = []
    for label, module in REPORTS:
        rows += module.run(con)
        print(f"[run_analysis] {label} 完成（累计 {len(rows)} 个关键数字，{time.time() - t0:.0f}s）")
    upsert_key_numbers(rows, KEY_NUMBERS_PATH)
    print(f"[run_analysis] 写入 {KEY_NUMBERS_PATH}（{len(rows)} 行）")
    return rows


if __name__ == "__main__":
    main()

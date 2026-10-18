"""批量执行 sql/ 目录下的 SQL，把每个文件的结果存成 outputs/tables/sql_XX_<名字>.csv。

背景：SQL 文件是给人读、给人学的；后面的 Python 分析、图表、报告都需要这些结果。
这里把"执行 SQL → 存 CSV"做成一个函数，保证文件名和 SQL 文件一一对应（08_xxx.sql → sql_08_xxx.csv），
看到一个 CSV 就知道它是哪段 SQL 算出来的。

和 P2 的同名脚本的区别：这里传入的是一个已经打开的 DuckDB 连接（src/analysis/db.py 的 connect_analysis），
里面是 data/processed 的视图 + account_flags 派生表；有没有原始数据/完整仓库，结果都一样。
"""
from pathlib import Path

import pandas as pd

from config import SQL_DIR, TABLES

FLOAT_FORMAT = "%.10g"   # 保留 10 位有效数字：并行求和的最后几位浮点误差不会让重跑结果出现差异


def run_sql_file(con, sql_file) -> pd.DataFrame:
    """执行一个 .sql 文件（里面只放一条查询），返回 DataFrame。"""
    return con.execute(Path(sql_file).read_text(encoding="utf-8")).df()


def write_table(df: pd.DataFrame, path) -> Path:
    """统一的 CSV 写法：UTF-8、不写行号、固定有效数字。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False, encoding="utf-8", float_format=FLOAT_FORMAT, lineterminator="\n")
    return path


def run_all_sql(con, sql_dir=SQL_DIR, out_dir=TABLES) -> list[Path]:
    """按文件名顺序执行 sql_dir 下所有 .sql，结果写到 out_dir，返回写出的 CSV 路径列表。"""
    paths = []
    for f in sorted(Path(sql_dir).glob("*.sql")):
        paths.append(write_table(run_sql_file(con, f), Path(out_dir) / f"sql_{f.stem}.csv"))
    return paths


def read_table(name, out_dir=TABLES) -> pd.DataFrame:
    """读回 outputs/tables 下的一张结果表（关键数字都从读回的 CSV 里取，保证和文件里写的一致）。"""
    return pd.read_csv(Path(out_dir) / name, encoding="utf-8")

"""关键数字表 outputs/tables/key_numbers.csv 的读写。

背景：
    报告、README、讲解文档里会反复引用同一批数字（例如"剔除机器人后的 D7 留存"）。
    如果每个地方各算各的，迟早会不一致。所以规定：所有关键数字只写进这一张表，
    其他地方一律从这里引用——这张表就是"唯一的数字来源"。

列：metric（指标英文名）, value（数值）, unit（单位）, source_file（来自哪张表）, note（中文说明），
    source_row（在来源表里是哪一行：`列=值;列=值`，空 = 来源表只有一行）, source_col（哪一列）。
    后两列让每个数字都能"按行列定位"回来源 CSV，测试 tests/test_key_numbers.py 逐条核对。
多个 notebook 会往同一张表里写数字，所以用"有则原地更新、无则追加"的方式，
重复运行时文件内容和行顺序都保持不变。
"""
import pandas as pd

from config import KEY_NUMBERS_PATH

COLUMNS = ["metric", "value", "unit", "source_file", "note", "source_row", "source_col"]
REQUIRED = COLUMNS[:5]


def upsert_key_numbers(rows, path=KEY_NUMBERS_PATH):
    """把 rows（list[dict]）写入 key_numbers.csv。

    已存在的 metric：原地更新数值（行的位置不变）；新的 metric：追加到最后。
    """
    new = pd.DataFrame(rows, dtype=object)  # object：整数和小数混在一列时，不把整数变成 500.0
    missing = [c for c in REQUIRED if c not in new.columns]
    if missing:
        raise ValueError(f"key_numbers 缺少列：{missing}")
    for c in COLUMNS[5:]:
        if c not in new.columns:
            new[c] = ""
    new = new[COLUMNS].fillna("")

    records = []
    if path.exists():
        # dtype=str：已有的行按原文读回、原样写出（否则 20 会被 pandas 读成 20.0，重跑后文件就变了）
        # keep_default_na=False：空的 note 读回来仍是空字符串，而不是 NaN
        old = pd.read_csv(path, encoding="utf-8", dtype=str, keep_default_na=False)
        for c in COLUMNS:
            if c not in old.columns:
                old[c] = ""
        records = old[COLUMNS].to_dict("records")
    position = {r["metric"]: i for i, r in enumerate(records)}  # 指标名 → 第几行
    for row in new.to_dict("records"):
        if row["metric"] in position:
            records[position[row["metric"]]] = row  # 已有：原地替换
        else:
            position[row["metric"]] = len(records)
            records.append(row)                     # 新的：追加
    table = pd.DataFrame(records, columns=COLUMNS, dtype=object)
    path.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(path, index=False, encoding="utf-8", lineterminator="\n")  # \n：Windows 上也和 git 里一致


def kn(metric, df, col, unit, source_file, note, /, digits=6, **where):
    """从一张结果表里按"行条件 + 列名"取出一个数，组装成一条 key_numbers 记录。

    为什么要这个函数：数字必须"从表里取"而不是手抄。where 写成 列=值（例如 segment='smart_new'），
    同样的条件会写进 source_row，测试就能按同样的行列重新定位、核对数值。
    前 6 个参数是"仅位置参数"（/ 之前）：这样来源表里叫 metric 的列也能写成 where 条件 metric=...。
    """
    sub = df
    for k, v in where.items():
        sub = sub[sub[k].astype(str) == str(v)]
    if len(sub) != 1:
        raise ValueError(f"{metric}: 条件 {where} 在表里匹配到 {len(sub)} 行，应恰好 1 行")
    value = sub[col].iloc[0]
    value = int(value) if float(value).is_integer() and abs(float(value)) >= 1 else round(float(value), digits)
    return {"metric": metric, "value": value, "unit": unit, "source_file": source_file, "note": note,
            "source_row": ";".join(f"{k}={v}" for k, v in where.items()), "source_col": col}


def locate(source: pd.DataFrame, source_row: str, source_col: str):
    """按 key_numbers 里记录的 source_row / source_col 在来源表里取回那个格子的值。"""
    sub = source
    if isinstance(source_row, str) and source_row:
        for cond in source_row.split(";"):
            k, v = cond.split("=", 1)
            sub = sub[sub[k].astype(str) == v]
    if len(sub) != 1:
        raise ValueError(f"source_row={source_row!r} 匹配到 {len(sub)} 行")
    return sub[source_col].iloc[0]

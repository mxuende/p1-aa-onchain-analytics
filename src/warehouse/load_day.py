"""
把"一天"的原始 parquet 解码后写进 DuckDB（先删掉这一天的旧数据，再插入新数据）。

解决什么问题：抽取是按天进行的，可能中途重跑、可能只完成了一部分。按天"先删后插"、并放在一个事务里，
同一天跑多少次结果都一样（幂等），任何一步出错整天回滚，不会留下半天的数据。
"""
import pandas as pd
import pyarrow.parquet as pq

from src.decode.events import decode_logs, decode_transfers
from src.decode.price import daily_eth_price

# transfers_v2_done：转账补抽完成的标记（旧版抽取器漏了大部分转账，补抽后出现）。也算进"指纹"，
# 这样补抽完成后这一天会被重新加载。
RAW_NAMES = ("aa_logs", "aa_token_transfers", "aa_txs", "tx_type_daily", "day_meta", "transfers_v2_done")
DAY_TABLES = ("userops", "account_deployments", "revert_reasons", "token_transfers", "bundles",
              "eth_price_daily", "tx_type_daily", "day_meta")


def raw_paths(raw_dir, day):
    return {name: raw_dir / name / f"date={day}.parquet" for name in RAW_NAMES}


def raw_signature(raw_dir, day) -> str:
    """原始文件的"指纹"（大小 + 修改时间）。抽取器重写了某天的文件，指纹就会变，构建时会重新加载那一天。"""
    parts = []
    for name, path in raw_paths(raw_dir, day).items():
        st = path.stat() if path.exists() else None
        parts.append(f"{name}:{st.st_size}:{int(st.st_mtime)}" if st else f"{name}:missing")
    return "|".join(parts)


def read_parquet_df(path) -> pd.DataFrame:
    return pq.read_table(path).to_pandas() if path.exists() else pd.DataFrame()


def big_int_to_text(df, cols, fmt=str):
    """Python 大整数（可能超过 64 位）先转成文本交给 DuckDB，再在 SQL 里 CAST 成 HUGEINT/UBIGINT。
    直接把大整数塞进 pandas 会变成 object 或溢出，转文本最稳妥。"""
    for col in cols:
        df[col] = [fmt(int(v)) for v in df[col]]
    return df


def decode_day(raw_dir, day, entrypoints) -> dict:
    """读取并解码一天的全部原始文件，返回 {表名: DataFrame} 和统计信息。"""
    paths = raw_paths(raw_dir, day)
    decoded = decode_logs(read_parquet_df(paths["aa_logs"]), entrypoints)
    frames = {k: decoded[k] for k in ("userops", "account_deployments", "revert_reasons")}
    big_int_to_text(frames["userops"], ["nonce", "nonce_seq", "actual_gas_cost_wei", "actual_gas_used"])
    big_int_to_text(frames["userops"], ["nonce_key"], fmt=hex)
    big_int_to_text(frames["revert_reasons"], ["nonce"])
    transfers = decode_transfers(read_parquet_df(paths["aa_token_transfers"]))
    frames["token_transfers"] = big_int_to_text(transfers, ["amount_raw"])
    swaps = decoded["swaps"].assign(date=day)
    frames["eth_price_daily"] = daily_eth_price(swaps)
    frames["txs"] = read_parquet_df(paths["aa_txs"])
    frames["tx_type_daily"] = read_parquet_df(paths["tx_type_daily"])
    frames["day_meta"] = read_parquet_df(paths["day_meta"])
    # 转账完整 = 有补抽标记，或者 day_meta 里有 n_transfers（新版抽取器一次性抽好的）
    new_meta = "n_transfers" in frames["day_meta"] and frames["day_meta"]["n_transfers"].notna().all()
    transfers_complete = bool(paths["transfers_v2_done"].exists() or new_meta)
    return {"frames": frames, "stats": decoded["stats"], "transfers_complete": transfers_complete}


# 每张表的插入语句。$day 是当天日期；df_xxx 是注册给 DuckDB 的 pandas 表。
INSERT_SQL = {
    "userops": """
        INSERT INTO userops BY NAME
        SELECT * EXCLUDE (nonce_seq, actual_gas_cost_wei, actual_gas_used, block_ts),
               CAST(nonce_seq AS UBIGINT) AS nonce_seq,
               CAST(actual_gas_cost_wei AS HUGEINT) AS actual_gas_cost_wei,
               TRY_CAST(actual_gas_used AS HUGEINT) AS actual_gas_used,
               CAST(block_ts AS TIMESTAMP) AS block_ts, CAST($day AS DATE) AS date
        FROM df_userops""",
    "account_deployments": """
        INSERT INTO account_deployments BY NAME
        SELECT d.* EXCLUDE (block_ts), CAST(d.block_ts AS TIMESTAMP) AS block_ts,
               e.version AS entry_point_version, CAST($day AS DATE) AS date
        FROM df_account_deployments d LEFT JOIN df_entrypoints e ON e.address = d.entry_point""",
    "revert_reasons": """
        INSERT INTO revert_reasons BY NAME
        SELECT * EXCLUDE (block_ts), CAST(block_ts AS TIMESTAMP) AS block_ts,
               CASE WHEN length(revert_reason_hex) >= 10 THEN substr(revert_reason_hex, 1, 10) END
                   AS revert_selector,
               CAST($day AS DATE) AS date
        FROM df_revert_reasons""",
    "token_transfers": """
        INSERT INTO token_transfers BY NAME
        SELECT * EXCLUDE (amount_raw, block_ts), TRY_CAST(amount_raw AS HUGEINT) AS amount_raw,
               CAST(block_ts AS TIMESTAMP) AS block_ts, CAST($day AS DATE) AS date
        FROM df_token_transfers""",
    # 打包交易：① 含有白名单 EntryPoint UserOp 的交易；② 发给白名单 EntryPoint 但失败的交易（n_userops=0）。
    # 发给 EntryPoint、成功但没有 UserOp 的交易（充值、质押等管理操作）不是打包交易，不计入。
    "bundles": """
        INSERT INTO bundles BY NAME
        WITH ops AS (
            SELECT tx_hash, count(*) AS n_userops, sum(actual_gas_cost_wei) AS userop_gas_paid_wei,
                   count(DISTINCT entry_point) AS n_entry_points,
                   -- 极少数交易里有多个 EntryPoint 的 UserOp（例如一个 UserOp 内部又调用了另一个 EntryPoint）
                   CASE WHEN count(DISTINCT entry_point) > 1 THEN 'multiple' ELSE min(entry_point) END
                       AS entry_point
            FROM userops WHERE date = CAST($day AS DATE) GROUP BY tx_hash)
        SELECT lower(t.hash) AS tx_hash, lower(t.from_address) AS bundler,
               coalesce(o.entry_point, lower(t.to_address)) AS entry_point,
               lower(t.to_address) AS to_address,
               t.receipt_gas_used AS gas_used, t.receipt_effective_gas_price AS effective_gas_price_wei,
               CAST(t.receipt_gas_used AS HUGEINT) * t.receipt_effective_gas_price AS tx_fee_wei,
               t.receipt_status AS status, t.transaction_type, t.block_number,
               CAST(t.block_timestamp AS TIMESTAMP) AS block_ts, CAST($day AS DATE) AS date,
               coalesce(o.n_userops, 0) AS n_userops, coalesce(o.n_entry_points, 0) AS n_entry_points,
               coalesce(o.userop_gas_paid_wei, 0) AS userop_gas_paid_wei,
               coalesce(o.userop_gas_paid_wei, 0) - tx_fee_wei AS bundler_profit_wei
        FROM df_txs t LEFT JOIN ops o ON o.tx_hash = lower(t.hash)
        WHERE o.tx_hash IS NOT NULL
           OR (t.receipt_status = 0 AND lower(t.to_address) IN (SELECT address FROM df_entrypoints))""",
    "eth_price_daily": "INSERT INTO eth_price_daily BY NAME SELECT * EXCLUDE (date), "
                       "CAST($day AS DATE) AS date FROM df_eth_price_daily",
    "tx_type_daily": "INSERT INTO tx_type_daily BY NAME SELECT * EXCLUDE (date), "
                     "CAST($day AS DATE) AS date FROM df_tx_type_daily",
    "day_meta": "INSERT INTO day_meta BY NAME SELECT * EXCLUDE (date), CAST($day AS DATE) AS date "
                "FROM df_day_meta",
}


def load_day(con, raw_dir, day, entrypoints) -> dict:
    """解码 + 在一个事务里替换这一天的数据。返回这一天的统计。"""
    decoded = decode_day(raw_dir, day, entrypoints)
    frames = decoded["frames"]
    ep_df = pd.DataFrame([{"address": a, "version": v["version"]} for a, v in entrypoints.items()])
    con.register("df_entrypoints", ep_df)
    for name, df in frames.items():
        con.register(f"df_{name}", df)
    con.execute("BEGIN TRANSACTION")
    try:
        for table in DAY_TABLES:
            con.execute(f"DELETE FROM {table} WHERE date = CAST($day AS DATE)", {"day": day})
            source = "txs" if table == "bundles" else table      # bundles 由交易表 + userops 生成
            if not frames[source].empty:
                con.execute(INSERT_SQL[table], {"day": day})
        con.execute("DELETE FROM load_log WHERE date = CAST($day AS DATE)", {"day": day})
        con.execute("INSERT INTO load_log (date, raw_signature, n_userops, dropped_unknown_emitter, loaded_at, "
                    "transfers_complete) VALUES (CAST($day AS DATE), $sig, $n, $dropped, now(), $tc)",
                    {"day": day, "sig": raw_signature(raw_dir, day), "n": len(frames["userops"]),
                     "dropped": decoded["stats"]["dropped_unknown_emitter"],
                     "tc": decoded["transfers_complete"]})
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        for name in list(frames) + ["entrypoints"]:
            con.unregister(f"df_{name}")
    return {"date": day, "n_userops": len(frames["userops"]), **decoded["stats"]}

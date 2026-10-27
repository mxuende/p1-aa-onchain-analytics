"""
测试辅助：手工做 ABI 编码，造出"已知答案"的链上日志，用来检验解码是否正确。

ABI 编码规则（我们只用到静态类型 + bytes）：
- 每个字段占 1 个"字"（word）= 32 字节 = 64 个十六进制字符，数字是大端序、左侧补 0；
- 负数用 256 位补码：-1 编码成 64 个 f；
- address 是 20 字节，左侧补 0 到 32 字节；
- bytes 是动态类型：原位置放"偏移量"，尾部放"长度 + 内容（右侧补 0 到 32 字节整数倍）"。
"""
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from config import TOPIC0


def enc_uint(v: int) -> str:
    return format(v, "064x")


def enc_int(v: int) -> str:
    return format(v % (1 << 256), "064x")   # 负数取模后就是补码


def enc_addr(a: str) -> str:
    return a.lower().removeprefix("0x").rjust(64, "0")


def enc_bytes_tail(hex_content: str) -> str:
    """bytes 的尾部：长度（字节数）+ 内容，右侧补 0 到整字。"""
    body = hex_content.removeprefix("0x")
    padded = body + "0" * ((-len(body)) % 64)
    return enc_uint(len(body) // 2) + padded


def t(word: str) -> str:
    """把 64 个十六进制字符变成 topic 字符串。"""
    return "0x" + word


def h32(n: int) -> str:
    """造一个 32 字节的哈希（userOpHash / tx hash）。"""
    return "0x" + format(n, "064x")


def addr(n: int) -> str:
    return "0x" + format(n, "040x")


# ------------------------------------------------------------ 各种事件日志
def uoe(ep, op_hash, sender, paymaster, nonce, success, cost, used):
    topics = [TOPIC0["UserOperationEvent"], op_hash, t(enc_addr(sender)), t(enc_addr(paymaster))]
    data = "0x" + enc_uint(nonce) + enc_uint(int(success)) + enc_uint(cost) + enc_uint(used)
    return ep, topics, data


def deployed(ep, op_hash, sender, factory, paymaster):
    topics = [TOPIC0["AccountDeployed"], op_hash, t(enc_addr(sender))]
    return ep, topics, "0x" + enc_addr(factory) + enc_addr(paymaster)


def revert(ep, op_hash, sender, nonce, reason_hex, event="UserOperationRevertReason"):
    topics = [TOPIC0[event], op_hash, t(enc_addr(sender))]
    if event == "UserOperationPrefundTooLow":
        return ep, topics, "0x" + enc_uint(nonce)
    # 第 2 个字是偏移量 0x40 = 64 字节（跳过 nonce 和偏移量本身这两个字）
    return ep, topics, "0x" + enc_uint(nonce) + enc_uint(64) + enc_bytes_tail(reason_hex)


def swap(pool, amount0, amount1, sqrt_price, liquidity, tick):
    topics = [TOPIC0["UniswapV3Swap"], t(enc_addr(addr(1))), t(enc_addr(addr(2)))]
    data = "0x" + "".join([enc_int(amount0), enc_int(amount1), enc_uint(sqrt_price),
                           enc_uint(liquidity), enc_int(tick)])
    return pool, topics, data


def transfer(token, frm, to, amount):
    topics = [TOPIC0["ERC20Transfer"], t(enc_addr(frm)), t(enc_addr(to))]
    return token, topics, "0x" + enc_uint(amount)


def before_execution(ep):
    return ep, [TOPIC0["BeforeExecution"]], "0x"


# ------------------------------------------------------------ 写一个"假的一天"到 raw 目录
def log_rows(entries, block_number, ts):
    """entries: [(tx_hash, (address, topics, data)), ...] → 原始 aa_logs 格式的行。"""
    rows = []
    for i, (tx_hash, (address, topics, data)) in enumerate(entries):
        rows.append({"address": address, "topics": topics, "data": data, "transaction_hash": tx_hash,
                     "log_index": i, "block_number": block_number, "block_timestamp": ts})
    return rows


def write_day(raw_dir: Path, day: str, logs, transfers, txs, tx_types, meta, with_meta=True,
              transfers_v2=True):
    """按抽取器的目录结构写文件；with_meta=False 模拟"这一天还没抽取完"；
    transfers_v2=False 模拟"转账还是旧版抽取器抽的（漏了大部分），还没有补抽"（不写 transfers_v2_done 标记）。"""
    log_schema = pa.schema([("address", pa.string()), ("topics", pa.list_(pa.string())),
                            ("data", pa.string()), ("transaction_hash", pa.string()),
                            ("log_index", pa.int64()), ("block_number", pa.int64()),
                            ("block_timestamp", pa.timestamp("ns"))])
    tables = {
        "aa_logs": pa.Table.from_pylist(logs, schema=log_schema),
        "aa_token_transfers": pa.Table.from_pylist(transfers, schema=log_schema),
        "aa_txs": pa.Table.from_pandas(pd.DataFrame(txs), preserve_index=False),
        "tx_type_daily": pa.Table.from_pandas(pd.DataFrame(tx_types), preserve_index=False),
        "day_meta": pa.Table.from_pandas(pd.DataFrame([meta]), preserve_index=False),
        "transfers_v2_done": pa.table({"date": [day], "n_transfers": [len(transfers)]}),
    }
    for name, table in tables.items():
        if (name == "day_meta" and not with_meta) or (name == "transfers_v2_done" and not transfers_v2):
            continue
        path = raw_dir / name / f"date={day}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(table, path)

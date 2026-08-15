"""
补充抽取：哪些 UserOp 的 sender 是"合约账户"（有部署记录），哪些不是（EOA + EIP-7702 委托）。

为什么需要：
- ERC-4337 智能账户是合约，一定在 contracts 表里有创建记录；
- EIP-7702 账户本质是普通地址（EOA），把代码"委托"给一个合约实现，它**不会**出现在 contracts 表里，也不会有 AccountDeployed 事件；
- 只看 AccountDeployed 事件会把 7702 账户和"窗口期之前就部署好的老账户"混在一起，所以要查 contracts 表区分。

做法：
1. 从已抽取的 aa_logs 中取出所有 UserOperationEvent 的 sender（约 113 万个地址）；
2. 扫描 AWS 公开数据集 contracts 表（2025-03-01 起，只读 address / block_number / block_timestamp 三列），
   只保留属于 sender 集合的地址 → 得到这些账户的创建日期。
   （EntryPoint v0.8 在 2025 年上线，7702 随 2025-05 的 Pectra 升级启用；更早部署的老账户会被归为"窗口前部署、日期未知"。）

输出：data/raw/aa_senders.parquet；data/raw/sender_contracts/date=YYYY-MM-DD.parquet
用法：python src/extract/extract_contracts.py --start 2025-03-01 --end 2026-12-12 --workers 6
"""
import argparse
import datetime as dt
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from extract_onchain import ENTRYPOINTS, RAW, TOPIC, day_files, s3, write_atomic  # noqa: E402

SENDERS = RAW / "aa_senders.parquet"
OUT = RAW / "sender_contracts"


def build_sender_set():
    """用 DuckDB 从 aa_logs 中取出全部 sender（topics[3] 是 32 字节，地址是最后 20 字节 = 40 个十六进制字符）。"""
    eps = ",".join(f"'{a}'" for a in ENTRYPOINTS.to_pylist())
    con = duckdb.connect()
    con.execute(f"""
        COPY (
          SELECT '0x' || substr(lower(topics[3]), 27) AS sender, min(block_timestamp) AS first_userop_ts
          FROM read_parquet('{RAW.as_posix()}/aa_logs/*.parquet')
          WHERE lower(topics[1]) = '{TOPIC["UserOperationEvent"]}' AND lower(address) IN ({eps})
          GROUP BY 1
        ) TO '{SENDERS.as_posix()}' (FORMAT parquet)""")


def process_day(day):
    out = OUT / f"date={day}.parquet"
    if out.exists():
        return day, "skip", 0.0
    senders = pq.read_table(SENDERS, columns=["sender"])["sender"]
    t0, err = time.time(), ""
    for attempt in range(4):
        try:
            fs, parts = s3(), []
            for path in day_files(fs, "contracts", day):
                f = pq.ParquetFile(path, filesystem=fs)
                for i in range(f.num_row_groups):
                    tb = f.read_row_group(i, columns=["address", "block_number", "block_timestamp"])
                    parts.append(tb.filter(pc.is_in(pc.utf8_lower(tb["address"]), value_set=senders)))
            if not parts:
                return day, "FAILED no contracts files", time.time() - t0
            res = pa.concat_tables(parts)
            write_atomic(res, out)
            return day, f"ok matched={res.num_rows}", time.time() - t0
        except Exception as e:  # noqa: BLE001
            err = repr(e)
            time.sleep(10 * (attempt + 1))
    return day, f"FAILED {err}", time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2025-03-01")
    ap.add_argument("--end", default="2026-12-12")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    if not SENDERS.exists():
        build_sender_set()
    d0, d1 = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)
    days = [str(d0 + dt.timedelta(n)) for n in range((d1 - d0).days + 1)]
    with ProcessPoolExecutor(a.workers) as ex:
        for f in as_completed([ex.submit(process_day, d) for d in days]):
            day, status, sec = f.result()
            print(f"{day} {status} {sec:.0f}s", flush=True)


if __name__ == "__main__":
    sys.exit(main())

"""
从 AWS 公开区块链数据集（Ethereum 主网，parquet 格式，免登录）抽取 ERC-4337 账户抽象相关数据。

为什么要自己抽取：
- 原始数据每天约 1GB 日志 + 0.8GB 交易，全量下载不现实；
- parquet 是列式存储，只读需要的列、逐个 row group 过滤，单日只需 1–2 分钟。

输出（每天一组文件；day_meta 最后写入，它存在才代表这一天完整，可断点续跑）：
- data/raw/aa_logs/date=YYYY-MM-DD.parquet        ERC-4337 事件日志 + Uniswap ETH/USDC 成交日志（用于算 ETH 美元价格）
- data/raw/aa_token_transfers/date=…parquet        与 UserOp 同一笔交易里的 ERC-20 Transfer 日志
                                                    （用于：判断 paymaster 是"真代付"还是"用户用代币付 gas"；
                                                      以及智能账户实际在转什么币，例如 USDC/USDT）
- data/raw/aa_txs/date=…parquet                    打包交易：①包含 UserOp 事件的交易；②发给 EntryPoint 但失败的交易
                                                    （失败的打包交易不产生事件，但 bundler 仍然付了 gas，算 bundler 利润时必须计入）
- data/raw/tx_type_daily/date=…parquet             全网每日按交易类型的计数（type 4 = EIP-7702 设置代码交易）
- data/raw/day_meta/date=…parquet                  完整性校验：当天扫描的行数、区块号范围（用来检查相邻两天的区块是否连续）

用法：python src/extract/extract_onchain.py --start 2026-06-01 --end 2026-12-12 --workers 5
修复早期漏抽的转账：python src/extract/extract_onchain.py --transfers-only --workers 6

注意：AWS 数据集里同一笔交易的日志会散落在不同 row group（行是打乱的），所以 ERC-20 转账要在拿到
"全天" AA 交易哈希之后再扫一遍日志去匹配（见 extract_transfers），这会让每天的抽取时间多约一倍。
"""
import argparse
import datetime as dt
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.fs as pafs
import pyarrow.parquet as pq

BUCKET = "aws-public-blockchain/v1.0/eth"
ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"

# 事件签名（topic0 = keccak256(事件签名)）。不同版本 EntryPoint 的事件签名相同，所以按 topic0 过滤能覆盖所有版本，
# 但其他合约也可能发出同签名的事件，所以后续处理时还要用 EntryPoint 地址白名单再过滤一次。
TOPIC = {
    "UserOperationEvent": "0x49628fd1471006c1482da88028e9ce4dbb080b815c9b0344d39e5a8e6ec1419f",
    "AccountDeployed": "0xd51a9c61267aa6196961883ecf5ff2da6619c37dac0fa92122513fb32c032d2d",
    "UserOperationRevertReason": "0x1c4fada7374c0a9ee8841fc38afe82932dc0f8e69012e927f061a8bae611a201",
    "PostOpRevertReason": "0xf62676f440ff169a3a9afdbf812e89e7f95975ee8e5c31214ffdef631c5f4792",  # v0.7+
    "UserOperationPrefundTooLow": "0x67b4fa9642f42120bf031f3051d1824b0fe25627945b27b8a6a65d5761d5482e",  # v0.7+
    "BeforeExecution": "0xbb47ee3e183a558b1a2ff0874b079f3fc5478b7454eacf2bfc5af2ff5878f972",
    "UniswapV3Swap": "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
    "ERC20Transfer": "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
}
AA_TOPICS = pa.array([TOPIC[k] for k in ("UserOperationEvent", "AccountDeployed", "UserOperationRevertReason",
                                          "PostOpRevertReason", "UserOperationPrefundTooLow", "BeforeExecution")])
# 已知 EntryPoint 合约（来自 eth-infinitism/account-abstraction 官方发布）：v0.6 / v0.7 / v0.8 / v0.9
ENTRYPOINTS = pa.array([
    "0x5ff137d4b0fdcd49dca30c7cf57e578a026d2789",
    "0x0000000071727de22e5e9d8baf0edac6f37da032",
    "0x4337084d9e255ff0702461cf8895ce9e3b5ff108",
    "0x433709009b8330fda32311df1c2afa402ed8d009",
])
# Uniswap V3 USDC/WETH 0.05% 池：以太坊上流动性最大的 ETH/USD 交易池，用它的成交价当日 ETH 价格
UNI_USDC_WETH_005 = "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640"

LOG_COLS = ["address", "topics", "data", "transaction_hash", "log_index",
            "block_number", "block_timestamp"]
TX_COLS = ["hash", "from_address", "to_address", "receipt_gas_used", "receipt_effective_gas_price",
           "receipt_status", "transaction_type", "block_number", "block_timestamp"]


def s3():
    return pafs.S3FileSystem(anonymous=True, region="us-east-2",
                             proxy_options=os.environ.get("HTTPS_PROXY") or None)


def day_files(fs, table, day):
    sel = pafs.FileSelector(f"{BUCKET}/{table}/date={day}/", allow_not_found=True)
    return [i.path for i in fs.get_file_info(sel) if i.path.endswith(".parquet")]


def first_topic(topics):
    """取每条日志的 topic0（事件签名）。匿名事件的 topics 为空列表，需要先替换成 [""] 避免越界。"""
    empty = pa.scalar([""], pa.list_(pa.string()))
    has_topic = pc.greater(pc.fill_null(pc.list_value_length(topics), 0), 0)
    return pc.utf8_lower(pc.list_element(pc.if_else(has_topic, topics, empty), 0))


def update_range(meta, key_min, key_max, column):
    """记录这一批数据的最小/最大区块号（用于完整性校验：相邻两天的区块号应当首尾相接）。"""
    mn, mx = pc.min_max(column).values()
    if mn.as_py() is None:
        return
    meta[key_min] = mn.as_py() if meta[key_min] is None else min(meta[key_min], mn.as_py())
    meta[key_max] = mx.as_py() if meta[key_max] is None else max(meta[key_max], mx.as_py())


def extract_logs(fs, day, meta):
    """第一遍扫描：逐个 row group 读取日志，保留 AA 事件和 Uniswap 成交。"""
    aa_parts = []
    meta.update(log_rows=0, log_min_block=None, log_max_block=None)
    for path in day_files(fs, "logs", day):
        f = pq.ParquetFile(path, filesystem=fs)
        for i in range(f.num_row_groups):
            tb = f.read_row_group(i, columns=LOG_COLS)
            meta["log_rows"] += tb.num_rows
            update_range(meta, "log_min_block", "log_max_block", tb["block_number"])
            topic0 = first_topic(tb["topics"])
            is_aa = pc.is_in(topic0, value_set=AA_TOPICS)
            is_uni = pc.and_(pc.equal(pc.utf8_lower(tb["address"]), UNI_USDC_WETH_005),
                             pc.equal(topic0, TOPIC["UniswapV3Swap"]))
            aa_parts.append(tb.filter(pc.or_(is_aa, is_uni)))
    if not aa_parts:
        return None
    return pa.concat_tables(aa_parts)


def aa_tx_hashes(logs):
    """一天内所有含 AA 事件的交易哈希（小写）。"""
    aa_mask = pc.is_in(first_topic(logs["topics"]), value_set=AA_TOPICS)
    return pc.unique(pc.utf8_lower(logs.filter(aa_mask)["transaction_hash"]))


def extract_transfers(fs, day, tx_hashes):
    """第二遍扫描：保留"属于当天任意一笔 AA 交易"的 ERC-20 Transfer 日志。

    为什么要单独扫第二遍：AWS 数据集里每个 row group 都覆盖全天的区块范围，行是打乱的，
    同一笔交易的日志会散落在不同的 row group。所以必须先拿到"全天"的 AA 交易哈希集合，
    再去匹配转账——只在同一个 row group 里匹配，会漏掉大量转账（早期版本的教训）。
    """
    parts = []
    for path in day_files(fs, "logs", day):
        f = pq.ParquetFile(path, filesystem=fs)
        for i in range(f.num_row_groups):
            tb = f.read_row_group(i, columns=LOG_COLS)
            is_transfer = pc.and_(pc.equal(first_topic(tb["topics"]), TOPIC["ERC20Transfer"]),
                                  pc.is_in(pc.utf8_lower(tb["transaction_hash"]), value_set=tx_hashes))
            parts.append(tb.filter(is_transfer))
    return pa.concat_tables(parts) if parts else None


def extract_txs(fs, day, tx_hashes, meta):
    parts, type_counts = [], {}
    meta.update(tx_rows=0, tx_min_block=None, tx_max_block=None)
    for path in day_files(fs, "transactions", day):
        f = pq.ParquetFile(path, filesystem=fs)
        for i in range(f.num_row_groups):
            tb = f.read_row_group(i, columns=TX_COLS)
            meta["tx_rows"] += tb.num_rows
            update_range(meta, "tx_min_block", "tx_max_block", tb["block_number"])
            for item in pc.value_counts(tb["transaction_type"]).to_pylist():
                type_counts[item["values"]] = type_counts.get(item["values"], 0) + item["counts"]
            keep = pc.or_(pc.is_in(pc.utf8_lower(tb["hash"]), value_set=tx_hashes),
                          pc.is_in(pc.utf8_lower(pc.fill_null(tb["to_address"], "")), value_set=ENTRYPOINTS))
            parts.append(tb.filter(keep))
    txs = pa.concat_tables(parts) if parts else None
    daily = pa.table({"date": [day] * len(type_counts),
                      "transaction_type": list(type_counts.keys()),
                      "n_tx": list(type_counts.values())})
    return txs, daily


def write_atomic(table, path):
    """先写临时文件再改名：别的进程正在读这个文件时，不会读到写了一半的内容。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    pq.write_table(table, tmp)
    os.replace(tmp, path)


def process_day(day):
    out = {name: RAW / name / f"date={day}.parquet"
           for name in ("aa_logs", "aa_token_transfers", "aa_txs", "tx_type_daily", "day_meta")}
    if out["day_meta"].exists():
        return day, "skip", 0.0
    t0 = time.time()
    err = ""
    for attempt in range(4):  # 网络偶发错误时重试
        try:
            fs = s3()
            meta = {"date": day}
            logs = extract_logs(fs, day, meta)
            if logs is None:
                return day, "FAILED no log files for this date", time.time() - t0
            tx_hashes = aa_tx_hashes(logs)
            transfers = extract_transfers(fs, day, tx_hashes)
            meta["n_transfers"] = transfers.num_rows
            txs, daily = extract_txs(fs, day, tx_hashes, meta)
            if txs is None:
                return day, "FAILED no transaction files for this date", time.time() - t0
            write_atomic(logs, out["aa_logs"])
            write_atomic(transfers, out["aa_token_transfers"])
            write_atomic(txs, out["aa_txs"])
            write_atomic(daily, out["tx_type_daily"])
            write_atomic(pa.table({k: [v] for k, v in meta.items()}), out["day_meta"])  # 最后写：完成标记
            return day, (f"ok logs={logs.num_rows} transfers={transfers.num_rows} txs={txs.num_rows} "
                         f"blocks={meta['log_min_block']}-{meta['log_max_block']}"), time.time() - t0
        except Exception as e:  # noqa: BLE001
            err = repr(e)
            time.sleep(10 * (attempt + 1))
    return day, f"FAILED {err}", time.time() - t0


def backfill_transfers_day(day):
    """修复模式：用本地已抽取的 aa_logs 得到全天 AA 交易哈希，只重抽 ERC-20 转账（不重抽其他表）。

    完成标记：data/raw/transfers_v2_done/date=….parquet（记录转账条数）。
    """
    done = RAW / "transfers_v2_done" / f"date={day}.parquet"
    if done.exists():
        return day, "skip", 0.0
    if not (RAW / "day_meta" / f"date={day}.parquet").exists():
        return day, "FAILED day not extracted yet (no day_meta)", 0.0
    t0, err = time.time(), ""
    tx_hashes = aa_tx_hashes(pq.read_table(RAW / "aa_logs" / f"date={day}.parquet"))
    for attempt in range(4):
        try:
            transfers = extract_transfers(s3(), day, tx_hashes)
            write_atomic(transfers, RAW / "aa_token_transfers" / f"date={day}.parquet")
            write_atomic(pa.table({"date": [day], "n_transfers": [transfers.num_rows]}), done)
            return day, f"ok transfers={transfers.num_rows}", time.time() - t0
        except Exception as e:  # noqa: BLE001
            err = repr(e)
            time.sleep(10 * (attempt + 1))
    return day, f"FAILED {err}", time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2026-06-01")
    ap.add_argument("--end", default="2026-12-12")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--transfers-only", action="store_true",
                    help="只重抽 ERC-20 转账（修复早期版本漏抽的问题），其他表保持不变")
    a = ap.parse_args()
    d0, d1 = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)
    days = [str(d0 + dt.timedelta(n)) for n in range((d1 - d0).days + 1)]
    with ProcessPoolExecutor(a.workers) as ex:
        job = backfill_transfers_day if a.transfers_only else process_day
        futs = [ex.submit(job, d) for d in days]
        for f in as_completed(futs):
            day, status, sec = f.result()
            print(f"{day} {status} {sec:.0f}s", flush=True)


if __name__ == "__main__":
    sys.exit(main())

"""
实体标注：把 factory / paymaster / bundler / EntryPoint 地址翻译成"谁"（账户实现、服务商）。

解决什么问题：分析报告里写"0x5c32…6295 占 66%"没人看得懂，要写成"某某账户实现"。
但标注错了比不标更糟，所以规则很严格：
- 只用官方来源（厂商在 GitHub 上的官方仓库/文档里的部署地址，通过 raw.githubusercontent.com 获取）；
- 每条标注都带 source_url，可以用 `python src/labels/build_labels.py --verify` 重新下载来源逐条核对；
- 查不到来源的地址一律不标，图表里显示为 "unlabeled 0x1234…abcd"。
注意：factory 是"账户实现"，不等于某个 App —— 例如 Safe、Coinbase Smart Wallet 的 factory 被很多 App 共用。
"""
import argparse
import sys
import urllib.request
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import ENTRYPOINTS, LABELS_CSV  # noqa: E402

ROLES = {"entrypoint", "factory", "paymaster", "bundler"}
CONFIDENCE = {"verified", "likely"}
COLUMNS = ["address", "role", "entity", "source_url", "confidence", "note"]


def load_labels(csv_path=LABELS_CSV) -> pd.DataFrame:
    """读取人工整理的标注表并做校验（地址格式、角色、置信度、来源链接）。"""
    df = pd.read_csv(csv_path, dtype=str, encoding="utf-8").fillna("")
    df["address"] = df["address"].str.strip().str.lower()
    bad = df[~df["address"].str.fullmatch(r"0x[0-9a-f]{40}")
             | ~df["role"].isin(ROLES) | ~df["confidence"].isin(CONFIDENCE)
             | ~df["source_url"].str.startswith("https://raw.githubusercontent.com/")]
    if not bad.empty:
        raise ValueError(f"entity_labels.csv 有不合规的行：\n{bad}")
    if df.duplicated(["address", "role"]).any():
        raise ValueError("entity_labels.csv 有重复的 (address, role)")
    return df[COLUMNS]


def entrypoint_labels() -> pd.DataFrame:
    """EntryPoint 的标注直接来自 config.ENTRYPOINTS 白名单（v0.9 的来源不是 eth-infinitism，置信度记为 likely）。"""
    rows = [{"address": a, "role": "entrypoint", "entity": f"EntryPoint {v['version']}",
             "source_url": v["source_url"],
             "confidence": "verified" if "eth-infinitism" in v["source_url"] else "likely",
             "note": "ERC-4337 官方 EntryPoint 合约"} for a, v in ENTRYPOINTS.items()]
    return pd.DataFrame(rows, columns=COLUMNS)


def all_labels(csv_path=LABELS_CSV) -> pd.DataFrame:
    return pd.concat([entrypoint_labels(), load_labels(csv_path)], ignore_index=True)


def short_address(address: str) -> str:
    return f"{address[:6]}…{address[-4:]}"


def display_name(address: str, labels: pd.DataFrame, role: str) -> str:
    """图表/报告里显示的名字：有标注用实体名，没有就显示 "unlabeled 0x1234…abcd"。"""
    hit = labels[(labels["address"] == address.lower()) & (labels["role"] == role)]
    return hit["entity"].iloc[0] if len(hit) else f"unlabeled {short_address(address)}"


def verify_sources(labels: pd.DataFrame) -> pd.DataFrame:
    """重新下载每个 source_url，检查地址字符串（不区分大小写）确实出现在来源文件里。"""
    cache, found = {}, []
    for url, address in zip(labels["source_url"], labels["address"]):
        if url not in cache:
            try:
                with urllib.request.urlopen(url, timeout=30) as resp:
                    cache[url] = resp.read().decode("utf-8", errors="replace").lower()
            except OSError as e:
                cache[url] = ""
                print(f"下载失败 {url}: {e}")
        found.append(address in cache[url])
    return labels.assign(found_in_source=found)


def main():
    ap = argparse.ArgumentParser(description="校验实体标注表")
    ap.add_argument("--verify", action="store_true", help="联网下载每条来源，确认地址确实出现在来源里")
    args = ap.parse_args()
    labels = all_labels()
    print(labels.groupby(["role", "confidence"]).size().to_string())
    if args.verify:
        checked = verify_sources(labels)
        missing = checked[~checked["found_in_source"]]
        print(f"核对 {len(checked)} 条，来源里找不到的 {len(missing)} 条")
        if len(missing):
            print(missing[["address", "role", "entity", "source_url"]].to_string())
            sys.exit(1)


if __name__ == "__main__":
    main()

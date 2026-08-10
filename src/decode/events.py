"""
把原始日志解码成"一行一个业务事件"的表：UserOperation、账户部署、失败原因、Uniswap 成交、ERC-20 转账。

解决什么问题：
- 原始日志只有 address / topics / data 三列十六进制字符串，看不出业务含义；
- 任何合约都能发出同名事件，所以 ERC-4337 事件只认白名单里的 EntryPoint 发出的（防伪造）；
- Swap 事件只认 Uniswap USDC/WETH 0.05% 池（别的池子的价格单位不一样）。

为什么用纯 Python 循环：每天只有几万条日志，逐行解码 1 秒以内，比向量化写法好懂得多。
"""
from collections import Counter

import pandas as pd

from config import TOPIC0, UNISWAP_USDC_WETH_POOL
from src.decode.abi import (read_dynamic_bytes, split_words, strip_0x, word_to_address,
                            word_to_bool, word_to_int, word_to_uint)

EVENT_BY_TOPIC0 = {topic: name for name, topic in TOPIC0.items()}
REVERT_EVENTS = ("UserOperationRevertReason", "PostOpRevertReason", "UserOperationPrefundTooLow")
ENTRYPOINT_EVENTS = ("UserOperationEvent", "AccountDeployed") + REVERT_EVENTS
NONCE_SEQ_BITS = 64      # ERC-4337 的 nonce：高 192 位是 key（"通道"），低 64 位是该通道内的序号

# 每张输出表的列（即使当天没有数据，也要返回带列名的空表）
LOCATION = ["tx_hash", "log_index", "block_number", "block_ts"]
COLUMNS = {
    "userops": ["user_op_hash", "sender", "paymaster", "nonce", "nonce_key", "nonce_seq", "success",
                "actual_gas_cost_wei", "actual_gas_used", "entry_point", "entry_point_version"] + LOCATION,
    "account_deployments": ["user_op_hash", "sender", "factory", "paymaster", "entry_point"] + LOCATION,
    "revert_reasons": ["user_op_hash", "sender", "nonce", "revert_reason_hex", "reason_type",
                       "entry_point"] + LOCATION,
    "swaps": ["amount0", "amount1", "sqrt_price_x96", "liquidity", "tick"] + LOCATION,
    "token_transfers": ["token", "from_addr", "to_addr", "amount_raw"] + LOCATION,
}


# ------------------------------------------------------------ 单条日志的解码
def decode_user_operation_event(topics, data):
    """UserOperationEvent(bytes32 indexed userOpHash, address indexed sender, address indexed paymaster,
                          uint256 nonce, bool success, uint256 actualGasCost, uint256 actualGasUsed)
    3 个 indexed 参数在 topics[1..3]；其余 4 个按顺序在 data 的 4 个字里。"""
    nonce_w, success_w, cost_w, used_w = split_words(data)[:4]
    nonce = word_to_uint(nonce_w)
    return {
        "user_op_hash": "0x" + strip_0x(topics[1]),
        "sender": word_to_address(topics[2]),
        "paymaster": word_to_address(topics[3]),       # 0 地址 = 没有 paymaster，账户自己付 gas
        "nonce": nonce,
        "nonce_key": nonce >> NONCE_SEQ_BITS,           # 右移 64 位 = 取高 192 位
        "nonce_seq": nonce & ((1 << NONCE_SEQ_BITS) - 1),  # 与上 64 个 1 = 取低 64 位
        "success": word_to_bool(success_w),
        "actual_gas_cost_wei": word_to_uint(cost_w),    # 实际 gas 费（wei），由账户或 paymaster 支付
        "actual_gas_used": word_to_uint(used_w),
    }


def decode_account_deployed(topics, data):
    """AccountDeployed(bytes32 indexed userOpHash, address indexed sender, address factory, address paymaster)
    注意：factory 和 paymaster 没有 indexed，所以在 data 里，不在 topics 里。"""
    factory_w, paymaster_w = split_words(data)[:2]
    return {"user_op_hash": "0x" + strip_0x(topics[1]), "sender": word_to_address(topics[2]),
            "factory": word_to_address(factory_w), "paymaster": word_to_address(paymaster_w)}


def decode_revert_event(topics, data):
    """三种失败事件共用：前两个参数都是 indexed 的 userOpHash 和 sender，data 第 1 个字是 nonce。
    - UserOperationRevertReason / PostOpRevertReason：data 第 2 个字是 bytes 的偏移量 → 读出失败原因；
    - UserOperationPrefundTooLow：只有 nonce，没有失败原因（返回 None）。"""
    words = split_words(data)
    reason = read_dynamic_bytes(data, head_index=1) if len(words) >= 3 else None
    return {"user_op_hash": "0x" + strip_0x(topics[1]), "sender": word_to_address(topics[2]),
            "nonce": word_to_uint(words[0]), "revert_reason_hex": reason}


def decode_uniswap_swap(topics, data):
    """Swap(address indexed sender, address indexed recipient, int256 amount0, int256 amount1,
            uint160 sqrtPriceX96, uint128 liquidity, int24 tick)
    amount 是"池子视角"的净变动：正数 = 池子收到，负数 = 池子付出，所以必须按补码解有符号数。"""
    a0, a1, sqrt_p, liq, tick = split_words(data)[:5]
    return {"amount0": word_to_int(a0), "amount1": word_to_int(a1),
            "sqrt_price_x96": word_to_uint(sqrt_p), "liquidity": word_to_uint(liq),
            "tick": word_to_int(tick)}


def decode_erc20_transfer(topics, data):
    """ERC-20 Transfer(address indexed from, address indexed to, uint256 value)。
    ERC-721（NFT）的 Transfer 签名完全相同，但 tokenId 也是 indexed（4 个 topics、data 为空），
    所以用"3 个 topics + data 恰好 1 个字"来区分，不是 ERC-20 的返回 None。"""
    if len(topics) != 3 or len(strip_0x(data)) != 64:
        return None
    return {"from_addr": word_to_address(topics[1]), "to_addr": word_to_address(topics[2]),
            "amount_raw": word_to_uint(strip_0x(data))}


# ------------------------------------------------------------ 整张表的解码
def _iter_logs(logs: pd.DataFrame):
    """逐行产出 (地址, topics, data, 位置信息)，并统一成小写。"""
    for address, topics, data, tx_hash, log_index, block_number, ts in zip(
            logs["address"], logs["topics"], logs["data"], logs["transaction_hash"],
            logs["log_index"], logs["block_number"], logs["block_timestamp"]):
        topics = [str(x).lower() for x in (topics if topics is not None else [])]
        location = {"tx_hash": str(tx_hash).lower(), "log_index": int(log_index),
                    "block_number": int(block_number), "block_ts": ts}
        yield str(address).lower(), topics, str(data or "0x").lower(), location


def decode_logs(logs: pd.DataFrame, entrypoints: dict) -> dict:
    """解码一天的 aa_logs。entrypoints：{地址: {"version": ...}} 白名单。

    返回 {"userops": DataFrame, "account_deployments": ..., "revert_reasons": ..., "swaps": ...,
          "stats": {"dropped_unknown_emitter": 被白名单丢弃的条数, "dropped_by_event": {事件名: 条数}}}"""
    rows = {name: [] for name in ("userops", "account_deployments", "revert_reasons", "swaps")}
    dropped = Counter()
    for address, topics, data, loc in _iter_logs(logs):
        event = EVENT_BY_TOPIC0.get(topics[0]) if topics else None
        if event in ENTRYPOINT_EVENTS:
            if address not in entrypoints:          # 白名单之外的合约发出的 → 丢弃（防伪造）
                dropped[event] += 1
                continue
            if event == "UserOperationEvent":
                rows["userops"].append({**decode_user_operation_event(topics, data), "entry_point": address,
                                        "entry_point_version": entrypoints[address]["version"], **loc})
            elif event == "AccountDeployed":
                rows["account_deployments"].append({**decode_account_deployed(topics, data),
                                                    "entry_point": address, **loc})
            else:
                rows["revert_reasons"].append({**decode_revert_event(topics, data), "reason_type": event,
                                               "entry_point": address, **loc})
        elif event == "UniswapV3Swap" and address == UNISWAP_USDC_WETH_POOL:
            rows["swaps"].append({**decode_uniswap_swap(topics, data), **loc})
        # BeforeExecution 等其他事件：不需要，跳过
    out = {name: pd.DataFrame(r, columns=COLUMNS[name]) for name, r in rows.items()}
    out["stats"] = {"dropped_unknown_emitter": sum(dropped.values()), "dropped_by_event": dict(dropped)}
    return out


def decode_transfers(logs: pd.DataFrame) -> pd.DataFrame:
    """解码一天的 aa_token_transfers（只保留 ERC-20 转账，NFT 转账跳过）。"""
    rows = []
    for address, topics, data, loc in _iter_logs(logs):
        if topics and topics[0] == TOPIC0["ERC20Transfer"]:
            decoded = decode_erc20_transfer(topics, data)
            if decoded is not None:
                rows.append({"token": address, **decoded, **loc})
    return pd.DataFrame(rows, columns=COLUMNS["token_transfers"])

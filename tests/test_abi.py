"""测试：手写 ABI 解码。用手工编码的"已知答案"日志，检查每个字段都解得对。"""
import pandas as pd

from config import ENTRYPOINTS, UNISWAP_USDC_WETH_POOL, ZERO_ADDRESS
from src.decode import abi, events
from fake_chain import (addr, deployed, enc_int, enc_uint, h32, revert, swap, transfer,
                        uoe, log_rows)

EP07 = "0x0000000071727de22e5e9d8baf0edac6f37da032"
SENDER = "0xaba6cdcd3d0ff7b00e99853c32e07dc5d5ef1ed6"
PAYMASTER = "0x777777777777aec03fd955926dbf81597e66834c"


def test_words_and_twos_complement():
    data = "0x" + enc_uint(5) + enc_int(-1) + enc_int(-200000)
    words = abi.split_words(data)
    assert len(words) == 3 and all(len(w) == 64 for w in words)
    assert abi.word_to_uint(words[0]) == 5
    assert words[1] == "f" * 64                 # -1 的补码是全 f
    assert abi.word_to_uint(words[1]) == 2 ** 256 - 1   # 当成无符号数读就是一个天文数字
    assert abi.word_to_int(words[1]) == -1               # 当成有符号数读才对
    assert abi.word_to_int(words[2]) == -200000
    assert abi.word_to_address("0" * 24 + "ab" * 20) == "0x" + "ab" * 20


def test_decode_useroperationevent():
    big_cost = 12_345_678_901_234_567_890_123     # ≈12345 ETH，超过 int64 上限，必须用 Python 大整数
    nonce = (7 << 64) | 42                         # 4337 的 nonce = key(高 192 位) + 序号(低 64 位)
    _, topics, data = uoe(EP07, h32(0xabc), SENDER, PAYMASTER, nonce, False, big_cost, 123_456)
    ev = events.decode_user_operation_event([x.upper() if i == 0 else x for i, x in enumerate(topics)],
                                            data)
    assert ev["user_op_hash"] == h32(0xabc)
    assert ev["sender"] == SENDER
    assert ev["paymaster"] == PAYMASTER
    assert ev["nonce"] == nonce
    assert ev["nonce_key"] == 7 and ev["nonce_seq"] == 42
    assert ev["success"] is False
    assert ev["actual_gas_cost_wei"] == big_cost
    assert ev["actual_gas_used"] == 123_456


def test_decode_account_deployed():
    factory = "0x0ba5ed0c6aa8c49038f819e587e2633c4a9f428a"
    _, topics, data = deployed(EP07, h32(1), SENDER, factory, ZERO_ADDRESS)
    ev = events.decode_account_deployed(topics, data)
    assert ev == {"user_op_hash": h32(1), "sender": SENDER, "factory": factory,
                  "paymaster": ZERO_ADDRESS}


def test_decode_revert_reasons():
    # Error(string) 的选择器 0x08c379a0 + 随便一段内容（长度 36 字节，不是 32 的整数倍，检查补零处理）
    reason = "0x08c379a0" + "11" * 32
    _, topics, data = revert(EP07, h32(2), SENDER, 9, reason)
    ev = events.decode_revert_event(topics, data)
    assert ev["nonce"] == 9 and ev["sender"] == SENDER
    assert ev["revert_reason_hex"] == reason
    _, topics, data = revert(EP07, h32(3), SENDER, 10, "", event="UserOperationPrefundTooLow")
    ev = events.decode_revert_event(topics, data)
    assert ev["nonce"] == 10 and ev["revert_reason_hex"] is None


def test_decode_uniswap_swap_signed_ints():
    # 用户卖出 1 ETH、换走 3000 USDC：池子收到 WETH（amount1 > 0），付出 USDC（amount0 < 0）
    _, topics, data = swap(UNISWAP_USDC_WETH_POOL, -3_000_000_000, 10 ** 18, 2 ** 96, 10 ** 20, -197_000)
    ev = events.decode_uniswap_swap(topics, data)
    assert ev["amount0"] == -3_000_000_000
    assert ev["amount1"] == 10 ** 18
    assert ev["sqrt_price_x96"] == 2 ** 96
    assert ev["liquidity"] == 10 ** 20
    assert ev["tick"] == -197_000


def test_decode_erc20_transfer_and_skip_nft():
    token = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
    _, topics, data = transfer(token, SENDER, PAYMASTER, 1_500_000)
    assert events.decode_erc20_transfer(topics, data) == {
        "from_addr": SENDER, "to_addr": PAYMASTER, "amount_raw": 1_500_000}
    # ERC-721 的 Transfer 同名同签名，但 tokenId 是第 4 个 topic、data 为空 → 不是 ERC-20，返回 None
    nft_topics = topics + ["0x" + enc_uint(77)]
    assert events.decode_erc20_transfer(nft_topics, "0x") is None


def test_only_known_entrypoints():
    fake_ep = "0x7529abff0f8665a4e7fcd532d0f528090435d10e"   # 数据里真实出现过的非官方合约
    ts = pd.Timestamp("2026-06-01 12:00:00")
    entries = [
        ("0x" + "a1" * 32, uoe(EP07.upper().replace("0X", "0x"), h32(10), SENDER, PAYMASTER, 1, True, 5, 6)),
        ("0x" + "a2" * 32, uoe(fake_ep, h32(11), SENDER, PAYMASTER, 2, True, 5, 6)),
        ("0x" + "a2" * 32, deployed(fake_ep, h32(11), addr(99), addr(98), ZERO_ADDRESS)),
        ("0x" + "a3" * 32, swap(UNISWAP_USDC_WETH_POOL, -3_000_000_000, 10 ** 18, 2 ** 96, 1, 0)),
        ("0x" + "a3" * 32, swap(addr(5), -1, 1, 2 ** 96, 1, 0)),   # 其他池子的 Swap 不能用来算价格
    ]
    decoded = events.decode_logs(pd.DataFrame(log_rows(entries, 100, ts)), ENTRYPOINTS)
    assert list(decoded["userops"]["user_op_hash"]) == [h32(10)]
    assert decoded["userops"]["entry_point"].iloc[0] == EP07          # 大小写已统一
    assert decoded["userops"]["entry_point_version"].iloc[0] == "v0.7"
    assert len(decoded["account_deployments"]) == 0
    assert len(decoded["swaps"]) == 1
    assert decoded["stats"]["dropped_by_event"] == {"UserOperationEvent": 1, "AccountDeployed": 1}

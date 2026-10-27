"""测试：ETH 美元价格。用构造的 Swap 得到已知价格（token0 = USDC 6 位小数，token1 = WETH 18 位小数）。"""
import math

import pandas as pd
import pytest

from src.decode import price


def sqrt_price_for(eth_usd: float) -> int:
    """反推：ETH = eth_usd 美元时池子的 sqrtPriceX96（用来构造测试数据）。"""
    raw_price = 10 ** 18 / (eth_usd * 10 ** 6)        # 1 个最小单位 USDC 值多少 wei
    return int(math.sqrt(raw_price) * 2 ** 96)


def test_swap_price_usd_uses_decimals_and_abs():
    # 池子付出 3000 USDC（负数）、收到 1 WETH（正数）→ 1 ETH = 3000 USD
    assert price.swap_price_usd(-3_000_000_000, 10 ** 18) == pytest.approx(3000.0)
    # 方向相反（池子收 USDC、付 WETH），价格一样
    assert price.swap_price_usd(1_500_000_000, -(10 ** 18) // 2) == pytest.approx(3000.0)
    assert price.swap_price_usd(5, 0) is None          # 没有 WETH 变动，无法算价格


def test_sqrt_price_to_eth_usd():
    assert price.sqrt_price_to_eth_usd(sqrt_price_for(3456.78)) == pytest.approx(3456.78, rel=1e-9)


def test_price_from_swaps():
    swaps = pd.DataFrame([
        # amount0（USDC 最小单位）, amount1（wei）, sqrtPriceX96
        {"amount0": -3_000_000_000, "amount1": 10 ** 18, "sqrt_price_x96": sqrt_price_for(3000)},
        {"amount0": 9_300_000_000, "amount1": -3 * 10 ** 18, "sqrt_price_x96": sqrt_price_for(3100)},
        # 异常值：成交价 30 美元（偏离中位价 99%）→ 剔除
        {"amount0": -3_000_000_000, "amount1": 100 * 10 ** 18, "sqrt_price_x96": sqrt_price_for(3050)},
        # 粉尘成交：0.5 美元（价格本身正常）→ 也剔除（金额太小，整数取整误差大）
        {"amount0": 500_000, "amount1": -163_934_426_229_508, "sqrt_price_x96": sqrt_price_for(3050)},
    ])
    swaps["date"] = "2026-06-01"
    out = price.daily_eth_price(swaps)
    row = out.iloc[0]
    # 成交量加权平均价 = (3000 + 9300) / (1 + 3) = 3075
    assert row["eth_usd"] == pytest.approx(3075.0)
    assert row["n_swaps"] == 4 and row["n_swaps_used"] == 2
    assert row["volume_usd"] == pytest.approx(12_300.0)
    # sqrtPriceX96 交叉验证：保留下来的两笔成交后价格的中位数
    assert row["eth_usd_sqrt_median"] == pytest.approx(3050.0, rel=1e-6)
    assert row["price_method"] == "vwap" and row["eth_usd_vwap"] == pytest.approx(3075.0)


def test_price_falls_back_to_sqrt_median_when_vwap_skewed():
    """一笔超大额、冲击价格的"来回"成交（成交价比池子最终价格高 5%，但还在 20% 的异常值阈值内）
    会把成交量加权均价拉偏。两种方法差 > 2% 时，改用 sqrtPriceX96 中位数（不受单笔大额成交影响）。"""
    swaps = pd.DataFrame([
        {"amount0": -3_000_000_000, "amount1": 10 ** 18, "sqrt_price_x96": sqrt_price_for(3000)},
        {"amount0": 3_000_000_000, "amount1": -(10 ** 18), "sqrt_price_x96": sqrt_price_for(3000)},
        {"amount0": -315_000_000_000, "amount1": 100 * 10 ** 18, "sqrt_price_x96": sqrt_price_for(3000)},
    ])
    swaps["date"] = "2026-06-01"
    row = price.daily_eth_price(swaps).iloc[0]
    assert row["eth_usd_vwap"] == pytest.approx(321_000 / 102)          # ≈ 3147，被大单拉高约 4.9%
    assert row["price_method"] == "sqrt_median"
    assert row["eth_usd"] == pytest.approx(3000.0, rel=1e-6)

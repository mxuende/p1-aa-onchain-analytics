"""
用 Uniswap V3 USDC/WETH 池的链上成交，计算每日 ETH 美元价格。

解决什么问题：gas 费在链上是用 ETH（wei）计价的，业务上要换算成美元才能谈"每个用户花多少钱"。
不用外部行情 API，而是直接用链上成交价：数据来源和其他数据一致、可复现、不需要任何账号。

池子的币种顺序（Uniswap 按地址大小排序）：token0 = USDC（6 位小数），token1 = WETH（18 位小数）。
- 用成交量反推价格：|USDC 变动| / |WETH 变动|（都先除以各自的小数位）；
- 用 sqrtPriceX96 交叉验证：池子价格 P = (sqrtPriceX96 / 2^96)^2 = "1 个最小单位 USDC 值多少 wei"，
  所以 1 ETH 的美元价 = 10^(18-6) / P。两种方法差太多就说明币种顺序或小数位搞错了。
"""
import pandas as pd

from config import (PRICE_MAX_REL_DEVIATION, PRICE_MAX_VWAP_SQRT_DIFF, PRICE_MIN_SWAP_USD,
                    USDC_DECIMALS, WETH_DECIMALS)

Q96 = 2 ** 96


def swap_price_usd(amount0: int, amount1: int):
    """一笔成交的 ETH 美元价。amount 有正有负（池子视角的净变动），取绝对值即可。"""
    if amount1 == 0 or amount0 == 0:
        return None
    usdc = abs(amount0) / 10 ** USDC_DECIMALS
    eth = abs(amount1) / 10 ** WETH_DECIMALS
    return usdc / eth


def sqrt_price_to_eth_usd(sqrt_price_x96: int) -> float:
    """由池子的 sqrtPriceX96 算 ETH 美元价（交叉验证用）。"""
    raw_price = (sqrt_price_x96 / Q96) ** 2            # 1 个最小单位 USDC = raw_price wei
    return 10 ** (WETH_DECIMALS - USDC_DECIMALS) / raw_price


def clean_swaps(swaps: pd.DataFrame) -> pd.DataFrame:
    """给每笔成交算价格和美元成交额，并标记哪些参与计算（used=True）。

    两步清洗（为什么要清洗：每天有几千笔成交，混着极小额成交和套利机器人的异常成交）：
    1. 粉尘成交：成交额 < PRICE_MIN_SWAP_USD 美元，整数取整误差太大；
    2. 异常值：偏离当天中位价超过 PRICE_MAX_REL_DEVIATION（中位数不受极端值影响，适合作基准）。"""
    df = swaps.copy()
    df["price"] = [swap_price_usd(int(a0), int(a1)) for a0, a1 in zip(df["amount0"], df["amount1"])]
    df["usd"] = [abs(int(a0)) / 10 ** USDC_DECIMALS for a0 in df["amount0"]]
    df["eth"] = [abs(int(a1)) / 10 ** WETH_DECIMALS for a1 in df["amount1"]]
    df["price_sqrt"] = [sqrt_price_to_eth_usd(int(s)) for s in df["sqrt_price_x96"]]
    df["price"] = df["price"].astype("float64")
    df["used"] = df["price"].notna() & (df["usd"] >= PRICE_MIN_SWAP_USD)
    median = df.loc[df["used"]].groupby("date")["price"].transform("median")
    deviation = (df["price"] / median.reindex(df.index) - 1).abs()
    df["used"] = df["used"] & (deviation <= PRICE_MAX_REL_DEVIATION)
    return df


def daily_eth_price(swaps: pd.DataFrame) -> pd.DataFrame:
    """按天汇总：默认用成交量加权平均价（VWAP = 总美元成交额 / 总 ETH 成交量）。

    为什么用成交量加权：大额成交更能代表当天真实的价格水平；小额成交权重小，不容易被操纵。
    但有一种情况会把 VWAP 拉偏：单笔超大额成交自身的价格冲击（例如几百万美元的"买入再卖出"来回成交，
    成交均价明显偏离池子价格，又没到 20% 的异常值阈值）。这时 VWAP 和 sqrtPriceX96 中位数（不加权，
    不受单笔大额成交影响）会差好几个百分点 → 差异 > PRICE_MAX_VWAP_SQRT_DIFF 时改用中位数。
    返回列：date, eth_usd（最终采用的价格）, n_swaps（原始笔数）, n_swaps_used（清洗后笔数）,
           volume_usd（清洗后成交额）, eth_usd_sqrt_median（清洗后成交的 sqrtPriceX96 价格中位数）,
           eth_usd_vwap（成交量加权均价）, price_method（'vwap' 或 'sqrt_median'）"""
    cols = ["date", "eth_usd", "n_swaps", "n_swaps_used", "volume_usd", "eth_usd_sqrt_median",
            "eth_usd_vwap", "price_method"]
    if swaps.empty:
        return pd.DataFrame(columns=cols)
    df = clean_swaps(swaps)
    used = df[df["used"]]
    out = df.groupby("date").size().rename("n_swaps").to_frame()
    agg = used.groupby("date").agg(usd=("usd", "sum"), eth=("eth", "sum"),
                                   n_swaps_used=("usd", "size"),
                                   eth_usd_sqrt_median=("price_sqrt", "median"))
    out = out.join(agg, how="left")
    out["eth_usd_vwap"] = out["usd"] / out["eth"]
    skewed = (out["eth_usd_vwap"] / out["eth_usd_sqrt_median"] - 1).abs() > PRICE_MAX_VWAP_SQRT_DIFF
    out["price_method"] = skewed.map({True: "sqrt_median", False: "vwap"})
    out["eth_usd"] = out["eth_usd_sqrt_median"].where(skewed, out["eth_usd_vwap"])
    out = out.rename(columns={"usd": "volume_usd"}).reset_index()
    out["n_swaps_used"] = out["n_swaps_used"].fillna(0).astype("int64")
    return out[cols]

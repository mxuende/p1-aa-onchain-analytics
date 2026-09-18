"""集中度指标 HHI（赫芬达尔—赫希曼指数）。

背景：判断"账户实现"市场、bundler 市场是寡头垄断还是充分竞争。
HHI = Σ (每家份额 × 100)² = 10000 × Σ 份额²，取值 0–10000：
    一家独占 = 10000；N 家平分 = 10000 / N；< 1500 分散，1500–2500 中度集中，> 2500 高度集中
    （美国司法部/联邦贸易委员会并购指南的常用分界）。
为什么不只看"第一名份额"：第一名 40% 时，剩下 60% 是 1 家还是 30 家，竞争格局完全不同，HHI 能区分。
SQL 版本见 sql/07_factory_share_hhi.sql 和 sql/13_bundler_market.sql，两者的结果由测试和手算核对。
"""
import numpy as np


def hhi(values) -> float:
    """values = 各家的数量（账户数、UserOp 数……）或份额，返回 0–10000 的 HHI。"""
    v = np.asarray(list(values), dtype=float)
    shares = v / v.sum()
    return float(10000 * np.sum(shares ** 2))

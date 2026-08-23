"""
仓库的"派生表"和完整性检查：每次构建都从基础表整体重算（几秒钟），不做增量。

解决什么问题：
1. paymaster ≠ 代付。有的 paymaster 是"用户用 USDC 等代币付 gas"（ERC-20 paymaster），不是平台补贴。
   判别方法：同一笔交易里，有没有"账户 → paymaster（或 paymaster 指定的收款地址）"的 ERC-20 转账。
   → userop_payment（每个 UserOp 的付费方式）、paymaster_receivers（识别出的收款地址）、
     paymaster_types（每个 paymaster 的类型和置信度）。
2. 完整性：抽取按天进行，必须确认相邻两天的区块号首尾相接，否则说明漏了数据。
"""
import datetime as dt

from config import (PAYMASTER_SPONSORED_MAX_SHARE, PAYMASTER_TOKEN_PAID_MIN_SHARE,
                    RECEIVER_MIN_EXCLUSIVITY, RECEIVER_MIN_SENDERS, RECEIVER_RATIO_RANGE,
                    STABLECOINS_6DP, ZERO_ADDRESS)

STABLES = ", ".join(f"'{a}'" for a in STABLECOINS_6DP)

PAYMENT_SQL = f"""
-- ① 账户在"同一笔交易"里转出的每一笔 ERC-20（按 tx_hash + from 地址 = sender 关联）。
--    如果是美元稳定币，顺便算出"转账金额（美元）"和"这笔 UserOp 的 gas 费（美元）"，第②步要比较两者。
CREATE OR REPLACE TEMP TABLE sender_out AS
SELECT u.user_op_hash, u.sender, u.paymaster, t.to_addr, t.token,
       CASE WHEN t.token IN ({STABLES}) THEN t.amount_raw / 1e6 END AS stable_usd,
       u.actual_gas_cost_wei / 1e18 * e.eth_usd AS gas_usd
FROM userops u
JOIN token_transfers t ON t.tx_hash = u.tx_hash AND t.from_addr = u.sender
LEFT JOIN eth_price_daily e ON e.date = u.date
WHERE t.to_addr <> '{ZERO_ADDRESS}';

-- ② "paymaster 指定的收款地址"：有些 ERC-20 paymaster 把代币收到另一个金库地址，而不是自己。
--    三个条件同时满足才算（防止把商户/应用的收款地址误判成 gas 收款地址）：
--    a) 收到 ≥{RECEIVER_MIN_SENDERS} 个不同账户的转账；
--    b) 独占：这些转账 ≥{RECEIVER_MIN_EXCLUSIVITY:.0%} 来自同一个 paymaster 的 UserOp（交易所充值地址、DEX 路由
--       会收到各种 paymaster 甚至自付账户的转账，独占度低）；
--    c) 金额是"gas 费大小"：稳定币转账金额 ÷ gas 费的中位数在 {RECEIVER_RATIO_RANGE[0]}–{RECEIVER_RATIO_RANGE[1]:.0f} 倍之间。
CREATE OR REPLACE TABLE paymaster_receivers AS
WITH stats AS (
    SELECT to_addr AS receiver, paymaster, count(DISTINCT sender) AS n_senders,
           count(DISTINCT user_op_hash) AS n_userops, count(stable_usd) AS n_stable_transfers,
           median(stable_usd / nullif(gas_usd, 0)) AS median_amount_to_gas_ratio
    FROM sender_out WHERE to_addr <> paymaster GROUP BY 1, 2)
SELECT paymaster, receiver, n_senders, n_userops, n_stable_transfers, median_amount_to_gas_ratio,
       n_userops / sum(n_userops) OVER (PARTITION BY receiver) AS exclusivity
FROM stats
QUALIFY paymaster <> '{ZERO_ADDRESS}' AND n_senders >= {RECEIVER_MIN_SENDERS}
    AND exclusivity >= {RECEIVER_MIN_EXCLUSIVITY} AND n_stable_transfers >= {RECEIVER_MIN_SENDERS}
    AND median_amount_to_gas_ratio BETWEEN {RECEIVER_RATIO_RANGE[0]} AND {RECEIVER_RATIO_RANGE[1]}
ORDER BY paymaster, receiver;

-- ③ 每个 UserOp 的付费方式：self_paid（没有 paymaster，账户自己付）/ token_paid（用代币付）/ sponsored（被代付）
--    / bundler_sponsored（没有 paymaster，但 gas 价格设成 0 → actualGasCost = 0：账户没有通过 EntryPoint 支付 gas，
--      打包交易的 gas 由 bundler 先垫付。账户仍可能在执行过程中另外付钱给 bundler 或收费地址（ETH 或 ERC-20），
--      所以它不等于"免费"；ERC-20 部分的核查见下面的 BUNDLER_SPONSORED_CHECK_SQL，ETH 转账在日志里看不到）
CREATE OR REPLACE TABLE userop_payment AS
WITH matched AS (
    SELECT s.user_op_hash,
           bool_or(s.to_addr = s.paymaster) AS direct,
           bool_or(r.receiver IS NOT NULL) AS via_receiver,
           min(s.token) FILTER (WHERE s.to_addr = s.paymaster OR r.receiver IS NOT NULL) AS fee_token
    FROM sender_out s
    LEFT JOIN paymaster_receivers r ON r.receiver = s.to_addr AND r.paymaster = s.paymaster
    WHERE s.paymaster <> '{ZERO_ADDRESS}'
    GROUP BY s.user_op_hash)
SELECT u.user_op_hash, u.date, u.paymaster,
       CASE WHEN u.paymaster = '{ZERO_ADDRESS}' AND u.actual_gas_cost_wei = 0 THEN 'bundler_sponsored'
            WHEN u.paymaster = '{ZERO_ADDRESS}' THEN 'self_paid'
            WHEN m.direct OR m.via_receiver THEN 'token_paid'
            ELSE 'sponsored' END AS payment_mode,
       CASE WHEN m.direct THEN 'sender_to_paymaster'
            WHEN m.via_receiver THEN 'sender_to_designated_receiver' END AS match_rule,
       m.fee_token
FROM userops u LEFT JOIN matched m USING (user_op_hash);

-- ④ 按 paymaster 汇总：代币付费占比 → 类型；样本少或依赖"指定收款地址"规则的，置信度降级
CREATE OR REPLACE TABLE paymaster_types AS
WITH s AS (
    SELECT paymaster, count(*) AS n_userops,
           avg(CASE WHEN match_rule = 'sender_to_paymaster' THEN 1.0 ELSE 0.0 END)
               AS share_with_sender_to_paymaster_transfer,
           avg(CASE WHEN match_rule = 'sender_to_designated_receiver' THEN 1.0 ELSE 0.0 END)
               AS share_with_sender_to_designated_receiver,
           avg(CASE WHEN payment_mode = 'token_paid' THEN 1.0 ELSE 0.0 END) AS share_token_paid
    FROM userop_payment WHERE paymaster <> '{ZERO_ADDRESS}' GROUP BY paymaster)
SELECT s.*,
       CASE WHEN share_token_paid <= {PAYMASTER_SPONSORED_MAX_SHARE} THEN 'sponsored'
            WHEN share_token_paid >= {PAYMASTER_TOKEN_PAID_MIN_SHARE} THEN 'token_paid'
            ELSE 'mixed' END AS paymaster_type,
       CASE WHEN n_userops < 100 THEN 'low'
            WHEN share_with_sender_to_designated_receiver > {PAYMASTER_SPONSORED_MAX_SHARE} THEN 'medium'
            ELSE 'high' END AS confidence,
       printf('代币付费 %.1f%%（sender→paymaster %.1f%%，sender→指定收款地址 %.1f%%）；'
              '≤{PAYMASTER_SPONSORED_MAX_SHARE * 100:.0f}%% 判 sponsored，≥{PAYMASTER_TOKEN_PAID_MIN_SHARE * 100:.0f}%% 判 token_paid，其余 mixed',
              100 * share_token_paid, 100 * share_with_sender_to_paymaster_transfer,
              100 * share_with_sender_to_designated_receiver) AS method_note
FROM s ORDER BY n_userops DESC;
"""


def build_payment_tables(con):
    """重算 paymaster_receivers / userop_payment / paymaster_types 三张派生表。"""
    con.execute(PAYMENT_SQL)


class CompletenessError(RuntimeError):
    """数据不完整，不能拿来做分析：区块号不连续、窗口内缺日期、或某天的转账还是旧版抽取器抽的。"""


def check_completeness(con, window=None) -> dict:
    """检查仓库里的数据是否完整：
    - block_gaps：日期相邻的两天，后一天的最小区块号 ≠ 前一天的最大区块号 + 1（交易和日志分别检查）；
    - missing_days：分析窗口 window=(首日, 末日) 内没有加载的日期（包括窗口两端）；不给 window 时只查中间的空洞；
    - stale_transfer_days：转账还是旧版抽取器抽的日期（旧版只在同一个 row group 里匹配转账，会漏掉大量转账）。"""
    result = con.execute("SELECT * FROM day_meta ORDER BY date")
    names = [c[0] for c in result.description]
    rows = [dict(zip(names, r)) for r in result.fetchall()]        # date 列是 datetime.date
    gaps = []
    for prev, cur in zip(rows, rows[1:]):
        if (cur["date"] - prev["date"]).days != 1:
            continue                                               # 中间缺日期 → 由 missing_days 报告
        for kind in ("tx", "log"):
            expected = prev[f"{kind}_max_block"] + 1
            if cur[f"{kind}_min_block"] != expected:
                gaps.append({"after_date": str(prev["date"]), "kind": kind, "expected_min_block": int(expected),
                             "actual_min_block": int(cur[f"{kind}_min_block"])})
    loaded = {r["date"] for r in rows}
    if window:
        first, last = (dt.date.fromisoformat(d) for d in window)
    else:
        first, last = (min(loaded), max(loaded)) if loaded else (None, None)
    span = range((last - first).days + 1) if first else range(0)
    missing = [str(first + dt.timedelta(n)) for n in span if first + dt.timedelta(n) not in loaded]
    stale = [str(r[0]) for r in con.execute(
        "SELECT date FROM load_log WHERE NOT coalesce(transfers_complete, false) ORDER BY date").fetchall()]
    return {"block_gaps": gaps, "missing_days": missing, "stale_transfer_days": stale}


# ---------------------------------------------------------------- 付费方式汇总（写入 outputs/tables）
# bundler_sponsored 的核查：这些 UserOp 没有通过 EntryPoint 付 gas，但账户可能在执行过程中另外付钱。
# 能在日志里看到的只有 ERC-20：① 同一笔交易里账户转出的任何 ERC-20；② 转给 bundler（交易发送方）的；
# ③ 转给"疑似收费地址"的稳定币：收到 ≥{RECEIVER_MIN_SENDERS} 个不同 bundler_sponsored 账户的转账，
#    且金额是"gas 费大小"（金额 ÷ 这笔 UserOp 分摊的交易手续费的中位数在 {RECEIVER_RATIO_RANGE} 倍之间）。
BUNDLER_SPONSORED_CHECK_SQL = f"""
WITH bs AS (
    SELECT u.user_op_hash, u.sender, u.tx_hash, b.bundler,
           b.tx_fee_wei / greatest(b.n_userops, 1) / 1e18 * e.eth_usd AS fee_usd
    FROM userop_payment p JOIN userops u USING (user_op_hash)
    JOIN bundles b ON b.tx_hash = u.tx_hash LEFT JOIN eth_price_daily e ON e.date = u.date
    WHERE p.payment_mode = 'bundler_sponsored'),
outs AS (
    SELECT bs.*, t.to_addr, CASE WHEN t.token IN ({STABLES}) THEN t.amount_raw / 1e6 END AS stable_usd
    FROM bs JOIN token_transfers t ON t.tx_hash = bs.tx_hash AND t.from_addr = bs.sender
    WHERE t.to_addr <> '{ZERO_ADDRESS}'),
collectors AS (
    SELECT to_addr FROM outs WHERE to_addr <> bundler GROUP BY to_addr
    HAVING count(DISTINCT sender) >= {RECEIVER_MIN_SENDERS} AND count(stable_usd) >= {RECEIVER_MIN_SENDERS}
       AND median(stable_usd / nullif(fee_usd, 0)) BETWEEN {RECEIVER_RATIO_RANGE[0]} AND {RECEIVER_RATIO_RANGE[1]}),
flags AS (
    SELECT bs.user_op_hash,
           count(o.to_addr) > 0 AS any_out,
           coalesce(bool_or(o.to_addr = o.bundler), false) AS to_bundler,
           coalesce(bool_or(c.to_addr IS NOT NULL AND o.stable_usd IS NOT NULL), false) AS to_collector
    FROM bs LEFT JOIN outs o USING (user_op_hash) LEFT JOIN collectors c ON c.to_addr = o.to_addr
    GROUP BY bs.user_op_hash)
SELECT metric, n_userops, n_userops / nullif((SELECT count(*) FROM flags), 0) AS share FROM (
    SELECT 1 AS k, 'bundler_sponsored_userops' AS metric, count(*) AS n_userops FROM flags
    UNION ALL SELECT 2, 'sender_erc20_out_same_tx', count(*) FILTER (WHERE any_out) FROM flags
    UNION ALL SELECT 3, 'sender_erc20_to_bundler', count(*) FILTER (WHERE to_bundler) FROM flags
    UNION ALL SELECT 4, 'sender_stablecoin_to_fee_collector', count(*) FILTER (WHERE to_collector) FROM flags
    UNION ALL SELECT 5, 'sender_pays_bundler_or_fee_collector',
                     count(*) FILTER (WHERE to_bundler OR to_collector) FROM flags)
ORDER BY k"""


def payment_summaries(con) -> dict:
    """三张小汇总表（构建时写到 outputs/tables/，报告里的付费方式数字以它们为准）。"""
    return {
        "payment_mode_mix": con.execute("""
            SELECT payment_mode, coalesce(match_rule, '') AS match_rule, count(*) AS n_userops,
                   count(*) / sum(count(*)) OVER () AS share
            FROM userop_payment GROUP BY ALL ORDER BY n_userops DESC, payment_mode""").fetchdf(),
        "paymaster_type_mix": con.execute("""
            SELECT paymaster_type, confidence, count(*) AS n_paymasters, sum(n_userops) AS n_userops
            FROM paymaster_types GROUP BY ALL ORDER BY n_userops DESC, paymaster_type""").fetchdf(),
        "bundler_sponsored_check": con.execute(BUNDLER_SPONSORED_CHECK_SQL).fetchdf(),
    }

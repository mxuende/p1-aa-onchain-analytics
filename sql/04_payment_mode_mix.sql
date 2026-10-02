-- ============================================================
-- 04 Gas 代付经济学（一）：谁在付 gas？按付费方式拆分的 UserOp 数和 gas 成本（按月 + 全窗口）
-- ------------------------------------------------------------
-- 业务问题：
--   "有 paymaster"不等于"被平台代付"：ERC-20 paymaster 是用户用 USDC 等代币自己付 gas。
--   真正被代付（sponsored）的占多少？每笔要花多少钱？这是 Aurora 设计 gas 补贴预算的起点。
-- SQL 知识点：
--   GROUPING SETS：一次查询同时得到"按月"和"全窗口合计"两种粒度（合计行的 month 为 NULL，用 COALESCE 改成 'ALL'）；
--   "比值的和"与"和的比值"：每笔平均成本必须用 SUM(成本)/SUM(笔数)，不能对每天的平均值再求平均；
--   NULLIF(x, 0) 防止除以 0。
-- 结果怎么读：
--   payment_mode（每个 UserOp 一个，见 docs/methodology.md 第 7 节）：
--     sponsored = paymaster 代付；token_paid = 用户用 ERC-20 付给 paymaster（或其指定收款地址）；
--     self_paid = 无 paymaster、账户通过 EntryPoint 自付；
--     bundler_sponsored = 无 paymaster 且 actualGasCost = 0：gas 没有通过 EntryPoint 支付，由 bundler 垫付
--       （不是"App 代付"；账户可能在执行中另外付费给 bundler，本数据看不到 ETH 部分）。
--   share_of_ops / share_of_cost = 该方式占当月全部 UserOp 笔数 / gas 美元成本的比例。
--   avg_cost_usd = 每笔平均 gas 成本（美元，按当天 ETH 价换算）；avg_gas_used 只用 actualGasUsed ≤ 3000 万
--   的 UserOp（更大的是离谱值，见 config.MAX_VALID_GAS_USED）。按笔统计，含疑似机器人。
-- ============================================================
WITH m AS (
    SELECT strftime(date, '%Y-%m') AS month, payment_mode,
           SUM(n_userops)      AS n_userops,
           SUM(n_success)      AS n_success,
           SUM(gas_cost_usd)   AS gas_cost_usd,
           SUM(gas_cost_eth)   AS gas_cost_eth,
           SUM(gas_used_valid) AS gas_used_valid,
           SUM(n_gas_valid)    AS n_gas_valid
    FROM daily_payment_mode
    GROUP BY GROUPING SETS ((strftime(date, '%Y-%m'), payment_mode), (payment_mode))
)
SELECT COALESCE(month, 'ALL')                                                       AS month,
       payment_mode,
       n_userops,
       ROUND(n_userops * 1.0 / SUM(n_userops) OVER (PARTITION BY month), 6)        AS share_of_ops,
       ROUND(gas_cost_usd, 2)                                                       AS gas_cost_usd,
       ROUND(gas_cost_usd / NULLIF(SUM(gas_cost_usd) OVER (PARTITION BY month), 0), 6) AS share_of_cost,
       ROUND(gas_cost_usd / NULLIF(n_userops, 0), 6)                                AS avg_cost_usd,
       ROUND(gas_cost_eth / NULLIF(n_userops, 0), 10)                               AS avg_cost_eth,
       ROUND(gas_used_valid * 1.0 / NULLIF(n_gas_valid, 0), 1)                      AS avg_gas_used,
       ROUND(n_success * 1.0 / NULLIF(n_userops, 0), 6)                             AS success_rate
FROM m
ORDER BY CASE WHEN month IS NULL THEN 1 ELSE 0 END, month, payment_mode;

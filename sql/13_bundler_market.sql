-- ============================================================
-- 13 Bundler 市场：份额、每个 bundle 的 UserOp 数、链上 gas 利润（含失败交易）、是否和某个 paymaster "绑定"
-- ------------------------------------------------------------
-- 业务问题：
--   打包 UserOp 的 bundler 市场有多集中？做 bundler 在链上赚钱吗？Aurora 自建 bundler 还是用第三方？
--   注意：链上利润 = 收到的 actualGasCost − 付出的交易手续费，不含链下收入（API 订阅费、paymaster 加价）；
--   如果同一家公司既做 bundler 又做 paymaster，链上利润只是"左口袋到右口袋"，不代表真实经济账。
-- SQL 知识点：
--   多个 CTE 分别汇总再 JOIN；arg_max(x, y)（取 y 最大那一行的 x，等价写法是 ROW_NUMBER 取第一名）；
--   FILTER 按打包类型拆利润；GROUPING SETS 同时输出每个 bundler、每种类型小计和总计；
--   窗口函数算份额和 HHI（只在 bundler 明细行上算）。
-- 结果怎么读：
--   bundler_type：bundler = 窗口内至少成功打包过一次的地址；failed_only = 只发过失败交易的地址（可能不是 bundler，
--   也可能是失败的充值/提款调用）。bundler = 'ALL' 是该类型小计；bundler_type = 'ALL' 是总计。
--   profit_eth = revenue_eth − fee_eth；profit_paid_eth / profit_zero_fee_eth / profit_mixed_eth / loss_failed_eth =
--   按打包类型拆分（paid = 每个 UserOp 都付了 gas；zero_fee = 全部是 bundler_sponsored（actualGasCost = 0，gas 由 bundler 垫付）；
--   failed = 失败交易，只付手续费）。top_paymaster_share = 这个 bundler 打包的 UserOp 中来自同一个 paymaster 的最大比例，
--   很高（例如 > 90%）提示 bundler 和 paymaster 可能是同一家的服务（只是提示，不是证明）。
--   bundler 地址几乎都没有公开标签，图表中显示为 unlabeled 0x1234…abcd。
-- ============================================================
WITH k AS (                   -- 每个 bundler：按打包类型拆分的交易数、利润
    SELECT bundler,
           SUM(n_bundles) FILTER (WHERE bundle_kind <> 'failed') AS n_bundles,
           SUM(n_bundles) FILTER (WHERE bundle_kind = 'failed')  AS n_failed,
           SUM(n_userops)                                        AS n_userops,
           SUM(revenue_eth)                                      AS revenue_eth,
           SUM(fee_eth)                                          AS fee_eth,
           SUM(profit_eth)                                       AS profit_eth,
           SUM(profit_usd)                                       AS profit_usd,
           SUM(profit_eth) FILTER (WHERE bundle_kind = 'paid')     AS profit_paid_eth,
           SUM(profit_eth) FILTER (WHERE bundle_kind = 'zero_fee') AS profit_zero_fee_eth,
           SUM(profit_eth) FILTER (WHERE bundle_kind = 'mixed')    AS profit_mixed_eth,
           SUM(profit_eth) FILTER (WHERE bundle_kind = 'failed')   AS loss_failed_eth
    FROM bundler_kind_daily
    GROUP BY bundler
),
pm AS (                       -- 每个 bundler 打包最多的 paymaster 及其占比
    SELECT bundler, arg_max(paymaster, n_userops) AS top_paymaster,
           MAX(n_userops) * 1.0 / SUM(n_userops) AS top_paymaster_share
    FROM bundler_paymaster
    GROUP BY bundler
),
b AS (
    SELECT k.*, pm.top_paymaster, pm.top_paymaster_share,
           CASE WHEN COALESCE(k.n_bundles, 0) > 0 THEN 'bundler' ELSE 'failed_only' END AS bundler_type
    FROM k LEFT JOIN pm USING (bundler)
),
agg AS (
    SELECT COALESCE(bundler_type, 'ALL') AS bundler_type, COALESCE(bundler, 'ALL') AS bundler,
           GROUPING(bundler) AS is_subtotal,
           CASE WHEN GROUPING(bundler) = 0 THEN ANY_VALUE(top_paymaster) END       AS top_paymaster,
           CASE WHEN GROUPING(bundler) = 0 THEN ANY_VALUE(top_paymaster_share) END AS top_paymaster_share,
           COUNT(*) AS n_addresses,
           COALESCE(SUM(n_bundles), 0) AS n_bundles, COALESCE(SUM(n_failed), 0) AS n_failed,
           SUM(n_userops) AS n_userops, SUM(revenue_eth) AS revenue_eth, SUM(fee_eth) AS fee_eth,
           SUM(profit_eth) AS profit_eth, SUM(profit_usd) AS profit_usd,
           COALESCE(SUM(profit_paid_eth), 0) AS profit_paid_eth, COALESCE(SUM(profit_zero_fee_eth), 0) AS profit_zero_fee_eth,
           COALESCE(SUM(profit_mixed_eth), 0) AS profit_mixed_eth, COALESCE(SUM(loss_failed_eth), 0) AS loss_failed_eth
    FROM b
    GROUP BY GROUPING SETS ((bundler_type, bundler), (bundler_type), ())
),
shares AS (                   -- 份额只在每个地址的明细行上算（小计行为空）
    SELECT *, CASE WHEN is_subtotal = 0
                   THEN n_userops * 1.0 / SUM(CASE WHEN is_subtotal = 0 THEN n_userops END) OVER () END AS share
    FROM agg
)
SELECT bundler_type, bundler, n_addresses, n_bundles, n_failed, n_userops,
       ROUND(n_userops * 1.0 / NULLIF(n_bundles, 0), 4)                 AS userops_per_bundle,
       ROUND(share, 6)                                                  AS share_userops,
       CASE WHEN is_subtotal = 0 THEN RANK() OVER (PARTITION BY is_subtotal ORDER BY n_userops DESC) END AS rank,
       ROUND(revenue_eth, 6) AS revenue_eth, ROUND(fee_eth, 6) AS fee_eth, ROUND(profit_eth, 6) AS profit_eth,
       ROUND(profit_usd, 2) AS profit_usd, ROUND(profit_paid_eth, 6) AS profit_paid_eth,
       ROUND(profit_zero_fee_eth, 6) AS profit_zero_fee_eth, ROUND(profit_mixed_eth, 6) AS profit_mixed_eth,
       ROUND(loss_failed_eth, 6) AS loss_failed_eth,
       top_paymaster, ROUND(top_paymaster_share, 6) AS top_paymaster_share,
       ROUND(10000 * SUM(share * share) OVER (), 2)                     AS hhi_userops
FROM shares
ORDER BY is_subtotal, bundler_type, n_userops DESC NULLS LAST, bundler;

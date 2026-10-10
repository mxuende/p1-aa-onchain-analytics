-- ============================================================
-- 10 代付 vs 留存（观察性研究第一步）：同一个账户实现内部，首笔被代付和没被代付的新账户，30 天回访率差多少
-- ------------------------------------------------------------
-- 业务问题：
--   "首笔代付的账户留存更高"能不能说明代付有用？不能直接说：代付比例在不同 factory 之间两极分化
--   （有的 factory 几乎全代付、有的完全不代付），而不同 factory 背后的 App、用户本来就不一样。
--   所以第一步只在"同一个 factory 内部、代付和不代付都有足够样本"的组里比较（分层对比）。
-- SQL 知识点：
--   条件聚合一次算出两组（代付 / 未代付）的人数和回访率；HAVING 只留下"两组都有样本"的 factory；
--   CASE 生成标记列（是否混合代付）；按人数加权的平均差（加权平均 = SUM(权重 × 值) / SUM(权重)）。
-- 结果怎么读：
--   每行一个 factory（只含剔除疑似机器人、D0 + 30 天已能观察到的 smart_new 账户；n_accounts = 两组合计，≥ 100 才输出）。
--   treated = 首笔 UserOp 的付费方式是 sponsored（paymaster 代付）；control = 用户明确自己付了 gas（token_paid / self_paid）。
--   bundler_sponsored（actualGasCost = 0、gas 由 bundler 垫付）不进任何一组：用户到底付没付钱看不清（可能在链下或用 ETH
--   另付给 bundler），放进哪组都会污染对比；它的人数单独列在 n_excluded_bundler_sponsored。
--   share_sponsored = 被代付的比例；r30_* = 30 天内回访率；diff = r30_sponsored − r30_not_sponsored。
--   is_mixed = 代付比例在 10%–90% 之间且两组各 ≥ 30 人：只有这些 factory 内部的比较才有意义（重叠/共同支撑）。
--   这仍然只是描述性的比较：同一个 factory 内部，代付与否也取决于具体是哪个 App、什么活动，见 Q5 的混杂因素。
-- ============================================================
WITH obs AS (
    SELECT MAX(date) AS last_day FROM day_meta
),
acc AS (
    SELECT f.sender, f.factory,
           f.first_op_payment_mode = 'bundler_sponsored'                       AS excluded,
           CASE WHEN f.first_op_payment_mode = 'sponsored' THEN 1 ELSE 0 END AS treated,
           MAX(CASE WHEN a.date IS NOT NULL THEN 1 ELSE 0 END)                AS r30
    FROM account_flags f
    CROSS JOIN obs
    LEFT JOIN account_daily a
           ON a.sender = f.sender AND a.n_success > 0
          AND a.date > f.cohort_date AND a.date <= f.cohort_date + 30
    WHERE f.account_class = 'smart_new' AND NOT f.is_bot AND f.cohort_date + 30 <= obs.last_day
    GROUP BY ALL
),
per_factory AS (
    SELECT factory,
           COUNT(*) FILTER (WHERE NOT excluded)                     AS n_accounts,
           SUM(treated)                                             AS n_sponsored,
           COUNT(*) FILTER (WHERE NOT excluded) - SUM(treated)      AS n_not_sponsored,
           COUNT(*) FILTER (WHERE excluded)                         AS n_excluded_bundler_sponsored,
           SUM(treated) * 1.0 / NULLIF(COUNT(*) FILTER (WHERE NOT excluded), 0) AS share_sponsored,
           AVG(r30) FILTER (WHERE treated = 1)                      AS r30_sponsored,
           AVG(r30) FILTER (WHERE treated = 0 AND NOT excluded)     AS r30_not_sponsored
    FROM acc
    GROUP BY factory
    HAVING COUNT(*) FILTER (WHERE NOT excluded) >= 100
)
SELECT factory, n_accounts, n_sponsored, n_not_sponsored, n_excluded_bundler_sponsored,
       ROUND(share_sponsored, 6)                                AS share_sponsored,
       ROUND(r30_sponsored, 6)                                  AS r30_sponsored,
       ROUND(r30_not_sponsored, 6)                              AS r30_not_sponsored,
       ROUND(r30_sponsored - r30_not_sponsored, 6)              AS diff,
       (share_sponsored BETWEEN 0.1 AND 0.9 AND n_sponsored >= 30 AND n_not_sponsored >= 30) AS is_mixed
FROM per_factory
ORDER BY is_mixed DESC, n_accounts DESC, factory;

-- ============================================================
-- 05 Gas 代付经济学（二）：每个活跃账户每月花多少 gas、付费方式结构（原始 vs 剔除疑似机器人）
-- ------------------------------------------------------------
-- 业务问题：
--   如果 Aurora 给用户全额代付 gas，一个活跃用户一个月大概要花多少钱？平均数会不会被少数重度账户拉高？
--   剔除机器人后，付费方式的结构（代付 / 代币付 / 自付 / bundler 垫付）有什么变化？
-- SQL 知识点：
--   两层聚合：先在 CTE 里把"账户 × 天"汇总成"账户 × 月"，再对账户求平均数和中位数（MEDIAN）；
--   CROSS JOIN 一个两行的小表（raw / excl_bots）+ WHERE 条件，同一段逻辑算出两个版本，避免复制粘贴 SQL；
--   QUANTILE_CONT 求分位数。
-- 结果怎么读：
--   每行 = 一个月 × 版本（raw = 全部账户，excl_bots = 剔除 account_flags.is_bot）。month = 'ALL' 是全窗口。
--   active_accounts = 当月至少一天有成功 UserOp 的账户；gas_usd_per_active_mean / _median / _p90 =
--   这些账户当月全部 UserOp（含失败）的 gas 成本，平均数远大于中位数说明成本集中在少数重度账户。
--   share_sponsored 等 = 当月这些账户的 UserOp 中各付费方式的笔数占比（口径同 04）。
--   只统计"当月活跃"的账户的成本，当月只有失败操作的账户不计入。
-- ============================================================
WITH v AS (
    SELECT * FROM (VALUES ('raw'), ('excl_bots')) t(version)
),
acct_month AS (               -- ① 账户 × 月（只保留当月至少有一笔成功 UserOp 的账户）
    SELECT v.version, strftime(d.date, '%Y-%m') AS month, d.sender,
           SUM(d.n_userops) AS n_userops, SUM(d.gas_cost_usd) AS gas_usd,
           SUM(d.n_sponsored) AS n_sponsored, SUM(d.n_token_paid) AS n_token_paid,
           SUM(d.n_self_paid) AS n_self_paid, SUM(d.n_bundler_sponsored) AS n_bundler_sponsored
    FROM account_daily d
    JOIN account_flags f ON f.sender = d.sender
    CROSS JOIN v
    WHERE v.version = 'raw' OR NOT f.is_bot
    GROUP BY v.version, strftime(d.date, '%Y-%m'), d.sender
    HAVING SUM(d.n_success) > 0
),
acct_all AS (                 -- ② 全窗口：同一账户各月加总（"全窗口活跃账户的人均月成本"= 总成本 / 活跃账户月数）
    SELECT version, 'ALL' AS month, sender, SUM(n_userops) AS n_userops, SUM(gas_usd) AS gas_usd,
           SUM(n_sponsored) AS n_sponsored, SUM(n_token_paid) AS n_token_paid,
           SUM(n_self_paid) AS n_self_paid, SUM(n_bundler_sponsored) AS n_bundler_sponsored,
           COUNT(*) AS n_active_months
    FROM acct_month GROUP BY version, sender
),
u AS (
    SELECT *, 1 AS n_active_months FROM acct_month
    UNION ALL
    SELECT * FROM acct_all
)
SELECT month, version,
       COUNT(*)                                                  AS active_accounts,
       SUM(n_active_months)                                      AS active_account_months,
       SUM(n_userops)                                            AS n_userops,
       ROUND(SUM(gas_usd), 2)                                    AS gas_usd_total,
       ROUND(SUM(gas_usd) / SUM(n_active_months), 6)             AS gas_usd_per_active_month,
       ROUND(AVG(gas_usd), 6)                                    AS gas_usd_per_active_mean,
       ROUND(MEDIAN(gas_usd), 6)                                 AS gas_usd_per_active_median,
       ROUND(QUANTILE_CONT(gas_usd, 0.9), 6)                     AS gas_usd_per_active_p90,
       ROUND(SUM(gas_usd) / SUM(n_userops), 6)                   AS gas_usd_per_op,
       ROUND(SUM(n_sponsored) * 1.0 / SUM(n_userops), 6)         AS share_sponsored,
       ROUND(SUM(n_token_paid) * 1.0 / SUM(n_userops), 6)        AS share_token_paid,
       ROUND(SUM(n_self_paid) * 1.0 / SUM(n_userops), 6)         AS share_self_paid,
       ROUND(SUM(n_bundler_sponsored) * 1.0 / SUM(n_userops), 6) AS share_bundler_sponsored
FROM u
GROUP BY month, version
ORDER BY CASE WHEN month = 'ALL' THEN 1 ELSE 0 END, month, version DESC;

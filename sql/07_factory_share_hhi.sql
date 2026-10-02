-- ============================================================
-- 07 账户实现格局：按 factory 的新账户份额、活跃份额和集中度 HHI（原始 vs 剔除疑似机器人）
-- ------------------------------------------------------------
-- 业务问题：
--   智能账户市场是被一两种账户实现垄断，还是很分散？剔除机器人以后格局变不变？
--   注意：factory ≠ 厂商/App。Safe、Coinbase Smart Wallet 这类 factory 被很多 App 共用，
--   这里只能说"使用某账户实现的新账户份额"，不能说成"某 App 的市场份额"。
-- SQL 知识点：
--   UNION ALL 把两种口径（新账户 / 活跃账户）拼成一张长表；COUNT(DISTINCT ...)；
--   窗口函数在分组结果上再算一次：份额 = n / SUM(n) OVER (PARTITION BY ...)，
--   HHI = Σ 份额² × 10000 = SUM(share * share) OVER (PARTITION BY ...)；RANK() 排名。
-- 结果怎么读：
--   scope = new_accounts（当月新部署的智能账户）或 monthly_active（当月有成功 UserOp 的、窗口内部署的智能账户；
--   窗口前就存在的账户不知道 factory，不在这里）。month = 'ALL' 为全窗口（活跃 = 窗口内活跃过）。
--   hhi 取值 0–10000：< 1500 分散，1500–2500 中度集中，> 2500 高度集中（美国司法部并购指南的常用分界）。
--   同一 (scope, version, month) 的各行 hhi 相同。
-- ============================================================
WITH v AS (
    SELECT * FROM (VALUES ('raw'), ('excl_bots')) t(version)
),
new_acc AS (
    SELECT 'new_accounts' AS scope, v.version, strftime(f.onboard_date, '%Y-%m') AS month, f.factory, f.sender
    FROM account_flags f CROSS JOIN v
    WHERE f.account_class = 'smart_new' AND (v.version = 'raw' OR NOT f.is_bot)
),
active AS (
    SELECT DISTINCT 'monthly_active' AS scope, v.version, strftime(d.date, '%Y-%m') AS month, f.factory, f.sender
    FROM account_daily d
    JOIN account_flags f ON f.sender = d.sender
    CROSS JOIN v
    WHERE f.account_class = 'smart_new' AND d.n_success > 0 AND (v.version = 'raw' OR NOT f.is_bot)
),
u AS (
    SELECT * FROM new_acc
    UNION ALL
    SELECT * FROM active
),
cnt AS (                      -- 每月 + 全窗口（'ALL'）各算一次每个 factory 的账户数
    SELECT scope, version, month, factory, COUNT(DISTINCT sender) AS n FROM u GROUP BY ALL
    UNION ALL
    SELECT scope, version, 'ALL', factory, COUNT(DISTINCT sender) FROM u GROUP BY scope, version, factory
),
sh AS (
    SELECT *, n * 1.0 / SUM(n) OVER (PARTITION BY scope, version, month) AS share FROM cnt
)
SELECT scope, version, month, factory, n,
       ROUND(share, 6)                                                              AS share,
       RANK() OVER (PARTITION BY scope, version, month ORDER BY n DESC)              AS rank,
       ROUND(10000 * SUM(share * share) OVER (PARTITION BY scope, version, month), 2) AS hhi,
       SUM(n) OVER (PARTITION BY scope, version, month)                             AS total
FROM sh
ORDER BY scope, version DESC, month, n DESC, factory;

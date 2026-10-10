-- ============================================================
-- 11 可靠性（一）：UserOp 失败率——按账户实现、按"账户类别 × EntryPoint 版本"、按 paymaster 拆分
-- ------------------------------------------------------------
-- 业务问题：
--   UserOp 失败（success = false：账户执行回滚）用户照样要付 gas、体验也差。哪种账户实现、哪个 paymaster
--   的失败率特别高？Aurora 选型和做监控告警时，要知道"正常的失败率"大概是多少。
-- SQL 知识点：
--   UNION ALL 拼接两个不同来源、同样列结构的结果（账户维度来自 account_daily，paymaster 维度来自 daily_paymaster）；
--   LEFT JOIN 标签表 + COALESCE 显示名称（没有标签的显示 unlabeled）；HAVING 过滤小样本；
--   失败率 = SUM(失败) / SUM(总数)（"和的比值"）。
-- 结果怎么读：
--   dimension = implementation：key = factory 地址（仅窗口内部署的智能账户知道 factory）；7702 账户记为 eoa_7702；
--   其余（窗口前创建的合约、无部署事件的合约、无法判定的 sender）合记为 existing（实现未知）。version = raw / excl_bots。
--   dimension = class_x_ep：key = "账户类别 | EntryPoint 版本"（版本取 account_daily 当天用过的最高版本）。
--   比较 7702 和其他账户时必须用这一维度：7702 账户既有 v0.8 的也有 v0.7 的，不能拿"v0.8 的 7702"去比"v0.7 的 7702"。
--   dimension = paymaster：key = paymaster 地址（0x000…000 = 无 paymaster）；按笔统计，含疑似机器人（version = raw）。
--   label = entity_labels 里的名称（paymaster 标签；factory 标签），没有则为空。只保留 ≥ 1000 笔的组。
-- ============================================================
WITH v AS (
    SELECT * FROM (VALUES ('raw'), ('excl_bots')) t(version)
),
impl AS (
    SELECT 'implementation' AS dimension, v.version,
           CASE f.account_class WHEN 'smart_new' THEN f.factory WHEN 'eoa_7702' THEN 'eoa_7702'
                ELSE 'existing' END                                     AS key,
           SUM(d.n_userops)                                             AS n_userops,
           SUM(d.n_userops - d.n_success)                               AS n_failed
    FROM account_daily d
    JOIN account_flags f ON f.sender = d.sender
    CROSS JOIN v
    WHERE v.version = 'raw' OR NOT f.is_bot
    GROUP BY ALL
),
cxe AS (                     -- 账户类别 × 当天用的 EntryPoint 版本（同口径比较）
    SELECT 'class_x_ep' AS dimension, v.version,
           f.account_class || ' | ' || d.entry_point_version             AS key,
           SUM(d.n_userops)                                             AS n_userops,
           SUM(d.n_userops - d.n_success)                               AS n_failed
    FROM account_daily d
    JOIN account_flags f ON f.sender = d.sender
    CROSS JOIN v
    WHERE v.version = 'raw' OR NOT f.is_bot
    GROUP BY ALL
),
pm AS (
    SELECT 'paymaster' AS dimension, 'raw' AS version, paymaster AS key,
           SUM(n_userops) AS n_userops, SUM(n_userops - n_success) AS n_failed
    FROM daily_paymaster
    GROUP BY paymaster
),
u AS (
    SELECT * FROM impl
    UNION ALL
    SELECT * FROM cxe
    UNION ALL
    SELECT * FROM pm
)
SELECT u.dimension, u.version, u.key, el.entity AS label, u.n_userops, u.n_failed,
       ROUND(u.n_failed * 1.0 / u.n_userops, 6) AS failure_rate
FROM u
LEFT JOIN entity_labels el
       ON el.address = u.key AND el.role = CASE u.dimension WHEN 'paymaster' THEN 'paymaster' ELSE 'factory' END
WHERE u.n_userops >= 1000
ORDER BY u.dimension, u.version DESC, u.n_userops DESC, u.key;

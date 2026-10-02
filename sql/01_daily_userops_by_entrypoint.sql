-- ============================================================
-- 01 市场概览（一）：每天有多少 UserOp、成功率多少、各 EntryPoint 版本各占多少
-- ------------------------------------------------------------
-- 业务问题：
--   ERC-4337 在以太坊主网的盘子有多大？EntryPoint 从 v0.6 → v0.7 → v0.8 的迁移有多快？
--   （Aurora Wallet 选哪个版本的 EntryPoint、要不要支持 7702（v0.8+），先看行业已经迁到哪一步。）
-- SQL 知识点：
--   SELECT / ORDER BY 基础；列之间做除法（注意整数除法：DuckDB 的 / 结果是小数，MySQL/SQL Server 要先乘 1.0）；
--   窗口函数 SUM(...) OVER (PARTITION BY date)：不把行"压扁"就能拿到"当天合计"，算占比的标准写法。
-- 结果怎么读：
--   每行 = 一天 × 一个 EntryPoint 版本。share_of_day = 这个版本当天的 UserOp 占全部 UserOp 的比例
--   （同一天各版本加起来 = 1）；success_rate = success=true 的比例（失败的 UserOp 照样扣 gas）。
--   n_active_senders = 这个版本当天至少有一笔成功 UserOp 的账户数（同一账户同一天用两个版本会算两次，
--   所以不能把各版本相加当作 DAU；DAU 见 02）。数据来自 daily_entrypoint（含疑似机器人，按笔统计）。
-- ============================================================
SELECT
    date,
    entry_point_version,
    n_userops,
    n_success,
    ROUND(n_success * 1.0 / n_userops, 6)                                   AS success_rate,
    ROUND(n_userops * 1.0 / SUM(n_userops) OVER (PARTITION BY date), 6)     AS share_of_day,
    n_active_senders
FROM daily_entrypoint
ORDER BY date, entry_point_version;

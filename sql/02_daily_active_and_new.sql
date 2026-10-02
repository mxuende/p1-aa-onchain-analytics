-- ============================================================
-- 02 市场概览（二）：每日活跃账户（DAU）、每日新账户、EIP-7702（type-4）交易——原始 vs 剔除疑似机器人
-- ------------------------------------------------------------
-- 业务问题：
--   每天有多少真实在用的智能账户？每天新增多少？剔除脚本批量开的号以后，增长曲线还剩多少？
--   7702 账户在涨吗？它和全网 type-4 交易数是一回事吗？
-- SQL 知识点：
--   以日历表（day_meta，每天一行）为左表做 LEFT JOIN：某天没有新账户也会出现一行 0，而不是整行消失；
--   COUNT(*) FILTER (WHERE ...)：一次扫描算出多个条件计数（等价写法 SUM(CASE WHEN ... THEN 1 ELSE 0 END)）；
--   COALESCE 把 LEFT JOIN 没匹配上的 NULL 变成 0。
-- 结果怎么读：
--   dau_* = 当天至少有一笔成功 UserOp 的 sender 数（account_daily.n_success > 0）。
--   *_excl_bots = 剔除 account_flags.is_bot（规则见 src/analysis/bots.py）后的版本。
--   new_smart_* = 当天部署的智能账户（AccountDeployed）；new_7702_first_seen_* = 当天第一次出现的 7702 账户
--   （6 月里混有窗口开始前就在用的老地址，所以 6 月的数偏高，留存分析不用 6 月队列）。
--   type4_txs = 全网当天 EIP-7702 设置代码交易数：一笔交易可以带多个授权、很多授权指向清扫合约，
--   所以它不等于"7702 钱包的采用量"，和 new_7702 对比看两者的差距。
-- ============================================================
WITH cal AS (                 -- 日历：窗口内每天一行
    SELECT date FROM day_meta
),
active AS (                   -- 每天的活跃账户数（原始 / 剔除机器人 / 其中 7702）
    SELECT d.date,
           COUNT(*)                                                      AS dau_raw,
           COUNT(*) FILTER (WHERE NOT f.is_bot)                          AS dau_excl_bots,
           COUNT(*) FILTER (WHERE f.is_bot)                              AS dau_bots,
           COUNT(*) FILTER (WHERE f.account_class = 'eoa_7702' AND NOT f.is_bot) AS dau_7702_excl_bots
    FROM account_daily d
    JOIN account_flags f ON f.sender = d.sender
    WHERE d.n_success > 0
    GROUP BY d.date
),
new_acc AS (                  -- 每天的新账户（按开户日）
    SELECT onboard_date AS date,
           COUNT(*) FILTER (WHERE account_class = 'smart_new')                    AS new_smart_raw,
           COUNT(*) FILTER (WHERE account_class = 'smart_new' AND NOT is_bot)     AS new_smart_excl_bots,
           COUNT(*) FILTER (WHERE account_class = 'eoa_7702')                     AS new_7702_first_seen_raw,
           COUNT(*) FILTER (WHERE account_class = 'eoa_7702' AND NOT is_bot)      AS new_7702_first_seen_excl_bots
    FROM account_flags
    WHERE onboard_date IS NOT NULL
    GROUP BY onboard_date
),
type4 AS (
    SELECT date, n_tx AS type4_txs FROM tx_type_daily WHERE transaction_type = 4
)
SELECT c.date,
       COALESCE(a.dau_raw, 0)                        AS dau_raw,
       COALESCE(a.dau_excl_bots, 0)                  AS dau_excl_bots,
       COALESCE(a.dau_bots, 0)                       AS dau_bots,
       COALESCE(a.dau_7702_excl_bots, 0)             AS dau_7702_excl_bots,
       COALESCE(n.new_smart_raw, 0)                  AS new_smart_raw,
       COALESCE(n.new_smart_excl_bots, 0)            AS new_smart_excl_bots,
       COALESCE(n.new_7702_first_seen_raw, 0)        AS new_7702_first_seen_raw,
       COALESCE(n.new_7702_first_seen_excl_bots, 0)  AS new_7702_first_seen_excl_bots,
       COALESCE(t.type4_txs, 0)                      AS type4_txs
FROM cal c
LEFT JOIN active  a ON a.date = c.date
LEFT JOIN new_acc n ON n.date = c.date
LEFT JOIN type4   t ON t.date = c.date
ORDER BY c.date;

-- ============================================================
-- 12 可靠性（二）：UserOp 为什么失败——revert reason 的分布（每种事件类型取前 10，其余合并）
-- ------------------------------------------------------------
-- 业务问题：
--   失败主要是用户侧原因（余额不足、滑点）还是钱包/paymaster 侧原因？前者靠产品提示（下单前检查余额、
--   滑点设置），后者要找供应商。
-- SQL 知识点：
--   ROW_NUMBER() OVER (PARTITION BY ... ORDER BY ...) 做"每组前 N 名"（常见写法）；
--   排名之外的行用 CASE 合并成"其他"再聚合一次；窗口函数算组内占比。
-- 结果怎么读：
--   reason_type：UserOperationRevertReason（账户执行回滚且带回了原因数据）/ PostOpRevertReason（paymaster 的 postOp 回滚）/
--   UserOperationPrefundTooLow（实际花费超过预付，没有原因数据）。
--   reason = 解码后的原因：Error(string) 显示字符串原文；Panic 显示错误码含义；其余是合约自定义错误，
--   只显示 4 字节选择器（例如 custom 0x5a154675），本项目不猜它的名字（没有可核查的公开来源）。
--   share_in_type = 占同一 reason_type 全部记录的比例。注意：不是所有失败的 UserOp 都会发出 revert reason 事件。
-- ============================================================
WITH r AS (
    SELECT reason_type,
           CASE WHEN message IS NOT NULL THEN message
                WHEN revert_selector IS NOT NULL THEN 'custom ' || revert_selector
                ELSE '(无原因数据)' END AS reason,
           SUM(n) AS n
    FROM revert_messages
    GROUP BY ALL
),
ranked AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY reason_type ORDER BY n DESC, reason) AS rn FROM r
),
folded AS (
    SELECT reason_type, CASE WHEN rn <= 10 THEN reason ELSE '其他' END AS reason,
           MIN(rn) AS rank, SUM(n) AS n
    FROM ranked
    GROUP BY ALL
)
SELECT reason_type, rank, reason, n,
       ROUND(n * 1.0 / SUM(n) OVER (PARTITION BY reason_type), 6) AS share_in_type,
       ROUND(n * 1.0 / SUM(n) OVER (), 6)                         AS share_all
FROM folded
ORDER BY SUM(n) OVER (PARTITION BY reason_type) DESC, reason_type, rank;

-- ============================================================
-- 03 账户分类：新部署的智能账户 / EOA + 7702 委托 / 存量账户（按 EntryPoint 版本和 7702 证据拆分）
-- ------------------------------------------------------------
-- 业务问题：
--   "新用户"到底有多少？EIP-7702（普通地址直接"变身"智能账户、不用部署）已经占多大比例？
--   这决定 Aurora Wallet 的账户方案：继续部署合约账户，还是支持 7702 升级现有地址。
-- SQL 知识点：
--   CASE WHEN 分类（按顺序判断，先命中先返回）；LEFT JOIN + IS NULL 判断"不在另一张表里"（反连接 anti-join，
--   等价于 NOT EXISTS / NOT IN，但 NOT IN 遇到 NULL 会出错，所以推荐前两种）；EXISTS 判断"至少有一行满足"；
--   AVG(布尔::INT) 直接得到比例。
-- 结果怎么读：
--   每行 = 账户类别 × 7702 规则命中情况（rule_7702）× 首笔 UserOp 的 EntryPoint 版本。
--   7702 判定规则（数据检查后放宽）：窗口内没有 AccountDeployed、不在 2025-03-01 起的合约创建表里，并且
--   (a) 用过 v0.8+ EntryPoint（rule_7702 = v08plus，原规则就能识别），或
--   (b) 窗口内首笔 UserOp 所在的打包交易是 type-4（SetCode）（rule_7702 = type4_only，只有放宽后才识别）。
--   share_first_op_type4 / share_first_op_nonce0 是"证据"列：首笔在 type-4 交易里的比例、首笔 nonce = 0（有史以来第一笔）的比例。
--   真正的存量合约账户（contract_pre_window）这两个比例应该很低，7702 账户应该很高——两类对比就是放宽规则的依据。
--   (b) 是强间接证据：没有抽取 type-4 交易的 authorization_list，同一笔交易里可能只有部分 sender 被授权。
--   existing_unverified = 两条证据都没有的无部署、无合约记录 sender：**无法判定**。可能是 2025-03 前的合约、窗口前就授权过的
--   7702 EOA，或在窗口内用单独的 type-4 交易（不含 UserOp）授权后才发 UserOp 的 7702 EOA（v0.6 这一组首笔 nonce 多为 0、
--   多在 7 月后首次出现，更像后者）——所以 7702 的规模仍可能被低估。
--   n_in_cohort = 能进留存队列的账户（smart_new 全部；eoa_7702 只算 7 月起第一次出现的，6 月是缓冲月）。
--   n_not_in_contract_table：smart_new 这一行"本该全在表里"，它的比例就是合约表的漏记率。
--   这个查询和 src/analysis/accounts.py 的分类逻辑相同，测试会核对两者结果一致。
-- ============================================================
WITH base AS (
    SELECT a.sender, a.deploy_date, a.first_op_date, a.first_op_entry_point_version, a.n_userops,
           c.address IS NOT NULL                                         AS is_contract,
           c.created_ts,
           EXISTS (SELECT 1 FROM account_daily d
                   WHERE d.sender = a.sender AND d.entry_point_version >= 'v0.8') AS used_v08plus,
           COALESCE(o.first_op_in_type4_tx, FALSE)                       AS first_op_in_type4_tx,
           o.first_op_nonce_zero
    FROM accounts a
    LEFT JOIN sender_contracts c ON c.address = a.sender
    LEFT JOIN account_first_ops o ON o.sender = a.sender
),
cls AS (
    SELECT *,
           CASE WHEN deploy_date IS NOT NULL                                    THEN 'smart_new'
                WHEN NOT is_contract AND (used_v08plus OR first_op_in_type4_tx) THEN 'eoa_7702'
                WHEN is_contract AND created_ts < TIMESTAMP '2026-06-01'        THEN 'contract_pre_window'
                WHEN is_contract                                                THEN 'contract_no_deploy_event'
                ELSE 'existing_unverified' END AS account_class,
           CASE WHEN deploy_date IS NULL AND NOT is_contract THEN
                CASE WHEN used_v08plus THEN 'v08plus' WHEN first_op_in_type4_tx THEN 'type4_only' END
           END AS rule_7702
    FROM base
)
SELECT account_class,
       COALESCE(rule_7702, '-')                                              AS rule_7702,
       first_op_entry_point_version,
       COUNT(*)                                                              AS n_senders,
       SUM(n_userops)                                                        AS n_userops,
       COUNT(*) FILTER (WHERE account_class = 'smart_new'
                           OR (account_class = 'eoa_7702' AND first_op_date >= DATE '2026-07-01')) AS n_in_cohort,
       COUNT(*) FILTER (WHERE NOT is_contract)                               AS n_not_in_contract_table,
       ROUND(AVG(first_op_in_type4_tx::INT), 6)                              AS share_first_op_type4,
       ROUND(AVG(first_op_nonce_zero::INT), 6)                               AS share_first_op_nonce0,
       ROUND(AVG((first_op_date >= DATE '2026-07-01')::INT), 6)              AS share_first_seen_from_jul
FROM cls
GROUP BY ALL
ORDER BY account_class, rule_7702, first_op_entry_point_version;

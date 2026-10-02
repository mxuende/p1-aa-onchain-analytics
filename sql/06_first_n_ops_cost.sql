-- ============================================================
-- 06 单位经济模型的输入：新账户"前 N 笔"操作的真实 gas 成本（N = 1, 3, 5, 10, 20）
-- ------------------------------------------------------------
-- 业务问题：
--   如果 Aurora 对每个新用户代付前 N 笔操作，每个新用户平均要花多少钱？第一笔（智能账户要顺带部署合约）
--   比后面的贵多少？7702 账户不用部署，是不是更便宜？（再除以留存率就是"每个留存用户的获客 gas 成本"，见 Q4）
-- SQL 知识点：
--   VALUES 构造一张小表（N 的取值）+ CROSS JOIN 把"宽表"展开成"长表"（每个账户 × 每个 N 一行）；
--   CASE 按 N 选列（等价于 UNPIVOT）；MEDIAN / QUANTILE_CONT 看分布，而不只看平均数。
-- 结果怎么读：
--   每行 = 账户类别（smart_new / eoa_7702）× 版本（raw / excl_bots）× 人群 × N。只含能进留存队列的新账户。
--   population：all = 全部队列账户；d7_observable / d30_observable = 队列日 + 7 / 30 天仍在观察期内的账户——
--   算"每个留存用户成本"时，成本和留存率必须来自同一批人（D7 用 d7_observable，D30 和 r30 用 d30_observable）。
--   first_op_ep = 首笔 UserOp 的 EntryPoint 版本（ALL = 不分版本）：7702 和智能账户要同版本比较。
--   cost_usd_* = 这个账户前 N 笔 UserOp（不论成功失败、不论谁付的）的实际 gas 成本之和（actualGasCost × 当天 ETH 价）；
--   账户总共不到 N 笔时，就是它全部操作的成本（代付前 N 笔时，用得少的人花得也少）。
--   gas_used_mean = 前 N 笔 actualGasUsed 之和的平均（剔除 > 3000 万的离谱值），用于"换一个 gas 价格情景"重算成本。
-- ============================================================
WITH ns AS (
    SELECT * FROM (VALUES (1), (3), (5), (10), (20)) t(n)
),
v AS (
    SELECT * FROM (VALUES ('raw'), ('excl_bots')) t(version)
),
pop AS (                  -- 人群：全部队列账户 / 可观察 D7 的 / 可观察 D30 的（和留存率的分母同一批人）
    SELECT * FROM (VALUES ('all', 0), ('d7_observable', 7), ('d30_observable', 30)) t(population, need_days)
),
obs AS (SELECT MAX(date) AS last_day FROM day_meta),
long AS (
    SELECT f.account_class, v.version, pop.population, ns.n, f.first_op_entry_point_version,
           CASE ns.n WHEN 1 THEN o.cost_usd_n1 WHEN 3 THEN o.cost_usd_n3 WHEN 5 THEN o.cost_usd_n5
                     WHEN 10 THEN o.cost_usd_n10 ELSE o.cost_usd_n20 END   AS cost_usd,
           CASE ns.n WHEN 1 THEN o.gas_used_n1 WHEN 3 THEN o.gas_used_n3 WHEN 5 THEN o.gas_used_n5
                     WHEN 10 THEN o.gas_used_n10 ELSE o.gas_used_n20 END   AS gas_used,
           LEAST(o.n_ops, ns.n)                                            AS n_ops_covered
    FROM account_first_ops o
    JOIN account_flags f ON f.sender = o.sender
    CROSS JOIN ns
    CROSS JOIN v
    CROSS JOIN pop
    WHERE f.cohort_date IS NOT NULL
      AND (v.version = 'raw' OR NOT f.is_bot)
      AND f.cohort_date + pop.need_days <= (SELECT last_day FROM obs)
)
SELECT account_class, version, population,
       COALESCE(first_op_entry_point_version, 'ALL')  AS first_op_ep,
       n,
       COUNT(*)                                  AS n_accounts,
       ROUND(AVG(n_ops_covered), 4)              AS ops_covered_mean,
       ROUND(AVG(cost_usd), 6)                   AS cost_usd_mean,
       ROUND(MEDIAN(cost_usd), 6)                AS cost_usd_median,
       ROUND(QUANTILE_CONT(cost_usd, 0.9), 6)    AS cost_usd_p90,
       ROUND(AVG(gas_used), 1)                   AS gas_used_mean
FROM long
GROUP BY GROUPING SETS ((account_class, version, population, n),
                        (account_class, version, population, n, first_op_entry_point_version))
ORDER BY account_class, version DESC, population, first_op_ep, n;

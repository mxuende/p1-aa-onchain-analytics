-- ============================================================
-- 09 留存分组：按账户实现（factory）、按首笔付费方式、按首笔 EntryPoint 版本拆分的 D1/D7/D30 和 30 天内回访率
-- ------------------------------------------------------------
-- 业务问题：
--   哪种账户实现的新账户留得最好？首笔被代付的账户，留存是不是更高？
--   （这里只是分组描述；"代付导致留存更高"是因果问题，要在 Q5 里控制混杂因素，见 10 和 src/analysis/causal.py）
-- SQL 知识点：
--   先算"每个账户一行"的 0/1 标记（d1、d7、d30、r30），再分组求平均——分组求平均 = 比例；
--   一次 LEFT JOIN 拿到 30 天内的全部活跃日，再用 MAX(CASE WHEN ...) 拆成多个标记（条件聚合）；
--   GROUPING SETS + GROUPING() 区分"这一行是按哪个维度分的组"；HAVING 过滤样本太小的组。
-- 结果怎么读：
--   dimension = factory / first_op_payment_mode / first_op_entry_point / all；
--   first_op_entry_point = 账户类别 × 首笔 UserOp 的 EntryPoint 版本（比较 7702 和智能账户时必须同版本比较，
--   例如都在 v0.7 上；7702 队列里 v0.7 和 v0.8 的账户都有，只比总数会把版本差异算成账户类型差异）。key = 该维度的取值（factory 地址的标签见 entity_labels，
--   图表里显示为"账户实现"名称或 unlabeled 0x1234…abcd）。只含能进留存队列的新账户。
--   d1/d7/d30 = 点留存（口径同 08）；r30 = 第 1–30 天内任意一天有成功 UserOp（"30 天内回访过"）。
--   n_d30 = D0 + 30 天已在观察期内的账户数（d30、r30 的分母）。只保留 n_d30 ≥ 100 的组。
-- ============================================================
WITH obs AS (
    SELECT MAX(date) AS last_day FROM day_meta
),
v AS (
    SELECT * FROM (VALUES ('raw'), ('excl_bots')) t(version)
),
acc AS (                      -- 每个账户 × 版本一行：第 1/7/30 天是否活跃、30 天内是否回来过
    SELECT f.sender, f.account_class AS segment, v.version, f.factory, f.first_op_payment_mode,
           f.first_op_entry_point_version, f.cohort_date,
           MAX(CASE WHEN a.date = f.cohort_date + 1  THEN 1 ELSE 0 END) AS d1,
           MAX(CASE WHEN a.date = f.cohort_date + 7  THEN 1 ELSE 0 END) AS d7,
           MAX(CASE WHEN a.date = f.cohort_date + 30 THEN 1 ELSE 0 END) AS d30,
           MAX(CASE WHEN a.date IS NOT NULL THEN 1 ELSE 0 END)          AS r30
    FROM account_flags f
    CROSS JOIN v
    LEFT JOIN account_daily a
           ON a.sender = f.sender AND a.n_success > 0
          AND a.date > f.cohort_date AND a.date <= f.cohort_date + 30
    WHERE f.cohort_date IS NOT NULL AND (v.version = 'raw' OR NOT f.is_bot)
    GROUP BY ALL
),
el AS (                       -- 每个账户 1/7/30 天是否已能观察到
    SELECT acc.*,
           CASE WHEN cohort_date + 1  <= last_day THEN 1 ELSE 0 END AS ok1,
           CASE WHEN cohort_date + 7  <= last_day THEN 1 ELSE 0 END AS ok7,
           CASE WHEN cohort_date + 30 <= last_day THEN 1 ELSE 0 END AS ok30
    FROM acc CROSS JOIN obs
)
SELECT CASE WHEN GROUPING(factory) = 0 THEN 'factory'
            WHEN GROUPING(first_op_payment_mode) = 0 THEN 'first_op_payment_mode'
            WHEN GROUPING(first_op_entry_point_version) = 0 THEN 'first_op_entry_point'
            ELSE 'all' END                                                  AS dimension,
       segment, version,
       COALESCE(factory, first_op_payment_mode, first_op_entry_point_version, 'ALL')                       AS key,
       COUNT(*)                                                              AS n_accounts,
       SUM(ok30)                                                             AS n_d30,
       ROUND(SUM(d1 * ok1)   * 1.0 / NULLIF(SUM(ok1), 0), 6)                 AS d1,
       ROUND(SUM(d7 * ok7)   * 1.0 / NULLIF(SUM(ok7), 0), 6)                 AS d7,
       ROUND(SUM(d30 * ok30) * 1.0 / NULLIF(SUM(ok30), 0), 6)                AS d30,
       ROUND(SUM(r30 * ok30) * 1.0 / NULLIF(SUM(ok30), 0), 6)                AS r30
FROM el
GROUP BY GROUPING SETS ((segment, version, factory), (segment, version, first_op_payment_mode),
                        (segment, version, first_op_entry_point_version), (segment, version))
-- 这里的 100 只是"明显太小的组不输出"的宽松下限，让结果表保留足够多的行供探索；
-- Python 端（report_retention.ep_rows 的 min_n = 1000、plot_by_factory 的 min_n = 300）会按各图/表自己的门槛再过滤，门槛更严，所以两处数字不同。
HAVING SUM(ok30) >= 100 AND NOT (GROUPING(factory) = 0 AND factory IS NULL)
ORDER BY dimension, segment, version DESC, n_accounts DESC, key;

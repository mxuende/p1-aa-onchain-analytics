-- ============================================================
-- 08 留存（核心）：按开户周分队列的 Dn 留存——智能账户 / 7702 账户，原始 vs 剔除疑似机器人
-- ------------------------------------------------------------
-- 业务问题：
--   新账户第 1 / 7 / 30 天还有多少在用？哪一周的队列特别差（往往是批量开号）？
--   7702 账户（普通地址升级）和新部署的智能账户，哪种留得住？这直接影响 Aurora 选哪种账户方案。
-- SQL 知识点：
--   队列分析三步：①每个账户一个 D0（队列日）→ ②展开成"账户 × n"→ ③LEFT JOIN 活跃表，看 D0 + n 那天是否活跃；
--   日期 + 整数 = n 天后的日期（DuckDB/PostgreSQL；MySQL 用 DATE_ADD）；
--   右删失：只有 D0 + n ≤ 观察期最后一天的账户才进分母（最近开户的人还没到第 n 天，不能算"没回来"）；
--   GROUPING SETS 同时输出"每周队列"和"全部队列"两种粒度。
-- 结果怎么读：
--   segment：smart_new = 窗口内部署的智能账户（D0 = 部署日）；eoa_7702 = EOA + 7702 委托（D0 = 窗口内第一笔 UserOp 日，
--   只含 7 月起的队列，6 月是缓冲期）。version：raw = 全部，excl_bots = 剔除 account_flags.is_bot。
--   cohort_week = 队列日所在的周（周一开始），'ALL' = 全部队列合计。day_n = n。
--   retention = n_retained / n_eligible：第 n 天（D0 之后第 n 个自然日，UTC）至少有一笔成功 UserOp 的账户占
--   "第 n 天已能观察到"的账户的比例。这是"第 n 天当天"留存（点留存），不是"n 天内任意一天"。
--   n_eligible = 0 时 retention 为空（这个队列还没到第 n 天）。
-- ============================================================
WITH obs AS (
    SELECT MAX(date) AS last_day FROM day_meta
),
days AS (
    SELECT * FROM (VALUES (1), (2), (3), (7), (14), (30), (60), (90)) t(n)
),
v AS (
    SELECT * FROM (VALUES ('raw'), ('excl_bots')) t(version)
),
cohort AS (                   -- ① 每个能进队列的账户：类别、版本、D0、所在周
    SELECT f.sender, f.account_class AS segment, v.version, f.cohort_date,
           CAST(DATE_TRUNC('week', f.cohort_date) AS DATE) AS cohort_week
    FROM account_flags f CROSS JOIN v
    WHERE f.cohort_date IS NOT NULL
      AND (v.version = 'raw' OR NOT f.is_bot)
),
active AS (                   -- 活跃 = 当天至少一笔成功的 UserOp
    SELECT sender, date FROM account_daily WHERE n_success > 0
),
flags AS (                    -- ② 账户 × n：第 n 天能否观察到、是否活跃
    SELECT c.segment, c.version, c.cohort_week, c.sender, d.n,
           CASE WHEN c.cohort_date + d.n <= o.last_day THEN 1 ELSE 0 END AS eligible,
           CASE WHEN a.sender IS NOT NULL THEN 1 ELSE 0 END             AS active_on_n
    FROM cohort c
    CROSS JOIN days d
    CROSS JOIN obs o
    LEFT JOIN active a ON a.sender = c.sender AND a.date = c.cohort_date + d.n
)
SELECT segment, version,
       COALESCE(CAST(cohort_week AS VARCHAR), 'ALL')               AS cohort_week,
       n                                                           AS day_n,
       COUNT(*)                                                    AS cohort_size,
       SUM(eligible)                                               AS n_eligible,
       SUM(eligible * active_on_n)                                 AS n_retained,
       ROUND(SUM(eligible * active_on_n) * 1.0 / NULLIF(SUM(eligible), 0), 6) AS retention
FROM flags
GROUP BY GROUPING SETS ((segment, version, cohort_week, n), (segment, version, n))
ORDER BY segment, version DESC, CASE WHEN cohort_week IS NULL THEN 1 ELSE 0 END, cohort_week, n;

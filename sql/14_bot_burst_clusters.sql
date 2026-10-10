-- ============================================================
-- 14 机器人识别（一）：突发批量开户簇——同一个账户实现 + 同一个 paymaster，在某一天突然开出大量新账户
-- ------------------------------------------------------------
-- 业务问题：
--   新增账户、留存、集中度这些核心指标，最怕被脚本批量开的号"灌水"。脚本开号有三个人类做不出来的特征：
--   ① 同一种账户实现（factory）+ 同一个 paymaster（或都不用 paymaster）；
--   ② 某一天的开户量是这个组合"平时"的好几倍；
--   ③ 开完基本就不再动（7 天内回来的比例极低）。
--   这个查询给每个"簇"（实现 × paymaster × 开户日）算出这三项证据；阈值判定在 src/analysis/bots.py
--   （阈值写在 config.py：≥300 个账户、≥ 平时 5 倍、7 天回访率 ≤ 10%）。
--   注意：这里完全不写死任何 factory 地址——已知的 0x5c328f3b… 批量开户应该被规则"自己"抓出来。
-- SQL 知识点：
--   多层 CTE 把复杂逻辑拆成小步；LEFT JOIN + 区间条件（x.date > d AND x.date <= d + 7）做"之后 7 天"的窗口；
--   用日历表补 0（没开户的日子也要算进"平时"，否则只开过一次的组合，平时 = 突发当天，永远抓不到）；
--   MEDIAN 聚合；GREATEST 防止除以 0；布尔表达式直接当列输出。
-- 结果怎么读：
--   每行一个簇。impl = factory 地址（7702 账户记为 eoa_7702），onboarding_paymaster = 开户那一笔的 paymaster
--   （0x000…000 = 没有 paymaster）。n_accounts = 当天开户数；median_daily = 这个组合从第一次出现起每天开户数的
--   中位数（含 0）；multiple = n_accounts / max(median_daily, 1)；return_share_7d = 开户后第 1–7 天有成功 UserOp 的比例；
--   observable_7d = 开户后 7 天都在观察窗口内（最后一周开户的簇还看不出回不回来，不做判定）。
--   只输出 n_accounts ≥ 100 的簇（更小的簇不可能达到 300 的阈值；保留 100–300 是为了做阈值敏感性分析）。
-- ============================================================
WITH obs AS (                 -- 观察窗口的最后一天
    SELECT MAX(date) AS last_day FROM day_meta
),
onb AS (                      -- ① 每个新账户一行：账户实现、开户 paymaster、开户日（来自 account_class）
    SELECT sender, impl, COALESCE(onboarding_paymaster, '') AS pm, onboard_date AS d
    FROM account_class
    WHERE impl IS NOT NULL
),
ret AS (                      -- ② 开户后第 1–7 天有没有回来（一天里至少一笔成功的 UserOp）
    SELECT o.sender, o.impl, o.pm, o.d,
           MAX(CASE WHEN x.n_success > 0 THEN 1 ELSE 0 END) AS returned
    FROM onb o
    LEFT JOIN account_daily x
           ON x.sender = o.sender AND x.date > o.d AND x.date <= o.d + 7
    GROUP BY o.sender, o.impl, o.pm, o.d
),
clusters AS (                 -- ③ 簇 = (实现, paymaster, 开户日)
    SELECT impl, pm, d, COUNT(*) AS n_accounts, AVG(returned) AS return_share_7d
    FROM ret
    GROUP BY impl, pm, d
),
key_days AS (                 -- ④ 每个 (实现, paymaster) 从第一次开户起到窗口结束的每一天（日历表）
    SELECT k.impl, k.pm, cal.date AS d
    FROM (SELECT impl, pm, MIN(d) AS first_d FROM clusters GROUP BY impl, pm) k
    JOIN day_meta cal ON cal.date >= k.first_d
),
baseline AS (                 -- ⑤ "平时"的日开户数 = 中位数（没开户的日子按 0 算）
    SELECT kd.impl, kd.pm, MEDIAN(COALESCE(c.n_accounts, 0)) AS median_daily
    FROM key_days kd
    LEFT JOIN clusters c ON c.impl = kd.impl AND c.pm = kd.pm AND c.d = kd.d
    GROUP BY kd.impl, kd.pm
)
SELECT c.impl,
       c.pm                                              AS onboarding_paymaster,
       c.d                                               AS onboard_date,
       c.n_accounts,
       ROUND(c.return_share_7d, 6)                       AS return_share_7d,
       b.median_daily,
       ROUND(c.n_accounts / GREATEST(b.median_daily, 1), 4) AS multiple,
       c.d + 7 <= obs.last_day                           AS observable_7d
FROM clusters c
JOIN baseline b ON b.impl = c.impl AND b.pm = c.pm
CROSS JOIN obs
WHERE c.n_accounts >= 100
ORDER BY c.n_accounts DESC, c.impl, c.pm, c.d;

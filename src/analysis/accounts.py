"""账户分类（新部署的智能账户 / EOA + 7702 委托 / 存量账户）+ 机器人标记 → 表 account_flags。

背景：
    "新增用户""留存"的分母必须先说清楚"谁算新用户"。链上的 sender 混着三类：
    1. smart_new：窗口内（2026-06-01 起）有 AccountDeployed 事件 → 新部署的智能账户，队列日 = 部署日；
    2. eoa_7702：普通钱包地址（EOA）通过 EIP-7702 把代码委托给智能账户实现，不需要部署。识别规则（数据检查后放宽）：
       ① 窗口内没有 AccountDeployed；② 不在合约创建表里（2025-03-01 起）——是合约就不可能是 EOA；
       ③ 并且满足任一条：(a) 用过 v0.8 或更新的 EntryPoint；(b) 窗口内首笔 UserOp 所在的打包交易是 type-4（SetCode）。
       为什么要 (b)：只认 v0.8+ 会漏掉大批在 v0.6/v0.7 上用 7702 的 EOA——它们首笔 UserOp 绝大多数落在 type-4 交易里、
       首笔 nonce 多为 0、首次出现逐月增加，和真正的存量合约账户完全不同（证据见 sql/03 的输出）。
       (b) 是强间接证据，不是直接证据：没有抽取 type-4 交易的 authorization_list，同一笔交易里可能只有部分 sender 被授权。
       rule_7702 列记录命中的是哪一条：v08plus（原规则就能识别）/ type4_only（只有放宽后才识别）。
       参数 rule_7702="v08_only" 可以退回原规则，做敏感性对照。
       队列日 = 窗口内第一笔 UserOp 的日期；6 月是缓冲期，不进队列（见 config.COHORT_7702_START）。
    3. 其余都没有可靠的"出生日"，不进留存队列：
       contract_pre_window（合约表里有，创建于窗口前）、contract_no_deploy_event（窗口内创建但没有 AccountDeployed，
       例如直接调用 factory）、existing_unverified（无部署、无合约记录、两条 7702 证据都没有：**无法判定**——
       可能是 2025-03 之前创建的合约账户，也可能是在窗口前就完成 7702 授权的 EOA）。
    然后调用 bots.py 给每个账户打"疑似机器人"标记——所有核心指标都要给"原始"和"剔除机器人"两个版本。
"""
from config import COHORT_7702_START, START_DATE
from src.analysis.bots import build_bot_flags

ACCOUNT_CLASS_SQL = """
CREATE OR REPLACE TABLE account_class AS
WITH v8 AS (            -- 用过 v0.8+ EntryPoint 的 sender（account_daily 的版本列是当天用过的最高版本）
    SELECT DISTINCT sender FROM account_daily WHERE entry_point_version >= 'v0.8'
),
base AS (
    SELECT a.*, c.address IS NOT NULL AS is_contract, c.created_ts, v.sender IS NOT NULL AS used_v08plus,
           coalesce(o.first_op_in_type4_tx, false) AS first_op_in_type4_tx, o.first_op_nonce_zero
    FROM accounts a
    LEFT JOIN sender_contracts c ON c.address = a.sender
    LEFT JOIN v8 v ON v.sender = a.sender
    LEFT JOIN account_first_ops o ON o.sender = a.sender
),
cls AS (
    SELECT *,
        CASE WHEN deploy_date IS NOT NULL                 THEN 'smart_new'
             WHEN NOT is_contract AND {is_7702}         THEN 'eoa_7702'
             WHEN is_contract AND created_ts < TIMESTAMP '{start}' THEN 'contract_pre_window'
             WHEN is_contract                             THEN 'contract_no_deploy_event'
             ELSE 'existing_unverified' END AS account_class,
        CASE WHEN deploy_date IS NULL AND NOT is_contract THEN
             CASE WHEN used_v08plus THEN 'v08plus' WHEN first_op_in_type4_tx THEN 'type4_only' END
        END AS rule_7702
    FROM base
)
SELECT sender, account_class,
       -- "账户实现"：智能账户 = factory；7702 账户看不到委托的实现合约，统一记为 eoa_7702
       CASE account_class WHEN 'smart_new' THEN factory WHEN 'eoa_7702' THEN 'eoa_7702' END AS impl,
       -- 开户日和开户那一笔的 paymaster：机器人"批量开户簇"按它们分组
       CASE account_class WHEN 'smart_new' THEN deploy_date WHEN 'eoa_7702' THEN first_op_date END AS onboard_date,
       CASE account_class WHEN 'smart_new' THEN deploy_paymaster
                          WHEN 'eoa_7702' THEN first_op_paymaster END AS onboarding_paymaster,
       -- 留存队列日：7702 账户 6 月是缓冲期（NULL = 不进队列）
       CASE WHEN account_class = 'smart_new' THEN deploy_date
            WHEN account_class = 'eoa_7702' AND first_op_date >= DATE '{cohort_7702_start}' THEN first_op_date
       END AS cohort_date,
       factory, deploy_date, first_op_date, first_op_entry_point_version, first_op_paymaster,
       first_op_payment_mode, n_userops, n_active_days, last_op_date, used_v08plus, is_contract,
       first_op_in_type4_tx, first_op_nonce_zero, rule_7702
FROM cls
"""
# 两套 7702 规则：widened = v0.8+ 或首笔在 type-4 交易里（主口径）；v08_only = 原规则（敏感性对照）
RULES_7702 = {"widened": "(used_v08plus OR first_op_in_type4_tx)", "v08_only": "used_v08plus"}

ACCOUNT_FLAGS_SQL = """
CREATE OR REPLACE TABLE account_flags AS
SELECT c.*, coalesce(b.flag_burst, false) AS flag_burst, coalesce(b.flag_high_freq, false) AS flag_high_freq,
       coalesce(b.flag_metronome, false) AS flag_metronome, coalesce(b.is_bot, false) AS is_bot,
       coalesce(b.bot_rule, 'none') AS bot_rule
FROM account_class c LEFT JOIN account_bot b USING (sender)
"""


def build_account_flags(con, rule_7702="widened", **bot_params):
    """在连接里建 account_class → account_bot → account_flags 三张表，返回突发开户簇的明细（DataFrame）。"""
    con.execute(ACCOUNT_CLASS_SQL.format(is_7702=RULES_7702[rule_7702], start=START_DATE,
                                         cohort_7702_start=COHORT_7702_START))
    clusters = build_bot_flags(con, **bot_params)
    con.execute(ACCOUNT_FLAGS_SQL)
    return clusters

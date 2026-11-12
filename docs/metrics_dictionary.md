# 指标字典（分析）

> 解决什么问题：报告、notebook、图表里出现的每个指标是什么意思、怎么算、在哪张表里。
> 本文只写定义，不写结果数字；结果见 `outputs/tables/`，汇总在 `outputs/tables/key_numbers.csv`。
> 通用约定：时间一律 UTC；金额一律美元（按当天 ETH 价格换算）或 ETH；"版本" raw = 全部账户，excl_bots = 剔除疑似机器人。

## 一、账户与用户

| 指标 | 定义 | 表 |
|---|---|---|
| 账户类别 account_class | smart_new / eoa_7702 / contract_pre_window / contract_no_deploy_event / existing_unverified，规则见 methodology 第 11 节 | sql_03 |
| 账户实现（account implementation / factory） | 部署账户的 factory 合约；7702 账户记为 eoa_7702。**不等于 App 或厂商** | sql_07、sql_09、sql_11 |
| 新账户数 | 窗口内有 AccountDeployed 的账户数（smart_new）；7702 新账户 = 第一笔 UserOp 落在 7702 队列期内的 eoa_7702 账户 | q1_summary、sql_02 |
| 日活 DAU | 当天至少 1 笔**成功** UserOp 的 sender 数 | sql_02、q1_summary |
| 机器人占比 | 被任一机器人规则标记的账户 ÷ 该类账户数；日活中的机器人占比按账户日计算 | q8_bot_summary、q1_summary |
| 7702 判定证据 | rule_7702 = v08plus（用过 v0.8+）/ type4_only（只因首笔 UserOp 在 type-4 交易里）；share_first_op_type4、share_first_op_nonce0 = 首笔在 type-4 交易里 / 首笔 nonce 为 0 的比例 | sql_03 |
| 7702 口径敏感性 | 两套规则（v08_only 原规则、widened 主口径）下的 7702 账户数、7 月起与新部署智能账户之比、11 月日活占比、D1/D7/D30、失败率 | q1_7702_rule_sensitivity |
| EntryPoint × 账户类别 | 每月各版本 UserOp 中各类账户的占比（share_of_version）、各类账户的 UserOp 在各版本的分布（share_of_class） | q1_ep_by_class |
| 合约表漏检率 contract_table_miss_rate | 窗口内部署（有 AccountDeployed）但不在 sender_contracts 里的账户比例 | q1_summary |
| type-4 / 7702 比 | 全网 type-4 交易数 ÷ 走 UserOp 的 7702 新账户数（说明大部分 7702 活动不经过 EntryPoint） | q1_summary |

## 二、机器人识别（Q8）

| 指标 | 定义 | 表 |
|---|---|---|
| 突发簇 burst cluster | 实现 × 开户 paymaster × 开户日 的一组新账户，满足 methodology 第 12 节的 4 个条件 | sql_14、q8_burst_clusters |
| multiple | 当天开户数 ÷ 该"实现 × paymaster"平时日开户数中位数（没开户的日子按 0） | sql_14 |
| return_share_7d | 簇内账户在开户后 7 天内再有成功 UserOp 的比例 | sql_14 |
| 检测器外部检验 | 已知批量开户 factory 在指定日期的账户中被标记的比例（规则里没有该地址） | q8_detector_validation |
| 阈值敏感性 | 各阈值组合下标记的簇数和账户数 | q8_threshold_sensitivity |
| 只因倍数不够没被标记的簇 | 规模、低回访、可观察三条都满足但 multiple 不够的簇（7702 账户全部放在同一组比较，基数大，更容易漏） | q8_missed_low_return_clusters |

## 三、市场与集中度（Q1–Q2、Q7）

| 指标 | 定义 | 表 |
|---|---|---|
| EntryPoint 份额 | 某版本 EntryPoint 的 UserOp 数 ÷ 全部 UserOp（按月）；v08_plus = v0.8 + v0.9 | sql_01、q1_entrypoint_monthly_share |
| HHI | 10000 × Σ(份额²)，0–10000；账户实现按新账户数或月活账户数，bundler 按 UserOp 笔数 | sql_07、q2_hhi_summary、q7_bundler_summary |
| top_share | 第一名的份额 | q2_hhi_summary |
| 顺序编号子簇 | 前缀簇里、前缀后 3 位是十进制编号且编号连续 ≥ 10 个的地址（批量生成地址池的特征，作为"同一运营方"的佐证）；hhi_bundler_seq_fleet = 只合并这类子簇后的 HHI | q7_bundler_clusters、q7_bundler_summary |
| 前缀簇 | 共用同一 6 位地址前缀（0x + 4 位十六进制）且 ≥ 5 个地址的 bundler 合为一簇（0x00 开头的前导零前缀不归簇）；0x4337/0x0000 是常见靓号前缀，合并后的 HHI 只当上限。只是"同一运营方"的提示 | q7_bundler_clusters |

## 四、留存（Q3）

| 指标 | 定义 | 表 |
|---|---|---|
| 队列 cohort | smart_new = 部署日；eoa_7702 = 第一笔 UserOp 日（从 COHORT_7702_START 起）；cohort_week = 队列日所在周（周一开始） | sql_08 |
| 活跃 | 那一天至少 1 笔**成功**的 UserOp | sql_08 |
| Dn 点留存 | 第 N 天活跃的账户数 ÷ 可观察第 N 天的队列账户数（n_eligible，右删失） | sql_08、sql_09 |
| r30 | 第 1–30 天任意一天活跃的比例（"30 天内回访过"），只算可观察满 30 天的账户 | sql_09 |
| n_d30 | 可观察 D30 的账户数（拆分维度时用于过滤小样本） | sql_09 |
| 首笔 EntryPoint 版本 first_op_entry_point / first_op_ep | 账户首笔 UserOp 所在的 EntryPoint 版本（v0.6 / v0.7 / v0.8）；比较 7702 与智能账户的留存和成本时按同一版本比（ALL = 不分版本） | sql_09、sql_06、q4_unit_economics |

## 五、付费方式与成本（Q4）

| 指标 | 定义 | 表 |
|---|---|---|
| payment_mode | 每笔 UserOp：sponsored（paymaster 代付）、token_paid（用户用代币付给 paymaster）、self_paid（账户自己付 ETH）、bundler_sponsored（没有 paymaster 且 actualGasCost = 0——gas 没有通过 EntryPoint 支付，gas 由 bundler 垫付；**不是 App 代付**） | sql_04 |
| share_of_ops | 某付费方式的 UserOp 数 ÷ 全部 UserOp | sql_04 |
| 每活跃账户 gas 成本 | 某月每个活跃账户的 actualGasCost 合计（美元）的均值 / 中位数 | sql_05 |
| 前 N 笔成本 cost_usd | 新账户前 N 笔 UserOp（不论成败、不论谁付）的实付 gas 成本之和；不到 N 笔按全部。population = all / d7_observable / d30_observable（和留存率同一批人） | sql_06 |
| gas_used_mean | 前 N 笔 actualGasUsed 之和的均值（剔除 > MAX_VALID_GAS_USED 的离谱值） | sql_06 |
| gas 行情情景 | 每日 UserOp 实付 gas 单价中位数在窗口内的 P10 / P50 / P90（gwei），ETH 价取窗口中位数 | q4_gas_regimes |
| 每个新用户成本 cost_per_new_user_usd | 情景下 = gas_used_mean × gwei × 1e-9 × ETH 价；observed = 实付成本均值 | q4_unit_economics |
| 每个留存用户成本 cost_per_retained_usd | 每个新用户成本 ÷ 留存率（retention_def = d7 / d30 / r30）；主口径 regime = median_gas_p50 | q4_unit_economics |
| 实付单价 usd_per_gigagas | 前 5 笔实付成本 ÷ gas 用量 × 10⁹（美元 / 10 亿 gas）；aggregate = 总和之比，median_account = 账户中位数 | q4_observed_vs_scenario |
| top1pct_accounts_cost_share | 前 5 笔成本最高的 1% 账户占总成本的比例 | q4_observed_vs_scenario |
| 收款地址依赖 cum_share | token_paid 判定依赖的前 k 个 paymaster 指定收款地址撑起的 UserOp 占全部 UserOp 的累计比例 | q4_receiver_dependency |

## 六、代付与留存（Q5，观察性）

| 指标 | 定义 | 表 |
|---|---|---|
| treated / control | 首笔 UserOp 为 sponsored / 首笔为 token_paid 或 self_paid；bundler_sponsored 主分析剔除 | sql_10、q5_sponsorship_effect |
| 混合代付的实现 is_mixed | 代付比例 10%–90% 且两组各 ≥ 30 人的账户实现（共同支撑） | sql_10 |
| naive | 代付组 r30 − 对照组 r30 | q5_sponsorship_effect |
| stratified_factory / matched_factory_week_d0 | 实现内（或 实现 × 队列周 × 首日操作数分桶 内）的差，按代付人数加权的 ATT；share_treated_supported = 找得到对照的代付账户比例 | q5_sponsorship_effect |
| regression_fe / regression_fe_factory_x_week | 线性概率模型中 treated 的系数（固定效应：实现 + 队列周 + 首日分桶；或 实现 × 队列周 + 首日分桶），HC1 标准误 | q5_sponsorship_effect |
| ci_low / ci_high | 95% 置信区间；分层 / 匹配用自助法（ci_method = bootstrap_300，se_analytic 是解析标准误，仅供对照），回归用 HC1 | q5_sponsorship_effect |
| *_no_d0 规格 | matched_factory_week、regression_fe_no_d0：不控制首日操作数（它在代付之后发生，可能是中介变量） | q5_sponsorship_effect |
| att_weight / ols_weight | 各实现在 ATT（代付人数占比）和回归（n·p·(1−p) 占比）中的权重；diff = 该实现内部的 r30 差 | q5_factory_weights |
| jump | 相邻两个月代付比例的变化（扫描代付政策突变） | q5_policy_change_scan |

## 七、可靠性与 bundler（Q6–Q7）

| 指标 | 定义 | 表 |
|---|---|---|
| failure_rate | success = false 的 UserOp ÷ 全部 UserOp（按账户实现、按"账户类别 × EntryPoint 版本"（class_x_ep，比较 7702 与其他账户时用它），或按 paymaster；0x000…000 = 无 paymaster） | sql_11 |
| share_in_type | 某失败原因占同一事件类型全部记录的比例；自定义错误显示为 custom 0x + 4 字节选择器 | sql_12 |
| 链上利润 profit_eth | 收到的 actualGasCost − 交易手续费（含失败交易，失败交易利润 = −手续费）；不含链下收入 | sql_13 |
| 打包类型 | paid = 每个 UserOp 都付了 gas；zero_fee = 全部 bundler_sponsored；mixed = 两者都有；failed = 失败交易 | sql_13 |
| top_paymaster_share | bundler 打包的 UserOp 中来自同一个 paymaster 的最大比例（高 = 可能同一家服务，只是提示） | sql_13 |
| failed_only | 窗口内只发过失败交易、从未成功打包的地址（不一定是 bundler） | sql_13 |

## 八、key_numbers.csv

| 列 | 含义 |
|---|---|
| metric | 指标名（报告和 notebook 中引用的名字），命名规则：`<指标>_<人群/口径>_<版本>`，例如 retention_d7_smart_new_excl_bots |
| value | 数值（整数原样；其余保留 6 位小数） |
| unit | 单位：比例（0–1）、比例差（两个比例之差）、个账户、笔、美元、ETH、0–10000（HHI）等 |
| source_file | 来源表 |
| source_row | 在来源表里定位那一行的条件（`列=值;列=值`） |
| source_col | 取值的列 |
| note | 中文说明 |

`tests/test_key_numbers.py::test_key_numbers_traceable_to_source_cells` 逐行按 source_file / source_row / source_col 回到原表取值核对。

# AA 钱包链上增长分析报告：给 Aurora Wallet 的建议

> **数据**：以太坊主网真实 ERC-4337 数据，{START_DATE} 至 {END_DATE}（UTC），来源 AWS Public Blockchain Data；共 {userops_total:,} 笔 UserOp、{senders_total:,} 个发过 UserOp 的账户。**Aurora Wallet 是虚构的钱包产品**，用来把行业分析落到"一家 AA 钱包公司该怎么做"；链上数据本身是真实的。
>
> **怎么读**：第一节是结论和建议；后面每个问题一节，按"发现 → 证据 → 对 Aurora Wallet 的建议 → 预期影响 → 局限"写。所有数字由模板从 `outputs/tables/key_numbers.csv` 填入（每行记着来源表的行和列），图在 `outputs/figures/`，SQL 在 `sql/`，方法细节见 `docs/methodology.md`。
>
> **口径先说清**：所有核心指标都先剔除疑似机器人（并同时给出原始口径）；比较不同账户类别时按"账户类别 × EntryPoint 版本"同口径比较；所有"代付和留存""账户类型和留存"的比较都是相关 ≠ 因果。

## 1. 结论与对 Aurora Wallet 的建议

1. **先剔除机器人，再看 KPI。** 窗口内新部署的智能账户有 {bots_smart_new_share:.1%} 是疑似机器人；不剔除时，新部署智能账户的 D1 留存只有 {retention_d1_smart_new_raw:.1%}，剔除后是 {retention_d1_smart_new_excl_bots:.1%}，账户实现的 HHI 从 {hhi_new_accounts_raw:,.0f} 变成 {hhi_new_accounts_excl_bots:,.0f}。→ 所有拉新、留存、份额看板默认用"剔除机器人"口径，原始口径并列展示；激励活动上线前接入同样的批量开户告警。
2. **把 EIP-7702 作为新用户的默认路径，同时支持 v0.7 和 v0.8 EntryPoint。** 7 月起 7702 新账户是新部署智能账户的 {ratio_7702_to_smart_new_from_jul:.1f} 倍，11 月日活中 7702 占 {sens7702_dau_7702_share_2026_11_v08_only:.1%}–{sens7702_dau_7702_share_2026_11_widened:.1%}（下限为严格口径：只认 v0.8+；上限为宽口径，即本文主口径）；而 7702 的 UserOp 有 {ep_7702_userops_on_v07_2026_11:.1%} 跑在 v0.7 上。v0.8 上的 7702 失败率 {failure_rate_eoa_7702_v08_excl_bots:.1%}，是 v0.7 上（{failure_rate_eoa_7702_v07_excl_bots:.1%}）的数倍 → 主流量先走 v0.7，v0.8 路径上线前做模拟执行和压测，失败率告警按"账户类别 × EntryPoint 版本"分别设基线。
3. **代付策略按"每个留存用户的成本"定预算，而不是按"每笔 gas"。** 代付新用户前 5 笔，按中位数 gas 价格，每个新用户只要 {cost_per_new_user_n5_eoa_7702:.2f}–{cost_per_new_user_n5_smart_new:.2f} 美元，但每留住一个 D30 用户要 {cost_per_retained_d30_n5_eoa_7702_v07:.2f}–{cost_per_retained_d30_n5_smart_new_v07:.2f} 美元（v0.7 上的 7702 / 智能账户）；高 gas 时（P90）智能账户可达 {cost_per_retained_d30_n5_smart_new_high_gas_p90:.2f} 美元。→ 预算按"留存用户成本 × 目标留存人数"编，给单个用户的代付设 gas 上限（成本最高的 1% 账户吃掉 {q4_top1pct_accounts_cost_share_smart_new:.0%} 的成本）。
4. **"代付能不能提高留存"用随机 A/B 实验来回答。** 观察数据给不出稳健答案：同一 factory 内，精确匹配 {q5_matched_estimate!p:+.1f}pp，固定效应回归 {q5_regression_estimate!p:+.1f}pp。→ 随机把一半新用户分到"代付前 N 笔"、一半不代付，主指标 D30 / r30，护栏指标是单用户 gas 成本，样本按真实留存率做功效分析。
5. **付费方式要分清"谁真的出钱"。** 真正由 paymaster 代付的只占 {payment_share_sponsored:.1%} 的 UserOp，{payment_share_token_paid:.1%} 是用户用代币付 gas，{payment_share_bundler_sponsored:.1%} 是 bundler_sponsored（actualGasCost = 0，gas 由 bundler 垫付，不是 App 代付）。→ 竞品分析里不要把"用了 paymaster"等同于"免费"。
6. **bundler 至少接两家。** 按地址看 bundler 很分散（HHI {q7_hhi_bundler_address:,.0f}），但一批顺序编号的地址合计打包了 {q7_top_cluster_seq_fleet_share:.1%} 的 UserOp，很可能是同一运营方；每笔都向用户收了 gas 的打包链上盈利 {q7_profit_paid_eth_total:+,.1f} ETH，合计亏损 {q7_profit_eth_total!m:,.1f} ETH 来自 bundler 垫付 gas 的打包（{q7_profit_zero_fee_eth_total:+,.1f} ETH，很可能在链下获得补偿）。→ 只靠链上数据判断不了自建 bundler 划不划算；接入第三方时做故障切换。

## 2. Q8 机器人与刷量（最先做）

先看结果：窗口内新部署的智能账户中 {bots_smart_new_share:.1%}（{bots_smart_new_n:,} 个）是疑似机器人；EOA + 7702 账户中只有 {bots_7702_share:.1%}。疑似机器人集中在 6 月和 7 月的几次突发批量开户。

依据：三条通用规则（`src/analysis/bots.py`、`sql/14`），规则里没有写任何地址：
- 突发批量开户：同一（账户实现 × 开户 paymaster × 开户日）一天 ≥ 300 个新账户，且 ≥ 5 倍于平时，且 7 天内回来的比例 ≤ 10%；共判定 {bots_burst_clusters_n} 个簇、{bots_rule_burst_n:,} 个账户；
- 高频：某一天 ≥ 100 笔 UserOp（{bots_rule_high_freq_n} 个账户）；节拍器：操作间隔的变异系数 < 0.1（{bots_rule_metronome_n} 个账户）。
- 事后验证：一个已知的批量开户 factory（`0x5c328f3b…`）在窗口初期三天部署的 {validation_known_factory_n:,} 个账户，占这几天新部署的 {validation_known_factory_share_of_deployments:.1%}，首笔被代付的比例 {validation_known_factory_share_sponsored:.0%}，部署后再活跃的只有 {validation_known_factory_share_active_after_deploy:.1%}——通用规则标记了其中 {validation_known_factory_flagged_share:.0%}。
- 剔除前后：新部署智能账户 {new_smart_raw:,} → {new_smart_excl_bots:,}；疑似机器人只占日活的 {dau_bot_share:.1%}（它们开完户就不再动），所以对日活影响小、对"新增"和"留存"影响大。

![新部署智能账户中的疑似机器人](../outputs/figures/q8_new_accounts_bots.png)

![突发批量开户簇](../outputs/figures/q8_burst_clusters.png)

给 Aurora Wallet 的建议：KPI 看板默认剔除机器人、原始口径并列；把"同一账户实现 × 同一 paymaster × 同一天开户突增"做成实时告警；激励活动（例如新人代付）发放前先过这三条规则。

预计效果：新增账户的口径会从 {new_smart_raw:,} 降到 {new_smart_excl_bots:,} 这一量级的"真实"数字，留存和份额不再被机器人压低或抬高，预算不会花在批量账号上。

需要注意：分散、慢速开户的机器人会漏掉；7702 账户看不到委托的实现合约，只能放进同一组比较"倍数"，更难触发——规模、低回访都满足、只因倍数不够没被标记的 7702 簇有 {bots_missed_low_return_eoa_7702_n_clusters} 个（{bots_missed_low_return_eoa_7702_n_accounts:,} 个账户）。阈值是事先按"人做不出来的行为"定的，敏感性见 `q8_threshold_sensitivity.csv`。地址 ≠ 用户。

## 3. Q1 市场规模与 EIP-7702

先看结果：EIP-7702 是这段时间新用户的主体。7 月起剔除机器人后的 EOA + 7702 新账户是新部署智能账户的 {ratio_7702_to_smart_new_from_jul:.1f} 倍；11 月日活中 7702 账户占 {dau_7702_share_excl_bots_2026_11:.1%}；剔除机器人后的日活日均从 6 月的 {dau_mean_excl_bots_2026_06:,.0f} 涨到 11 月的 {dau_mean_excl_bots_2026_11:,.0f}。

依据：
- 7702 账户的识别（`src/analysis/accounts.py`、`sql/03`）：窗口内没有 AccountDeployed、{CONTRACTS_SINCE} 起不在合约创建表里，并且满足其一：(a) 用过 v0.8+ EntryPoint；(b) 首笔 UserOp 所在的打包交易是 type-4（SetCode）交易。共 {eoa_7702_senders:,} 个；其余无部署、无合约记录的账户标为 existing_unverified（无法判定），还有 {sens7702_n_existing_unverified_widened:,} 个。
- 敏感性：只认 v0.8+ 的原规则 vs 放宽后的规则（两套规则各自重建账户类别和机器人标记）：

| 指标 | 只认 v0.8+ | 放宽（主口径） |
|---|---|---|
| 7702 账户数 | {sens7702_n_7702_senders_v08_only:,} | {sens7702_n_7702_senders_widened:,} |
| 7 月起 7702 新账户 ÷ 新部署智能账户 | {sens7702_ratio_7702_to_smart_new_from_jul_v08_only:.1f} 倍 | {sens7702_ratio_7702_to_smart_new_from_jul_widened:.1f} 倍 |
| 11 月日活中 7702 占比 | {sens7702_dau_7702_share_2026_11_v08_only:.1%} | {sens7702_dau_7702_share_2026_11_widened:.1%} |
| D1 / D7 / D30 留存 | {sens7702_retention_d1_v08_only:.1%} / {sens7702_retention_d7_v08_only:.1%} / {sens7702_retention_d30_v08_only:.2%} | {sens7702_retention_d1_widened:.1%} / {sens7702_retention_d7_widened:.1%} / {sens7702_retention_d30_widened:.2%} |
| UserOp 失败率 | {sens7702_failure_rate_v08_only:.2%} | {sens7702_failure_rate_widened:.2%} |
| 无法判定的账户 | {sens7702_n_existing_unverified_v08_only:,} | {sens7702_n_existing_unverified_widened:,} |
| 7702 账户中的疑似机器人 | {sens7702_bot_share_7702_v08_only:.1%} | {sens7702_bot_share_7702_widened:.1%} |

- EntryPoint 版本：v0.7 的 UserOp 份额从 6 月的 {ep_share_v07_2026_06:.1%} 升到 11 月的 {ep_share_v07_2026_11:.1%}，v0.8+ 从 {ep_share_v08plus_2026_06:.1%} 变为 {ep_share_v08plus_2026_11:.1%}，没有加速迁移。11 月 v0.7 的 UserOp 中 {ep_v07_userops_from_7702_2026_11:.1%} 来自 7702 账户；7702 的 UserOp {ep_7702_userops_on_v07_2026_11:.1%} 在 v0.7、{ep_7702_userops_on_v08_2026_11:.1%} 在 v0.8。
- 全网 type-4 交易 {type4_txs_total:,} 笔，是通过 ERC-4337 首次出现的 7702 账户的 {ratio_type4_to_new_7702:.1f} 倍：type-4 交易数不能代表钱包采用量（一笔可带多个授权，很多指向清扫合约）。

![剔除机器人后的日活与新账户](../outputs/figures/q1_dau_new_accounts.png)

![EntryPoint 版本份额](../outputs/figures/q1_entrypoint_share.png)

![type-4 交易数 vs 7702 新账户](../outputs/figures/q1_7702_vs_type4.png)

给 Aurora Wallet 的建议：新用户默认走"EOA + 7702"（不用部署合约，第一笔更便宜：按中位数 gas 价格，代付第一笔平均 {cost_per_new_user_n1_eoa_7702:.2f} 美元，新部署智能账户 {cost_per_new_user_n1_smart_new:.2f} 美元）；7702 路径同时支持 v0.7 和 v0.8 EntryPoint，因为大部分 7702 流量在 v0.7 上。

预计效果：产品路线和 7702 的实际流量对齐；用 type-4 交易数估市场会高估好几倍，用本口径可以避免。

需要注意：放宽后的规则里，"首笔 UserOp 在 type-4 交易里"是强间接证据，不是直接证据：没有抽取 type-4 交易的 authorization_list，同一笔交易里可能只有部分 sender 被授权；仍有一批账户无法判定，7702 规模可能仍被低估。合约创建表漏记率 {contract_table_miss_rate:.2%}，再早创建的合约看不到。不经过 ERC-4337 的 7702 活动本项目看不到。

## 4. Q2 账户实现集中度

先看结果：剔除机器人后，市场没有一家独大：新账户按账户实现（factory）的 HHI 从原始的 {hhi_new_accounts_raw:,.0f} 降到 {hhi_new_accounts_excl_bots:,.0f}，第一名的份额从 {top_factory_share_new_accounts_raw:.1%} 降到 {top_factory_share_new_accounts_excl_bots:.1%}。

依据：`sql/07`、`src/analysis/concentration.py`；HHI = 各份额（百分数）的平方和，取值 0–10,000。按月活跃账户算，原始 {hhi_monthly_active_raw:,.0f}、剔除机器人 {hhi_monthly_active_excl_bots:,.0f}。原始口径的"第一名"是被批量开户抬上去的。

![账户实现份额](../outputs/figures/q2_factory_share.png)

给 Aurora Wallet 的建议：选账户实现时看剔除机器人后的份额和留存，以及审计情况和功能，不必追随原始口径的"第一名"。

预计效果：避免因为被机器人放大的份额而选错技术方案。

需要注意：factory ≠ App：同一个 factory 被很多 App 共用，一个 App 也可能换 factory，所以这里只说"账户实现的份额"，不说某个 App 的份额。7702 账户没有 factory，不在这个口径里。

## 5. Q3 留存

先看结果：同口径（同在 v0.7 EntryPoint 上、剔除机器人）比较，7702 账户 D1 / D7 / D30 = {retention_d1_eoa_7702_v07_excl_bots:.1%} / {retention_d7_eoa_7702_v07_excl_bots:.1%} / {retention_d30_eoa_7702_v07_excl_bots:.2%}，新部署智能账户 = {retention_d1_smart_new_v07_excl_bots:.1%} / {retention_d7_smart_new_v07_excl_bots:.1%} / {retention_d30_smart_new_v07_excl_bots:.2%}：7702 账户的留存更高，但这是相关 ≠ 因果。大部分新账户第二天就不再回来。

依据：
- 口径（`sql/08`、`sql/09`）：队列日 = 部署日（7702 = 窗口内第一笔 UserOp 日，6 月作为缓冲期不进队列）；Dn = 第 n 天当天有成功 UserOp（点留存）；第 n 天还观察不到的账户不计入（右删失）。
- 版本本身也有差别：7702 在 v0.8 上 D30 {retention_d30_eoa_7702_v08_excl_bots:.2%}，智能账户在 v0.6 上 {retention_d30_smart_new_v06_excl_bots:.2%}。所以不分版本的总数（智能账户 D30 {retention_d30_smart_new_excl_bots:.2%}、7702 {retention_d30_eoa_7702_excl_bots:.2%}）不能直接比。
- 30 天内回访过（r30）：v0.7 上 7702 {retention_r30_eoa_7702_v07_excl_bots:.1%}、智能账户 {retention_r30_smart_new_v07_excl_bots:.1%}。
- 不剔除机器人时，智能账户 D1 只有 {retention_d1_smart_new_raw:.1%}（剔除后 {retention_d1_smart_new_excl_bots:.1%}）。

![同一 EntryPoint 版本上比较留存](../outputs/figures/q3_retention_by_entrypoint.png)

![队列留存热力图](../outputs/figures/q3_retention_heatmap.png)

![留存曲线](../outputs/figures/q3_retention_curves.png)

![按账户实现的留存](../outputs/figures/q3_retention_by_factory.png)

给 Aurora Wallet 的建议：把"首周内回访"作为新用户的北极星指标，重点优化第一次使用后的 7 天内（提醒、第二个任务、余额引导）；比较 7702 与智能账户路径时，固定 EntryPoint 版本再比。

预计效果：留存看板不再被版本构成和机器人扭曲；产品改动的效果可以在首周指标上更快看到。

需要注意：点留存很严格（必须恰好第 n 天活跃）；队列越晚可观察天数越少；一个人可能有多个地址；版本按首笔 UserOp 的 EntryPoint 归类；同一版本下的差异仍可能来自 App 和用户构成，不是账户类型本身的作用。

## 6. Q4 gas 代付的单位经济

> 本节的"代付"指 App 自己的 paymaster 代付，不是 bundler_sponsored（那是 bundler 垫付 gas）。

先看结果：gas 本身不贵，贵的是留不住。代付新用户前 5 笔（剔除机器人、按中位数 gas 价格），每个新用户 {cost_per_new_user_n5_eoa_7702:.2f}（7702）/ {cost_per_new_user_n5_smart_new:.2f}（智能账户）美元；但每个 D30 留存用户，同在 v0.7 上，是 {cost_per_retained_d30_n5_eoa_7702_v07:.2f}（7702）/ {cost_per_retained_d30_n5_smart_new_v07:.2f}（智能账户）美元。

依据：
- 情景法（`src/analysis/economics.py`、`sql/06`）：成本 = 前 N 笔的真实 gas 用量 × 窗口内每日 gas 价格中位数的中位数 × ETH 中位价；低 / 高 gas（P10 / P90）情景下智能账户为 {cost_per_retained_d30_n5_smart_new_low_gas_p10:.2f}–{cost_per_retained_d30_n5_smart_new_high_gas_p90:.2f} 美元，7702 为 {cost_per_retained_d30_n5_eoa_7702_low_gas_p10:.2f}–{cost_per_retained_d30_n5_eoa_7702_high_gas_p90:.2f} 美元。不分版本：智能账户 {cost_per_retained_d30_n5_smart_new:.2f}、7702 {cost_per_retained_d30_n5_eoa_7702:.2f} 美元；v0.8 上的 7702 {cost_per_retained_d30_n5_eoa_7702_v08:.2f} 美元。
- 链上实付对照：按链上记录的实际成本算，每个 D30 留存用户是 {cost_per_retained_d30_n5_smart_new_observed:.2f}（智能账户）/ {cost_per_retained_d30_n5_eoa_7702_observed:.2f}（7702）美元。差距来自少数"重 gas"账户：智能账户前 5 笔的实付单价按总额算是每 10 亿 gas {q4_usd_per_gigagas_aggregate_smart_new:,.0f} 美元，账户中位数只有 {q4_usd_per_gigagas_median_account_smart_new:,.0f} 美元（情景价 {q4_usd_per_gigagas_scenario_median_smart_new:,.0f} 美元）；成本最高的 1% 账户占总成本 {q4_top1pct_accounts_cost_share_smart_new:.0%}；另有 {q4_share_accounts_zero_cost_smart_new:.1%} 的账户链上成本为零（gas 由 bundler 垫付）。
- 宽松口径（r30，30 天内回访过）：每个留存用户 {cost_per_retained_r30_n5_smart_new:.2f} / {cost_per_retained_r30_n5_eoa_7702:.2f} 美元。代付前 20 笔，每个新用户也只要 {cost_per_new_user_n20_smart_new:.2f} 美元：N 不是主要的成本杠杆。
- 付费结构（按笔）：paymaster 代付 {payment_share_sponsored:.1%}、用户用代币付 {payment_share_token_paid:.1%}、账户自付 ETH {payment_share_self_paid:.1%}、bundler_sponsored（actualGasCost = 0，gas 由 bundler 垫付）{payment_share_bundler_sponsored:.1%}。token_paid 的判定有 {token_paid_top2_receivers_share_of_all_ops:.1%} 的 UserOp 依赖两个 Pimlico 收款地址。

![付费方式结构](../outputs/figures/q4_payment_mix.png)

![代付前 N 笔的单位经济](../outputs/figures/q4_unit_economics.png)

给 Aurora Wallet 的建议：新人代付先定在前 5 笔；预算按"每个 D30 留存用户的成本"编（7702 主路径用 v0.7 的数字，高 gas 时按 P90 情景留余量），给单个用户设 gas 上限；省下的钱优先投到提升首周留存的产品改动上。

预计效果：预算和真实获客结果挂钩；gas 上限可以挡住吃掉大部分成本的少数重 gas 操作。

需要注意：情景成本不含 paymaster 服务商加价和链下费用；成本和留存用同一批（可观察 D30 的）队列账户；链上实付成本里 bundler 垫付记为零，会低估；token_paid 判定集中依赖两个收款地址，判错会影响付费结构。

## 7. Q5 代付与留存（观察性）

先看结果：没有稳健证据说明"首笔被代付"会让用户留得更久。首笔被代付的账户 30 天回访率高 {q5_naive_all_estimate!p:+.1f}pp（朴素差），但在同一 factory 内控制混杂后，估计从 {q5_matched_estimate!p:+.1f}pp（精确匹配）到 {q5_regression_estimate!p:+.1f}pp（固定效应回归）不等，方向都不一致。

依据（`src/analysis/causal.py`、`sql/10`）：
- 只在代付比例 10%–90%、两组各 ≥ 30 人的 factory 内比较，共 {q5_n_mixed_factories} 个；精确匹配（factory × 队列周 × 首日操作数）找得到对照的代付账户占 {q5_matched_share_treated_supported:.1%}。
- 精确匹配 {q5_matched_estimate!p:+.1f}pp（自助法 95% 区间 {q5_matched_ci_low!p:+.1f} 到 {q5_matched_ci_high!p:+.1f}pp）；同 factory 分层 {q5_stratified_estimate!p:+.1f}pp；固定效应回归 {q5_regression_estimate!p:+.1f}pp（{q5_regression_ci_low!p:+.1f} 到 {q5_regression_ci_high!p:+.1f}pp）。
- 首日操作数发生在代付之后，可能是中介变量（"坏控制"）。不控制它时：匹配 {q5_matched_no_d0_estimate!p:+.1f}pp、回归 {q5_regression_no_d0_estimate!p:+.1f}pp——匹配与回归的分歧在两套规格下都存在。
- 分歧来自异质性：匹配里权重最大的 factory 占 {q5_top_att_weight_factory_weight:.0%}，内部差 {q5_top_att_weight_factory_diff!p:+.1f}pp；回归里权重最大的 factory 占 {q5_top_ols_weight_factory_weight:.0%}，内部差 {q5_top_ols_weight_factory_diff!p:+.1f}pp。即使在代付比例混合的 factory 内部，方向也相反。

![代付与留存：各估计量](../outputs/figures/q5_sponsorship_effect.png)

给 Aurora Wallet 的建议：不要把"代付 → 留存更高"当成已知事实写进预算。做随机 A/B 实验：新用户随机分成"代付前 N 笔"和"不代付"两组，主指标 D30 / r30，护栏指标单用户 gas 成本，按真实留存率做样本量计算，实验期覆盖完整的 D30 观察期。

预计效果：用一次实验的成本，换来"代付值不值"的因果答案；避免按一个可能不存在的效应长期花钱。

需要注意：相关 ≠ 因果：同一 factory 下的不同 App、营销活动、用户意图、未识别的机器人都是未观测的混杂；可比的 factory 很少；扫描到的"代付政策突变"都不能当自然实验（见 `q5_policy_change_scan.csv`）。

## 8. Q6 可靠性

先看结果：失败率差异跟着 EntryPoint 版本 / 接入栈走，而不是"7702 vs 智能账户"。同为 EOA + 7702，v0.8 上的 UserOp 失败率 {failure_rate_eoa_7702_v08_excl_bots:.2%}，v0.7 上 {failure_rate_eoa_7702_v07_excl_bots:.2%}；同在 v0.7 上，新部署智能账户 {failure_rate_smart_new_v07_excl_bots:.2%}、窗口前创建的合约账户 {failure_rate_contract_pre_window_v07_excl_bots:.2%}。

依据：`sql/11`（失败 = UserOperationEvent 的 success = false，执行回滚但 gas 照付）、`sql/12`（回滚原因解码）。全部 UserOp 成功率 {userop_success_rate:.1%}；不用 paymaster 的 UserOp 失败率 {failure_rate_no_paymaster:.1%}；执行回滚原因第一名（一个未解码的自定义错误）占 {revert_top_reason_share_in_type:.1%}。

![按账户类别 × EntryPoint 版本的失败率](../outputs/figures/q6_failure_rates.png)

![回滚原因](../outputs/figures/q6_revert_reasons.png)

给 Aurora Wallet 的建议：上线 v0.8 的 7702 路径前单独压测并做模拟执行；先按合约追查占比最高的自定义错误；失败率告警按"账户类别 × EntryPoint 版本"分别设基线。

预计效果：用户看到的"交易失败"更少，而且失败的 UserOp 也要付 gas，失败少了代付预算也省。

需要注意：验证阶段就被拒的 UserOp 不上链，这里看不到；版本按当天用过的最高版本归类；自定义错误只显示选择器，不猜名字。

## 9. Q7 Bundler 市场

先看结果：按地址看 bundler 很分散（HHI {q7_hhi_bundler_address:,.0f}），但 {q7_top_cluster_seq_fleet_n_addresses} 个顺序编号的 `0x4337…` 地址合计打包了 {q7_top_cluster_seq_fleet_share:.1%} 的 UserOp，很可能是同一运营方；把它们算作一家后 HHI {q7_hhi_bundler_seq_fleet:,.0f}。全部 bundler 链上合计 {q7_profit_eth_total:+,.1f} ETH（约 {q7_profit_usd_total!m:,.0f} 美元的亏损，含失败交易），但亏损来自 bundler 垫付 gas 的打包；每笔都向用户收了 gas 的打包是盈利的（{q7_profit_paid_eth_total:+,.1f} ETH）。

依据（`sql/13`、`src/analysis/report_ops.py`）：
- 共 {q7_n_bundlers} 个地址打包过 UserOp；前十个地址份额 {q7_top10_address_share:.1%}。整个 `0x4337` 前缀有 {q7_top_cluster_n_addresses} 个地址、{q7_top_cluster_share:.1%} 的份额，最常合作的 paymaster 有 {q7_top_cluster_n_distinct_top_paymaster} 种，合并后的 HHI {q7_hhi_bundler_cluster:,.0f} 只能当上限。顺序编号子簇里 {q7_top_cluster_seq_fleet_paymaster_agreement:.1%} 的地址最常合作同一个 paymaster，但那是很多 bundler 都会打包的公开 Pimlico paymaster，只算弱佐证。
- 利润 = 收到的 actualGasCost − 链上交易手续费。按打包类型拆：每笔都付了 gas 的打包 {q7_profit_paid_eth_total:+,.1f} ETH，全部由 bundler 垫付的打包 {q7_profit_zero_fee_eth_total:+,.1f} ETH，混合打包 {q7_profit_mixed_eth_total:+,.1f} ETH，失败交易 {q7_loss_failed_eth_total:+,.2f} ETH（{q7_n_failed_txs:,} 笔）。链上利润为正的地址只占 {q7_share_bundlers_profitable:.1%}。
- {q7_share_bundlers_single_paymaster:.1%} 的 bundler 地址几乎只打包同一个 paymaster（或无 paymaster）的 UserOp，提示 bundler 和 paymaster 可能是同一家的服务。

![bundler 市场](../outputs/figures/q7_bundler_market.png)

给 Aurora Wallet 的建议：链上数据只能说明：向用户收 gas 的打包是盈利的，整体亏损来自 bundler 垫付 gas 的打包（很可能在链下获得补偿），所以光靠链上数据判断不了自建 bundler 划不划算——需要先问清第三方 bundler 的链下结算方式再算账；接入第三方 bundler 时至少接两家做故障切换，因为流量很可能集中在一个运营方手里。

预计效果：单一 bundler 故障时用户交易不中断；不在只看链上账面的前提下仓促投入自建资源。

需要注意：`0x4337`（ERC 编号）、`0x0000`（前导零）是常见靓号前缀，顺序编号只是"同一运营方"的强提示，不是证明；链上利润不含链下收入（API 订阅、paymaster 加价）；如果 bundler 和 paymaster 是同一家，链上盈亏只是左口袋到右口袋。

## 10. 数据血缘与可复现性

```
AWS Public Blockchain Data  s3://aws-public-blockchain/v1.0/eth/（匿名读取）
  │ src/extract/extract_onchain.py、extract_contracts.py        → data/raw/（不提交，几 GB）
  ▼
data/warehouse.duckdb（不提交）  src/warehouse/build_warehouse.py：ABI 解码、EntryPoint 白名单、付费方式分类、完整性检查
  │ export_processed.py、src/analysis/build_extra_processed.py
  ▼
data/processed/*.parquet（提交 git，每个文件 < 50MB）
  │ python -m src.analysis.run_analysis --from-processed：sql/01–14 → outputs/tables、outputs/figures、key_numbers.csv
  ▼
notebooks/01–04（执行后提交）→ src/report/render_docs.py → 本报告、README
```

- `python run_all.py`（= `--from-processed`）只读 `data/processed/`，重跑全部表、图、notebook 和本报告，{RUNTIME_FROM_PROCESSED}；`python run_all.py --full` 先从 AWS 重新抽取（{RUNTIME_EXTRACT}）并重建仓库（{RUNTIME_WAREHOUSE}）。
- 可复现：同一份 processed 数据重跑，表逐字节相同；图在同一台机器上逐字节相同，换机器时会因字体渲染有像素级差别。`tests/test_deliverables.py` 在一个没有原始数据、没有仓库文件的干净副本里重跑并比对（表逐字节，图检查尺寸）。
- 可追溯：本报告的每个数字都来自 `outputs/tables/key_numbers.csv`，每行记着来源表、行条件和列名（`tests/test_key_numbers.py` 逐条核对）；测试会拦下模板里任何手打的数字。
- 防伪造：只保留白名单 EntryPoint 发出的事件；仓库构建时检查窗口内每一天都在、相邻两天区块号首尾相接。

## 11. 局限

- **地址 ≠ 用户**：一个人可以有多个地址；机器人规则只能抓有明显模式的批量行为。
- **7702 口径**：依赖合约创建表的覆盖范围和"首笔在 type-4 交易里"这一间接证据（没有抽取 authorization_list）；existing_unverified 里还有 {sens7702_n_existing_unverified_widened:,} 个账户无法判定，7702 规模可能仍被低估；不经过 ERC-4337 的 7702 活动看不到。
- **factory ≠ App**：账户实现被很多 App 共用；bundler 和大部分 paymaster 没有公开标签，标为 unlabeled。
- **相关 ≠ 因果**：代付与留存、账户类型与留存都是观察性比较；因果效应要靠随机实验。
- **链上口径**：成本、bundler 利润不含链下费用和收入；bundler 和 paymaster 可能是同一家；bundler_sponsored 是"gas 由 bundler 垫付"，账户可能在执行中另外付费（原生 ETH 转账看不到）。
- **窗口**：只有 {START_DATE} 至 {END_DATE}，晚开户的队列看不到完整的 D30 及以后（右删失）；结论是这一段时间的市场状态。

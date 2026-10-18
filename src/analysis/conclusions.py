"""把 key_numbers.csv 里的数字拼成"发现 → 证据 → 对 Aurora Wallet 的建议 → 局限"的结论表（notebook 和报告共用）。

解决什么问题：
    结论里的每个数字都必须能追溯到 outputs/tables。这里不手写任何数字——全部从 key_numbers.csv 读出来再格式化，
    数据一变，结论文字里的数字跟着变；如果某个数字不存在，直接报错（KeyError），而不是悄悄写错。
"""
import pandas as pd

from config import KEY_NUMBERS_PATH

COLUMNS = ["问题", "发现", "证据", "对 Aurora Wallet 的建议", "局限"]


def load_key_numbers(path=KEY_NUMBERS_PATH) -> dict:
    k = pd.read_csv(path, encoding="utf-8")
    return dict(zip(k["metric"], k["value"].astype(float)))


def key_table(metrics, path=KEY_NUMBERS_PATH) -> pd.DataFrame:
    """notebook 里展示"证据"用：按给定顺序列出若干关键数字及其来源。"""
    k = pd.read_csv(path, encoding="utf-8").set_index("metric")
    return k.loc[list(metrics), ["value", "unit", "source_file", "note"]]


def _fmt(k):
    p = lambda m, d=1: f"{100 * k[m]:.{d}f}%"                     # noqa: E731  比例 → 百分数
    pp = lambda m: f"{100 * k[m]:+.1f}pp"                          # noqa: E731  比例差 → 百分点
    n = lambda m: f"{k[m]:,.0f}"                                   # noqa: E731  计数
    usd = lambda m: f"{k[m]:,.2f} 美元"                            # noqa: E731
    x = lambda m: f"{k[m]:.1f}"                                    # noqa: E731
    return p, pp, n, usd, x


def conclusions(path=KEY_NUMBERS_PATH) -> pd.DataFrame:
    k = load_key_numbers(path)
    p, pp, n, usd, x = _fmt(k)
    rows = [
        ("Q8 机器人与刷量",
         f"窗口内新部署的智能账户有 {p('bots_smart_new_share')} 是疑似机器人；EOA + 7702 账户只有 {p('bots_7702_share')}。",
         f"{n('bots_burst_clusters_n')} 个突发开户簇；规则里没有写任何地址，却把已知批量开户的 factory 在 6/3–6/5 的账户标记了 "
         f"{p('validation_known_factory_flagged_share')}（它占这几天新部署的 {p('validation_known_factory_share_of_deployments')}，"
         f"部署后再活跃的只有 {p('validation_known_factory_share_active_after_deploy')}）。",
         "所有拉新、留存、份额看板默认用剔除机器人口径；对“同一账户实现 × 同一 paymaster × 同一天”的开户突增做告警，"
         "激励活动按这条规则做事前反作弊。",
         "两类账户的机器人占比不能直接比：7702 账户看不到委托的实现合约，只能全部放进同一组比较“倍数”，平时基数大、"
         f"更难触发——规模、低回访、可观察都满足却只因倍数不够没被标记的 7702 簇有 {n('bots_missed_low_return_eoa_7702_n_clusters')} 个"
         f"（{n('bots_missed_low_return_eoa_7702_n_accounts')} 个账户），智能账户为 {n('bots_missed_low_return_smart_new_n_clusters')} 个。"
         "分散、慢速开户的机器人也会漏掉；阈值敏感性见 q8_threshold_sensitivity.csv。"),
        ("Q1 市场规模与 7702",
         f"7702 是新用户的主体：7 月起剔除机器人后的 EOA + 7702 新账户是新部署智能账户的 {x('ratio_7702_to_smart_new_from_jul')} 倍，"
         f"2026-11 日活中 7702 账户占 {p('dau_7702_share_excl_bots_2026_11')}；剔除机器人后日活从 2026-06 的 "
         f"{n('dau_mean_excl_bots_2026_06')} 涨到 2026-11 的 {n('dau_mean_excl_bots_2026_11')}。",
         f"7702 账户的 UserOp 大多数跑在 v0.7 EntryPoint 上（2026-11：{p('ep_7702_userops_on_v07_2026_11')}，"
         f"v0.8 上 {p('ep_7702_userops_on_v08_2026_11')}）；v0.7 的 UserOp 中 {p('ep_v07_userops_from_7702_2026_11')} 来自 7702 账户、"
         f"{p('ep_v07_userops_from_smart_new_2026_11')} 来自新部署智能账户（同期 v0.7 的总份额从 {p('ep_share_v07_2026_06')} 升到 "
         f"{p('ep_share_v07_2026_11')}）。只认 v0.8+ 的旧规则会把这个比例算成 "
         f"{x('sens7702_ratio_7702_to_smart_new_from_jul_v08_only')} 倍、日活占比算成 {p('sens7702_dau_7702_share_2026_11_v08_only')}。",
         "新用户默认走 7702（不用部署合约；按中位数 gas 价格，第一笔平均 "
         f"{usd('cost_per_new_user_n1_eoa_7702')}，新部署智能账户 {usd('cost_per_new_user_n1_smart_new')}）；"
         "7702 路径要同时支持 v0.7 和 v0.8 EntryPoint，因为 7702 流量大多在 v0.7 上。",
         "放宽后的 7702 规则里，“首笔 UserOp 在 type-4 交易里”是强间接证据：没有抽取 type-4 交易的 authorization_list，"
         f"同一笔交易里可能只有部分 sender 被授权；仍有 {n('sens7702_n_existing_unverified_widened')} 个 sender 无法判定。"
         f"合约表漏检率 {p('contract_table_miss_rate', 2)}；type-4 交易数是 7702 新账户的 {x('ratio_type4_to_new_7702')} 倍，"
         "不经过 UserOp 的 7702 活动这里看不到。两套规则下的指标见 q1_7702_rule_sensitivity.csv。"),
        ("Q2 账户实现集中度",
         f"新账户按账户实现（factory）的 HHI：原始 {n('hhi_new_accounts_raw')}，剔除机器人后 {n('hhi_new_accounts_excl_bots')}。",
         f"第一名的份额从 {p('top_factory_share_new_accounts_raw')}（被机器人抬上来的实现）变为 "
         f"{p('top_factory_share_new_accounts_excl_bots')}。",
         "选账户实现时看剔除机器人后的份额与留存，不看原始份额；市场没有一家独大，可按功能和审计情况选，不必追随“第一名”。",
         "factory 是账户实现，不等于某个 App 或厂商：同一个 factory 可能被很多 App 使用，一个 App 也可能换 factory。"),
        ("Q3 留存",
         f"同口径（同在 v0.7 EntryPoint 上、剔除机器人）比较：7702 账户 D1 / D7 / D30 = {p('retention_d1_eoa_7702_v07_excl_bots')} / "
         f"{p('retention_d7_eoa_7702_v07_excl_bots')} / {p('retention_d30_eoa_7702_v07_excl_bots')}，新部署智能账户 = "
         f"{p('retention_d1_smart_new_v07_excl_bots')} / {p('retention_d7_smart_new_v07_excl_bots')} / "
         f"{p('retention_d30_smart_new_v07_excl_bots')}——7702 账户的留存更高（这是相关，不说明账户类型本身带来留存）。",
         f"版本本身也有差别：7702 在 v0.8 上 D30 {p('retention_d30_eoa_7702_v08_excl_bots')}，智能账户在 v0.6 上 "
         f"{p('retention_d30_smart_new_v06_excl_bots')}；所以不分版本的总数（智能账户 D30 {p('retention_d30_smart_new_excl_bots')}、"
         f"7702 {p('retention_d30_eoa_7702_excl_bots')}）不能直接比。30 天内回访过（r30）在 v0.7 上：7702 "
         f"{p('retention_r30_eoa_7702_v07_excl_bots')}，智能账户 {p('retention_r30_smart_new_v07_excl_bots')}。"
         f"不剔除机器人时智能账户 D1 只有 {p('retention_d1_smart_new_raw')}，机器人会把留存压低一截。",
         "把“首周内回访”作为新用户北极星指标，重点优化第一次使用后的 7 天（提醒、第二个任务、余额引导）；"
         "评估 7702 与智能账户路径时，按同一 EntryPoint 版本比较。",
         "点留存很严格（必须恰好第 N 天活跃）；队列越晚可观察天数越少（右删失已处理）；一个人可能有多个地址；"
         "版本按首笔 UserOp 的 EntryPoint 归类；7702 队列从 2026-07 开始（6 月是缓冲月）；同版本下的差异仍可能来自 App 和用户构成，"
         "不是“账户类型导致”。"),
        ("Q4 代付的单位经济",
         f"代付前 5 笔、按中位数 gas 价格：每个 D30 留存用户约 {usd('cost_per_retained_d30_n5_smart_new')}（智能账户）/ "
         f"{usd('cost_per_retained_d30_n5_eoa_7702')}（7702）；按链上实付成本算则是 "
         f"{usd('cost_per_retained_d30_n5_smart_new_observed')} / {usd('cost_per_retained_d30_n5_eoa_7702_observed')}。"
         f"按 r30 口径约 {usd('cost_per_retained_r30_n5_smart_new')} / {usd('cost_per_retained_r30_n5_eoa_7702')}。"
         f"同在 v0.7 上比较：7702 {usd('cost_per_retained_d30_n5_eoa_7702_v07')}、智能账户 "
         f"{usd('cost_per_retained_d30_n5_smart_new_v07')}（7702 在 v0.8 上 {usd('cost_per_retained_d30_n5_eoa_7702_v08')}）。",
         f"情景与实付的差距来自少数“重 gas”账户：智能账户前 5 笔的实付单价，按总额算是每 10 亿 gas "
         f"{usd('q4_usd_per_gigagas_aggregate_smart_new')}，账户中位数只有 {usd('q4_usd_per_gigagas_median_account_smart_new')}，"
         f"情景价 {usd('q4_usd_per_gigagas_scenario_median_smart_new')}；成本最高的 1% 账户占总成本 "
         f"{p('q4_top1pct_accounts_cost_share_smart_new', 0)}。低 / 高 gas 情景为 "
         f"{usd('cost_per_retained_d30_n5_smart_new_low_gas_p10')} – {usd('cost_per_retained_d30_n5_smart_new_high_gas_p90')}。"
         f"全窗口 UserOp 中 paymaster 代付 {p('payment_share_sponsored')}、token_paid {p('payment_share_token_paid')}、"
         f"bundler_sponsored（actualGasCost = 0，gas 由 bundler 垫付）{p('payment_share_bundler_sponsored')}。",
         f"gas 本身不贵，贵的是“留不住”：代付前 20 笔每个新用户也只要 {usd('cost_per_new_user_n20_smart_new')}"
         f"（前 1 笔 {usd('cost_per_new_user_n1_smart_new')}），N 不是主要成本杠杆；预算优先花在提升首周留存上，"
         "并给单个用户的代付设 gas 上限，防止少数重 gas 操作吃掉预算。",
         "开头的总数混了不同 EntryPoint 版本（两类账户的版本构成不同），比较 7702 与智能账户请用同版本数字；成本和留存率用同一批人（可观察 D30 的队列账户）；不含 paymaster 服务商加价和链下费用；"
         f"token_paid 判定中有 {p('token_paid_top2_receivers_share_of_all_ops')} 的 UserOp 依赖两个收款地址。"),
        ("Q5 代付与留存（观察性）",
         f"首笔被代付的账户 30 天回访率高 {pp('q5_naive_all_estimate')}（朴素差）；但在同一 factory 内控制混杂后，"
         f"估计从 {pp('q5_matched_estimate')}（精确匹配）到 {pp('q5_regression_estimate')}（固定效应回归）不等。",
         f"差异来自异质性：匹配里权重最大的 factory 内部差为 {pp('q5_top_att_weight_factory_diff')}，回归里权重最大的为 "
         f"{pp('q5_top_ols_weight_factory_diff')}；精确匹配自助法 95% 区间 {pp('q5_matched_ci_low')} 到 {pp('q5_matched_ci_high')}。"
         f"不控制首日操作数（它在代付之后发生，可能是中介变量）时：匹配 {pp('q5_matched_no_d0_estimate')}，"
         f"回归 {pp('q5_regression_no_d0_estimate')}——匹配与回归的分歧在两套规格下都存在，所以仍然没有稳健的证据。",
         "不要把“代付 → 留存”当成已知事实写进预算；如果要代付，用随机对照实验（随机一半新用户代付前 N 笔）测真实效应。",
         f"相关 ≠ 因果：只有 {n('q5_n_mixed_factories')} 个混合代付的 factory 可比；App 本身、活动、用户意图、"
         "未识别的机器人都是未观测的混杂。"),
        ("Q6 可靠性",
         f"同为 EOA + 7702，v0.8 EntryPoint 上的 UserOp 失败率 {p('failure_rate_eoa_7702_v08_excl_bots')}，"
         f"v0.7 上只有 {p('failure_rate_eoa_7702_v07_excl_bots')}；同在 v0.7 上，新部署智能账户 "
         f"{p('failure_rate_smart_new_v07_excl_bots')}、窗口前的合约账户 {p('failure_rate_contract_pre_window_v07_excl_bots')}。",
         f"全部 UserOp 成功率 {p('userop_success_rate')}；不用 paymaster 的 UserOp 失败率 {p('failure_rate_no_paymaster')}；"
         f"执行回滚原因第一名（一个未解码的自定义错误）占 {p('revert_top_reason_share_in_type')}。",
         "失败率差异主要在 EntryPoint 版本 / 接入栈上，而不是“7702 vs 智能账户”：上线 v0.8 的 7702 路径前单独压测并做模拟执行；"
         "先按合约追查占比最高的自定义错误；失败率告警按“账户类别 × EntryPoint 版本”分别设基线。",
         "success = false 只是执行回滚；验证阶段就被拒的 UserOp 不上链，这里看不到；版本按“当天用过的最高版本”归类；"
         "自定义错误不猜名字。"),
        ("Q7 Bundler 市场",
         f"按地址看 bundler 很分散（HHI {n('q7_hhi_bundler_address')}）；但 {n('q7_top_cluster_seq_fleet_n_addresses')} 个"
         f"顺序编号的 0x4337… 地址合计打包了 {p('q7_top_cluster_seq_fleet_share')} 的 UserOp，很可能是同一运营方，"
         f"把它们算作一家后 HHI {n('q7_hhi_bundler_seq_fleet')}。",
         f"佐证主要是顺序编号本身；这批地址中 {p('q7_top_cluster_seq_fleet_paymaster_agreement')} 最常合作的是同一个 paymaster，"
         "但它（0x7777…）是很多 bundler 都会打包的公开 Pimlico singleton paymaster，只是弱佐证；"
         f"而整个 0x4337 前缀（{n('q7_top_cluster_n_addresses')} 个地址）的最常合作 paymaster 有 "
         f"{n('q7_top_cluster_n_distinct_top_paymaster')} 种，全部合并的 HHI {n('q7_hhi_bundler_cluster')} 只能当上限。"
         f"全部 bundler 链上合计 {k['q7_profit_eth_total']:+,.0f} ETH：每笔都付费的打包 {k['q7_profit_paid_eth_total']:+,.1f} ETH，"
         f"全部由 bundler 垫付的打包 {k['q7_profit_zero_fee_eth_total']:+,.1f} ETH。",
         "链上数据只能说明：向用户收 gas 的打包是盈利的，整体亏损来自 bundler 垫付 gas 的打包（很可能在链下获得补偿），所以光靠链上数据判断不了自建 bundler 划不划算；接入第三方 bundler 时至少接两家做故障切换，因为流量很可能集中在一个运营方手里。",
         "0x4337（ERC 编号）、0x0000（前导零）是常见靓号前缀，不同运营方都可能用；顺序编号只是“同一运营方”的强提示，不是证明。"
         "链上利润不含链下收入（API 订阅、paymaster 加价）；bundler 和 paymaster 可能是同一家，此时盈亏只是左口袋到右口袋。"),
    ]
    return pd.DataFrame(rows, columns=COLUMNS)


def section(question_prefix, path=KEY_NUMBERS_PATH) -> pd.DataFrame:
    """取一个问题的结论，竖着展示（notebook 每节末尾用）。"""
    c = conclusions(path)
    row = c[c["问题"].str.startswith(question_prefix)].iloc[0]
    return row.drop("问题").to_frame(row["问题"])

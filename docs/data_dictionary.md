# 数据字典（data/warehouse.duckdb）

> 所有时间都是 **UTC**；所有地址、哈希都是 **小写** 的 `0x` 十六进制字符串；金额单位写在列名里（`_wei` = wei，1 ETH = 10^18 wei）。
> 仓库由 `python src/warehouse/build_warehouse.py` 生成，表结构定义见 `src/warehouse/schema.sql`（基础表）和 `src/warehouse/derived.py`（派生表）。
> 行数见 `outputs/tables/warehouse_row_counts.csv`（每次构建自动更新）。

## 一、基础表（按天增量加载，分区键 `date`）

### userops —— 每个 UserOperation 一行（ERC-4337 的"用户操作"）
来源：白名单 EntryPoint 发出的 `UserOperationEvent` 日志。**主键：`user_op_hash`**

| 列 | 类型 | 含义 |
|---|---|---|
| user_op_hash | VARCHAR | UserOperation 的哈希（唯一标识） |
| sender | VARCHAR | 智能账户地址（"用户"） |
| paymaster | VARCHAR | 为这笔操作付 gas 的 paymaster；`0x000…000` = 没有 paymaster，账户自己付 |
| nonce | VARCHAR | uint256 原值的十进制文本（最大 2^256，任何整数类型都放不下） |
| nonce_key | VARCHAR | nonce 的高 192 位（十六进制）。不同 key 相当于账户的不同"通道" |
| nonce_seq | UBIGINT | nonce 的低 64 位：该 key 下的序号（从 0 开始） |
| success | BOOLEAN | 账户执行 callData 是否成功。`false` = 执行回滚，**但 gas 照样扣** |
| actual_gas_cost_wei | HUGEINT | 实际 gas 费（wei），由账户或 paymaster 支付给 bundler |
| actual_gas_used | HUGEINT | 实际消耗的 gas 数量（含验证、部署、执行）。**注意有离谱值**：gas 价格为 0 时这个数不受约束，真实数据里有远超区块 gas 上限（几千万）的值。分析时超过 `config.MAX_VALID_GAS_USED` 的值视为无效（`data/processed/account_first_ops` 的 `n_invalid_gas` 列记录每个账户前 N 笔里被剔除了几笔）。算平均 gas 时先过滤（例如 `actual_gas_used <= 1e8`）或用中位数；超过 HUGEINT 范围的记为 NULL |
| entry_point | VARCHAR | 发出事件的 EntryPoint 合约 |
| entry_point_version | VARCHAR | `v0.6` / `v0.7` / `v0.8` / `v0.9` |
| tx_hash, log_index, block_number | | 所在的打包交易、日志序号、区块号 |
| block_ts | TIMESTAMP | 区块时间（UTC） |
| date | DATE | 区块日期（UTC） |

### account_deployments —— 每个新部署的智能账户一行
来源：`AccountDeployed` 事件（同一个 UserOp 先部署账户、再执行）。**主键：`user_op_hash`**（每个 sender 也只出现一次）

| 列 | 含义 |
|---|---|
| user_op_hash, sender | 部署账户的那个 UserOp、新账户地址 |
| factory | 部署账户用的 factory 合约 = **账户实现（account implementation）**。注意：Safe、Coinbase Smart Wallet 等 factory 被很多 App 共用，**factory ≠ 某个 App** |
| paymaster | 部署那一笔的 paymaster（0 地址 = 自付） |
| entry_point, entry_point_version | EntryPoint 及版本 |
| tx_hash, log_index, block_number, block_ts, date | 位置与时间 |

### revert_reasons —— UserOp 失败/异常的原因
来源：三种事件，`reason_type` 区分。**主键：`(tx_hash, log_index)`**

| reason_type | 什么时候发出 | revert_reason_hex |
|---|---|---|
| UserOperationRevertReason | 账户执行 callData 回滚（且返回了数据） | 回滚返回的原始 bytes |
| PostOpRevertReason（v0.7+） | paymaster 的 postOp 回滚 | 回滚返回的原始 bytes |
| UserOperationPrefundTooLow（v0.7+） | 实际花费超过预付，操作被回滚、不退款 | NULL（事件没有这个字段） |

其他列：`user_op_hash, sender, nonce`（文本），`revert_selector`（原因的前 4 字节，例如 `0x08c379a0` = `Error(string)`，`0x4e487b71` = `Panic(uint256)`），`entry_point, tx_hash, log_index, block_number, block_ts, date`。

### bundles —— 打包交易（bundler 发出的链上交易）
来源：`aa_txs`（交易回执）+ userops 按 `tx_hash` 汇总。**主键：`tx_hash`**

包含：① 含有白名单 EntryPoint UserOp 的交易；② 发给白名单 EntryPoint 但**失败**的交易（`status = 0`，没有事件，`n_userops = 0`，但手续费照付）。注意 ② 是"任何发给 EntryPoint 的失败交易"，可能包含不是 handleOps 的调用（例如失败的充值/提款），发送方也不一定是真正的 bundler；分析 bundler 时可以只看至少成功打包过一次的地址。
不包含：发给 EntryPoint、成功但没有 UserOp 的交易（充值 / 质押等管理操作）。

| 列 | 类型 | 含义 |
|---|---|---|
| bundler | VARCHAR | 交易的 from（付手续费的 EOA） |
| entry_point | VARCHAR | 交易中 UserOp 所属的 EntryPoint；失败交易取 to 地址；一笔交易里有多个 EntryPoint 的 UserOp 时为 `multiple` |
| to_address | VARCHAR | 交易的 to（通常是 EntryPoint，也可能是转发合约） |
| gas_used | BIGINT | 交易实际消耗的 gas |
| effective_gas_price_wei | BIGINT | 每单位 gas 的实际价格（含 base fee + 小费） |
| tx_fee_wei | HUGEINT | bundler 付出的手续费 = gas_used × effective_gas_price_wei |
| status | INTEGER | 1 成功 / 0 失败 |
| transaction_type | INTEGER | 0 legacy / 2 EIP-1559 / 4 EIP-7702 等 |
| n_userops | INTEGER | 交易里的 UserOp 数 |
| n_entry_points | INTEGER | 交易里的 UserOp 来自几个 EntryPoint（绝大多数为 1；失败交易为 0） |
| userop_gas_paid_wei | HUGEINT | Σ actualGasCost：账户/paymaster 付给 bundler 的钱 |
| bundler_profit_wei | HUGEINT | 链上利润 = userop_gas_paid_wei − tx_fee_wei（口径和局限见 methodology） |
| block_number, block_ts, date | | 位置与时间 |

### token_transfers —— AA 交易里的 ERC-20 转账
来源：`aa_token_transfers`（与 AA 事件同一笔交易里的 `Transfer` 日志，NFT 转账已剔除）。**主键：`(tx_hash, log_index)`**。抽取器先拿到全天的 AA 交易哈希、再扫第二遍日志去匹配（早期版本只在同一个 row group 里匹配，会漏掉大量转账，已全部补抽；`load_log.transfers_complete` 记录每天是否为新版）。

| 列 | 含义 |
|---|---|
| token | 代币合约地址（USDC = `0xa0b8…eb48`，USDT = `0xdac1…1ec7`） |
| from_addr, to_addr | 转出方、转入方 |
| amount_raw | 最小单位数量（HUGEINT，未除以小数位）；超过 HUGEINT 范围的垃圾代币数额为 NULL |
| block_number, block_ts, date | 位置与时间 |

### eth_price_daily —— 每日 ETH 美元价格
来源：Uniswap V3 USDC/WETH 0.05% 池的 Swap 事件。**主键：`date`**

| 列 | 含义 |
|---|---|
| eth_usd | **最终采用的日价格**：默认 = eth_usd_vwap；两种方法相差 > 2% 时 = eth_usd_sqrt_median（见 price_method） |
| eth_usd_vwap | 当日成交量加权平均价（清洗后） |
| price_method | `vwap` 或 `sqrt_median`（加权均价被大额冲击成交拉偏时改用中位数） |
| n_swaps / n_swaps_used | 当日成交笔数 / 清洗后参与计算的笔数 |
| volume_usd | 清洗后的美元成交额 |
| eth_usd_sqrt_median | 用 sqrtPriceX96 独立算出的价格中位数（交叉验证用） |

### tx_type_daily —— 全网每日按交易类型的交易数
**主键：`(date, transaction_type)`**。`transaction_type = 4` 是 EIP-7702 设置代码交易（注意：type-4 交易数 ≠ 7702 采用量，一笔交易可以包含多个授权）。

### day_meta —— 每天抽取的完整性信息
**主键：`date`**。`log_rows / tx_rows`：当天扫描的原始日志/交易行数；`*_min_block / *_max_block`：区块号范围。`n_transfers`：新版抽取器记录的转账条数（旧文件为 NULL）。构建时检查相邻两天 `min_block = 前一天 max_block + 1`。

### load_log —— 加载记录
**主键：`date`**。`raw_signature`（原始文件大小 + 修改时间，变了就重新加载）、`n_userops`、`dropped_unknown_emitter`（被白名单丢弃的非官方合约事件数）、`loaded_at`、`transfers_complete`（这一天的转账是否由新版两遍扫描抽取：有 `transfers_v2_done` 补抽标记或 day_meta 里有 n_transfers）。`data/sample/load_log.csv` 不含 `raw_signature` 和 `loaded_at` 两列（与机器和构建时间有关，每次重建都会变，见 `export_processed.SAMPLE_EXCLUDE_COLUMNS`）。

## 二、派生表（每次构建整体重算）

### entity_labels —— 地址标注
**主键：`(address, role)`**。来源：`config.ENTRYPOINTS` + `src/labels/entity_labels.csv`。

| 列 | 含义 |
|---|---|
| role | `entrypoint` / `factory` / `paymaster` / `bundler` |
| entity | 实体名（factory 写"账户实现"，例如 "Safe（SafeProxyFactory v1.4.1）"） |
| source_url | 官方来源原文件（raw.githubusercontent.com） |
| confidence | `verified`（厂商自己的官方仓库/文档）/ `likely`（可信的第三方 SDK 常量文件） |
| note | 补充说明 |

没有出现在这张表里的地址 = **unlabeled**，图表中显示为 `unlabeled 0x1234…abcd`（`src/labels/build_labels.display_name`）。

### userop_payment —— 每个 UserOp 的付费方式
**主键：`user_op_hash`**。

| 列 | 含义 |
|---|---|
| payment_mode | `self_paid`（无 paymaster，账户通过 EntryPoint 自付）/ `bundler_sponsored`（无 paymaster 且 actualGasCost = 0：账户**未通过 EntryPoint 支付 gas**，打包交易的 gas 由 bundler 垫付；账户仍可能在执行中另外付 ETH 或 ERC-20 给 bundler/收费地址，ERC-20 部分的核查见 `outputs/tables/bundler_sponsored_check.csv`）/ `token_paid`（用户用 ERC-20 付 gas）/ `sponsored`（被 paymaster 代付） |
| match_rule | 判为 token_paid 的依据：`sender_to_paymaster` 或 `sender_to_designated_receiver` |
| fee_token | 付费用的代币 |
| date, paymaster | 冗余列，方便汇总 |

### paymaster_receivers —— 识别出的"paymaster 指定收款地址"
**主键：`(paymaster, receiver)`**。列：`n_senders, n_userops, n_stable_transfers, median_amount_to_gas_ratio, exclusivity`（规则见 methodology）。

### paymaster_types —— 每个 paymaster 的类型
**主键：`paymaster`**。

| 列 | 含义 |
|---|---|
| n_userops | 该 paymaster 付费的 UserOp 数 |
| share_with_sender_to_paymaster_transfer | 同一笔交易里有"账户 → paymaster" ERC-20 转账的 UserOp 占比 |
| share_with_sender_to_designated_receiver | 有"账户 → paymaster 指定收款地址"转账的占比 |
| share_token_paid | 判为 token_paid 的占比（前两者之并） |
| paymaster_type | ≤5% → `sponsored`；≥80% → `token_paid`；其余 → `mixed` |
| confidence | `low`（样本 <100）/ `medium`（依赖"指定收款地址"规则）/ `high` |
| method_note | 文字版的判定依据 |

## 三、data/processed/（提交 git，供 `run_all.py --from-processed`）

| 文件 | 粒度 | 主要列 |
|---|---|---|
| daily_entrypoint.parquet | 日 × EntryPoint 版本 | n_userops, n_success, n_sponsored, n_token_paid, n_self_paid, n_bundler_sponsored, gas_cost_eth, gas_cost_usd, n_senders, n_active_senders |
| daily_paymaster.parquet | 日 × paymaster | 同上（无 n_active_senders） |
| daily_factory.parquet | 日 × factory × 版本 | n_deployments, n_deployments_with_paymaster |
| daily_bundler.parquet | 日 × bundler | n_bundles, n_failed_bundles, n_userops, revenue_eth, fee_eth, profit_eth, profit_usd |
| daily_revert_reasons.parquet | 日 × 原因类型 × EntryPoint × selector | n |
| accounts.parquet | 账户 | deploy_date, factory, deploy_paymaster, first_op_date/ts, first_op_entry_point_version, first_op_paymaster, first_op_payment_mode, first_op_success, n_userops, n_active_days, last_op_date |
| account_daily/month=YYYY-MM.parquet | 账户 × 日（按月拆分） | n_userops, n_success, n_sponsored, n_token_paid, n_self_paid, n_bundler_sponsored, gas_cost_eth, gas_cost_usd, first_ts, last_ts, first_paymaster, entry_point_version |
| eth_price_daily / tx_type_daily / day_meta / entity_labels / paymaster_types / paymaster_receivers .parquet | 与仓库同名表相同 | |

新增的 8 个小表（`python -m src.analysis.build_extra_processed` 从 warehouse 只读导出；用途见 `docs/methodology.md` 第 10 节）：

| 文件 | 粒度 | 主要列 / 用途 |
|---|---|---|
| sender_contracts.parquet | 合约地址（只保留在 UserOp 里出现过的 sender） | address, created_ts, created_block；7702 口径："在合约创建表里"就不是 7702 账户 |
| account_op_gaps.parquet | 账户（操作间隔数 ≥ 5） | n_gaps, mean_gap_s, sd_gap_s, median_gap_s；节拍器规则（间隔变异系数），均值/标准差用整数精确求和 |
| account_first_ops/month=YYYY-MM.parquet | 账户（全部 sender，按首笔 UserOp 月份拆成 7 个文件） | n_ops, cost_usd_n{1,3,5,10,20}（前 N 笔实付成本，纳美元整数求和）, gas_used_n{…}（剔除离谱 gas 值）, n_invalid_gas；first_op_in_type4_tx（首笔 UserOp 所在打包交易是 type-4）、first_op_nonce_zero（首笔 nonce 序号为 0）；单位经济 + 7702 判定 |
| daily_payment_mode.parquet | 日 × EntryPoint 版本 × 付费方式 | n_userops, n_success, n_senders, gas_cost_eth/usd, gas_used_valid, n_gas_valid |
| daily_gas_price.parquet | 日 | n_bundles, bundle_p10/median/p90_gwei（打包交易单价）, userop_median_gwei（UserOp 实付单价中位数）；gas 行情情景 |
| bundler_kind_daily.parquet | 日 × bundler × 打包类型（paid / zero_fee / mixed / failed） | n_bundles, n_userops, revenue_eth, fee_eth, profit_eth, profit_usd；bundler 利润拆分 |
| bundler_paymaster.parquet | bundler × paymaster | n_userops, revenue_eth；bundler 与 paymaster 的"绑定"程度 |
| revert_messages.parquet | 原因类型 × selector × 解码后的原因 | n；Error(string) / Panic 解码，自定义错误只留 selector |

可复现：所有导出都 ORDER BY，gas 费先按整数 wei 求和再换算成 ETH/美元，同一个仓库重复导出的 parquet 逐字节相同（已用 md5 核对）。

`data/sample/<表名>.csv`：**同一天（`config.SAMPLE_DATE`）里按区块顺序的一段完整打包交易**——这些交易的 UserOp、部署、失败原因、转账、付费方式，相关 paymaster 的类型，以及当天的价格/交易类型/day_meta/load_log；每张表 ≤ 1000 行，各表的行能互相 JOIN 上。

## 四、outputs/tables/（构建时自动生成）

| 文件 | 内容 |
|---|---|
| warehouse_row_counts.csv | 各表行数 |
| label_coverage.csv | paymaster / factory / bundler 的标注覆盖率 |
| payment_mode_mix.csv | 各付费方式（及 token_paid 的判别规则）的 UserOp 数和占比 |
| paymaster_type_mix.csv | paymaster 类型 × 置信度：paymaster 个数、UserOp 数 |
| bundler_sponsored_check.csv | bundler_sponsored 的 UserOp 中，同一笔交易里账户转出 ERC-20 / 转给 bundler / 转给疑似收费地址的数量和占比 |

分析结果表（`sql_XX_*.csv`、`qN_*.csv`、`key_numbers.csv`）的列含义和指标定义见 `docs/metrics_dictionary.md`。

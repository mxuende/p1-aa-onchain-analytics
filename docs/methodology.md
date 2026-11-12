# 方法论

> 第 1–9 节是"数据血缘"和"数据处理口径"；第 10–18 节是分析方法（账户分类与 7702 口径、机器人识别、留存、HHI、单位经济、代付的观察性研究、可靠性与 bundler）。
> 文中不写具体数字；数字一律以 `outputs/tables/*.csv` 为准。

## 1. 数据血缘：从 S3 原始数据到仓库

```
AWS Public Blockchain Data  s3://aws-public-blockchain/v1.0/eth/{logs,transactions}/date=YYYY-MM-DD/
   │  src/extract/extract_onchain.py（匿名读取，逐 row group 过滤，只保留需要的行和列）
   ▼
data/raw/                                         （不提交 git，约 1 GB）
   ├─ aa_logs/            ERC-4337 事件（6 种 topic0，任何合约发出的都先保留）+ Uniswap USDC/WETH 池的 Swap
   ├─ aa_token_transfers/ 与 AA 事件同一笔交易里的 ERC-20/721 Transfer（第二遍扫描：先拿到全天 AA 交易哈希再匹配）
   ├─ transfers_v2_done/  转账补抽完成标记（早期版本漏抽，见第 2 节）
   ├─ aa_txs/             含 AA 事件的交易 + 发给 EntryPoint 的所有交易（含失败交易）的回执字段
   ├─ tx_type_daily/      全网每日按交易类型计数
   └─ day_meta/           完整性信息（最后写入：存在 = 这一天抽取完整）
   │  src/warehouse/build_warehouse.py
   │    ├─ load_day.py      按天：解码（src/decode/*）→ 事务内"先删后插"
   │    ├─ derived.py       整体重算：付费方式分类、完整性检查
   │    └─ src/labels/build_labels.py  实体标注
   ▼
data/warehouse.duckdb                             （不提交 git，可随时重建）
   │  src/warehouse/export_processed.py
   ▼
data/processed/*.parquet（提交 git）  data/sample/*.csv（提交 git）
   │  src/analysis/db.py：内存 DuckDB，把 parquet 注册成视图 + 派生 account_flags 表（第 10 节）
   │  python -m src.analysis.run_analysis：sql/01–14 → outputs/tables/sql_XX_*.csv
   │                                       src/analysis/report_*.py → outputs/tables/qN_*.csv、outputs/figures/*.png
   │                                       → outputs/tables/key_numbers.csv（报告、notebook 中所有数字的唯一来源）
   ▼
notebooks/*.ipynb（只展示，逻辑全在 src/analysis）→ 报告
```

每张表、每个字段的含义见 `docs/data_dictionary.md`。

## 2. 增量构建与完整性

- **完成标记**：抽取器对每一天最后写 `day_meta/date=…parquet`，而且每个文件都是"先写临时文件再改名"的原子写入。构建脚本只处理 `day_meta` 存在的日期，所以抽取进行中也可以安全地构建。
- **幂等**：每天的数据在一个事务里"先删除这一天、再插入"，出错整天回滚；同一天跑多少次结果都一样。
- **增量**：`load_log` 记录每天原始文件的"指纹"（文件大小 + 修改时间）。再次运行时只加载新日期或指纹变了的日期；`--full` 强制全部重建。派生表（标注、付费方式）每次整体重算（几秒钟）。
- **完整性检查**（`derived.check_completeness`），三项任何一项不满足 → 构建报错（`CompletenessError`），而且在导出 `data/processed`、`data/sample` **之前**报错，避免产出不完整的汇总表；抽取进行中想先看数据时显式加 `--allow-gaps`（只警告）：
  1. 分析窗口 `config.START_DATE – END_DATE` 内每一天都已加载（包括窗口两端）；
  2. 相邻两天，后一天的最小区块号等于前一天的最大区块号 + 1（交易和日志分别检查）；
  3. 每天的转账都由新版抽取器抽取（`load_log.transfers_complete`）。**教训**：AWS 数据集里每个 row group 都覆盖全天的区块范围、行是打乱的，同一笔交易的日志散落在不同 row group。早期抽取器只在同一个 row group 里匹配"AA 交易的转账"，会漏掉大量转账（同一笔交易的转账多半不在同一个 row group），导致 ERC-20 paymaster 被误判成 mixed。旧数据已全部补抽，所以漏掉的具体比例没有保留，这里不给数字。现在先拿到全天 AA 交易哈希、再扫第二遍日志；旧数据用 `extract_onchain.py --transfers-only` 补抽，完成后写 `transfers_v2_done` 标记。
- **内存上限**：DuckDB 默认会用到机器内存的大部分，全量构建时可能被系统杀掉，所以 `config.DUCKDB_MEMORY_LIMIT` 设了上限（默认 4GB，超出部分写到磁盘临时目录）。内存小的电脑用环境变量 `AA_DUCKDB_MEMORY_LIMIT` 改，例如 `AA_DUCKDB_MEMORY_LIMIT=2GB`；仓库构建、`build_extra_processed` 和分析（`src/analysis/db.py`）都读这个值。
- **主键检查**：DuckDB 中没有声明主键约束（分析型数据库在"先删后插"时约束检查会误报），改为构建结束时检查所有表的主键唯一，重复就报错；`tests/test_warehouse.py` 也做同样的检查。

## 3. ABI 解码（`src/decode/abi.py`、`src/decode/events.py`）

不依赖 web3 等库，按 ABI 规则手写：
- data 按 32 字节（64 个十六进制字符）切成"字"；无符号数直接 `int(word, 16)`（Python 整数无上限）；
- 有符号数（Swap 的 amount0/amount1/tick）用**二进制补码**：值 ≥ 2^255 时减去 2^256；
- address 取一个字的最后 20 字节；bool 为 0/1；
- `bytes`（失败原因）是动态类型：头部是偏移量 → 偏移处是长度 → 之后是内容；
- `indexed` 参数在 topics 里（topics[0] 是事件签名），其余在 data 里。例如 AccountDeployed 的 factory、paymaster **不是** indexed，在 data 里。
- **topic0 核对**：topic0 = keccak256(事件签名)，例如 `UserOperationEvent(bytes32,address,address,uint256,bool,uint256,uint256)`。8 个常量（`config.TOPIC0`）都用纯 Python 实现的 keccak256 离线逐个算过，与抽取器中的值一致。
- **ERC-721 区分**：NFT 的 Transfer 与 ERC-20 签名相同，但 tokenId 也是 indexed（4 个 topics、data 为空），按"3 个 topics + data 恰好 1 个字"只保留 ERC-20。
- **大数存储**：wei 金额用 HUGEINT（128 位）；nonce 高 192 位是 key，数值可达 2^256，存为十进制文本，并拆出 `nonce_key`、`nonce_seq`。
- 测试：`tests/test_abi.py` 用手工 ABI 编码的日志（含 success=false、超过 int64 的 gas 费、负数补码、动态 bytes、NFT 转账）验证每个字段。

## 4. EntryPoint 白名单（防伪造事件）

任何合约都能发出同名同签名的事件；数据中确实有非官方合约（如 `0x7529abff…`）发出 `UserOperationEvent`。因此只保留以下 4 个地址发出的 ERC-4337 事件（`config.ENTRYPOINTS`），其余计入 `load_log.dropped_unknown_emitter`：

| 版本 | 地址 | 核实来源（raw.githubusercontent.com） |
|---|---|---|
| v0.6 | 0x5ff137d4b0fdcd49dca30c7cf57e578a026d2789 | eth-infinitism/account-abstraction `releases/v0.6/deployments/mainnet/EntryPoint.json` |
| v0.7 | 0x0000000071727de22e5e9d8baf0edac6f37da032 | eth-infinitism/bundler `releases/v0.7/packages/bundler/localconfig/bundler.config.json` |
| v0.8 | 0x4337084d9e255ff0702461cf8895ce9e3b5ff108 | eth-infinitism/account-abstraction `releases/v0.8/deployments/ethereum/EntryPoint.json`（README 也写明 "EntryPoint v0.8 is always deployed at address …"） |
| v0.9 | 0x433709009b8330fda32311df1c2afa402ed8d009 | 在 eth-infinitism 仓库可通过 raw 访问的文件中**没有找到**（Release 页面在本环境不可访问）；用 wevm/viem `src/account-abstraction/constants/address.ts`（`entryPoint09Address`）核实，置信度记为 likely |

白名单效果由 `tests/test_abi.py::test_only_known_entrypoints` 和 `tests/test_warehouse.py` 验证。

## 5. ETH 美元价格（`src/decode/price.py`）

- 来源：Uniswap V3 USDC/WETH 0.05% 池（`0x88e6…5640`），token0 = USDC（6 位小数），token1 = WETH（18 位小数）。
- 单笔价格 = |amount0| / 10^6 ÷ (|amount1| / 10^18)。amount 是"池子视角"的有符号净变动，取绝对值。
- 清洗：① 剔除成交额 < 10 美元的粉尘成交（整数取整误差大）；② 剔除偏离当日中位价 > 20% 的异常成交。
- 日价格默认 = 清洗后的**成交量加权平均价**（总美元成交额 ÷ 总 ETH 成交量）。
- 交叉验证：池子价格 P = (sqrtPriceX96 / 2^96)^2（1 个最小单位 USDC 值多少 wei），ETH 美元价 = 10^12 / P。如果币种顺序或小数位搞反，两种方法会差几个数量级。正常日子两者几乎重合。
- **回退规则**：单笔超大额成交自身的价格冲击（例如几百万美元的"买入再卖出"来回成交，成交均价明显偏离池子价格、又没到 20% 的异常值阈值）会把加权均价拉偏，而 sqrtPriceX96 中位数不加权、不受单笔大单影响。两者相差 > 2%（`config.PRICE_MAX_VWAP_SQRT_DIFF`）时，当天改用中位数，`price_method = 'sqrt_median'`；加权均价仍保留在 `eth_usd_vwap`。测试：`tests/test_price.py::test_price_falls_back_to_sqrt_median_when_vwap_skewed`；真实数据要求最终价格与中位数差异 ≤ 2%、加权均价与中位数差异的中位数 < 1%（`tests/test_warehouse.py::test_real_warehouse_sanity`）。

## 6. 打包交易与 bundler 利润

- 一笔交易 = 一个 bundle，按 `tx_hash` 分组。极少数交易里有多个 EntryPoint 的 UserOp（例如某个 UserOp 的执行过程中又调用了另一个 EntryPoint），这类 bundle 的 `entry_point` 记为 `multiple`，`n_entry_points` 记录个数；按 EntryPoint 版本分析 bundle 时要单独处理它们。
- **链上利润** = Σ 该交易中 UserOp 的 actualGasCost − 交易手续费（gas_used × effective_gas_price）。
- 失败的打包交易（发给 EntryPoint、status=0）也计入，n_userops = 0，利润 = −手续费。注意这里是"任何发给 EntryPoint 的失败交易"，可能包含不是 handleOps 的调用（例如失败的充值/提款），发送方也不一定是 bundler；分析 bundler 时可以只看至少成功打包过一次的地址。
- 链上"利润"整体为负，主要来自 `bundler_sponsored` 的 bundle：这些 UserOp 的 actualGasCost = 0（未通过 EntryPoint 支付 gas），bundler 在 EntryPoint 层面收入为 0、手续费照付。账户可能在执行过程中另外付给 bundler 或收费地址 ETH/ERC-20（ETH 转账在日志里看不到；ERC-20 部分见 `outputs/tables/bundler_sponsored_check.csv`），也可能是钱包/服务商在链下补贴。分析 bundler 利润时应区分这类 bundle。
- 局限：① actualGasCost 付给 handleOps 指定的 beneficiary，通常就是 bundler 自己，但不一定；② 如果同一家公司既做 bundler 又做 paymaster，链上"利润"只是左口袋到右口袋，不代表真实经济账；③ 不含链下收入（API 订阅费、paymaster 加价）。

## 7. paymaster ≠ 代付：付费方式分类（`src/warehouse/derived.py`）

有的 paymaster 是 ERC-20 paymaster（用户用 USDC 等代币付 gas），不是平台补贴。判别方法：
1. **直接规则**：同一笔交易里有"账户（sender）→ paymaster"的 ERC-20 转账 → `token_paid`。
2. **指定收款地址规则**：有些 paymaster（如 Pimlico 的 singleton paymaster 支持指定收款地址）把代币收进另一个金库地址。某地址被认定为 paymaster P 的收款地址，需同时满足：
   a) 收到 ≥ 20 个不同账户的转账；
   b) 独占度 ≥ 90%：这些转账几乎都来自 P 付费的 UserOp（交易所充值地址、DEX 路由会收到各种 paymaster 和自付账户的转账，被排除）；
   c) **金额是"gas 费大小"**：USDC/USDT 转账金额 ÷ 这笔 UserOp 的 gas 费（美元）的中位数在 0.5–20 倍之间。ERC-20 paymaster 按 gas 费加价收费，倍数接近 1；商户/应用的收款是任意金额，倍数通常是几十到几万倍。没有条件 c 时，"被代付的应用里用户付钱给商户"会被误判成 token_paid（`tests/test_warehouse.py::test_designated_receiver_rule` 专门测这种情况）。
3. 其余有 paymaster 的 UserOp → `sponsored`；没有 paymaster 的分两种：`actualGasCost = 0`（账户把 gas 价格设成 0，**未通过 EntryPoint 支付 gas**，打包交易的 gas 由 bundler 垫付）→ `bundler_sponsored`；其余 → `self_paid`。`bundler_sponsored` 不等于"免费"：账户可能在执行过程中另外付给 bundler/收费地址 ETH 或 ERC-20（见下方局限）。它的占比见 `outputs/tables/payment_mode_mix.csv`；并入 self_paid 会严重高估"账户自付"。
4. 按 paymaster 汇总：代币付费占比 ≤ 5% → sponsored，≥ 80% → token_paid，其余 → mixed；样本 < 100 置信度 low，依赖规则 2 的 medium，其余 high。

局限：① 只看同一笔交易内的转账（先充值、后扣费的模式识别不了）；② 只用 USDC/USDT 判断金额大小；③ 转账数据必须完整——早期抽取器会漏掉大量转账（见第 2 节），补抽后构建会检查每天的 `transfers_complete`；④ `bundler_sponsored` 的账户可能在执行过程中付钱给 bundler 或收费地址：原生 ETH 转账不产生日志、本数据看不到；ERC-20 部分按"同一笔交易里账户 → bundler（交易发送方）"和"账户 → 疑似收费地址"统计。疑似收费地址的判定与代码（`derived.py` 的 `collectors`）一致，三条同时满足：a) 收到 ≥ 20 个不同 bundler_sponsored 账户的转账（任意 ERC-20）；b) 其中稳定币转账 ≥ 20 笔（USDC/USDT）；c) 稳定币金额 ÷ 这笔 UserOp 分摊的交易手续费（美元）的中位数在 0.5–20 倍之间（手续费大小）。注意 a) 数的是任意代币的不同账户、b) 数的是稳定币笔数，所以"≥ 20 个不同账户转过稳定币"并不是必要条件，这条规则偏宽松；它只用于这张核查表：结果见 `outputs/tables/bundler_sponsored_check.csv`，没有据此改判付费方式。

## 8. 实体标注（`src/labels/`）

- 只标注能在**官方来源**找到的地址：厂商自己在 GitHub 上的官方仓库/文档（`verified`），或可信 SDK 的常量文件（`likely`）。来源一律是 raw.githubusercontent.com 上的原始文件，`source_url` 记录在每一行。
- `python src/labels/build_labels.py --verify` 会重新下载所有来源，逐条确认地址字符串确实出现在来源文件里。
- 查不到来源的地址不标注，图表中显示 `unlabeled 0x1234…abcd`。大多数 bundler EOA 没有公开来源，属于正常情况。
- **factory = 账户实现，不等于 App**：Safe、Coinbase Smart Wallet 等 factory 被很多 App 共用，只能说"使用某账户实现的新账户份额"，不能说成"某 App 的份额"。

## 9. 已知局限（数据层面）

- 失败的打包交易只抽取了"发给 EntryPoint"的；通过 bundler 自己的转发合约发出、又失败的交易不在数据中。
- 7702 账户识别需要合约部署表（`v1.0/eth/contracts/`），由 `src/extract/extract_contracts.py` 另行抽取到 `data/raw/sender_contracts/`；分析时把其中"出现过的 sender"压缩成 `data/processed/sender_contracts.parquet`（第 10 节）。
- tx_type_daily 中 type-4 交易数 ≠ EIP-7702 采用量。

---

# 分析方法

> 和前面一样：本文只写口径，不写结果数字；结果一律见 `outputs/tables/*.csv`，汇总在 `outputs/tables/key_numbers.csv`
> （每行带 `source_file` / `source_row` / `source_col`，可以定位到原表的具体单元格，`tests/test_key_numbers.py` 逐行核对）。
> 阈值等常量写在 `config.py`，这里只写常量名。

## 10. 分析数据血缘：从 processed 到每一张图

`run_analysis` 只读 `data/processed/*.parquet`（导出的 13 张 + 新增的 8 张小表，见 `docs/data_dictionary.md` 第三节），
不需要原始数据或 warehouse。新增的小表由 `python -m src.analysis.build_extra_processed` 从 warehouse（只读）和
`data/raw/sender_contracts/` 生成。每次运行先建派生表 `account_flags`（每个出现过的 sender 一行：账户类别、实现、队列日、
机器人标记），所有 SQL 和图表都基于它，保证各处口径一致。

| 图（outputs/figures/） | 生成函数 | 数据表（outputs/tables/） | SQL / processed 来源 |
|---|---|---|---|
| （表）7702 口径敏感性、EntryPoint × 账户类别 | `report_7702.run` | q1_7702_rule_sensitivity、q1_ep_by_class、q8_missed_low_return_clusters | account_flags（两套规则）、account_daily、sql_14 |
| q8_new_accounts_bots.png、q8_burst_clusters.png | `report_bots.run` | q8_bot_summary、q8_burst_clusters、q8_detector_validation、q8_threshold_sensitivity | sql/14；accounts、account_daily、account_op_gaps |
| q1_entrypoint_share.png | `report_market.plot_entrypoint` | sql_01、q1_entrypoint_monthly_share | sql/01；daily_entrypoint |
| q1_dau_new_accounts.png、q1_7702_vs_type4.png | `report_market` | sql_02、sql_03、q1_summary | sql/02、sql/03；account_daily、tx_type_daily、sender_contracts |
| q2_factory_share.png | `report_market.plot_factory_share` | sql_07、q2_hhi_summary | sql/07；account_flags |
| q3_retention_heatmap / curves / by_factory / by_entrypoint.png | `report_retention` | sql_08、sql_09 | sql/08、sql/09；account_daily、account_flags |
| q4_payment_mix.png | `report_economics.plot_payment_mix` | sql_04、q4_receiver_dependency | sql/04；daily_payment_mode |
| q4_unit_economics.png | `report_economics.plot_unit_economics` | sql_06、sql_09、q4_gas_regimes、q4_unit_economics、q4_observed_vs_scenario | sql/06；account_first_ops、daily_gas_price、eth_price_daily |
| q5_sponsorship_effect.png | `report_economics.plot_effects` | sql_10、q5_sponsorship_effect、q5_factory_weights、q5_policy_change_scan | sql/10；account_flags、account_daily |
| q6_failure_rates.png、q6_revert_reasons.png | `report_ops` | sql_11、sql_12 | sql/11、sql/12；account_daily、daily_paymaster、revert_messages |
| q7_bundler_market.png | `report_ops.plot_bundlers` | sql_13、q7_bundler_clusters、q7_bundler_summary | sql/13；bundler_kind_daily、bundler_paymaster |

可复现性：CSV 统一用 `%.10g` 写浮点数、金额在 SQL 里用整数（纳美元 / wei）求和再换算，图片不写软件版本元数据；
同一份 processed 数据重跑两次，表逐字节相同；图在同一台机器上逐字节相同，换机器（字体不同）时只有像素级差别。

## 11. 账户类别与 EIP-7702 口径（`src/analysis/accounts.py`、`sql/03`）

| 类别 | 规则 | 队列日（留存用） |
|---|---|---|
| smart_new | 窗口内有 AccountDeployed 事件 | 部署日 |
| eoa_7702 | 窗口内没有 AccountDeployed，**且**不在合约创建表（sender_contracts）里，**且**满足任一条：(a) 用过 EntryPoint v0.8+；(b) 窗口内首笔 UserOp 所在的打包交易是 type-4（SetCode） | 第一笔 UserOp 日，只从 `COHORT_7702_START` 起 |
| contract_pre_window | 在合约创建表里、窗口前创建 | 无 |
| contract_no_deploy_event | 窗口内创建了合约但没有 AccountDeployed 事件（例如不经 factory 的部署） | 无 |
| existing_unverified | 其余无部署、无合约记录、两条 7702 证据都没有的 sender：**无法判定**。可能是 ① 2025-03 前创建的合约；② 窗口前就授权过的 7702 EOA；③ 窗口内用一笔单独的 type-4 交易（不含 UserOp）完成授权、之后才发 UserOp 的 7702 EOA（v0.6 这一组首笔 nonce 多为 0、多数 7 月后才首次出现，更像 ③）。所以 7702 的规模仍可能被低估 | 无 |

- 7702 委托后的 EOA 本身没有合约代码创建记录，所以"在合约创建表里"就一定不是 7702 账户。
- **为什么放宽规则**：最初只认 v0.8+（v0.8 起 EntryPoint 原生支持 7702）。但 v0.6/v0.7 上也能用 7702：
  大批无部署、无合约记录的 v0.6/v0.7 sender，首笔 UserOp 绝大多数落在 type-4 交易里、首笔 nonce 多为 0（有史以来第一笔）、
  首次出现逐月增加——和真正的存量合约账户（这两个比例都很低、首次出现逐月减少）完全不同。证据列见 sql_03
  （share_first_op_type4、share_first_op_nonce0、share_first_seen_from_jul），`rule_7702` 列区分 v08plus / type4_only。
  原规则把它们当成"存量账户"，7702 的规模、日活占比都被低估一倍以上。
- **敏感性对照**：两套规则各自重建账户分类和机器人标记，主要指标并排列在 q1_7702_rule_sensitivity
  （7702 账户数、7 月起 7702 与新部署智能账户之比、11 月日活占比、D1/D7/D30、失败率、无法判定的 sender 数）。
- **局限**：① 没有抽取 type-4 交易的 authorization_list，"首笔 UserOp 在 type-4 交易里"是强间接证据，不是直接证据
  （同一笔交易里可能只有部分 sender 被授权）；② 窗口前就完成授权、或在窗口内用单独的 type-4 交易（不含 UserOp）授权的 7702 EOA——首笔 UserOp 不在 type-4 交易里、又没用过 v0.8+ 时——
  仍会落在"无法判定"里；③ 合约创建表只覆盖 `CONTRACTS_SINCE` 以后创建的合约，更早的合约账户如果用了 v0.8+ 会被误判为 7702
  （7702 账户首笔 nonce 几乎都是 0，这类误判很少）；窗口内部署却不在表里的比例（`contract_table_miss_rate`）给出表的漏检率。
- **比较必须同口径**：7702 账户既有 v0.8 的也有 v0.7 的，失败率、留存、每个留存用户成本都按"账户类别 × EntryPoint 版本"拆开
  （sql_11 的 class_x_ep；sql_09 的 first_op_entry_point；sql_06 / q4_unit_economics 的 first_op_ep），结论引用同版本的比较。
- **6 月是缓冲月，不是队列**：窗口开始前就在用的 7702 账户会在 6 月"第一次出现"，不能算新用户，所以 7702 队列从 `COHORT_7702_START` 开始。

## 12. 机器人识别（`src/analysis/bots.py`、`sql/14`；Q8，最先做）

所有核心指标（新账户数、HHI、留存、单位经济、代付研究）都给出 raw 和 excl_bots 两个版本，或只用 excl_bots。
规则是通用的，**不写任何具体地址**；一个账户命中多条规则时按 burst > high_frequency > metronome 记 `bot_rule`。

1. **突发开户簇（burst）**：键 = 账户实现（factory；7702 记为 eoa_7702）× 开户时的 paymaster × 开户日。
   某键当天开户数 ≥ `BOT_BURST_MIN_ACCOUNTS`，且 ≥ `BOT_BURST_MULTIPLE` × 该"实现 × paymaster"组合平时的日开户数中位数
   （从组合第一次出现起，没开户的日子按 0 计入），且之后 `BOT_BURST_RETURN_DAYS` 天内回来的比例 ≤ `BOT_BURST_MAX_RETURN`，
   且观察期足够（能看满回访窗口）→ 整簇标记。"真实的活动拉新"一般会有相当比例的人回来，因此回访条件能把它和机器人区分开。
2. **高频（high_frequency）**：任意一天 UserOp ≥ `BOT_HF_MIN_OPS_PER_DAY`。
3. **节拍器（metronome）**：操作间隔数 ≥ `BOT_METRONOME_MIN_GAPS`，且间隔的变异系数 < `BOT_METRONOME_MAX_CV`（脚本定时操作）。

检验：① 构造样例（`tests/test_analysis.py`：批量开户簇、回访率高的活动拉新、量大但稳定的 factory、观察期不足、7702 簇、
高频与节拍器的正反例）；② 外部检验——数据检查中已知某 factory 在 6 月初批量开户，规则里没有这个地址，事后核对被标记的比例
（q8_detector_validation）；③ 阈值敏感性（q8_threshold_sensitivity）。
局限：分散、慢速开户的机器人会漏掉；回访率低的真实活动拉新可能被误伤；一个人控制多个地址无法识别。
**7702 账户的突发簇规则更弱**：看不到 7702 委托的实现合约（没有抽取 authorization_list），所有 7702 账户只能放进同一个
"实现"（eoa_7702）里比较，平时日开户基数很大，"倍数"条件更难满足。q8_missed_low_return_clusters 列出满足规模、低回访、
可观察三条、只因倍数不够没被标记的簇——所以"7702 的机器人占比低于智能账户"有一部分是规则造成的，比较时要注明。

## 13. 付费方式（分析时的用法）

按每笔 UserOp 的 `userop_payment.payment_mode`（第 7 节）统计，不按 paymaster 类型推断。
`bundler_sponsored` 一律表述为"没有 paymaster 且 actualGasCost = 0——gas 没有通过 EntryPoint 支付（gas 由 bundler 垫付）"，
**不说成 App 代付**。`token_paid` 有相当一部分依赖"指定收款地址"规则，而这部分集中在少数几个收款地址上
（q4_receiver_dependency 列出依赖程度），这是 token_paid 份额的主要不确定性来源。

## 14. 留存（`sql/08`、`sql/09`；Q3）

- 队列 = 第 11 节的队列日；第 N 天活跃 = 那一天至少 1 笔**成功**的 UserOp；
- Dn = 点留存（恰好第 N 天活跃），N ∈ `RETENTION_DAYS`；r30 = 第 1–30 天任意一天活跃；
- **右删失**：队列日 + N 超出观察期的账户不进入 Dn 的分母（sql_08 的 n_eligible）；
- 按队列周画热力图；按账户实现、首笔付费方式拆分时只保留可观察 D30 的样本足够多的组；
- 测试：手工小库（`tests/test_analysis.py::test_retention_sql_hand_example`）逐个核对 D1/D7/D30、右删失、剔除机器人、7702 队列。

## 15. 集中度 HHI（`sql/07`、`src/analysis/concentration.py`；Q2、Q7）

HHI = 10000 × Σ 份额²（0–10000）。账户实现的 HHI 按新账户数和月活账户数两种口径、raw / excl_bots 两个版本计算；
Python 与 SQL 两种实现都和手算例子比对。bundler 的 HHI 按 UserOp 笔数计算，另给出"同前缀地址合并成簇"后的 HHI（第 18 节）。

## 16. 代付的单位经济（`src/analysis/economics.py`、`sql/06`；Q4）

- 问题："如果 Aurora 给每个新用户代付前 N 笔（N ∈ `UNIT_ECON_N`），每留住一个用户要花多少钱？"
- 每个留存用户成本 = 每个新用户前 N 笔的 gas 成本均值 ÷ 留存率（D7 / D30 / r30），剔除疑似机器人；
  成本和留存率来自同一批人：D7 用可观察 D7 的队列账户，D30 和 r30 用可观察 D30 的队列账户（sql_06 的 population 列）；
- gas 成本主口径 = 真实 gas 用量（actualGasUsed，剔除 > `MAX_VALID_GAS_USED` 的离谱值）× 情景 gas 单价 × ETH 价；
  情景单价 = 每日 UserOp 实付 gas 单价中位数在窗口内的 P10 / P50 / P90，ETH 价取窗口中位数（只看 gas 行情的影响）；
- 为什么不以链上实付成本为主口径：它同时被两头扭曲——bundler_sponsored 的成本记录为 0（往低拉），
  少数操作付了远高于常态的单价（往高拉）；两者的大小见 q4_observed_vs_scenario。实付成本作为 `observed` 情景保留，
  并在结论里和主口径并列：实付"总额 ÷ 总 gas"的单价被少数重 gas 账户拉高，而账户中位数的实付单价低于情景价——
  均值代表"预算总共要花多少"，情景价代表"典型用户按常态价格要花多少"，两者都要看；
- 局限：用的是"观察到的留存"，不假设代付能提高留存；不含 paymaster 服务商加价、链下费用、7702 授权交易本身的成本。

## 17. 代付与留存：观察性研究（`src/analysis/causal.py`、`sql/10`；Q5）

代付不是随机分配的，所以只能做观察性比较，结论措辞是"相关"，不是"导致"。

1. **比较对象**：treated = 首笔 UserOp 被 paymaster 代付（sponsored）；control = 首笔用户自己付（token_paid / self_paid）。
   bundler_sponsored 主分析剔除，稳健性检验并入对照组。
2. **共同支撑**：代付比例按账户实现两极分化，只在"代付比例 10%–90%、两组各至少 30 人"的实现内比较。
3. **估计量**：朴素差 → 实现内分层（ATT，按代付人数加权）→ 实现 × 队列周 × 首日操作数分桶的精确匹配（ATT）
   → 线性概率模型 + 固定效应（加法；以及实现 × 队列周交互），HC1 稳健标准误。结果变量 r30，附 D7。
   分层 / 匹配估计的 95% 置信区间用自助法（整行有放回重抽 300 次、种子固定，取 2.5%/97.5% 分位数）：
   很多层里某一组只有 1 个人，解析公式会把这些层的方差记为 0，区间偏窄。
4. **已控制的混杂**：账户实现、开户周（市场行情与季节）、首日操作数（投入程度）。
   注意首日操作数是在处理（首笔被代付）**之后**测到的：代付可能让人首日多做几笔，它可能是中介变量，
   控制它会把一部分真实效应"控制掉"（bad control）。所以同时报告不控制首日操作数的规格
   （matched_factory_week、regression_fe_no_d0）；两套规格结论一致才算稳健。
   **未控制的混杂**：同一实现下的不同 App、营销活动、用户意图、未识别的机器人。
5. **异质性**：各实现内部的差方向不一时，ATT（按代付人数加权）和回归（近似按 n·p·(1−p) 加权）会被不同的实现主导，
   q5_factory_weights 列出两种权重。估计量之间不一致本身就说明"平均效应"不稳健。
6. **自然实验**：扫描相邻月份代付比例突变的实现（q5_policy_change_scan）。如果"不再代付"只是换成了 bundler_sponsored，
   那是付费机制变化，用户感受到的价格未必变化，不能当自然实验。
7. **验证**：合成数据中代付与"实现质量"相关（制造混杂）、真实效应已知；测试要求朴素差明显偏高，匹配和回归都还原真实效应，
   零效应时估计接近 0（`tests/test_analysis.py::test_estimators_recover_known_effect_on_synthetic_data`）。

## 18. 可靠性与 bundler 市场（`sql/11–13`、`src/analysis/report_ops.py`；Q6–Q7）

- 失败 = UserOperationEvent 的 success = false（执行回滚，gas 照付）。验证阶段就被拒绝的 UserOp 不会上链，这里看不到。
- 失败原因：解码 UserOperationRevertReason / PostOpRevertReason 的数据——Error(string) 显示原文，Panic 显示错误码含义，
  合约自定义错误只显示 4 字节选择器，不猜名字。
- bundler 利润口径见第 6 节，按打包类型拆分：paid（每个 UserOp 都付了 gas）、zero_fee（全部 bundler_sponsored）、mixed、failed。
- **前缀簇与佐证**：bundler 地址几乎都没有公开标签。规则"同一 6 位前缀（0x + 4 位十六进制）≥ 5 个地址"归为一个前缀簇；
  但 0x4337（ERC 编号）和 0x0000（前导零，省 gas）是很常见的靓号前缀，不同运营方都可能用，所以：
  ① 前导零前缀（0x00 开头）不参与归簇；② 每个簇给出佐证——"顺序编号子簇"（前缀后 3 位是十进制编号、且编号连续 ≥ 10 个，
  批量生成地址池的典型特征）以及簇内各地址最常合作的 paymaster 分布（q7_bundler_clusters 的 paymaster_profile）。
  注意 paymaster 分布只是弱佐证：0x7777… 是公开的 Pimlico singleton paymaster，很多不相关的 bundler 都会打包它的 UserOp；
  主要证据是顺序编号本身。集中度主口径是**按地址**的 HHI；"只合并顺序编号子簇"的 HHI 是有佐证的估计；"合并整个前缀簇"的 HHI 只当上限。
- `top_paymaster_share` 很高提示 bundler 与某个 paymaster 可能是同一家的服务，同样只是提示。

## 19. 分析层面的局限（汇总）

- 地址 ≠ 用户：一个人可以有多个地址；机器人规则只能抓到有明显模式的。
- factory = 账户实现，不等于 App 或厂商；bundler 和大部分 paymaster 没有公开标签。
- 7702 口径依赖合约创建表的覆盖范围和"首笔在 type-4 交易里"这一间接证据（第 11 节，两套规则的敏感性见 q1_7702_rule_sensitivity）；
  不经过 UserOp 的 7702 活动本项目看不到。
- 代付研究里的首日操作数发生在处理之后，可能是中介变量；主结论同时看控制和不控制它的两套规格（第 17 节）。
- 代付与留存的结论是相关性的；要知道因果效应，需要随机对照实验。
- 链上成本与利润不含链下费用和收入。

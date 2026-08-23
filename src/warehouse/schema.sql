-- DuckDB 仓库的基础表（按天增量加载）。字段含义详见 docs/data_dictionary.md。
-- 为什么不声明 PRIMARY KEY：DuckDB 是分析型数据库，"先删后插"同一个主键时约束检查会误报；
-- 主键唯一性改由构建结束时的检查和 tests/test_warehouse.py 保证。
-- 为什么有些大数用 HUGEINT（128 位整数）：wei 单位的金额很容易超过 BIGINT（64 位，约 9.2e18 = 9.2 ETH）。
-- 为什么 nonce 存文本：ERC-4337 的 nonce 高 192 位是 key，数值可达 2^256，任何整数类型都放不下。

CREATE TABLE IF NOT EXISTS userops (
    user_op_hash        VARCHAR,     -- 主键：UserOperation 的哈希
    sender              VARCHAR,     -- 智能账户地址
    paymaster           VARCHAR,     -- 付 gas 的 paymaster；0 地址 = 账户自己付
    nonce               VARCHAR,     -- uint256 原值（十进制文本）
    nonce_key           VARCHAR,     -- nonce 高 192 位（十六进制文本）
    nonce_seq           UBIGINT,     -- nonce 低 64 位：该 key 下的序号
    success             BOOLEAN,     -- 账户的调用是否成功（false = callData 执行回滚，但 gas 照付）
    actual_gas_cost_wei HUGEINT,     -- 实际 gas 费（wei）
    actual_gas_used     HUGEINT,     -- 实际消耗的 gas 数量（gas 价格为 0 时数值不受约束，真实数据里有远超区块
                                     -- gas 上限的值，BIGINT 放不下 2^63 以上的数会让整天加载失败；超过 HUGEINT 记为 NULL）
    entry_point         VARCHAR,     -- 发出事件的 EntryPoint 合约（已过白名单）
    entry_point_version VARCHAR,     -- v0.6 / v0.7 / v0.8 / v0.9
    tx_hash             VARCHAR,     -- 所在的打包交易
    log_index           INTEGER,
    block_number        BIGINT,
    block_ts            TIMESTAMP,   -- 区块时间（UTC）
    date                DATE         -- 区块日期（UTC），也是增量加载的分区键
);

CREATE TABLE IF NOT EXISTS account_deployments (
    user_op_hash VARCHAR, sender VARCHAR, factory VARCHAR, paymaster VARCHAR,
    entry_point VARCHAR, entry_point_version VARCHAR,
    tx_hash VARCHAR, log_index INTEGER, block_number BIGINT, block_ts TIMESTAMP, date DATE
);

CREATE TABLE IF NOT EXISTS revert_reasons (
    user_op_hash      VARCHAR,
    sender            VARCHAR,
    nonce             VARCHAR,
    revert_reason_hex VARCHAR,       -- 原始失败原因（ABI 编码的 bytes）；PrefundTooLow 没有原因 → NULL
    revert_selector   VARCHAR,       -- 失败原因的前 4 字节（错误类型，例如 0x08c379a0 = Error(string)）
    reason_type       VARCHAR,       -- UserOperationRevertReason / PostOpRevertReason / UserOperationPrefundTooLow
    entry_point VARCHAR, tx_hash VARCHAR, log_index INTEGER, block_number BIGINT,
    block_ts TIMESTAMP, date DATE
);

CREATE TABLE IF NOT EXISTS bundles (
    tx_hash                 VARCHAR,  -- 主键：打包交易哈希
    bundler                 VARCHAR,  -- 发交易并付 gas 的 EOA（交易的 from）
    entry_point             VARCHAR,  -- 交易里 UserOp 所属的 EntryPoint（失败交易取 to 地址；多个时为 'multiple'）
    to_address              VARCHAR,  -- 交易的 to（通常就是 EntryPoint，也可能是 bundler 自己的转发合约）
    gas_used                BIGINT,
    effective_gas_price_wei BIGINT,
    tx_fee_wei              HUGEINT,  -- bundler 实际付出的手续费 = gas_used × effective_gas_price
    status                  INTEGER,  -- 1 成功；0 失败（失败交易没有事件，但手续费照付）
    transaction_type        INTEGER,
    block_number BIGINT, block_ts TIMESTAMP, date DATE,
    n_userops               INTEGER,  -- 这笔交易里（白名单 EntryPoint 的）UserOp 数；失败交易为 0
    n_entry_points          INTEGER,  -- 这笔交易里的 UserOp 来自几个 EntryPoint（绝大多数是 1；失败交易为 0）
    userop_gas_paid_wei     HUGEINT,  -- Σ actualGasCost：账户/paymaster 付给 bundler 的 gas 费
    bundler_profit_wei      HUGEINT   -- 链上利润 = userop_gas_paid_wei − tx_fee_wei
);

CREATE TABLE IF NOT EXISTS token_transfers (
    tx_hash VARCHAR, log_index INTEGER,
    token      VARCHAR,              -- ERC-20 代币合约地址
    from_addr  VARCHAR,
    to_addr    VARCHAR,
    amount_raw HUGEINT,              -- 最小单位的数量（未除以小数位）；超过 HUGEINT 范围的垃圾代币数额为 NULL
    block_number BIGINT, block_ts TIMESTAMP, date DATE
);

CREATE TABLE IF NOT EXISTS eth_price_daily (
    date DATE, eth_usd DOUBLE, n_swaps INTEGER, n_swaps_used INTEGER, volume_usd DOUBLE,
    eth_usd_sqrt_median DOUBLE,
    eth_usd_vwap DOUBLE,          -- 成交量加权均价
    price_method VARCHAR          -- eth_usd 用的是哪种方法：'vwap' 或 'sqrt_median'（两者差 >2% 时）
);

CREATE TABLE IF NOT EXISTS tx_type_daily (date DATE, transaction_type INTEGER, n_tx BIGINT);

CREATE TABLE IF NOT EXISTS day_meta (
    date DATE, log_rows BIGINT, log_min_block BIGINT, log_max_block BIGINT,
    tx_rows BIGINT, tx_min_block BIGINT, tx_max_block BIGINT,
    n_transfers BIGINT            -- 新版抽取器才有（转账条数）；旧文件为 NULL
);

-- 加载记录：哪一天、用哪个版本的原始文件加载的（原始文件变了就重新加载这一天）
CREATE TABLE IF NOT EXISTS load_log (
    date DATE, raw_signature VARCHAR, n_userops BIGINT, dropped_unknown_emitter BIGINT,
    loaded_at TIMESTAMP,
    transfers_complete BOOLEAN    -- 这一天的转账是否由新版抽取器（两遍扫描）抽取；false = 旧版，漏了大部分转账
);

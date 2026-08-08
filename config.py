"""
项目配置：路径、随机种子、日期范围、链上常量（EntryPoint 白名单、事件签名、代币精度）。

为什么单独放一个 config.py：
- 所有脚本共用同一份常量，改一处即可，避免"这个文件写 6 位小数、那个文件写 18 位"的口径不一致；
- 路径一律用 pathlib 从本文件位置推算，Windows / macOS / Linux 都能直接运行，不写死任何本机的绝对路径。
"""
import os
from pathlib import Path

# ---------------------------------------------------------------- 路径
ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
RAW = DATA / "raw"                      # 抽取器输出的原始 parquet（不提交 git）
PROCESSED = DATA / "processed"          # 汇总表（提交 git，供 run_all.py --from-processed 使用）
SAMPLE = DATA / "sample"                # 每张表 ≤1000 行的样例（提交 git，方便没有原始数据的人看结构）
WAREHOUSE = DATA / "warehouse.duckdb"   # DuckDB 数据仓库文件（不提交 git，可随时重建）
OUTPUTS = ROOT / "outputs"
FIGURES = OUTPUTS / "figures"
TABLES = OUTPUTS / "tables"
LABELS_CSV = ROOT / "src" / "labels" / "entity_labels.csv"

# ---------------------------------------------------------------- 通用
SEED = 2026
# DuckDB 内存上限：默认会用到机器内存的 80%，全量构建时和别的程序一起可能被系统杀掉；
# 设上限后超出部分会写到磁盘临时目录（慢一点但稳定）。
# 默认 4GB；内存小（例如 ≤ 8GB）的电脑可以用环境变量改小，例如 PowerShell：$env:AA_DUCKDB_MEMORY_LIMIT="2GB"，
# macOS / Linux：export AA_DUCKDB_MEMORY_LIMIT=2GB。--from-processed 只读汇总表，2GB 也够用。
DUCKDB_MEMORY_LIMIT = os.environ.get("AA_DUCKDB_MEMORY_LIMIT", "4GB")
START_DATE = "2026-06-01"   # 分析窗口（UTC）；构建时窗口内每一天都必须完整，否则报错
END_DATE = "2026-12-12"
SAMPLE_DATE = "2026-09-15"  # data/sample 取这一天的一段连续交易（各表的样例行能互相关联）

# ---------------------------------------------------------------- 链上常量
ZERO_ADDRESS = "0x" + "0" * 40   # paymaster 为 0 地址 = 没有 paymaster，账户自己付 gas

# 事件签名 topic0 = keccak256("事件名(参数类型,...)")。
# 与抽取器 src/extract/extract_onchain.py 中的值一致，并已用 keccak256 离线逐个核对过（见 docs/methodology.md）。
TOPIC0 = {
    "UserOperationEvent": "0x49628fd1471006c1482da88028e9ce4dbb080b815c9b0344d39e5a8e6ec1419f",
    "AccountDeployed": "0xd51a9c61267aa6196961883ecf5ff2da6619c37dac0fa92122513fb32c032d2d",
    "UserOperationRevertReason": "0x1c4fada7374c0a9ee8841fc38afe82932dc0f8e69012e927f061a8bae611a201",
    "PostOpRevertReason": "0xf62676f440ff169a3a9afdbf812e89e7f95975ee8e5c31214ffdef631c5f4792",
    "UserOperationPrefundTooLow": "0x67b4fa9642f42120bf031f3051d1824b0fe25627945b27b8a6a65d5761d5482e",
    "BeforeExecution": "0xbb47ee3e183a558b1a2ff0874b079f3fc5478b7454eacf2bfc5af2ff5878f972",
    "UniswapV3Swap": "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
    "ERC20Transfer": "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
}

# EntryPoint 白名单。为什么必须有白名单：任何合约都能发出"同名同签名"的事件，
# 只按 topic0 过滤会把伪造/山寨合约的事件也算进来（数据里确实有，例如 0x7529abff…）。
# source_url 是核实地址用的官方来源（raw.githubusercontent.com 上的原始文件）。
_EI = "https://raw.githubusercontent.com/eth-infinitism"
ENTRYPOINTS = {
    "0x5ff137d4b0fdcd49dca30c7cf57e578a026d2789": {
        "version": "v0.6",
        "source_url": f"{_EI}/account-abstraction/releases/v0.6/deployments/mainnet/EntryPoint.json"},
    "0x0000000071727de22e5e9d8baf0edac6f37da032": {
        "version": "v0.7",
        "source_url": f"{_EI}/bundler/releases/v0.7/packages/bundler/localconfig/bundler.config.json"},
    "0x4337084d9e255ff0702461cf8895ce9e3b5ff108": {
        "version": "v0.8",
        "source_url": f"{_EI}/account-abstraction/releases/v0.8/deployments/ethereum/EntryPoint.json"},
    # v0.9：eth-infinitism 仓库里能通过 raw 访问到的文件中没有找到这个地址（github.com 网页/Release 页面在本环境不可访问），
    # 改用被广泛使用的以太坊库 viem 的常量文件核实（entryPoint09Address），置信度记为 likely。详见 docs/methodology.md。
    "0x433709009b8330fda32311df1c2afa402ed8d009": {
        "version": "v0.9",
        "source_url": "https://raw.githubusercontent.com/wevm/viem/main/src/account-abstraction/constants/address.ts"},
}

# Uniswap V3 USDC/WETH 0.05% 池：token0 = USDC（6 位小数），token1 = WETH（18 位小数）
UNISWAP_USDC_WETH_POOL = "0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640"
USDC_DECIMALS = 6
WETH_DECIMALS = 18
WEI_PER_ETH = 10 ** 18

# ETH 日价格的清洗参数（为什么要清洗见 src/decode/price.py）
PRICE_MIN_SWAP_USD = 10.0        # 成交额 < 10 美元的"粉尘"成交，整数取整误差大，不参与计算
PRICE_MAX_REL_DEVIATION = 0.20   # 偏离当日中位价 20% 以上的成交视为异常值剔除
PRICE_MAX_VWAP_SQRT_DIFF = 0.02  # 加权均价与 sqrtPriceX96 中位数相差 >2% → 加权均价被大额冲击成交拉偏，改用中位数

# paymaster 分类参数（"代付"还是"用户用代币付 gas"，见 src/warehouse/derived.py）
PAYMASTER_SPONSORED_MAX_SHARE = 0.05   # 代币付费占比 ≤5% → sponsored（纯代付）
PAYMASTER_TOKEN_PAID_MIN_SHARE = 0.80  # 代币付费占比 ≥80% → token_paid；中间 → mixed
RECEIVER_MIN_SENDERS = 20              # "paymaster 指定收款地址"至少要收到 20 个不同账户的转账
RECEIVER_MIN_EXCLUSIVITY = 0.90        # 且这个地址收到的转账中 ≥90% 来自同一个 paymaster 的 UserOp
# 且转账金额是"gas 费大小"的：稳定币转账金额 ÷ 这笔 UserOp 的 gas 费（美元）的中位数在 0.5–20 倍之间
# （ERC-20 paymaster 按 gas 费加价收费，倍数接近 1；商户/应用收款是任意金额，倍数通常几十到几万）
RECEIVER_RATIO_RANGE = (0.5, 20.0)
# 用于上面"金额 vs gas 费"比较的美元稳定币（都是 6 位小数，1 个 ≈ 1 美元）
STABLECOINS_6DP = {
    "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48": "USDC",
    "0xdac17f958d2ee523a2206206994597c13d831ec7": "USDT",
}

# ================================================================ 分析
SQL_DIR = ROOT / "sql"
NOTEBOOKS = ROOT / "notebooks"
KEY_NUMBERS_PATH = TABLES / "key_numbers.csv"   # 报告/README 唯一的数字来源
SENDER_CONTRACTS_RAW = RAW / "sender_contracts"  # 2025-03-01 起、地址属于 UserOp sender 集合的合约部署记录
CONTRACTS_SINCE = "2025-03-01"                   # 合约表抽取的起点（再早部署的合约本数据看不到）

# 留存口径：Dn = 队列日之后第 n 个自然日（UTC）当天有成功 UserOp；只对"第 n 天已经能观察到"的账户计算（右删失）
RETENTION_DAYS = (1, 2, 3, 7, 14, 30, 60, 90)
# 7702 账户没有部署事件，只能用"窗口内第一笔 UserOp"当队列日；6 月作为缓冲期不进队列：
# 6 月第一次出现的地址里混着"窗口开始前就在用"的老用户（左删失），7 月起这种混入少得多
COHORT_7702_START = "2026-07-01"
MAX_VALID_GAS_USED = 30_000_000   # 单笔 actualGasUsed 超过 3000 万（≈ 区块 gas 上限）视为离谱值，求平均前剔除

# 机器人/脚本识别规则（src/analysis/bots.py）。阈值是按"什么样的行为人类做不出来"事先定的，
# 不是为了抓某个已知 factory 调出来的；notebook 里给了阈值敏感性表。
BOT_BURST_MIN_ACCOUNTS = 300        # 规则 1 突发批量开户：同一 (账户实现, 开户 paymaster, 队列日) 一天 ≥300 个新账户
BOT_BURST_MULTIPLE = 5.0            #   且 ≥ 该 (账户实现, paymaster) 平时日开户数中位数的 5 倍
BOT_BURST_RETURN_DAYS = 7           #   且这批账户在之后 7 天内回来（有成功 UserOp）的比例
BOT_BURST_MAX_RETURN = 0.10         #   ≤ 10%（真实的拉新活动会有人回来；脚本批量开的号基本不再动）
BOT_HF_MIN_OPS_PER_DAY = 100        # 规则 2 高频：某一天发出 ≥100 笔 UserOp（人工签名做不到，通常是服务/做市脚本）
BOT_METRONOME_MIN_GAPS = 9          # 规则 3 节拍器：至少 10 个不同时间点（9 个间隔）
BOT_METRONOME_MAX_CV = 0.10         #   且间隔的变异系数（标准差/均值）< 0.1：像定时任务一样准

# 单位经济模型：Aurora 为新用户代付前 N 笔
UNIT_ECON_N = (1, 3, 5, 10, 20)

# ================================================================ 交付物
README_PATH = ROOT / "README.md"
README_EN_PATH = ROOT / "README_EN.md"
REPORT_PATH = ROOT / "report" / "AA钱包链上增长分析报告.md"
MAX_COMMIT_FILE_MB = 50     # GitHub 单个文件的硬上限是 100MB、超过 50MB 会警告；本仓库每个提交的文件都 < 50MB
# 运行时间（作者机器上实测，供 README 说明用；不是分析结果）：
# 抽取 = 全量抽取的实测；仓库构建 = build_warehouse --full 的实测；from_processed = 在干净副本里跑 run_all.py 的实测
RUNTIME_NOTES = {"extract": "约 1 小时以上", "warehouse": "约 7 分钟", "from_processed": "约 2 分钟"}

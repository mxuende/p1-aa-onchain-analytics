English summary: [README_EN.md](README_EN.md)

# 以太坊账户抽象（ERC-4337 / EIP-7702）链上增长与留存分析

这个项目用以太坊主网的真实 ERC-4337 数据，替一家虚构的 AA 钱包公司 Aurora Wallet 回答四个问题：新用户从哪来、留不留得住、gas 代付划不划算、该接哪个 EntryPoint。我的做法是先把机器人剔掉，再看增长、留存和单位经济；不剔的话，几次批量开户就能把新增和活跃曲线整个带偏。

**关于数据**：真实链上数据来自以太坊主网 {START_DATE} 至 {END_DATE}（UTC），源是 AWS Public Blockchain Data（匿名读取，不需要账号），一共 {userops_total:,} 笔 UserOp、{senders_total:,} 个账户。Aurora Wallet 是我虚构的产品名，只用来把分析落到"一家钱包公司该怎么做"上，链上数据本身没有经过任何模拟。

下面先列我关心的术语，不熟可以跳过：UserOp 是 ERC-4337 里用户提交的操作，相当于智能账户的一笔交易，由 bundler 打包上链；EntryPoint v0.6 / v0.7 / v0.8 是处理 UserOp 的官方入口合约的三代版本；factory 是部署智能账户的合约，代表账户实现，不等于某个 App；paymaster 替用户付 gas，bundler 则把 UserOp 打成交易并先垫付手续费；EIP-7702 / type-4 tx 让普通 EOA 把代码委托给智能账户实现，不用部署新合约；HHI 是份额平方和（0–10,000），越大越集中；D1 / D30 指开户后第 n 天当天仍有成功 UserOp 的比例，r30 是 30 天内回访过的比例；pp 是百分点。

我先跑了一遍机器人规则，后面几个专题都基于剔除后的口径。下面的结论按我关心的顺序排，不是按报告章节排。

## 先看结论

- **机器人要先清掉**：窗口内新部署的智能账户里，有 **{bots_smart_new_share:.1%}** 是疑似机器人（批量开户之后再也不动）。三条规则都是通用行为规则，没有写死任何地址，却能把一个已知的批量开户 factory 标记出 {validation_known_factory_flagged_share:.0%}。新增、份额和留存我都同时给了原始口径与剔除机器人后的口径。
- **增长主要靠 EIP-7702**：从 7 月开始，剔除机器人后，EOA + 7702 新账户数量是新部署智能账户的 **{ratio_7702_to_smart_new_from_jul:.1f} 倍**。11 月日活里 7702 账户占 **{sens7702_dau_7702_share_2026_11_v08_only:.1%}–{sens7702_dau_7702_share_2026_11_widened:.1%}**。区间下限是严格口径，只认 v0.8+；上限是宽口径，也是全文主口径，认 v0.8+ 或首笔操作出现在 type-4 交易里。主口径一共识别出 {eoa_7702_senders!w:.1f} 万个 7702 账户；严格口径下，7 月起的倍数只有 {sens7702_ratio_7702_to_smart_new_from_jul_v08_only:.1f} 倍。
- **留存必须同口径比较**：同样在 v0.7 EntryPoint 上，7702 账户的 D30 留存是 **{retention_d30_eoa_7702_v07_excl_bots:.2%}**，新部署智能账户是 **{retention_d30_smart_new_v07_excl_bots:.2%}**。这只是相关，不是因果；不分版本的总数不能直接拿来比。
- **代付的钱花在哪**：给新用户代付前 5 笔，按中位数 gas 价格算，每留住一个 D30 用户要花 **{cost_per_retained_d30_n5_eoa_7702_v07:.2f}–{cost_per_retained_d30_n5_smart_new_v07:.2f} 美元**（分别是 v0.7 上的 7702 账户和新部署智能账户）；而摊到每个新用户头上只有 {cost_per_new_user_n5_eoa_7702:.2f}–{cost_per_new_user_n5_smart_new:.2f} 美元。贵的不是 gas，是留不住人。
- **代付能不能提高留存，目前没有稳健证据**：在同一个 factory 内控制混杂因素后，精确匹配给出 {q5_matched_estimate!p:+.1f}pp，固定效应回归给出 {q5_regression_estimate!p:+.1f}pp，两个估计连方向都不一致。所以我的建议是用随机 A/B 实验去测，而不是拿观察性结果编预算。
- **bundler 市场比表面集中**：按地址算很分散，HHI 只有 {q7_hhi_bundler_address:,.0f}；但 {q7_top_cluster_seq_fleet_n_addresses} 个顺序编号的 `0x4337…` 地址合计打包了 {q7_top_cluster_seq_fleet_share:.1%} 的 UserOp，很可能是同一家运营方。链上账面方面，每笔都向用户收了 gas 的打包是盈利的，合计 {q7_profit_paid_eth_total:+,.0f} ETH；整体亏损 {q7_profit_eth_total!m:,.0f} ETH，全部来自 bundler 垫付 gas 的打包（{q7_profit_zero_fee_eth_total:+,.0f} ETH，很可能在链下拿到了补偿）。只靠链上数据，判断不了自建 bundler 划不划算。

详细过程都记在 [report/AA钱包链上增长分析报告.md](report/AA钱包链上增长分析报告.md)，按问题分节；每节先给结论和证据，再写对 Aurora Wallet 的建议。

![剔除机器人后的日活与新账户：7702 是新增主体](outputs/figures/q1_dau_new_accounts.png)

![新部署智能账户中的疑似机器人](outputs/figures/q8_new_accounts_bots.png)

![同一 EntryPoint 版本上比较留存](outputs/figures/q3_retention_by_entrypoint.png)

![代付前 N 笔的单位经济](outputs/figures/q4_unit_economics.png)

## 这个项目里做了哪些分析

- **增长/留存指标体系**：日活、新账户、D1/D7/D30 点留存（右删失）和 r30 窗口内回访率，口径、来源表和常见坑写在 `docs/metrics_dictionary.md`，对应 `sql/02`、`sql/08`、`sql/09`。
- **八个专题分析**：机器人、7702 增长、账户实现集中度、留存、代付单位经济、代付与留存、可靠性、bundler 市场。报告和 notebook 都落到"对 Aurora Wallet 的建议"。
- **统计/因果推断**：`src/analysis/causal.py` 和 `notebooks/03_unit_economics_and_sponsorship.ipynb` 里做了共同支撑检查、分层、精确匹配、固定效应回归、自助法置信区间，还检查了"坏控制"（中介变量）。两个估计量方向不一致时，我如实写没有稳健证据，并给出 A/B 实验设计。
- **SQL**：`sql/01` 到 `sql/14`，全部在 DuckDB 上跑。从普通聚合、窗口函数、队列留存，到 GROUPING SETS 和 HHI，由浅入深；每个文件头都写了业务问题、用到的 SQL 知识点、结果怎么读。
- **Python**：`src/` 和 `tests/`。ABI 解码是纯 Python 手写的，按 ABI 定长字切片，不依赖 web3；分析用 pandas 和 statsmodels；pytest 覆盖解码、价格、留存、机器人规则和交付物。
- **可视化**：`outputs/figures/` 和 `src/analysis/charts.py`。统一配色，中文字体带回退，图标题直接写结论，副标题写清口径和来源表。
- **网安视角的机器人识别**：`src/analysis/bots.py`、`sql/14`。三条通用规则分别是突发批量开户、高频、节拍器，不写死任何地址；再用已知的批量开户 factory 做事后验证，并做了阈值敏感性；EntryPoint 白名单用来防伪造事件。
- **自动化**：`run_all.py` 一条命令从汇总数据重跑全部表、图、notebook 和报告；报告里的数字由测试保证可以追溯。

## 数据和复现

[![tests](https://github.com/mxuende/p1-aa-onchain-analytics/actions/workflows/tests.yml/badge.svg)](https://github.com/mxuende/p1-aa-onchain-analytics/actions/workflows/tests.yml)

CI 在每次 push 和 pull request 时用 Python 3.13 加 `requirements-lock.txt` 跑 `python -m pytest -q`。耗时很长的完整复现测试默认跳过，CI 里也没有开。

```
pip install -r requirements.txt
python run_all.py                  # 默认 = --from-processed：只用仓库里的 data/processed，不需要 AWS
python run_all.py --with-tests     # 跑完再执行 pytest
python run_all.py --full           # 从 AWS 重新抽取 → 重建仓库 → 重新导出 processed → 再跑上面全部
```

- **精确复现**请用 `requirements-lock.txt`：`pip install -r requirements-lock.txt`。它锁定的是 `requirements.txt` 里那些包的确切版本，我的环境是 Python 3.13。
- **默认的 `--from-processed`** 只读提交在 git 里的 `data/processed/`，也就是按天和按账户汇总的表，每个文件 < 50MB。从那里重跑 SQL `01`–`14`、全部图表、`key_numbers.csv`、notebook `01`–`04`、报告和本 README，{RUNTIME_FROM_PROCESSED}跑完。数据表重复运行时逐字节相同；图片在同一台机器上也逐字节相同，换机器会因字体渲染差几个像素。`tests/test_deliverables.py` 在一个没有原始数据、没有仓库文件的干净副本里验证过这件事。
- **`--full`** 从 `s3://aws-public-blockchain/v1.0/eth/` 匿名抽取（{RUNTIME_EXTRACT}，支持断点续跑），然后 `build_warehouse --full`（{RUNTIME_WAREHOUSE}）。走代理时设 `HTTPS_PROXY`；如果代理替换了 HTTPS 证书，把代理的 CA 证书路径设到 `AWS_CA_BUNDLE`。
- **内存**：DuckDB 默认最多用 `4GB`。内存小的机器可以设环境变量 `AA_DUCKDB_MEMORY_LIMIT`，比如 PowerShell 里 `$env:AA_DUCKDB_MEMORY_LIMIT="2GB"`。
- Windows（PowerShell / cmd）、macOS、Linux 命令一样；路径全部走 pathlib，文件统一 UTF-8；我在 Python 3.13 上测的。
- 报告和本 README 里的每个数字都从 `outputs/tables/key_numbers.csv` 填入，每行记着来源表、行、列。手打的数字会被测试拦下。
- 数据血缘从 S3、原始 parquet、DuckDB 仓库、processed 一直写到每张图，见 `docs/methodology.md`；字段见 `docs/data_dictionary.md`，指标口径见 `docs/metrics_dictionary.md`。

## 技术栈

Python（pandas、numpy、pyarrow、scipy、statsmodels、scikit-learn、matplotlib）、DuckDB SQL、Jupyter / nbconvert、pytest。没用 web3，也没有依赖任何需要登录的服务。

## 仓库地图

```
config.py                  路径、分析窗口、EntryPoint 白名单、机器人规则阈值等所有常量
run_all.py                 一键复现（--from-processed / --full）
src/extract/               从 AWS 公开数据集抽取（只读需要的列，逐 row group 过滤）
src/decode/                纯 Python ABI 解码、ETH 美元价格
src/labels/                factory / paymaster 标注（只用官方来源，查不到就 unlabeled）
src/warehouse/             DuckDB 仓库：按天增量加载、付费方式分类、完整性检查、导出 processed
src/analysis/              账户分类与 7702 口径、机器人识别、留存、单位经济、代付观察性研究、bundler
src/report/                报告和 README 的模板与生成器（数字从 key_numbers.csv 填入）
sql/01–14                  由浅入深的分析 SQL
notebooks/01–04            叙事型 notebook（已执行，带输出）
data/processed/            提交 git 的汇总表（--from-processed 的输入）
data/sample/               各表 ≤ 1000 行的样例（看表结构用）
outputs/tables/            全部结果表；key_numbers.csv 是报告/README 唯一的数字来源
outputs/figures/           图
report/                    AA钱包链上增长分析报告.md
docs/                      方法论（含数据血缘）、数据字典、指标字典
tests/                     pytest
```

## 后面还想补的

- 7702 的 `authorization_list` 还没抽，`existing_unverified` 那部分后面再看。
- 代付和留存的因果部分目前只有观察性结果，实验设计先写在报告里，还没跑。

## 局限

- **地址不等于用户**：一个人可以有很多地址。机器人规则只能抓有明显模式的批量行为，分散、慢速开户的会漏掉。
- **7702 的识别是强间接证据**：我没有抽取 type-4 交易里的 authorization_list，还有 {sens7702_n_existing_unverified_widened:,} 个账户无法判定，标成了 existing_unverified。7702 的实际规模可能仍被低估。
- **factory 不等于 App**：factory 是账户实现，很多 App 共用；bundler 和大部分 paymaster 没有公开标签。
- **相关不等于因果**：代付与留存、账户类型与留存都是观察性比较，想要因果效应只能做随机实验。
- **链上口径有边界**：成本和 bundler 利润都不含链下费用和收入。bundler_sponsored 指 actualGasCost = 0、gas 由 bundler 垫付，不是 App 代付。

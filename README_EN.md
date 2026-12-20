<!-- 本文件由 python run_all.py 自动生成：模板在 src/report/templates/，数字来自 outputs/tables/key_numbers.csv。请改模板，不要直接改本文件。 -->
# ERC-4337 / EIP-7702 on-chain growth analysis

English summary. The Chinese README is the main document; this page is only a short map of the repo.

**What this is.** An analysis of real Ethereum mainnet ERC-4337 data for a fictional AA wallet company called Aurora Wallet. I first filter out likely bots, then look at account growth, retention, paymaster unit economics, EntryPoint versions and the bundler market.

**Data.** Real on-chain data comes from the AWS Public Blockchain Data dataset (anonymous read access). Aurora Wallet is only a fictional product name used to frame the recommendations; the chain data itself is not simulated.

**What is in the repo.** Numbered DuckDB SQL files, analysis code under `src/`, four executed notebooks, tables and figures under `outputs/`, the full Chinese report under `report/`, and tests under `tests/`.

**How to run.**

```
pip install -r requirements.txt
python run_all.py
```

The default command uses the processed tables already in the repo and does not need AWS. See the Chinese README for `--full`, memory settings and proxy variables.

**Layout.** `src/` holds extraction, decoding, warehouse, analysis and report code. `sql/` holds the queries, `notebooks/` the narrative analysis, `outputs/` the generated tables and figures, and `docs/` the methodology and dictionaries.

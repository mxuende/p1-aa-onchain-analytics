"""一键复现：data/processed → 全部 SQL 结果表、图、关键数字 → 4 个 notebook → 报告和 README。

背景：
    作品集要经得起"在我电脑上能跑吗？"的检验。原始链上数据有几 GB、抽取要 1 小时以上，不可能让每个人都重抽，
    所以仓库里提交了 data/processed/（日 × 实体、账户 × 日的汇总表，每个文件 < 50MB）。
    默认模式只靠这些汇总表就能重跑出全部表格、图、notebook、报告和 README，而且逐字节相同
    （SQL 结果按固定格式写 CSV、图不写软件版本、notebook 不记录运行时间），所以 git 里看到的就是脚本跑出来的。

用法（Windows / macOS / Linux 相同，在仓库根目录）：
    pip install -r requirements.txt
    python run_all.py                    # = --from-processed：不需要 AWS、不需要原始数据，几分钟内跑完
    python run_all.py --with-tests       # 跑完再执行 pytest
    python run_all.py --full             # 从 AWS 公开数据集重新抽取 → 重建仓库 → 重新导出 processed → 再跑上面全部

--full 的网络说明（只在 --full 时需要）：
    数据来自 AWS Public Blockchain Data（s3://aws-public-blockchain，匿名读取，不需要 AWS 账号）。
    如果你在公司/学校的代理后面：设置环境变量 HTTPS_PROXY（例如 http://代理地址:端口）；
    如果代理会替换 HTTPS 证书，再把代理的 CA 证书路径设到 AWS_CA_BUNDLE，S3 客户端会用它校验证书。
    内存小的电脑可以设置 AA_DUCKDB_MEMORY_LIMIT（默认 4GB，例如 2GB）。
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import config  # noqa: E402  （要先把仓库根目录加入 import 路径）

NOTEBOOKS = sorted(config.NOTEBOOKS.glob("0[1-4]_*.ipynb"))   # 01 → 04 按编号顺序执行


def nbconvert_command(path):
    """原地执行 notebook。record_timing=False：不把运行时间写进文件，重跑后 git 里没有无意义的改动。"""
    return [sys.executable, "-m", "nbconvert", "--to", "notebook", "--execute", "--inplace",
            "--ExecutePreprocessor.record_timing=False", "--ExecutePreprocessor.timeout=1800", str(path)]


def full_steps():
    """--full 模式的数据准备步骤（名称, 命令）。每一步都是独立的脚本，出错时可以单独重跑那一步。"""
    py = sys.executable
    return [
        ("extract_onchain：从 AWS 抽取 ERC-4337 日志、打包交易、转账（约 1 小时以上，取决于网络；可断点续跑）",
         [py, str(ROOT / "src" / "extract" / "extract_onchain.py"),
          "--start", config.START_DATE, "--end", config.END_DATE]),
        ("extract_contracts：抽取 sender 的合约创建记录（用于识别 EIP-7702 账户）",
         [py, str(ROOT / "src" / "extract" / "extract_contracts.py"),
          "--start", config.CONTRACTS_SINCE, "--end", config.END_DATE]),
        ("build_warehouse --full：解码、建 DuckDB 仓库、完整性检查、导出 data/processed 和 data/sample",
         [py, str(ROOT / "src" / "warehouse" / "build_warehouse.py"), "--full"]),
        ("build_extra_processed：导出分析需要的其余 processed 小表",
         [py, "-m", "src.analysis.build_extra_processed"]),
    ]


def _env():
    """子进程统一用 UTF-8（Windows 默认是 GBK，中文输出会乱码或报错）。"""
    return dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")


def _run(cmd):
    subprocess.run(cmd, cwd=ROOT, env=_env(), check=True)


def _step(name, func):
    start = time.perf_counter()
    print(f"▶ {name} ...", flush=True)
    result = func()
    print(f"  完成（{time.perf_counter() - start:.1f} 秒）", flush=True)
    return result


def run_from_processed():
    """只读 data/processed：分析 → notebook → 报告/README。"""
    from src.analysis.run_analysis import main as run_analysis
    from src.report.render_docs import render_all

    # key_numbers.csv 是"有则更新、无则追加"：先删掉，保证行顺序只取决于运行顺序、也不会残留已经不用的指标
    config.KEY_NUMBERS_PATH.unlink(missing_ok=True)
    total = 2 + len(NOTEBOOKS)
    _step(f"1/{total} SQL 01–14 + 各问题的表和图 + key_numbers.csv（只读 data/processed）",
          lambda: run_analysis(["--from-processed"]))
    for i, nb in enumerate(NOTEBOOKS, start=2):
        _step(f"{i}/{total} 执行 notebooks/{nb.name}", lambda nb=nb: _run(nbconvert_command(nb)))
    _step(f"{total}/{total} 用 key_numbers.csv 生成报告和 README", render_all)


def main(argv=None):
    parser = argparse.ArgumentParser(description="一键复现（默认只用 data/processed，不需要 AWS）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--from-processed", action="store_true", help="默认：只用提交在 git 里的 data/processed")
    mode.add_argument("--full", action="store_true", help="先从 AWS 公开数据集重新抽取并重建仓库（耗时长、要联网）")
    parser.add_argument("--with-tests", action="store_true", help="最后运行 pytest")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")       # 老式 Windows 终端打不出的字符用 ? 代替，不报错

    start = time.perf_counter()
    if args.full:
        for name, cmd in full_steps():
            _step(name, lambda cmd=cmd: _run(cmd))
    run_from_processed()
    if args.with_tests:
        _step("测试", lambda: _run([sys.executable, "-m", "pytest", "-q"]))
    print(f"全部完成，用时 {time.perf_counter() - start:.0f} 秒。")


if __name__ == "__main__":
    main()

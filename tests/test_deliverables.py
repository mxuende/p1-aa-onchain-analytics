"""交付物：报告/README 的数字可追溯、data/processed 可提交、run_all 可在"干净副本"里复现。

可复现性测试的思路：把仓库复制到临时目录，但**不带** data/raw、data/warehouse.duckdb 和 outputs/，
只靠代码 + data/processed 重跑分析，生成的每张表必须和仓库里提交的逐字节相同；
每张图必须重新生成出来、尺寸基本一致（不同机器的字体会让文字宽度差几个像素，图片按文字自动裁边，所以不要求逐字节）。
- test_from_processed_reproduces_outputs_in_clean_copy：只跑分析（表 + 图，约半分钟），默认就跑；
- test_run_all_in_clean_copy_is_byte_identical：完整的 run_all.py（再加 4 个 notebook 和报告/README，
  约 1–2 分钟），标记为 slow，默认跳过；设置环境变量 AA_RUN_SLOW=1 再运行 pytest 才会跑。
"""
import hashlib
import importlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

import config
from src.analysis.db import PROCESSED_VIEWS

ROOT = config.ROOT
MAX_FILE_MB = 50
# 复制"干净副本"时排除：原始数据、仓库、输出、缓存、git 元数据
CLEAN_COPY_IGNORE = shutil.ignore_patterns(".git", "raw", "warehouse.duckdb*", "outputs", "logs", "__pycache__",
                                           ".pytest_cache", ".superpowers", ".ipynb_checkpoints")
# run_analysis 生成的文件（仓库构建另外生成 label_coverage 等 5 张表，从 processed 无法也无需重算）
WAREHOUSE_ONLY_TABLES = {"bundler_sponsored_check.csv", "label_coverage.csv", "paymaster_type_mix.csv",
                         "payment_mode_mix.csv", "warehouse_row_counts.csv"}
needs_processed = pytest.mark.skipif(not (config.PROCESSED / "accounts.parquet").exists(), reason="没有 data/processed")


def _md5(path):
    return hashlib.md5(path.read_bytes()).hexdigest()


def _env():
    return dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")


def _analysis_outputs(root):
    tables = [p for p in (root / "outputs" / "tables").glob("*.csv") if p.name not in WAREHOUSE_ONLY_TABLES]
    return {p.relative_to(root).as_posix(): p for p in [*tables, *(root / "outputs" / "figures").glob("*.png")]}


def _clean_copy(tmp_path):
    dst = tmp_path / "repo"
    shutil.copytree(ROOT, dst, ignore=CLEAN_COPY_IGNORE)
    assert not (dst / "data" / "raw").exists() and not (dst / "data" / "warehouse.duckdb").exists()
    return dst


# ============================== 报告 / README：数字可追溯 ==============================
def test_docs_are_rendered_from_key_numbers_and_up_to_date():
    # 报告和 README 由模板 + key_numbers.csv 生成：已提交的文件必须等于"现在重新生成"的结果
    from src.report.render_docs import DOCS, load_values, render

    values = load_values()
    for template, output in DOCS:
        assert output.exists(), f"缺少 {output.name}：请运行 python run_all.py"
        expected = render(template.read_text(encoding="utf-8"), values)
        assert output.read_text(encoding="utf-8") == expected, f"{output.name} 过期了：请运行 python run_all.py"


def test_every_number_in_docs_is_traceable_to_key_numbers():
    # 模板里的数字只能是 {指标名:格式} 占位符（从 key_numbers.csv 填入）；
    # 手打的数字只允许 config.py 里的参数（日期、阈值、种子等），清单见 render_docs.allowed_literals()
    from src.report.render_docs import DOCS, load_values, render, untraced_numbers

    values = load_values()
    for template, _ in DOCS:
        marked = render(template.read_text(encoding="utf-8"), values, mark=True)
        assert untraced_numbers(marked) == [], f"{template.name} 里有不能追溯到 key_numbers 的数字"


def test_untraced_number_detector_catches_hand_typed_numbers():
    from src.report.render_docs import render, untraced_numbers

    marked = render("机器人占 {x:.1%}；窗口 2026-06-01 起；手打的 43.7% 不行，826,318 也不行", {"x": 0.4368}, mark=True)
    assert untraced_numbers(marked) == ["43.7%", "826,318"]


def test_template_conversions():
    from src.report.render_docs import render

    out = render("{a!p:+.1f}pp | {b!m:.1f} | {c!w:.1f} 万 | {d:,}", {"a": -0.005379, "b": -383.06, "c": 826318, "d": 5206926})
    assert out.endswith("-0.5pp | 383.1 | 82.6 万 | 5,206,926")


def test_allowed_literals_are_config_parameters_not_results():
    from src.report.render_docs import allowed_literals

    lits = allowed_literals()
    assert config.START_DATE in lits and config.END_DATE in lits and f"SEED = {config.SEED}" in lits
    key = pd.read_csv(config.KEY_NUMBERS_PATH, encoding="utf-8", dtype=str)
    results = {v for v in key["value"] if len(v.replace(".", "").replace("-", "")) >= 3}
    assert not any(r in lit for lit in lits for r in results), "白名单里混进了分析结果"


# ============================== data/processed：完整、可提交 ==============================
@needs_processed
def test_processed_has_every_view_and_every_file_is_small_enough():
    for rel in PROCESSED_VIEWS.values():
        assert list(config.PROCESSED.glob(rel)), rel
    files = [p for p in config.PROCESSED.rglob("*") if p.is_file()]
    assert files
    too_big = [(p.name, round(p.stat().st_size / 2**20, 1)) for p in files if p.stat().st_size >= MAX_FILE_MB * 2**20]
    assert too_big == []


def test_processed_and_outputs_are_not_git_ignored():
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("没有 git")
    for rel in ["data/processed/accounts.parquet", "data/processed/account_daily/month=2026-06.parquet",
                "outputs/tables/key_numbers.csv", "report/AA钱包链上增长分析报告.md"]:
        r = subprocess.run(["git", "check-ignore", "-q", rel], cwd=ROOT)
        assert r.returncode == 1, f"{rel} 被 .gitignore 排除了"
    for rel in ["data/raw/x.parquet", "data/warehouse.duckdb"]:
        assert subprocess.run(["git", "check-ignore", "-q", rel], cwd=ROOT).returncode == 0, rel


def test_tracked_files_are_under_50mb():
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("没有 git")
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    paths = [ROOT / p for p in out.decode("utf-8").split("\0") if p]
    assert [p.name for p in paths if p.exists() and p.stat().st_size >= MAX_FILE_MB * 2**20] == []


def test_gitattributes_normalizes_line_endings_and_marks_binaries():
    text = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    for line in ["* text=auto eol=lf", "*.png binary", "*.parquet binary", "*.duckdb binary"]:
        assert line in text


# ============================== 补充检查：内存上限、样例表 ==============================
def test_duckdb_memory_limit_env_override(monkeypatch):
    monkeypatch.setenv("AA_DUCKDB_MEMORY_LIMIT", "1GB")
    assert importlib.reload(config).DUCKDB_MEMORY_LIMIT == "1GB"
    monkeypatch.delenv("AA_DUCKDB_MEMORY_LIMIT")
    assert importlib.reload(config).DUCKDB_MEMORY_LIMIT == "4GB"


def test_sample_load_log_has_no_machine_specific_columns():
    # loaded_at（加载时间）和 raw_signature（文件修改时间）每次重建都会变 → git 里出现无意义的改动
    cols = pd.read_csv(config.SAMPLE / "load_log.csv", nrows=0).columns
    assert "loaded_at" not in cols and "raw_signature" not in cols
    from src.warehouse.export_processed import SAMPLE_EXCLUDE_COLUMNS

    assert set(SAMPLE_EXCLUDE_COLUMNS["load_log"]) == {"loaded_at", "raw_signature"}


# ============================== run_all ==============================
def test_run_all_exposes_main_and_uses_stable_nbconvert():
    import run_all

    assert callable(run_all.main)
    cmd = run_all.nbconvert_command(ROOT / "notebooks" / "01_bots_and_account_classes.ipynb")
    assert "--ExecutePreprocessor.record_timing=False" in cmd and "--inplace" in cmd
    assert [p.name[:2] for p in run_all.NOTEBOOKS] == ["01", "02", "03", "04"]
    assert all(p.exists() for p in run_all.NOTEBOOKS)


def test_run_all_full_mode_runs_pipeline_in_order():
    import run_all

    names = [name for name, _ in run_all.full_steps()]
    order = ["extract_onchain", "extract_contracts", "build_warehouse", "build_extra_processed"]
    assert [next(i for i, n in enumerate(names) if key in n) for key in order] == [0, 1, 2, 3]
    cmds = [cmd for _, cmd in run_all.full_steps()]
    assert any("--full" in c for c in cmds)
    assert all(c[0] == sys.executable for c in cmds)


@needs_processed
def test_from_processed_reproduces_outputs_in_clean_copy(tmp_path):
    repo = _clean_copy(tmp_path)
    subprocess.run([sys.executable, "-m", "src.analysis.run_analysis", "--from-processed"], cwd=repo, env=_env(),
                   check=True, capture_output=True)
    expected, produced = _analysis_outputs(ROOT), _analysis_outputs(repo)
    assert sorted(produced) == sorted(expected)
    # 数据表必须逐字节一致；图片换机器后字体宽度不同，自动裁边会让尺寸差几个像素，
    # 所以图片只检查：确实重新生成了、能正常读取、长宽各自相差不超过 3%
    diff = [rel for rel, p in expected.items()
            if _md5(p) != _md5(produced[rel]) and not (rel.endswith(".png") and _png_similar_size(p, produced[rel]))]
    assert diff == [], f"干净副本重跑结果与提交的不一致：{diff}"


def _png_similar_size(a, b, rel_tol=0.03):
    import matplotlib.image as mpimg

    x, y = mpimg.imread(a).shape, mpimg.imread(b).shape
    return all(abs(i - j) <= rel_tol * i for i, j in zip(x[:2], y[:2]))


@pytest.mark.slow
@needs_processed
@pytest.mark.skipif(os.environ.get("AA_RUN_SLOW") != "1", reason="完整 run_all（约 1–2 分钟）：设置 AA_RUN_SLOW=1 才跑")
def test_run_all_in_clean_copy_is_byte_identical(tmp_path):
    repo = _clean_copy(tmp_path)
    shutil.copytree(ROOT / "outputs", repo / "outputs")
    for p in _analysis_outputs(repo).values():          # 删掉分析产物（保留只有仓库构建才能生成的 5 张表）
        p.unlink()
    for p in [repo / "README.md", config.REPORT_PATH.relative_to(ROOT)]:
        (repo / p).unlink()
    subprocess.run([sys.executable, "run_all.py", "--from-processed"], cwd=repo, env=_env(), check=True,
                   capture_output=True)
    compare = {**_analysis_outputs(ROOT), "README.md": config.README_PATH,
               config.REPORT_PATH.relative_to(ROOT).as_posix(): config.REPORT_PATH,
               **{f"notebooks/{p.name}": p for p in (ROOT / "notebooks").glob("*.ipynb")}}
    diff = [rel for rel, p in compare.items() if _md5(p) != _md5(repo / rel)]
    assert diff == []


def test_heatmap_first_7702_row_is_labelled_by_first_cohort_day():
    # 自查复盘后补充：7702 队列从 7 月 1 日（周三）开始，第一行所在周的周一是 06-29，但这一行只含 7/1–7/5
    from src.analysis.report_retention import cohort_week_labels

    weeks = ["2026-06-29", "2026-07-06"]
    assert cohort_week_labels(weeks, "eoa_7702") == [config.COHORT_7702_START[5:], "07-06"]
    assert cohort_week_labels(["2026-06-01", "2026-06-08"], "smart_new") == ["06-01", "06-08"]

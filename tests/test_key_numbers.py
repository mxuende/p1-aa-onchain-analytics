"""key_numbers.csv 是报告/README 的唯一数字来源：重复运行要能安全覆盖、顺序稳定，每个数字都能按行列定位回来源表。"""
import pandas as pd
import pytest

from config import KEY_NUMBERS_PATH, ROOT
from src.common.key_numbers import kn, locate, upsert_key_numbers


def _row(metric, value, note=""):
    return {"metric": metric, "value": value, "unit": "个", "source_file": "outputs/tables/x.csv", "note": note}


def test_upsert_updates_in_place_and_appends(tmp_path):
    path = tmp_path / "key_numbers.csv"
    upsert_key_numbers([_row("a", 1), _row("b", 2)], path)
    upsert_key_numbers([_row("a", 10, "更新"), _row("c", 3)], path)
    df = pd.read_csv(path)
    assert df["metric"].tolist() == ["a", "b", "c"] and df["value"].tolist() == [10, 2, 3]


def test_upsert_is_idempotent_and_keeps_integers(tmp_path):
    path = tmp_path / "key_numbers.csv"
    upsert_key_numbers([_row("n", 500), _row("p", 0.45)], path)
    first = path.read_text(encoding="utf-8")
    upsert_key_numbers([_row("n", 500), _row("p", 0.45)], path)
    assert path.read_text(encoding="utf-8") == first and "n,500," in first


def test_upsert_requires_columns(tmp_path):
    with pytest.raises(ValueError):
        upsert_key_numbers([{"metric": "a", "value": 1}], tmp_path / "k.csv")


def test_kn_locates_exactly_one_row():
    df = pd.DataFrame({"segment": ["a", "a", "b"], "day_n": [1, 7, 1], "retention": [0.5, 0.25, 0.1],
                       "metric": ["x", "y", "z"]})
    row = kn("r", df, "retention", "比例", "f.csv", "说明", segment="a", day_n=7)
    assert row["value"] == 0.25 and row["source_row"] == "segment=a;day_n=7"
    assert locate(df, row["source_row"], row["source_col"]) == 0.25
    assert kn("m", df, "retention", "", "f.csv", "", metric="z")["value"] == 0.1   # 来源表里叫 metric 的列也能当条件
    with pytest.raises(ValueError):
        kn("bad", df, "retention", "", "f.csv", "", segment="a")                  # 匹配到 2 行 → 报错


def test_key_numbers_traceable_to_source_cells():
    """全局约束：每个关键数字都能按 source_row / source_col 在 source_file 里定位到同一个值。"""
    if not KEY_NUMBERS_PATH.exists():
        pytest.skip("尚未生成 key_numbers.csv（先运行 python -m src.analysis.run_analysis）")
    key = pd.read_csv(KEY_NUMBERS_PATH, encoding="utf-8", keep_default_na=False)
    assert key["metric"].is_unique
    bad = []
    for r in key.itertuples():
        src = pd.read_csv(ROOT / r.source_file, encoding="utf-8")
        cell = float(locate(src, r.source_row, r.source_col))
        if abs(cell - float(r.value)) > 5e-7 + 1e-9 * abs(cell):
            bad.append((r.metric, r.value, cell))
    assert bad == []

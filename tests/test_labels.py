"""测试：实体标注表的格式校验，以及查不到标注时的显示规则（不联网；联网核对用 build_labels.py --verify）。"""
import pandas as pd
import pytest

from config import ENTRYPOINTS
from src.labels import build_labels


def test_labels_csv_is_valid():
    labels = build_labels.all_labels()        # 读取时已校验：地址格式、角色、置信度、来源必须是 raw.githubusercontent.com
    assert set(ENTRYPOINTS) <= set(labels.loc[labels["role"] == "entrypoint", "address"])
    assert not labels.duplicated(["address", "role"]).any()
    assert (labels["source_url"].str.len() > 0).all()


def test_invalid_label_rejected(tmp_path):
    bad = tmp_path / "bad.csv"
    pd.DataFrame([{"address": "0x1234", "role": "factory", "entity": "X",
                   "source_url": "https://example.com/x", "confidence": "verified", "note": ""}]
                 ).to_csv(bad, index=False)
    with pytest.raises(ValueError):
        build_labels.load_labels(bad)


def test_unlabeled_display_name():
    labels = build_labels.all_labels()
    unknown = "0x5c328f3b5f117ffc693378a2c5b16c4f80f86295"
    assert build_labels.display_name(unknown, labels, "factory") == "unlabeled 0x5c32…6295"
    ep = "0x0000000071727de22e5e9d8baf0edac6f37da032"
    assert build_labels.display_name(ep, labels, "entrypoint") == "EntryPoint v0.7"

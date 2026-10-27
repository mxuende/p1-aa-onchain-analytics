"""测试：中文字体回退。没有任何 CJK 字体的机器上要给出明确警告，而不是默默画出方框乱码。"""
import warnings

import matplotlib
from matplotlib import font_manager

from src.common import plot_style


def test_finds_available_cjk_font():
    font = plot_style.setup_plot_style()
    installed = {f.name for f in font_manager.fontManager.ttflist}
    # 本机至少装了一个回退列表里的字体（容器里是 WenQuanYi Zen Hei）
    assert font in plot_style.CJK_FONT_FALLBACK
    assert font in installed
    assert matplotlib.rcParams["font.sans-serif"][0] == font
    assert matplotlib.rcParams["axes.unicode_minus"] is False


def test_warns_when_no_cjk_font(monkeypatch):
    monkeypatch.setattr(plot_style, "CJK_FONT_FALLBACK", ["Definitely Not A Font 123"])
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        font = plot_style.setup_plot_style()
    assert font is None
    assert any("中文字体" in str(w.message) for w in caught)


def test_palette_has_fixed_order():
    # 分类色按固定顺序使用，不循环生成新颜色
    assert len(plot_style.SERIES_COLORS) == 8
    assert plot_style.SERIES_COLORS[0] == "#257de0"

"""
统一的图表样式：中文字体回退 + 固定顺序的配色 + 弱化的网格和坐标轴。

解决什么问题：
- 中文图表在别人电脑上经常显示成方框（缺字体）。这里按顺序尝试常见中文字体，
  Windows / macOS / Linux 至少能命中一个；一个都没有时给出明确警告，而不是默默画出乱码；
- 所有图用同一套配色和样式，报告看起来是"一个系统"，也避免每张图各选各的颜色。
"""
import warnings

import matplotlib
from matplotlib import font_manager

# 中文字体回退顺序：Windows → Windows → macOS → Linux → Linux
CJK_FONT_FALLBACK = ["Microsoft YaHei", "SimHei", "PingFang SC", "WenQuanYi Zen Hei",
                     "Noto Sans CJK SC"]

# 分类色（按固定顺序使用，不要循环生成新颜色；超过 8 类就合并成"其他"）。
# 这套顺序已经过色盲可分辨性校验（来源：dataviz 规范的参考配色）。
SERIES_COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2",
                 "#ec4647"]
SEQUENTIAL_BLUE = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
TEXT_PRIMARY, TEXT_SECONDARY = "#191919", "#666666"
GRID, AXIS = "#e7e7e7", "#c2c2c2"


def find_cjk_font():
    """返回本机第一个可用的中文字体名；一个都没有就返回 None。"""
    installed = {f.name for f in font_manager.fontManager.ttflist}
    for name in CJK_FONT_FALLBACK:
        if name in installed:
            return name
    return None


def setup_plot_style():
    """设置 matplotlib 全局样式，返回实际使用的中文字体名（找不到返回 None 并警告）。"""
    font = find_cjk_font()
    if font is None:
        warnings.warn("没有找到可用的中文字体（" + " / ".join(CJK_FONT_FALLBACK) +
                      "），图中的中文可能显示为方框。请安装其中任意一个字体。", stacklevel=2)
    matplotlib.rcParams.update({
        "font.sans-serif": ([font] if font else []) + ["DejaVu Sans"],
        "font.family": "sans-serif",
        "axes.unicode_minus": False,          # 用中文字体时，负号要用普通减号，否则显示成方框
        "axes.prop_cycle": matplotlib.cycler(color=SERIES_COLORS),
        "axes.edgecolor": AXIS, "axes.labelcolor": TEXT_SECONDARY,
        "axes.titlecolor": TEXT_PRIMARY, "axes.grid": True, "grid.color": GRID,
        "grid.linewidth": 0.6, "axes.spines.top": False, "axes.spines.right": False,
        "xtick.color": TEXT_SECONDARY, "ytick.color": TEXT_SECONDARY,
        "lines.linewidth": 2.0, "figure.dpi": 110, "savefig.dpi": 150,
        "savefig.bbox": "tight", "figure.facecolor": "white",
    })
    return font

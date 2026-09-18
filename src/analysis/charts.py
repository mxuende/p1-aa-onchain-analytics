"""图表的公共部分：样式、保存、地址显示名、百分比格式。

解决什么问题：所有图用同一套样式（src/common/plot_style.py，含中文字体回退）和同一套规则（dataviz 规范）：
- 标题直接写结论（读者只看标题也知道"所以呢"），副标题写口径和数据来源；
- 分类色按固定顺序取用、同一实体在不同图里颜色不变；强调一个系列时其余用灰色；
- 一张图只有一个 y 轴（不画双坐标轴），量纲不同就拆成上下两张小图；
- 地址显示为标签名，没有标签的显示 "unlabeled 0x1234…abcd"（factory 是"账户实现"，不是 App）。
"""
import logging

import matplotlib
import matplotlib.pyplot as plt
import pandas as pd

from config import FIGURES, ZERO_ADDRESS
from src.common.plot_style import SERIES_COLORS, TEXT_SECONDARY, setup_plot_style
from src.labels.build_labels import short_address

GRAY = "#b8b8b8"          # 弱化（背景/对照）系列
BLUE, ORANGE = SERIES_COLORS[0], SERIES_COLORS[1]
SPECIAL_NAMES = {"eoa_7702": "EOA + 7702 委托（无 factory）", "existing": "存量账户（实现未知）",
                 ZERO_ADDRESS: "无 paymaster"}


def setup():
    """全局样式 + 只画水平网格线（竖线对时间轴/柱状图是噪音）+ 关掉字体粗细的提示信息。"""
    logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
    font = setup_plot_style()
    matplotlib.rcParams["axes.grid.axis"] = "y"
    matplotlib.rcParams["axes.axisbelow"] = True      # 网格线压在柱子下面，不切断柱子
    return font


def labeler(con, role):
    """返回一个函数：地址 → 显示名（有标签用标签，没有显示 unlabeled 0x1234…abcd）。"""
    labels = con.execute("SELECT address, entity FROM entity_labels WHERE role = ?", [role]).df()
    names = dict(zip(labels["address"], labels["entity"]))

    def name(address):
        if address in SPECIAL_NAMES:
            return SPECIAL_NAMES[address]
        if not isinstance(address, str):
            return "未知"
        return names.get(address, f"unlabeled {short_address(address)}")
    return name


def pct(x, digits=1):
    return f"{100 * x:.{digits}f}%"


def finish(fig, ax, title, subtitle, tight=True):
    """标题（结论）+ 副标题（口径/来源），左对齐。"""
    ax.set_title(title, loc="left", fontsize=13, pad=26)
    ax.text(0, 1.02, subtitle, transform=ax.transAxes, fontsize=9, color=TEXT_SECONDARY, va="bottom")
    if tight:
        fig.tight_layout()


def save(fig, name):
    FIGURES.mkdir(parents=True, exist_ok=True)
    path = FIGURES / name
    fig.savefig(path, metadata={"Software": None})   # 不写软件版本，重跑时文件更稳定
    plt.close(fig)
    return path


def weekly(df, date_col, value_cols, how="sum"):
    """按周（周一开始）汇总，用于把每日的锯齿曲线变平滑；不满 7 天的周（窗口最后几天）丢掉，免得最后一根柱子"假性下跌"。

    df 必须每天一行。
    """
    d = df.copy()
    d["week"] = pd.to_datetime(d[date_col]).dt.to_period("W-SUN").dt.start_time
    out = d.groupby("week").agg(**{c: (c, how) for c in value_cols}, n_days=(date_col, "size")).reset_index()
    return out[out["n_days"] == 7].drop(columns="n_days").reset_index(drop=True)

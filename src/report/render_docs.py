"""报告和 README 的生成器：模板 + key_numbers.csv → Markdown。

背景：
    报告里的数字如果是手打的，数据一更新、口径一修正，报告就悄悄过期了，而且没人发现。
    所以报告和 README 都写成模板：数字一律写成 {指标名:格式} 占位符，从 outputs/tables/key_numbers.csv 填入。
    再用 untraced_numbers() 扫一遍生成结果：除了占位符填进来的数字，只允许 allowed_literals() 里
    来自 config.py 的参数（分析窗口日期、随机种子、机器人规则阈值、EntryPoint 版本号等）。出现任何别的数字就报错——
    这样"报告里的每个数字都能追溯到 key_numbers.csv"是被测试保证的，而不是靠自觉。

模板语法（就是 Python 的 str.format，另加 3 个换算）：
    {bots_smart_new_share:.1%}            → 43.7%
    {q5_matched_estimate!p:+.1f}pp        → -0.5pp（!p = 乘 100：比例差写成百分点）
    {q7_profit_eth_total!m:,.0f}          → 383（!m = 取绝对值：表里存的是 -383，"亏损 383 ETH"更好读）
    {eoa_7702_senders!w:.1f} 万           → 82.6 万（!w = 除以 1 万）
    {{ 和 }} 表示字面的花括号。
"""
import inspect
import re
import string
from pathlib import Path

import pandas as pd

import config
from src.analysis.causal import mixed_factories
from src.analysis.report_retention import ep_rows

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
DOCS = [(TEMPLATES_DIR / "README.md", config.README_PATH),
        (TEMPLATES_DIR / "report.md", config.REPORT_PATH),
        (TEMPLATES_DIR / "README_EN.md", config.README_EN_PATH)]
GENERATED_NOTE = ("<!-- 本文件由 python run_all.py 自动生成：模板在 src/report/templates/，"
                  "数字来自 outputs/tables/key_numbers.csv。请改模板，不要直接改本文件。 -->\n")
MARK_START, MARK_END = "\x00", "\x01"           # 标记"由占位符填入"的数字，只在检查时使用


def load_values(path=config.KEY_NUMBERS_PATH):
    """key_numbers.csv → {指标名: 数值}。整数保持整数（格式化成 "40,000" 而不是 "40,000.0"）。"""
    table = pd.read_csv(path, encoding="utf-8", dtype=str, keep_default_na=False)
    return {m: int(v) if re.fullmatch(r"-?\d+", v) else float(v) for m, v in zip(table["metric"], table["value"])}


class _Formatter(string.Formatter):
    CONVERSIONS = {"m": abs, "p": lambda v: 100 * v, "w": lambda v: v / 10_000}

    def __init__(self, mark):
        super().__init__()
        self.mark = mark

    def convert_field(self, value, conversion):
        if conversion in self.CONVERSIONS:
            return self.CONVERSIONS[conversion](value)
        return super().convert_field(value, conversion)

    def format_field(self, value, format_spec):
        text = format(value, format_spec)
        return f"{MARK_START}{text}{MARK_END}" if self.mark else text


def config_values():
    """模板里可以用的 config.py 参数（大写占位符），例如 {START_DATE}、{RUNTIME_EXTRACT}：它们是设定，不是分析结果。"""
    return {"START_DATE": config.START_DATE, "END_DATE": config.END_DATE, "SEED": config.SEED,
            "COHORT_7702_START": config.COHORT_7702_START, "CONTRACTS_SINCE": config.CONTRACTS_SINCE,
            **{f"RUNTIME_{k.upper()}": v for k, v in config.RUNTIME_NOTES.items()}}


def render(template, values, mark=False):
    """把模板里的 {指标名:格式} 换成 key_numbers 的数值（大写的 {参数} 换成 config 的设定）。
    mark=True 时给填入的数字加上标记（供检查用）。"""
    return GENERATED_NOTE + _Formatter(mark).vformat(template, (), {**config_values(), **values})


def _default(func, name):
    return inspect.signature(func).parameters[name].default


def allowed_literals():
    """允许直接写在模板里的数字：标准编号、版本号、config.py / 规则代码里的参数，都不是分析结果。"""
    lo, hi, min_arm = (_default(mixed_factories, k) for k in ("lo", "hi", "min_arm"))
    first, last = int(config.START_DATE[5:7]), int(config.END_DATE[5:7])
    versions = sorted({v["version"] for v in config.ENTRYPOINTS.values()})
    return [
        # 标准与版本号（名字的一部分，不是数字结论）
        "ERC-4337", "EIP-7702", "ERC-20", "7702", "type-4", "Uniswap V3", *versions, "v0.8+",
        *[f"Q{i}" for i in range(1, 9)], *[f"D{n}" for n in config.RETENTION_DAYS], "r30", "R30",
        # 分析窗口、队列起点、合约表起点、随机种子
        config.START_DATE, config.END_DATE, config.COHORT_7702_START, config.CONTRACTS_SINCE,
        f"SEED = {config.SEED}",
        *[f"{config.START_DATE[:4]}-{m:02d}" for m in range(first, last + 1)], *[f"{m} 月" for m in range(first, last + 1)],
        # 单位经济的"代付前 N 笔"
        *[f"前 {n} 笔" for n in config.UNIT_ECON_N],
        # 机器人规则阈值（config.py）
        f"≥ {config.BOT_BURST_MIN_ACCOUNTS} 个", f"≥ {config.BOT_BURST_MULTIPLE:g} 倍", f"{config.BOT_BURST_RETURN_DAYS} 天内",
        f"≤ {config.BOT_BURST_MAX_RETURN:.0%}", f"≥ {config.BOT_HF_MIN_OPS_PER_DAY} 笔",
        f"< {config.BOT_METRONOME_MAX_CV:g}",
        # Q5 共同支撑的门槛（causal.mixed_factories 的默认参数）、Q3 同口径比较的样本门槛（report_retention.ep_rows）
        f"{lo:.0%}–{hi:.0%}", f"≥ {min_arm} 人", f"≥ {_default(ep_rows, 'min_n'):,}",
        # HHI 的取值范围（定义）、提交文件大小上限、作者的 Python 版本、运行时间说明
        "0–10,000", f"< {config.MAX_COMMIT_FILE_MB}MB", "actualGasCost = 0", "web3", "UTF-8", "S3",
        # 指标定义里的参数：gas 价格情景（P10/P90 分位）、r30 的窗口、置信水平、"成本最高的 1%"、单价单位
        "P10", "P90", "30 天", "95% 区间", "成本最高的 1% 账户", "每 10 亿 gas", "Python 3.13", *config.RUNTIME_NOTES.values(),
    ]


def untraced_numbers(marked):
    """返回 marked（render(..., mark=True) 的结果）里不能追溯到 key_numbers 的数字。"""
    text = re.sub(f"{MARK_START}.*?{MARK_END}", " ", marked, flags=re.S)   # 占位符填入的数字
    text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)                     # HTML 注释
    text = re.sub(r"```.*?```", " ", text, flags=re.S)                      # 代码块（命令、目录图）
    text = re.sub(r"`[^`\n]*`", " ", text)                                  # 行内代码（文件名、地址、函数名）
    text = re.sub(r"\]\([^)]*\)", "]", text)                                # 链接地址（图片文件名）
    text = re.sub(r"^(#+\s*)\d+\.\s", r"\1", text, flags=re.M)              # 章节编号 "## 1. "
    text = re.sub(r"^(\s*)\d+\.\s", r"\1", text, flags=re.M)                # 有序列表编号 "1. "
    for literal in sorted(allowed_literals(), key=len, reverse=True):
        text = text.replace(literal, " ")
    return [t.rstrip(".,") for t in re.findall(r"\d[\d,.]*%?", text)]


def render_all():
    """生成 README.md 和报告；有不能追溯的数字就报错（不写文件）。"""
    values = load_values()
    for template_path, output in DOCS:
        template = template_path.read_text(encoding="utf-8")
        bad = untraced_numbers(render(template, values, mark=True))
        if bad:
            raise ValueError(f"{template_path.name} 里有不能追溯到 key_numbers.csv 的数字：{bad}")
        output.parent.mkdir(parents=True, exist_ok=True)
        text = render(template, values)
        output.write_text(text, encoding="utf-8", newline="\n")   # 统一 \n：Windows 上也和 git 一致
    return [output for _, output in DOCS]


if __name__ == "__main__":
    for path in render_all():
        print(f"已生成 {path.relative_to(config.ROOT).as_posix()}")

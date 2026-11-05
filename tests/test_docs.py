"""报告、README、docs 的"质量门槛"测试：结构、措辞、诚实标注、Windows 兼容。

- 报告先给结论（对 Aurora Wallet 的建议），每个分析章节按"发现 → 证据 → 对 Aurora Wallet 的建议 → 预期影响 → 局限"写；
- 措辞：bundler_sponsored 只能写成"gas 由 bundler 垫付"，不能说成 App 代付；代付与留存只说"相关"，不说"导致"；
- 公开仓库不能出现禁用词（扫描 README、报告、docs、代码、SQL、notebook、结果表、样例数据）；
- 自查复盘后补充的问题：文档里不能再有无法追溯的数字、文档与代码的口径要一致。
"""
import json
import re

import pytest

import config

ROOT = config.ROOT
SECTIONS = ["结论与对 Aurora Wallet 的建议", "Q8 机器人与刷量", "Q1 市场规模与 EIP-7702", "Q2 账户实现集中度", "Q3 留存",
            "Q4 gas 代付的单位经济", "Q5 代付与留存", "Q6 可靠性", "Q7 Bundler 市场", "数据血缘与可复现性", "局限"]
ANALYSIS_SECTIONS = SECTIONS[1:9]
SO_WHAT = ["先看结果", "依据", "给 Aurora Wallet 的建议", "预计效果", "需要注意"]
# 禁用词用 unicode 转义编码，避免本测试文件自己出现这些词；扫描时不区分大小写
BANNED = [
    "\u8d4c",
    "\u535a\u5f69",
    "\u0063\u0061\u0073\u0069\u006e\u006f",
    "\u0067\u0061\u006d\u0062\u006c",
    "\u0062\u0061\u0063\u0063\u0061\u0072\u0061\u0074",
    "\u767e\u5bb6\u4e50",
    "\u8f6e\u76d8",
    "\u0072\u006f\u0075\u006c\u0065\u0074\u0074\u0065",
    "\u5e84\u5bb6",
    "\u0068\u006f\u0075\u0073\u0065\u0020\u0065\u0064\u0067\u0065",
    "\u0068\u006f\u0075\u0073\u0065\u0065\u0064\u0067\u0065",
    "\u4e0b\u6ce8",
    "\u5f69\u7968",
    "\u8001\u864e\u673a",
    "\u771f\u4eba\u89c6\u8baf",
]


def _report():
    return config.REPORT_PATH.read_text(encoding="utf-8")


def _readme():
    return config.README_PATH.read_text(encoding="utf-8")


def _h2(text):
    return [re.sub(r"^\d+\.\s*", "", h).strip() for h in re.findall(r"^## (.+)$", text, flags=re.M)]


def _section(text, name):
    chunks = re.split(r"^## ", text, flags=re.M)
    return next(c for c in chunks if re.sub(r"^\d+\.\s*", "", c.split("\n", 1)[0]).startswith(name))


# ============================== 报告结构 ==============================
def test_report_starts_with_recommendations_and_has_sections_in_order():
    headings = _h2(_report())
    assert headings[0].startswith(SECTIONS[0]), f"第一个章节应该是结论与建议：{headings[:2]}"
    positions = [next(i for i, h in enumerate(headings) if h.startswith(s)) for s in SECTIONS]
    assert positions == sorted(positions), "章节顺序不对"


def test_recommendations_cover_entrypoint_sponsorship_bots_and_ab_test():
    first = _section(_report(), SECTIONS[0])
    for phrase in ["EntryPoint", "7702", "代付", "预算", "机器人", "A/B", "随机"]:
        assert phrase in first, phrase


@pytest.mark.parametrize("name", ANALYSIS_SECTIONS)
def test_each_analysis_section_answers_so_what(name):
    body = _section(_report(), name)
    idx = [body.find(label) for label in SO_WHAT]
    assert -1 not in idx, f"「{name}」缺少 {SO_WHAT[idx.index(-1)]}"
    assert idx == sorted(idx), f"「{name}」没有按 发现→证据→建议→预期影响→局限 的顺序"
    assert re.search(r"!\[[^\]]*\]\(\.\./outputs/figures/[^)]+\.png\)", body), f"「{name}」没有嵌入图"


def test_report_references_every_figure_and_links_exist():
    text = _report()
    links = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", text)
    for link in links:
        assert (config.REPORT_PATH.parent / link).resolve().exists(), link
    for fig in config.FIGURES.glob("*.png"):          # 每张图都在报告里用到
        assert fig.name in text, fig.name


def test_report_discloses_honestly():
    text = _report()
    for phrase in ["真实", "相关 ≠ 因果", "authorization_list", "existing_unverified", "v0.8+",
                   "同一家", "链下", "右删失", "factory ≠ App"]:
        assert phrase in text, phrase


def test_seven_702_sensitivity_reports_both_rules():
    body = _section(_report(), "Q1 市场规模与 EIP-7702")
    assert "只认 v0.8+" in body and "放宽" in body
    assert body.count("|") > 20                       # 两套规则对照表


# ============================== README 首屏 ==============================
def _first_screen(text):
    return text[: text.find("## ", text.find("## ") + 3)]   # 第二个二级标题之前


def test_readme_first_screen():
    text = _readme()
    first = _first_screen(text)
    assert "真实链上数据" in first and "Aurora Wallet" in first and "虚构" in first
    template = (ROOT / "src" / "report" / "templates" / "README.md").read_text(encoding="utf-8")
    assert len(re.findall(r"\{[a-z0-9_]+(?:![a-z])?:[^}]*\}", _first_screen(template))) >= 4, "首屏至少 4 个关键数字"


def test_readme_has_skills_table_figures_reproducibility_and_map():
    text = _readme()
    for phrase in ["增长/留存指标体系", "专题分析", "统计/因果推断", "SQL", "Python", "可视化", "网安视角的机器人识别",
                   "pip install -r requirements.txt", "python run_all.py", "--from-processed", "--full",
                   "AWS_CA_BUNDLE", "HTTPS_PROXY", "AA_DUCKDB_MEMORY_LIMIT", "技术栈", "仓库地图", "局限",
                   "AA钱包链上增长分析报告.md"]:
        assert phrase in text, phrase
    figures = re.findall(r"!\[[^\]]*\]\((outputs/figures/[^)]+)\)", text)
    assert 3 <= len(figures) <= 4, figures
    for f in figures:
        assert (ROOT / f).exists(), f


# ============================== 措辞 ==============================
def _public_texts():
    """公开仓库里所有给人看的文字（tests/ 除外：这里要写出禁用词清单）。"""
    paths = [config.README_PATH, config.README_EN_PATH, config.REPORT_PATH, ROOT / "config.py", ROOT / "run_all.py",
             ROOT / "requirements.txt", *ROOT.glob("docs/*.md"), *ROOT.glob("src/**/*.py"),
             *ROOT.glob("src/**/*.md"), *ROOT.glob("src/**/*.csv"), *ROOT.glob("sql/*.sql"),
             *ROOT.glob("outputs/tables/*.csv"), *ROOT.glob("data/sample/*.csv")]
    for path in paths:
        yield path.name, path.read_text(encoding="utf-8")
    for nb in ROOT.glob("notebooks/*.ipynb"):
        for cell in json.loads(nb.read_text(encoding="utf-8"))["cells"]:
            yield nb.name, "".join(cell["source"])
            for out in cell.get("outputs", []):            # 只扫文字输出，不扫图片的 base64
                yield nb.name, "".join(out.get("text", "")) + "".join(out.get("data", {}).get("text/plain", ""))


def test_no_banned_wording():
    """禁用词扫描"""
    hits = [(name, word) for name, text in _public_texts() for word in BANNED if word in text.lower()]
    assert hits == []


def test_bundler_sponsored_is_never_called_app_sponsorship():
    # bundler_sponsored = 没有 paymaster 且 actualGasCost = 0：gas 由 bundler 垫付，不是 App/平台代付
    for text in (_report(), _readme()):
        assert "gas 由 bundler 垫付" in text
    bad = ["bundler 代付", "bundler_sponsored（代付", "bundler_sponsored 代付", "bundler 赞助"]
    hits = [(name, b) for name, text in _public_texts() for b in bad if b in text]
    assert hits == []


def test_correlation_not_causation_wording():
    q5 = _section(_report(), "Q5 代付与留存")
    assert "相关 ≠ 因果" in q5 and "随机" in q5
    # 只扫叙事文字（README、报告、结论表）：代码注释和方法论里有"不假设代付能提高留存"这样的否定句，不算过度声称
    from src.analysis.conclusions import conclusions

    narrative = [_report(), _readme(), conclusions().to_string()]
    overclaims = ["代付提高了留存", "代付能提高留存", "代付导致", "7702 导致", "账户类型导致留存"]
    assert [o for text in narrative for o in overclaims if o in text] == []


def test_q5_wording_is_precise_about_disagreement():
    # 自查复盘后补充：不控制首日操作数时"结论不变"太含糊；要说清楚"匹配和回归的分歧在两套规格下都存在"
    from src.analysis.conclusions import conclusions

    q5 = conclusions().set_index("问题").loc["Q5 代付与留存（观察性）"]
    text = " ".join(q5.astype(str))
    assert "结论不变" not in text
    assert "两套规格下都" in text
    assert "两套规格下都" in _section(_report(), "Q5 代付与留存")


# ============================== 补充检查：文档可追溯、文档 = 代码 ==============================
def test_no_untraceable_numbers_left_in_docs_and_code_comments():
    texts = [p.read_text(encoding="utf-8") for p in [*ROOT.glob("docs/*.md"), *ROOT.glob("src/**/*.py"),
                                                   *ROOT.glob("src/**/*.sql")]]
    for phrase in ["70–80%", "70-80%", "7.5e16", "7.5e+16"]:
        assert not any(phrase in t for t in texts), phrase


def test_fee_collector_rule_in_docs_matches_code():
    # derived.py 的 collectors：count(DISTINCT sender) 统计任意 ERC-20 转入的不同账户；另要求稳定币转账笔数 ≥ 阈值
    code = (ROOT / "src" / "warehouse" / "derived.py").read_text(encoding="utf-8")
    assert "count(DISTINCT sender) >= {RECEIVER_MIN_SENDERS} AND count(stable_usd) >= {RECEIVER_MIN_SENDERS}" in code
    doc = (ROOT / "docs" / "methodology.md").read_text(encoding="utf-8")
    assert "≥20 个不同 bundler_sponsored 账户的稳定币" not in doc
    assert "（任意 ERC-20）" in doc and "稳定币转账 ≥ 20 笔" in doc


def test_memory_limit_is_documented():
    for text in (_readme(), (ROOT / "docs" / "methodology.md").read_text(encoding="utf-8")):
        assert "AA_DUCKDB_MEMORY_LIMIT" in text


# ============================== Windows / 可复现 ==============================
def test_code_is_windows_safe():
    # 不写死本机路径、run_all 只用 pathlib；所有 .py 的 open()/read_text()/write_text() 都写明 UTF-8
    for path in [ROOT / "run_all.py", ROOT / "config.py", *ROOT.glob("src/**/*.py")]:
        text = path.read_text(encoding="utf-8")
        assert "/home/" not in text and "C:\\" not in text, path.name
        for call in re.findall(r"\b(?:open|read_text|write_text)\([^)]*\)", text):
            assert "encoding" in call or "rb" in call or "wb" in call, f"{path.name}: {call}"
    run_all = (ROOT / "run_all.py").read_text(encoding="utf-8")
    assert "os.path" not in run_all and "PYTHONUTF8" in run_all


def test_csv_writers_use_unix_newlines():
    # Windows 上 pandas 默认写 \r\n；统一写 \n，重跑结果在各系统上逐字节相同
    for rel in ["src/analysis/run_sql.py", "src/common/key_numbers.py"]:
        text = (ROOT / rel).read_text(encoding="utf-8")
        for call in re.findall(r"\.to_csv\([^)]*\)", text):
            assert 'lineterminator="\\n"' in call, f"{rel}: {call}"


def test_notebooks_have_no_timing_metadata_and_no_errors():
    for nb in ROOT.glob("notebooks/*.ipynb"):
        for cell in json.loads(nb.read_text(encoding="utf-8"))["cells"]:
            assert "execution" not in cell.get("metadata", {}), nb.name
            for out in cell.get("outputs", []):
                assert out.get("output_type") != "error", nb.name
                assert out.get("name") != "stderr", nb.name


def test_nb02_entrypoint_table_uses_same_filter_as_chart():
    # 自查复盘后补充：nb02 的"账户类别 × EntryPoint"表打印了 D30 可观察 < 1000 的小组，和图的口径不一致
    nb = json.loads((ROOT / "notebooks" / "02_market_concentration_retention.ipynb").read_text(encoding="utf-8"))
    sources = ["".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"]
    assert not any("first_op_entry_point" in s and "ep_rows" not in s for s in sources)
    assert any("ep_rows(" in s for s in sources)

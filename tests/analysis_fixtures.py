"""测试用的手工小库：几行到几千行的 accounts / account_daily / sender_contracts / account_op_gaps /
account_first_ops / day_meta。

为什么手工造：留存、HHI、机器人规则这些"口径"类逻辑，最可靠的验证方法是在一个能笔算出答案的小例子上跑，
再和笔算结果逐个比较。列名、类型与 data/processed 里的同名表一致（见 docs/data_dictionary.md）。
"""
from datetime import date, datetime, timedelta

import pandas as pd

from src.analysis.db import new_connection

ZERO = "0x" + "0" * 40
ACCOUNT_COLS = ["sender", "deploy_date", "factory", "deploy_paymaster", "deploy_entry_point_version",
                "first_op_date", "first_op_ts", "first_op_entry_point_version", "first_op_paymaster",
                "first_op_payment_mode", "first_op_success", "n_userops", "n_active_days", "last_op_date"]


def day(s):
    return date.fromisoformat(s)


def calendar(start, end):
    d0, d1 = day(start), day(end)
    return pd.DataFrame({"date": [d0 + timedelta(days=i) for i in range((d1 - d0).days + 1)]})


def account(sender, first_op, deploy=None, factory=None, paymaster=ZERO, version="v0.7", mode="self_paid"):
    """accounts 表的一行；deploy 不为空 = 窗口内部署过（smart_new）。"""
    fo = day(first_op)
    return {"sender": sender, "deploy_date": day(deploy) if deploy else None, "factory": factory,
            "deploy_paymaster": paymaster if deploy else None, "deploy_entry_point_version": version if deploy else None,
            "first_op_date": fo, "first_op_ts": datetime(fo.year, fo.month, fo.day, 12), "first_op_entry_point_version": version,
            "first_op_paymaster": paymaster, "first_op_payment_mode": mode, "first_op_success": True,
            "n_userops": 1, "n_active_days": 1, "last_op_date": fo}


def activity(sender, d, n_userops=1, n_success=None, version="v0.7"):
    """account_daily 表的一行。"""
    n_success = n_userops if n_success is None else n_success
    dd = day(d)
    return {"date": dd, "sender": sender, "n_userops": n_userops, "n_success": n_success, "n_sponsored": 0,
            "n_token_paid": 0, "n_self_paid": n_userops, "n_bundler_sponsored": 0, "gas_cost_eth": 0.0001 * n_userops,
            "gas_cost_usd": 0.3 * n_userops, "first_ts": datetime(dd.year, dd.month, dd.day, 1),
            "last_ts": datetime(dd.year, dd.month, dd.day, 2), "first_paymaster": ZERO, "entry_point_version": version}


SCHEMAS = {   # 与 data/processed 同名表的列和类型一致（显式建表：空表也有正确的类型）
    "accounts": "sender VARCHAR, deploy_date DATE, factory VARCHAR, deploy_paymaster VARCHAR, "
                "deploy_entry_point_version VARCHAR, first_op_date DATE, first_op_ts TIMESTAMP, "
                "first_op_entry_point_version VARCHAR, first_op_paymaster VARCHAR, first_op_payment_mode VARCHAR, "
                "first_op_success BOOLEAN, n_userops BIGINT, n_active_days BIGINT, last_op_date DATE",
    "account_daily": "date DATE, sender VARCHAR, n_userops BIGINT, n_success BIGINT, n_sponsored BIGINT, "
                     "n_token_paid BIGINT, n_self_paid BIGINT, n_bundler_sponsored BIGINT, gas_cost_eth DOUBLE, "
                     "gas_cost_usd DOUBLE, first_ts TIMESTAMP, last_ts TIMESTAMP, first_paymaster VARCHAR, "
                     "entry_point_version VARCHAR",
    "day_meta": "date DATE",
    "sender_contracts": "address VARCHAR, created_ts TIMESTAMP, created_block BIGINT",
    "account_op_gaps": "sender VARCHAR, n_gaps BIGINT, mean_gap_s DOUBLE, sd_gap_s DOUBLE, median_gap_s DOUBLE",
    "account_first_ops": "sender VARCHAR, n_ops BIGINT, "
                         + "".join(f"cost_usd_n{n} DOUBLE, " for n in (1, 3, 5, 10, 20))
                         + "".join(f"gas_used_n{n} DOUBLE, " for n in (1, 3, 5, 10, 20))
                         + "n_invalid_gas BIGINT, first_op_in_type4_tx BOOLEAN, first_op_nonce_zero BOOLEAN",
}


def first_ops(accounts, type4=()):
    """account_first_ops：每个账户一行，成本全 0；type4 里的 sender 首笔 UserOp 落在 type-4 交易里。"""
    zeros = {f"{k}_n{n}": 0.0 for k in ("cost_usd", "gas_used") for n in (1, 3, 5, 10, 20)}
    return pd.DataFrame([{"sender": a["sender"], "n_ops": a["n_userops"], **zeros, "n_invalid_gas": 0,
                          "first_op_in_type4_tx": a["sender"] in set(type4), "first_op_nonce_zero": True}
                         for a in accounts])


def make_db(accounts, daily, cal, contracts=(), gaps=(), type4=()):
    """把各表写进一个内存 DuckDB（表名和 data/processed 的视图名一致）。"""
    con = new_connection()
    data = {"accounts": pd.DataFrame(accounts, columns=ACCOUNT_COLS),
            "account_daily": pd.DataFrame(daily, columns=list(activity("x", "2026-06-01").keys())),
            "day_meta": cal,
            "sender_contracts": pd.DataFrame(list(contracts), columns=["address", "created_ts", "created_block"]),
            "account_op_gaps": pd.DataFrame(list(gaps), columns=["sender", "n_gaps", "mean_gap_s", "sd_gap_s",
                                                                 "median_gap_s"]),
            "account_first_ops": first_ops(accounts, type4)}
    for name, df in data.items():
        con.execute(f"CREATE TABLE {name} ({SCHEMAS[name]})")
        if len(df):
            con.register("_tmp", df)
            con.execute(f"INSERT INTO {name} SELECT * FROM _tmp")
            con.unregister("_tmp")
    return con


def bot_example_db():
    """机器人规则的构造样例（窗口 2026-06-01 ~ 07-31）。每类账户的预期结果写在注释里。"""
    cal = calendar("2026-06-01", "2026-07-31")
    accts, daily, gaps = [], [], []
    days = [str(d) for d in cal["date"]]

    def new(prefix, i, d, factory=None, pm=ZERO, deploy=True, version="v0.7", returns=False):
        s = f"{prefix}{i:05d}"
        accts.append(account(s, d, deploy=d if deploy else None, factory=factory, paymaster=pm, version=version))
        daily.append(activity(s, d, version=version))
        if returns:
            daily.append(activity(s, str(day(d) + timedelta(days=3)), version=version))
        return s

    for k, d in enumerate(days):
        for j in range(2):                                    # 三个 factory 平时每天各开 2 个号
            new("bot_base", k * 2 + j, d, "0xfacbot")
            new("camp_base", k * 2 + j, d, "0xfaccamp")
            new("late_base", k * 2 + j, d, "0xfaclate")
        for j in range(320):                                  # 稳定的大 factory：每天 320 个、都不回来
            new("steady", k * 320 + j, d, "0xfacsteady")       # → 不标记（量大但不是"突发"：只有平时的 1 倍）
        for j in range(3):                                    # 7702 账户平时每天 3 个（无 paymaster）
            new("e7702_base", k * 3 + j, d, deploy=False, version="v0.8")
    for i in range(400):
        new("bot", i, "2026-06-10", "0xfacbot")                         # → burst（400 个、平时 2 个、0% 回来）
        new("camp", i, "2026-06-15", "0xfaccamp", returns=i % 2 == 0)   # → 不标记（50% 在 7 天内回来）
        new("late", i, "2026-07-28", "0xfaclate")                       # → 不标记（开户后 7 天超出窗口，看不出来）
        new("e7702burst", i, "2026-06-20", pm="0xpm7702", deploy=False, version="v0.8")  # → burst（7702 也适用）
    # 规则 2 高频：hf_yes 某天 150 笔 → 标记；hf_no 最多 99 笔 → 不标记（两者都是存量账户，没有部署记录）
    for s, n in (("hf_yes", 150), ("hf_no", 99)):
        accts.append(account(s, "2026-06-05"))
        daily.append(activity(s, "2026-06-05", n_userops=n))
    # 规则 3 节拍器：metro_yes 20 个间隔、cv≈0.017 → 标记；metro_noisy cv=0.8、metro_few 只有 5 个间隔 → 不标记
    for s, n_gaps, sd in (("metro_yes", 20, 60.0), ("metro_noisy", 20, 2880.0), ("metro_few", 5, 10.0)):
        accts.append(account(s, "2026-06-05"))
        daily.append(activity(s, "2026-06-05"))
        gaps.append({"sender": s, "n_gaps": n_gaps, "mean_gap_s": 3600.0, "sd_gap_s": sd, "median_gap_s": 3600.0})
    return make_db(accts, daily, cal, gaps=gaps)

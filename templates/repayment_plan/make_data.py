"""生成还款计划演示库（全部虚构）。已有文件时拒绝覆盖。

用法：python templates/repayment_plan/make_data.py [输出路径] [--clean]
--clean 只写入正常借据。
"""
from __future__ import annotations

import argparse
import sqlite3
from contextlib import closing
from fractions import Fraction
from math import floor
from pathlib import Path

ANNUITY, EQUAL = "等额本息", "等额本金"
# 借据号: (放款本金/分, 年利率/万分数, 期数, 还款方式)
NORMAL = {
    "T01": (1_200_000, 1200, 6, ANNUITY),    # 无尾差
    "T02": (1_200_000, 1200, 6, EQUAL),      # 本金整除
    "T03": (1_000_000, 1200, 12, ANNUITY),   # 尾差 -2 分
    "T04": (1_000_000, 1200, 6, EQUAL),      # 本金除不尽
}
_BASE = NORMAL["T01"]
ERRORS = {
    "E01": (_BASE, "末期本金和期供各少 1 分"),
    "E02": (_BASE, "第 3 期利息多 1 分，期供不变"),
    "E03": (_BASE, "第 3 期利息和期供各多 1 分"),
    "E04": (_BASE, "删掉第 3 期"),
    "E05": (_BASE, "第 3 期重复一行"),
    "E06": (_BASE, "第 3 期剩余本金多 1 分"),
    "E07": (_BASE, "第 4 期还款日早于第 3 期"),
    "E08": (_BASE, "第 3 期本金写成 abc"),
    "E09": (_BASE, "有借据，没有还款计划"),
    "E10": (None, "计划的借据号不存在"),
    "E11": (_BASE, "每期期供多 1 元，差额压到末期"),
    "E12": (NORMAL["T02"], "每期本金多 1 元，差额压到末期"),
    "E13": (_BASE, "第 3 期利息为 NULL"),
}


def _round_half_up(value: Fraction) -> int:
    return floor(value + Fraction(1, 2))


def schedule(principal, rate_bp, term, method, *, extra=0):
    """返回 [期次, 还款日, 本金, 利息, 期供, 剩余本金]。extra 用于埋入系统性算错。"""
    rate = Fraction(rate_bp, 120_000)
    if method == ANNUITY:
        if rate:
            factor = (1 + rate) ** term
            payment = _round_half_up(principal * rate * factor / (factor - 1)) + extra
        else:
            payment = _round_half_up(Fraction(principal, term)) + extra
    remaining, rows = principal, []
    for no in range(1, term + 1):
        interest = (remaining * rate_bp + 60_000) // 120_000
        if no == term:
            part = remaining
        elif method == ANNUITY:
            part = payment - interest
        else:
            part = principal // term + extra
        remaining -= part
        year, month = divmod(no - 1, 12)
        rows.append([no, f"{2027 + year}-{month + 1:02d}-15", part, interest,
                     part + interest, remaining])
    return rows


def _inject(case: str, rows: list) -> list:
    if case == "E01":
        rows[-1][2] -= 1
        rows[-1][4] -= 1
    elif case == "E02":
        rows[2][3] += 1
    elif case == "E03":
        rows[2][3] += 1
        rows[2][4] += 1
    elif case == "E04":
        del rows[2]
    elif case == "E05":
        rows.insert(3, list(rows[2]))
    elif case == "E06":
        rows[2][5] += 1
    elif case == "E07":
        rows[3][1] = "2027-02-28"
    elif case == "E08":
        rows[2][2] = "abc"
    elif case == "E09":
        rows = []
    elif case == "E13":
        rows[2][3] = None
    return rows


def build(path: str | Path, *, errors: bool = True) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb"):
        pass
    cases = {loan_id: (terms, "") for loan_id, terms in NORMAL.items()}
    if errors:
        cases.update(ERRORS)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE loan (loan_id TEXT, principal_amt INTEGER, rate_bp INTEGER,
                               term INTEGER, method TEXT);
            CREATE TABLE repay_plan (loan_id TEXT, period_no INTEGER, due_date TEXT,
                                     principal_amt INTEGER, interest_amt INTEGER,
                                     total_amt INTEGER, remaining_amt INTEGER);
        """)
        for loan_id, (terms, _) in cases.items():
            extra = 100 if loan_id in ("E11", "E12") else 0
            rows = _inject(loan_id, schedule(*(terms or _BASE), extra=extra))
            if terms:  # E10 只有计划，没有借据
                db.execute("INSERT INTO loan VALUES (?,?,?,?,?)", (loan_id, *terms))
            db.executemany("INSERT INTO repay_plan VALUES (?,?,?,?,?,?,?)",
                           [(loan_id, *row) for row in rows])
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="生成还款计划演示库")
    parser.add_argument("path", nargs="?", default=Path(__file__).with_name("repay.db"))
    parser.add_argument("--clean", action="store_true", help="只写入正常借据")
    args = parser.parse_args()
    try:
        print(f"已生成 {build(args.path, errors=not args.clean)}（虚构数据）")
    except FileExistsError:
        parser.exit(1, f"文件已存在，未覆盖：{args.path}\n")

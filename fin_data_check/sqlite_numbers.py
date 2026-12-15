"""SQLite 的数值规则。逐项按十进制解析，不让 SQL 隐式转换非数字。"""
from __future__ import annotations

import math
import re
import sqlite3
from decimal import Context, Decimal, InvalidOperation

_NUMERIC = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
# 限制输入的数量级，避免极大指数撑开计算。再留出 SQLite 行数所需的进位。
_PLACES = 1024
_PRECISION = 2 * _PLACES + 32


def decimal_value(value) -> Decimal | None:
    if type(value) is int:
        number = Decimal(value)
        return number if number.adjusted() < _PLACES else None
    if type(value) is float:
        return Decimal(str(value)) if math.isfinite(value) else None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if len(text) > _PRECISION or not _NUMERIC.fullmatch(text):
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if number.adjusted() >= _PLACES or number.as_tuple().exponent < -_PLACES:
        return None
    return number


def sql_number(value: Decimal) -> int | float | str:
    """在 SQLite 支持的类型中选能保留十进制值的表示，必要时用文本。"""
    if value.as_tuple().exponent >= 0 and -(2**63) <= value < 2**63:
        return int(value)
    number = float(value)
    if abs(number) < 2**53 and Decimal(str(number)) == value:
        return number
    return str(value)


def _outside(value, low, high) -> bool:
    number = decimal_value(value)
    return (number is None or
            (low is not None and number < Decimal(str(low))) or
            (high is not None and number > Decimal(str(high))))


class _DecimalSum:
    def __init__(self):
        self.total = Decimal(0)
        self.context = Context(prec=_PRECISION)

    def step(self, value):
        if self.total is not None:
            number = decimal_value(value)
            self.total = None if number is None else self.context.add(self.total, number)

    def finalize(self):
        return None if self.total is None else sql_number(self.total)


def _difference(total, balance):
    # 两侧均由 _DecimalSum 生成。缺行由调用方补 0，非法金额保留 NULL。
    if total is None or balance is None:
        return None
    diff = Context(prec=_PRECISION).subtract(Decimal(str(total)), Decimal(str(balance)))
    return sql_number(diff)


def register_sqlite_functions(conn: sqlite3.Connection) -> None:
    conn.create_function("fdc_outside", 3, _outside)
    conn.create_aggregate("fdc_sum", 1, _DecimalSum)
    conn.create_function("fdc_diff", 2, _difference)

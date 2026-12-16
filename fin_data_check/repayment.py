"""还款模板专用的 SQLite 函数。金额单位为分，年利率用万分数表示。"""
from __future__ import annotations

import sqlite3
from datetime import date
from functools import lru_cache

_MONTHLY_DIVISOR = 12 * 10_000


def _valid_date(value) -> bool:
    if not isinstance(value, str) or len(value) != 10:
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _nonnegative_int(value) -> bool:
    return type(value) is int and value >= 0


def _blank(value) -> bool:
    return value is None or (isinstance(value, (str, bytes)) and not value.strip())


def _sql_int(number: int) -> int | str:
    # 极端参数下公式值可能超过 SQLite 的有符号整数上限，仍要能报告差异。
    return number if number < 2**63 else str(number)


def _interest(balance, rate_bp):
    if not _nonnegative_int(balance) or not _nonnegative_int(rate_bp):
        return None
    return _sql_int((balance * rate_bp + _MONTHLY_DIVISOR // 2) // _MONTHLY_DIVISOR)


def payment_ratio(principal: int, rate_bp: int, term: int) -> tuple[int, int]:
    """等额本息月供的精确分数。区间复核和独立试算共用公式，各自选择舍入策略。"""
    if not rate_bp:
        return principal, term
    base = _MONTHLY_DIVISOR
    power = (base + rate_bp) ** term
    return principal * rate_bp * power, base * (power - base ** term)


def _payment_bounds(principal, rate_bp, term):
    """与理论期供相差严格小于 1 分的整数只有向下、向上取整两个端点。"""
    if (not _nonnegative_int(principal) or principal == 0 or not _nonnegative_int(rate_bp)
            or type(term) is not int or not 1 <= term <= 600):
        return None, None
    floor, remainder = divmod(*payment_ratio(principal, rate_bp, term))
    return _sql_int(floor), _sql_int(floor + bool(remainder))


def register_repayment_functions(conn: sqlite3.Connection) -> None:
    # 同一借据的多期共用一对端点。缓存随本次连接释放，不跨批次保留。
    bounds = lru_cache(maxsize=128, typed=True)(_payment_bounds)
    conn.create_function("fdc_payment_floor", 3, lambda p, r, n: bounds(p, r, n)[0])
    conn.create_function("fdc_payment_ceil", 3, lambda p, r, n: bounds(p, r, n)[1])
    conn.create_function("fdc_interest", 2, _interest)
    conn.create_function("fdc_cents", 1, _nonnegative_int)
    conn.create_function("fdc_date", 1, _valid_date)
    conn.create_function("fdc_blank", 1, _blank)

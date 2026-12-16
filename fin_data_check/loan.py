"""等额本息和等额本金的独立试算。输入只含借据与口径，不接触实际计划。"""

from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import date

from .repayment import _MONTHLY_DIVISOR, payment_ratio

BASIS = {"monthly": "按月", "360": "按日360", "365": "按日365"}
ANNUITY = {"discount": "按实际天数折现定期供", "monthly": "按月公式定期供"}
ROUNDING = {"half_up": "四舍五入", "half_even": "四舍六入五成双", "floor": "舍去不足一分"}
TAIL = {"last": "末期结清", "recast": "逐期重算分摊"}
METHODS = ("等额本息", "等额本金")


@dataclass(frozen=True)
class Policy:
    basis: str = "monthly"
    annuity: str = "discount"
    rounding: str = "half_up"
    tail: str = "last"

    def __post_init__(self):
        for key, options in (
            ("basis", BASIS),
            ("annuity", ANNUITY),
            ("rounding", ROUNDING),
            ("tail", TAIL),
        ):
            value = getattr(self, key)
            if not isinstance(value, str) or value not in options:
                raise ValueError(f"无效的试算口径 {key}")


@dataclass(frozen=True)
class Loan:
    loan_id: str
    amount: int  # 分
    rate: int  # 年利率，基点
    term: int
    method: str
    start: date
    due_day: int | None = None

    def __post_init__(self):
        if (
            not isinstance(self.loan_id, str)
            or not self.loan_id.strip()
            or len(self.loan_id) > 64
            or not self.loan_id.isprintable()
            or self.loan_id != self.loan_id.strip()
        ):
            raise ValueError("借据号须为 1 至 64 个字符，不能含首尾空格或控制字符")
        for name, v, lo, hi in (
            ("放款本金（分）", self.amount, 1, 10**14 - 1),
            ("年利率（基点）", self.rate, 0, 99999),
            ("期数", self.term, 1, 600),
        ):
            if type(v) is not int or not lo <= v <= hi:
                raise ValueError(f"{name}须为 {lo} 至 {hi} 的整数")
        if self.method not in METHODS:
            raise ValueError("还款方式仅支持等额本息、等额本金")
        if type(self.start) is not date:
            raise ValueError("请提供有效放款日")
        if self.due_day is not None and (type(self.due_day) is not int or not 1 <= self.due_day <= 31):
            raise ValueError("约定还款日须为 1 至 31 的整数")
        if self.start.year * 12 + self.start.month - 1 + self.term >= 10000 * 12:
            raise ValueError("还款日期超出日历范围")


@dataclass(frozen=True)
class Period:
    number: int
    due: date
    days: int
    opening: int
    principal: int
    interest: int
    remaining: int

    @property
    def total(self):
        return self.principal + self.interest


def _round(numerator, denominator, rule):
    q, r = divmod(numerator, denominator)
    if rule == "floor":
        return q
    return q + int(2 * r > denominator or (2 * r == denominator and (rule == "half_up" or q % 2)))


def _calendar(loan):
    # 总是从原始约定日取值，短月截到月末后，下一月恢复原日。
    previous = loan.start
    day = loan.due_day or loan.start.day
    for n in range(1, loan.term + 1):
        year, month = divmod(loan.start.year * 12 + loan.start.month - 1 + n, 12)
        due = date(year, month + 1, min(day, monthrange(year, month + 1)[1]))
        yield due, (due - previous).days
        previous = due


def _discount_factors(rates, recast):
    # 剩余每期还 1 分的现值 D_i=(1+D_{i+1})/(1+r_i)。只做整数乘加，避免累计舍入。
    num, den = 0, 1
    factors = {}
    for i in reversed(range(len(rates))):
        rate, base = rates[i]
        num, den = (den + num) * base, den * (base + rate)
        if recast or not i:
            factors[i] = (den, num)
    return factors


def schedule(loan: Loan, policy: Policy = Policy()) -> list[Period]:
    dates = list(_calendar(loan))
    monthly = policy.basis == "monthly"
    rates = [
        (loan.rate, _MONTHLY_DIVISOR) if monthly else (loan.rate * days, 10000 * int(policy.basis))
        for _, days in dates
    ]
    recast = policy.tail == "recast"
    equal = loan.method == "等额本金"
    discounts = (
        _discount_factors(rates, recast)
        if not monthly and not equal and policy.annuity == "discount"
        else {}
    )
    rows = []
    balance = loan.amount
    quota = 0
    for idx, (due, days) in enumerate(dates):
        left = loan.term - idx
        a, b = rates[idx]
        interest = _round(balance * a, b, policy.rounding)
        if left == 1:
            principal = balance
        else:
            if idx == 0 or recast:
                if equal:
                    num, den = balance, left
                elif discounts:
                    mul, den = discounts[idx]
                    num = balance * mul
                else:
                    num, den = payment_ratio(balance, loan.rate, left)
                quota = _round(num, den, policy.rounding)
            principal = quota if equal else quota - interest
            if principal < 0 or principal >= balance:
                raise ValueError(f"第 {idx + 1} 期本金为负或提前耗尽余额，请核对金额、期限与舍入口径")
        rows.append(Period(idx + 1, due, days, balance, principal, interest, balance - principal))
        balance -= principal
    return rows

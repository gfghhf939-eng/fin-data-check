"""独立十进制现值模型，覆盖全部 48 种适用组合及年末、闰月、短月恢复。"""

import unittest
from datetime import date
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, localcontext
from itertools import product

from fin_data_check.diagnosis import policies
from fin_data_check.loan import Loan, Policy, schedule
from fin_data_check.trial import Trial

DATES = [
    date.fromisoformat(d)
    for d in (
        "2023-12-31",
        "2024-01-31",
        "2024-02-29",
        "2024-03-31",
        "2024-04-30",
        "2024-05-31",
        "2024-06-30",
        "2024-07-31",
    )
]
ROUND = {"half_up": ROUND_HALF_UP, "half_even": ROUND_HALF_EVEN, "floor": ROUND_DOWN}


def reference(method, basis, annuity, rounding, tail):
    # 独立定义的逐期现金流。正向累积贴现，避免复用被测函数的整数递推算法。
    def quantize(x):
        return int(x.to_integral_value(rounding=ROUND[rounding]))

    with localcontext() as ctx:
        ctx.prec = 70
        annual = Decimal("0.0763")
        rates = [
            annual / 12 if basis == "monthly" else annual * (b - a).days / int(basis)
            for a, b in zip(DATES, DATES[1:])
        ]
        balance = 853417
        rows = []
        for idx, daily_or_monthly in enumerate(rates):
            if idx == 0 or tail == "recast":
                discount, annuity_value = Decimal(1), Decimal(0)
                for rate in rates[idx:]:
                    if method == "等额本金":
                        rate = Decimal(0)
                    elif annuity == "monthly":
                        rate = annual / 12
                    discount /= 1 + rate
                    annuity_value += discount
                payment = quantize(balance / annuity_value)
            interest = quantize(balance * daily_or_monthly)
            principal = payment if method == "等额本金" else payment - interest
            if idx == len(rates) - 1:
                principal = balance
            balance -= principal
            rows.append(
                dict(
                    loan_id="case",
                    period_no=idx + 1,
                    due_date=DATES[idx + 1].isoformat(),
                    principal_amt=principal,
                    interest_amt=interest,
                    total_amt=principal + interest,
                    remaining_amt=balance,
                )
            )
        return rows


class PolicyMatrixTest(unittest.TestCase):
    def test_48_policies_without_using_the_engine_to_generate_expected_values(self):
        total = 0
        for method in ("等额本金", "等额本息"):
            loan = Loan("case", 853417, 763, 7, method, date(2023, 12, 31), 31)
            expected_policies = set()
            for basis, rounding, tail in product(("monthly", "360", "365"), ROUND, ("last", "recast")):
                algorithms = (
                    ("monthly", "discount") if method == "等额本息" and basis != "monthly" else ("monthly",)
                )
                for algorithm in algorithms:
                    p = Policy(basis, algorithm, rounding, tail)
                    expected_policies.add(p)
                    with self.subTest(method=method, policy=p):
                        actual = reference(method, basis, algorithm, rounding, tail)
                        trial = Trial([(loan, p)], actual, 0)
                        self.assertEqual(trial.diffs, [])
                        self.assertEqual(trial.matched, 7)
                        self.assertEqual(sum(r.principal for r in schedule(loan, p)), loan.amount)
                        # 只改变计算口径，完整实际计划必须可被再次识别。
                        baseline = Policy("360") if basis == "monthly" else Policy()
                        alt = Trial([(loan, baseline)], actual, 0)
                        self.assertTrue(alt.diffs)
                        (reason,) = alt.findings
                        self.assertIn(reason.status, ("exact", "ambiguous"))
                        self.assertEqual(reason.remaining, 0)
                        self.assertTrue(reason.alternatives)
                    total += 1
            self.assertEqual(set(policies(method)), expected_policies)
        self.assertEqual(total, 48)

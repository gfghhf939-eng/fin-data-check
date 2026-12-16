"""独立试算对拍。预期向量来自手算与单独的十进制计算，不从待测函数生成。"""

import unittest
from dataclasses import replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext

from fin_data_check.loan import Loan, Policy, schedule

BASE = Loan("L01", 60000, 1200, 2, "等额本息", date(2024, 1, 31))


def values(items):
    return [(r.principal, r.interest, r.total, r.remaining) for r in items]


class LoanTest(unittest.TestCase):
    def test_monthly_hand_calculation(self):
        # 100 万分 + 101 万分，月息 1%，每期精确为 1020100 分。
        rows = schedule(replace(BASE, amount=2010000))
        self.assertEqual(values(rows), [(1000000, 20100, 1020100, 1010000), (1010000, 10100, 1020100, 0)])

    def test_leap_february_and_original_day(self):
        rows = schedule(replace(BASE, method="等额本金"), Policy(basis="365"))
        self.assertEqual(
            [(r.due.isoformat(), r.days) for r in rows], [("2024-02-29", 29), ("2024-03-31", 31)]
        )
        self.assertEqual(values(rows), [(30000, 572, 30572, 30000), (30000, 306, 30306, 0)])
        rows = schedule(replace(BASE, start=date(2023, 1, 30)))
        self.assertEqual([r.due.isoformat() for r in rows], ["2023-02-28", "2023-03-30"])

    def test_daily_annuity_vectors(self):
        # 两期按日折现，期供 P*(1+r1)*(1+r2)/(2+r2)。月公式期供为 30451 分。
        for basis, algorithm, expected in [
            ("360", "discount", [(29866, 580, 30446, 30134), (30134, 311, 30445, 0)]),
            ("365", "discount", [(29868, 572, 30440, 30132), (30132, 307, 30439, 0)]),
            ("360", "monthly", [(29871, 580, 30451, 30129), (30129, 311, 30440, 0)]),
            ("365", "monthly", [(29879, 572, 30451, 30121), (30121, 307, 30428, 0)]),
        ]:
            with self.subTest(basis=basis, algorithm=algorithm):
                self.assertEqual(values(schedule(BASE, Policy(basis=basis, annuity=algorithm))), expected)

    def test_zero_rate_and_residual(self):
        for method in ("等额本息", "等额本金"):
            for basis in ("monthly", "360", "365"):
                loan = replace(BASE, amount=10000, rate=0, term=3, method=method)
                self.assertEqual(
                    [r.principal for r in schedule(loan, Policy(basis=basis))], [3333, 3333, 3334]
                )
                rows = schedule(loan, Policy(basis=basis, tail="recast"))
                self.assertEqual([r.principal for r in rows], [3333, 3334, 3333])
                self.assertEqual(sum(r.interest for r in rows), 0)

    def test_one_period_exact_half_and_truncation(self):
        loan = replace(BASE, term=1, amount=10050)
        for method in ("等额本息", "等额本金"):
            for rounding, interest in [("half_up", 101), ("half_even", 100), ("floor", 100)]:
                (r,) = schedule(replace(loan, method=method), Policy(rounding=rounding))
                self.assertEqual((r.principal, r.interest, r.remaining), (10050, interest, 0))
        self.assertEqual(
            schedule(replace(loan, amount=10150), Policy(rounding="half_even"))[0].interest, 102
        )

    def test_360_periods_reference(self):
        loan = replace(BASE, amount=100000000, rate=420, term=360)
        rows = schedule(loan)
        self.assertEqual(len(rows), 360)
        self.assertEqual(
            values([rows[0], rows[179], rows[-1]]),
            [
                (139017, 350000, 489017, 99860983),
                (259823, 229194, 489017, 65224048),
                (487439, 1706, 489145, 0),
            ],
        )
        self.assertEqual(sum(r.interest for r in rows), 76046248)

    def test_independent_decimal_oracle(self):
        with localcontext() as c:
            c.prec = 80
            for basis in ("monthly", "360", "365"):
                for term in (3, 12, 360, 600):
                    loan = replace(BASE, amount=123456789, rate=426, term=term)
                    rows = schedule(loan, Policy(basis=basis))
                    discount = Decimal(1)
                    annuity = Decimal(0)
                    rates = []
                    for r in rows:
                        interest = Decimal("0.0426") * (
                            Decimal(r.days) / int(basis) if basis != "monthly" else Decimal(1) / 12
                        )
                        discount /= 1 + interest
                        annuity += discount
                        rates.append(interest)
                    pmt = int((Decimal(loan.amount) / annuity).to_integral_value(rounding=ROUND_HALF_UP))
                    balance = loan.amount
                    for n, (r, rate) in enumerate(zip(rows, rates), 1):
                        i = int((balance * rate).to_integral_value(rounding=ROUND_HALF_UP))
                        part = pmt - i if n < term else balance
                        balance -= part
                        self.assertEqual(
                            (r.opening, r.principal, r.interest, r.remaining),
                            (balance + part, part, i, balance),
                        )

    def test_all_combinations_conserve_principal(self):
        for method in ("等额本金", "等额本息"):
            for basis in ("monthly", "360", "365"):
                for annuity in ("discount", "monthly"):
                    for rounding in ("half_up", "half_even", "floor"):
                        for tail in ("last", "recast"):
                            loan = replace(
                                BASE, amount=1250033, rate=433, term=37, method=method, due_day=18
                            )
                            rows = schedule(
                                loan, Policy(basis=basis, annuity=annuity, rounding=rounding, tail=tail)
                            )
                            self.assertTrue(
                                all(
                                    r.due.day == 18
                                    and r.total == r.principal + r.interest
                                    and r.opening - r.principal == r.remaining
                                    and r.remaining >= 0
                                    for r in rows
                                )
                            )
                            self.assertEqual(sum(r.principal for r in rows), loan.amount)
                            self.assertEqual(rows[-1].remaining, 0)

    def test_reject_invalid_model_inputs(self):
        for updates in [
            {"amount": 0},
            {"rate": -1},
            {"term": True},
            {"amount": 0.9},
            {"term": 601},
            {"method": "其他"},
            {"start": date(9999, 12, 1)},
            {"due_day": 32},
            {"loan_id": " "},
        ]:
            with self.assertRaises(ValueError):
                schedule(replace(BASE, **updates))
        for updates in [
            {"basis": "366"},
            {"rounding": "other"},
            {"annuity": "skip"},
            {"tail": "invalid"},
        ]:
            with self.assertRaises(ValueError):
                schedule(BASE, Policy(**updates))

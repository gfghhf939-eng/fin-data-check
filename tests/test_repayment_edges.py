"""还款计划边界。金额以整数分记录，关键反例用手算值独立于造数公式。"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fin_data_check.engine import load_config, run_checks

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "repayment_plan"


class TestRepaymentEdges(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "repay.db"
        self.config = load_config(TEMPLATE / "check.yaml")
        self.config["database"]["path"] = str(path)
        self.db = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE loan (loan_id TEXT, principal_amt INTEGER, rate_bp INTEGER,
                               term INTEGER, method TEXT);
            CREATE TABLE repay_plan (loan_id TEXT, period_no INTEGER, due_date TEXT,
                                     principal_amt INTEGER, interest_amt INTEGER,
                                     total_amt INTEGER, remaining_amt INTEGER);
        """)

    def add(self, key, delta=0, second_date="2027-02-15"):
        # 年利率 12%，月利率 1%，2 期。理论期供恰为 2,010,000 × 10201 / 20100 分。
        self.db.execute("INSERT INTO loan VALUES (?, 2010000, 1200, 2, '等额本息')", (key,))
        self.db.executemany("INSERT INTO repay_plan VALUES (?,?,?,?,?,?,?)", [
            (key, 1, "2027-01-15", 1000000 + delta, 20100, 1020100 + delta, 1010000 - delta),
            (key, 2, second_date, 1010000 - delta, 10100, 1020100 - delta, 0),
        ])

    def check(self, limit=100):
        report = run_checks(self.config, sample_limit=limit)
        self.assertFalse([r.error for r in report.results if r.error])
        # 本组用例只统计已确认异常，无法复核的状态与数量由 test_coverage 独立检查。
        return {r.rule.name.split()[0]: r for r in report.results if r.bad_count}

    def test_exact_one_cent_in_both_directions(self):
        self.add("exact")
        self.add("less", -1)
        self.add("more", 1)
        failed = self.check()
        self.assertEqual(set(failed), {"C12"})
        self.assertCountEqual([(r["loan_id"], r["period_no"]) for r in failed["C12"].sample_rows],
                              [("less", 1), ("more", 1)])

    def test_fractional_cent_allows_either_adjacent_integer(self):
        # 10001 / 2 = 5000.5。两侧各差半分，允许尾差在末期吸收。
        for first in (5000, 5001):
            key = str(first)
            self.db.execute("INSERT INTO loan VALUES (?,10001,0,2,'等额本息')", (key,))
            self.db.executemany("INSERT INTO repay_plan VALUES (?,?,?,?,?,?,?)", [
                (key, 1, "2028-02-29", first, 0, first, 10001 - first),
                (key, 2, "2028-03-29", 10001 - first, 0, 10001 - first, 0),
            ])
        self.assertEqual(self.check(), {})

    def test_reject_impossible_dates_without_flagging_leap_day(self):
        for date in ("2027-02-29", "2027-02-30", "2027-04-31", "2027-13-01", "2028-02-29"):
            self.add(date, second_date=date)
        failed = self.check()
        self.assertEqual(set(failed), {"C01"})
        self.assertCountEqual([r["loan_id"] for r in failed["C01"].sample_rows],
                              ["2027-02-29", "2027-02-30", "2027-04-31", "2027-13-01"])

    def test_blank_identifiers_on_both_sides_do_not_pass(self):
        for key in ("   ", "\t", "　", "合法 01"):
            self.add(key)
        failed = self.check()
        self.assertEqual(set(failed), {"L01", "C01"})
        self.assertEqual(failed["L01"].bad_count, 3)
        self.assertEqual(failed["C01"].bad_count, 6)

    def test_numeric_loan_id_is_not_blank(self):
        self.add("12")
        self.db.executescript("""
            ALTER TABLE loan RENAME TO old_loan;
            ALTER TABLE repay_plan RENAME TO old_plan;
            CREATE TABLE loan AS SELECT CAST(loan_id AS INTEGER) AS loan_id,
                principal_amt, rate_bp, term, method FROM old_loan;
            CREATE TABLE repay_plan AS SELECT CAST(loan_id AS INTEGER) AS loan_id,
                period_no, due_date, principal_amt, interest_amt, total_amt, remaining_amt FROM old_plan;
        """)
        self.assertEqual(self.check(), {})

    def test_zero_original_principal_does_not_create_first_interest_mismatch(self):
        self.add("bad")
        self.db.execute("UPDATE loan SET principal_amt=0")
        self.assertEqual(set(self.check()), {"L01", "C04"})

    def test_interest_resumes_with_next_valid_previous_balance(self):
        self.db.executescript("""
            INSERT INTO loan VALUES ('N', 30000, 1200, 3, '等额本金');
            INSERT INTO repay_plan VALUES ('N',1,'2027-01-15',10000,300,10300,NULL);
            INSERT INTO repay_plan VALUES ('N',2,'2027-02-15',10000,200,10200,10000);
            INSERT INTO repay_plan VALUES ('N',3,'2027-03-15',10000,101,10101,0);
        """)
        failed = self.check()
        self.assertEqual(set(failed), {"C01", "C09"})
        self.assertEqual([(r["period_no"], r["expected_amt"]) for r in failed["C09"].sample_rows],
                         [(3, 100)])

    def test_non_numeric_principal_does_not_create_follow_on_discrepancies(self):
        self.add("bad")
        self.add("separate")
        self.db.execute("UPDATE repay_plan SET principal_amt='abc' WHERE loan_id='bad' AND period_no=1")
        self.db.execute("UPDATE repay_plan SET remaining_amt=1 WHERE loan_id='separate' AND period_no=2")
        failed = self.check()
        self.assertEqual(set(failed), {"C01", "C04", "C07"})
        self.assertEqual([r["loan_id"] for r in failed["C07"].sample_rows], ["separate"])
        self.assertIn("无法复核", failed["C01"].sample_rows[0]["issue"])

    def test_missing_previous_balance_does_not_reset_interest_base(self):
        self.add("gap")
        self.db.execute("UPDATE repay_plan SET remaining_amt=NULL WHERE period_no=1")
        failed = self.check()
        self.assertEqual(set(failed), {"C01"})
        self.assertIn("无法复核", failed["C01"].sample_rows[0]["issue"])

    def test_invalid_rate_does_not_create_zero_interest_expectations(self):
        self.add("invalid")
        self.db.execute("UPDATE loan SET rate_bp='abc'")
        self.assertEqual(set(self.check()), {"L01"})

    def test_missing_period_does_not_reuse_an_older_balance(self):
        self.add("gap")
        self.db.execute("DELETE FROM repay_plan WHERE period_no=1")
        self.assertEqual(set(self.check()), {"C04", "C05"})

    def test_duplicate_period_does_not_create_a_fictitious_predecessor(self):
        self.add("duplicate")
        self.db.execute("INSERT INTO repay_plan SELECT * FROM repay_plan WHERE period_no=1")
        self.assertEqual(set(self.check()), {"C02", "C04", "C05"})

    def test_late_bad_principal_does_not_hide_earlier_mismatch(self):
        self.add("bad")
        self.db.execute("UPDATE repay_plan SET remaining_amt=1010001 WHERE period_no=1")
        self.db.execute("UPDATE repay_plan SET principal_amt='abc' WHERE period_no=2")
        failed = self.check()
        self.assertEqual([r["period_no"] for r in failed["C07"].sample_rows], [1])

    def test_compare_equal_principal_even_if_multiplication_would_overflow(self):
        self.db.executescript("""
            INSERT INTO loan VALUES ('P',9223372036854775806,0,2,'等额本金');
            INSERT INTO repay_plan VALUES ('P',1,'2028-01-01',4611686018427387904,0,
                4611686018427387904,4611686018427387902);
            INSERT INTO repay_plan VALUES ('P',2,'2028-02-01',4611686018427387902,0,
                4611686018427387902,0);
        """)
        self.assertEqual(set(self.check()), {"C13"})

    def test_invalid_payment_not_compared_to_numeric_installments(self):
        self.add("bad")
        self.db.execute("UPDATE repay_plan SET total_amt='abc' WHERE period_no=1")
        self.assertEqual(set(self.check()), {"C01"})

    def test_empty_batch_warns_even_when_no_samples_are_requested(self):
        failed = self.check(limit=0)
        self.assertEqual(len(failed), 1)
        warning = next(iter(failed.values()))
        self.assertEqual((warning.status, warning.bad_count, warning.sample_rows), ("warn", 1, []))

    def test_integer_overflow_cannot_abort_balance_audit(self):
        self.add("large")
        self.db.execute("UPDATE repay_plan SET principal_amt=9223372036854775807 WHERE period_no=2")
        self.assertEqual(set(self.check()), {"C04", "C06", "C07"})

    def test_exact_interest_when_intermediate_product_exceeds_sqlite_integer(self):
        # 10**16 × 1200 超出 SQLite 整数范围，利息本身能够精确表示。
        self.db.executescript("""
            INSERT INTO loan VALUES ('I',10000000000000000,1200,1,'等额本金');
            INSERT INTO repay_plan VALUES ('I',1,'2028-01-01',10000000000000000,
                100000000000000,10100000000000000,0);
        """)
        self.assertEqual(self.check(), {})

    def test_equal_principal_keeps_one_cent_boundary_above_float_precision(self):
        self.db.executescript("""
            INSERT INTO loan VALUES ('P',9000000000000000000,0,2,'等额本金');
            INSERT INTO repay_plan VALUES ('P',1,'2028-01-01',4500000000000000001,0,
                4500000000000000001,4499999999999999999);
            INSERT INTO repay_plan VALUES ('P',2,'2028-02-01',4499999999999999999,0,
                4499999999999999999,0);
        """)
        self.assertEqual(set(self.check()), {"C13"})

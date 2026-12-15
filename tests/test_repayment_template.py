"""还款计划模板：正常借据不误报，每个埋入的错误命中预期校验点。"""
import importlib.util
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fin_data_check.engine import load_config, run_checks

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "repayment_plan"
_spec = importlib.util.spec_from_file_location("repayment_data", TEMPLATE / "make_data.py")
data = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(data)

# 预期结果单独写在这里，不从造数脚本推导。
EXPECTED = {
    # 缺期、重复期及非法本金仅报告可以独立判定的问题，不推算虚假的后续余额或利息。
    "E01": "C04 C07", "E02": "C06 C09", "E03": "C09 C10", "E04": "C04 C05",
    "E05": "C02 C04 C05", "E06": "C07", "E07": "C08", "E08": "C01 C04",
    "E09": "C04 C05", "E10": "C03 C04", "E11": "C11 C12", "E12": "C13", "E13": "C01",
}


def check(path):
    """返回 {借据号: 命中的校验点集合}。"""
    config = load_config(TEMPLATE / "check.yaml")
    config["database"]["path"] = str(path)
    hits = {}
    for result in run_checks(config, sample_limit=10_000).results:
        if result.error:
            raise AssertionError(f"{result.rule.name}: {result.error}")
        for row in result.sample_rows:
            loan_id = row.get("loan_id", row.get("key_value"))
            hits.setdefault(loan_id, set()).add(result.rule.name.split()[0])
    return hits


class TestRepaymentTemplate(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "repay.db"

    def add_loan(self, loan_id, terms, rows):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO loan VALUES (?,?,?,?,?)", (loan_id, *terms))
            db.executemany("INSERT INTO repay_plan VALUES (?,?,?,?,?,?,?)",
                           [(loan_id, *row) for row in rows])

    def test_normal_loans_pass(self):
        data.build(self.path, errors=False)
        self.assertEqual(check(self.path), {})

    def test_each_injected_error_hits_expected_checks(self):
        data.build(self.path)
        expected = {loan_id: set(codes.split()) for loan_id, codes in EXPECTED.items()}
        self.assertEqual(check(self.path), expected)

    def test_long_term_loan_only_raises_tail_reminder(self):
        data.build(self.path, errors=False)
        terms = (100_000_000, 420, 360, data.ANNUITY)
        self.add_loan("LONG", terms, data.schedule(*terms))
        self.assertEqual(check(self.path), {"LONG": {"C11"}})

    def test_zero_rate_and_single_period_pass(self):
        data.build(self.path, errors=False)
        for loan_id, terms in {
            "ZERO-A": (1_000_000, 0, 6, data.ANNUITY),
            "ZERO-P": (1_000_000, 0, 6, data.EQUAL),
            "ONE": (1_000_000, 1200, 1, data.ANNUITY),
        }.items():
            self.add_loan(loan_id, terms, data.schedule(*terms))
        self.assertEqual(check(self.path), {})

    def test_invalid_loan_terms_are_reported(self):
        data.build(self.path, errors=False)
        terms = (1_000_000, 1200, 6, data.ANNUITY)
        self.add_loan("BAD", (1_000_000, 1200, 6, "等额本"), data.schedule(*terms))
        self.assertIn("L01", check(self.path)["BAD"])

    def test_build_does_not_overwrite(self):
        self.path.write_bytes(b"original")
        with self.assertRaises(FileExistsError):
            data.build(self.path)
        self.assertEqual(self.path.read_bytes(), b"original")


if __name__ == "__main__":
    unittest.main()

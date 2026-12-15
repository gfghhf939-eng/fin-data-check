"""覆盖率必须独立于样本上限。不把缺少上游数据当作验证成功。"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fin_data_check.engine import load_config, run_checks
from fin_data_check.report import render_html


class TestCoverage(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "source.db"
        self.db = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE loan(loan_id TEXT, principal_amt INTEGER, rate_bp INTEGER,
                              term INTEGER, method TEXT);
            CREATE TABLE repay_plan(loan_id TEXT, period_no INTEGER, due_date TEXT,
                              principal_amt INTEGER, interest_amt INTEGER,
                              total_amt INTEGER, remaining_amt INTEGER);
            CREATE TABLE t(k,v);
            INSERT INTO t VALUES (1,1),(1,2),(2,NULL),(3,'abc'),(4,'');
        """)
        path = Path(__file__).resolve().parents[1] / "templates/repayment_plan/check.yaml"
        self.config = load_config(path)
        self.config["database"]["path"] = str(self.path)

    def run_plan(self):
        report = run_checks(self.config, sample_limit=0)
        self.assertEqual([r.error for r in report.results if r.error], [])
        return {r.rule.name.split()[0]: r for r in report.results}

    def test_no_checks_and_mixed_coverage(self):
        rows = self.run_plan()
        self.assertEqual((rows["B01"].status, rows["C07"].status), ("warn", "skipped"))
        self.db.executescript("""
            INSERT INTO loan VALUES ('01',300,0,3,'等额本金');
            INSERT INTO repay_plan VALUES ('01',1,'2027-01-01',100,0,100,201);
            INSERT INTO repay_plan VALUES ('01',2,'2027-02-01','abc',0,100,100);
            INSERT INTO repay_plan VALUES ('01',3,'2027-03-01',100,0,100,0);
        """)
        rows = self.run_plan()
        self.assertEqual((rows["C06"].status, rows["C06"].checked_count,
                          rows["C06"].skipped_count), ("skipped", 2, 1))
        r = rows["C07"]
        self.assertEqual((r.status, r.checked_count, r.skipped_count, r.bad_count), ("fail", 1, 2, 1))
        self.assertTrue(r.reason and r.suggestion and r.skip_reason)
        self.assertFalse(r.sample_rows or r.skipped_rows)
        self.assertEqual(rows["C09"].checked_count, 3)

    def test_gap_masks_skipped_examples(self):
        self.db.executescript("""
            INSERT INTO loan VALUES ('secret',200,0,2,'等额本金');
            INSERT INTO repay_plan VALUES ('secret',2,'2027-02-01',100,0,100,0);
        """)
        self.config["mask_columns"] = ["loan_id"]
        report = run_checks(self.config)
        for r in report.results:
            if r.rule.name.startswith(("C07", "C08", "C09")):
                self.assertEqual((r.status, r.checked_count, r.skipped_count), ("skipped", 0, 1))
                self.assertEqual(r.skipped_rows[0]["loan_id"], "****")
        page = render_html(report)
        for text in ("无法复核", "跳过 1", "已校验 0", "修复建议"):
            self.assertIn(text, page)
        self.assertNotIn("secret", page)

    def test_builtin_counts_and_opaque_sql(self):
        self.config["rules"] = [
            dict(type="range", table="t", column="v", min=0, where="k<=2"),
            dict(type="unique", table="t", column="k"),
            dict(type="regex", table="t", column="v", pattern="[0-9]"),
            dict(type="not_null", table="t", column="v", where="k=5"),
            dict(type="custom_sql", sql="select * from t where 0"),
            dict(type="custom_sql", sql="select count(*) from t", expect=5),
            dict(type="custom_sql", audit=True, sql="select 'wrong' as fdc_status"),
        ]
        report = run_checks(self.config)
        self.assertEqual([(r.checked_count, r.skipped_count, r.bad_count) for r in report.results],
                         [(2,1,0), (4,0,1), (3,2,1), (0,0,0), (None,0,0), (1,0,0), (None,0,0)])
        self.assertEqual([r.status for r in report.results],
                         ["skipped","fail","fail","skipped","pass","pass","error"])
        self.assertEqual(report.skipped, 2)

    def test_foreign_reference_with_null_duplicates_and_text_keys(self):
        self.db.executescript("""
            INSERT INTO loan(loan_id) VALUES('01'), ('01'),(NULL);
            INSERT INTO repay_plan(loan_id) VALUES('01'), ('1'),('01'),(NULL),('2');
        """)
        self.config["rules"] = [dict(type="foreign_key", table="repay_plan", column="loan_id",
                                     ref_table="loan",ref_column="loan_id")]
        r = run_checks(self.config).results[0]
        self.assertEqual((r.checked_count,r.skipped_count,r.bad_count), (4,1,2))
        self.assertEqual([row["loan_id"] for row in r.sample_rows], ["1","2"])
        self.assertIsNone(r.skipped_rows[0]["loan_id"])

    def test_partial_failure_filter_includes_both_kinds_of_detail(self):
        self.config["rules"] = [dict(type="range",table="t",column="v",min=0)]
        r = run_checks(self.config)
        self.assertEqual((r.error_failed, r.skipped), (1,0))
        page = render_html(r)
        self.assertTrue('data-filter="partial"' in page and 'data-skips="1"' in page)

    def test_duplicate_contract_does_not_multiply_plan_or_generate_formula_errors(self):
        self.db.executescript("""
            INSERT INTO loan VALUES ('D',30000,0,3,'等额本息'),('D',10000,0,3,'等额本息');
            INSERT INTO repay_plan VALUES ('D',1,'2027-01-01',10000,0,10000,20000);
            INSERT INTO repay_plan VALUES ('D',2,'2027-02-01',10000,0,10000,10000);
            INSERT INTO repay_plan VALUES ('D',3,'2027-03-01',10000,0,10000,0);
        """)
        rows = self.run_plan()
        self.assertEqual({k for k,v in rows.items() if v.bad_count}, {"L02","C04"})
        for key, count in {"C05":1, "C07":3, "C09":3, "C10":1, "C11":1, "C12":2}.items():
            with self.subTest(key=key):
                self.assertEqual((rows[key].status,rows[key].skipped_count), ("skipped",count))

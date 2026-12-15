"""用真实双工作表、中文列名和文本金额检验文件入口。"""
import sqlite3
import tempfile
import unittest
from importlib.resources import files
from contextlib import closing
from pathlib import Path

from fin_data_check.engine import run_checks
from fin_data_check.imports import import_files
from fin_data_check.templates import catalog, template_config

BOOK = Path(__file__).resolve().parents[1] / "examples/repayment.xlsx"


class TestFiles(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.file = Path(t.name) / "test.db"

    def run_template(self, files, key, mapping=None):
        tables = import_files(files, self.file)
        config = template_config(key, tables, mapping)
        config["database"] = {"path": str(self.file)}
        report = run_checks(config)
        self.assertFalse([r.error for r in report.results if r.error])
        return report

    def test_real_excel_sheets_and_repayment(self):
        report = self.run_template([(BOOK.name, BOOK.read_bytes())], "repayment")
        self.assertEqual(report.total, 16)
        hits = {r.rule.name[:3]: r for r in report.results if r.bad_count}
        self.assertEqual(set(hits), {"C01", "C04", "C06", "C09"})
        self.assertEqual(hits["C09"].sample_rows[0]["loan_id"], "0002")
        self.assertEqual(hits["C01"].sample_rows[0]["due_date"], "2027-02-15")
        self.assertEqual(hits["C01"].sample_rows[0]["principal_amt"], "abc")
        self.assertEqual(next(r for r in report.results if r.rule.name.startswith("C07")).skipped_count, 2)

    def test_csv_decimal_text_and_exact_key(self):
        flow = "客户号,金额\n001,0.1\n001,0.2\n002,abc\n0003,15\n"
        bal = "客户号,余额\n001,0.3\n002,0\n003,15\n"
        report = self.run_template([("流水.csv", flow.encode("gb18030")),
                                    ("余额.csv", bal.encode("utf-8-sig"))], "balance")
        r = next(r for r in report.results if r.rule.type == "cross_table_sum")
        self.assertEqual((r.checked_count, r.bad_count), (4,3))
        self.assertEqual({row["key_value"] for row in r.sample_rows}, {"002","003","0003"})
        self.assertIn("明细金额非数字", {row["issue"] for row in r.sample_rows})

    def test_mapping_exact_and_missing(self):
        raw = '编号,客户名称,联系电话\n0001,甲,13800138000\n0002,乙,1380013800８\n'
        tables = import_files([("自定义 表.csv",raw.encode())],self.file)
        entry = next(e for e in catalog(tables) if e["key"]=="customer")
        with self.assertRaisesRegex(ValueError,"匹配|选择"):
            template_config("customer", tables)
        mapping = entry["mapping"]
        mapping["customer"]["source"] = "自定义 表"
        mapping["customer"]["columns"] = dict(customer_id="编号",name="客户名称",phone="联系电话")
        config = template_config("customer", tables, mapping)
        config["database"] = dict(path=str(self.file))
        result = run_checks(config)
        self.assertEqual((result.execution_errors,result.error_failed), (0,1))
        self.assertNotIn("1380013800８",str([r.sample_rows for r in result.results]))
        with closing(sqlite3.connect(self.file)) as db:
            self.assertEqual(db.execute("select name from sqlite_master").fetchall(),[("自定义 表",)])
        for wrong in ["不存在", "客户名称", '编号" FROM sqlite_master;--']:
            mapping["customer"]["columns"]["customer_id"] = wrong
            with self.assertRaises(ValueError):
                template_config("customer", tables, mapping)

    def test_reject_invalid_file_without_partial_tables(self):
        for data in [[("bad.xlsx",b"bad")],[("bad.csv",b"k,k\n1,2")],
                     [("bad.csv",b"v,k\n1,2,3")],[("bad.csv",b"")],
                     [("a.csv",b"k\n1"),("A.csv",b"x\n2")],[("bad.xls",b"x")]]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                import_files(data,self.file)
            self.assertFalse(self.file.exists())

    def test_no_overwrite(self):
        self.file.write_bytes(b"original")
        with self.assertRaises(FileExistsError):
            import_files([("x.csv",b"k\n1")],self.file)
        self.assertEqual(self.file.read_bytes(),b"original")

    def test_bundled_plan_consistent(self):
        packaged = files("fin_data_check").joinpath("repayment.yaml").read_text(encoding="utf-8")
        path = BOOK.parents[1] / "templates/repayment_plan/check.yaml"
        self.assertEqual(packaged, path.read_text(encoding="utf-8"))

    def test_repayment_rejects_unit_conflict(self):
        tables = import_files([(BOOK.name, BOOK.read_bytes())], self.file)
        entry = next(e for e in catalog(tables) if e["key"]=="repayment")
        tables["借据"].append("放款本金（元）")
        entry["mapping"]["loan"]["columns"]["principal_amt"] = "放款本金（元）"
        with self.assertRaisesRegex(ValueError,"单位"):
            template_config("repayment", tables, entry["mapping"])

"""导出不受页面预览条数限制，脱敏策略和跳过口径必须一致。"""
from contextlib import closing
from io import BytesIO
from pathlib import Path
import sqlite3
import tempfile
import unittest

from openpyxl import load_workbook

from fin_data_check.engine import run_checks
from fin_data_check.excel import IssueExport


class TestExcel(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        path = Path(root.name) / "db"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE data(code TEXT, phone TEXT, amount TEXT)")
            db.executemany("INSERT INTO data VALUES(?, ?, ?)", [
                ("=1+2", "secret", "abc"), ("000007", "secret", "-1"),
                ("9007199254740993", "secret", None), ("good","secret","10")
            ])
        self.config = dict(database=dict(path=str(path)),mask_columns=["phone"],
                           rules=[dict(type="range",table="data",column="amount",min=0,name="金额检查")])

    def test_all_anomalies_and_skips_even_with_zero_sample(self):
        export = IssueExport()
        report = run_checks(self.config, 0, capture=export.add)
        self.assertFalse(report.results[0].sample_rows)
        raw = export.xlsx(report)
        with closing(load_workbook(BytesIO(raw))) as book:
            self.assertEqual(book.sheetnames, ["校验概览", "异常清单", "无法复核"])
            sheet = book["异常清单"]
            self.assertEqual(sheet.freeze_panes, "A2")
            self.assertTrue(sheet.auto_filter.ref)
            rows = list(sheet.values)
            self.assertEqual(len(rows), 3)
            self.assertEqual([r[rows[0].index("code")] for r in rows[1:]], ["=1+2","000007"])
            self.assertTrue(rows[1][rows[0].index("修复建议")])
            self.assertTrue(rows[1][rows[0].index("异常原因")])
            for ws in book:
                self.assertFalse(any(c.data_type=="f" for row in ws for c in row))
                self.assertNotIn("secret",str(list(ws.values)))
            self.assertIn("9007199254740993",str(list(book["无法复核"].values)))
            self.assertIn("****",str(rows))

    def test_too_many_and_sql_errors_never_produce_partial_file(self):
        for rule in [self.config["rules"][0], dict(type="custom_sql",sql="SELECT * FROM absent")]:
            self.config["rules"] = [rule]
            export = IssueExport(max_rows=1)
            report = run_checks(self.config, 1, capture=export.add)
            with self.assertRaises(ValueError):
                export.xlsx(report)

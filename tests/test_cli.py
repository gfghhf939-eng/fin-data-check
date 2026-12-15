"""通过 CLI 入口验证退出码、采样和报告写入。"""
import io
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import yaml

from fin_data_check.cli import main


class TestCli(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "demo.db"
        self.config = self.root / "check.yaml"
        self.output = self.root / "reports" / "check.html"
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("""
                CREATE TABLE items (label TEXT);
                INSERT INTO items VALUES ('example-row-one'), ('example-row-two');
            """)
        self.configure()

    def configure(self, sql="SELECT label FROM items WHERE 0", severity="error"):
        config = {
            "database": {"path": str(self.db)},
            "rules": [{"name": "核对记录", "type": "custom_sql", "sql": sql, "severity": severity}],
        }
        self.config.write_text(yaml.safe_dump(config), encoding="utf-8")

    def invoke(self, *args, output=None):
        command = ["run", str(self.config), "-o", str(output or self.output), *args]
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(self.stdout), redirect_stderr(self.stderr):
            return main(command)

    def test_pass_creates_report_and_parent(self):
        self.assertEqual(self.invoke(), 0)
        self.assertIn("核对记录", self.output.read_text(encoding="utf-8"))
        self.assertIn("核对记录", self.stdout.getvalue())

    def test_sheet_templates_and_excel_output(self):
        source = Path(__file__).resolve().parents[1] / "examples/repayment.xlsx"
        file = self.root / "input.xlsx"
        file.write_bytes(source.read_bytes())
        excel = self.root / "issues.xlsx"
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(["check", str(file), "--template", "repayment", "--no-report",
                                   "--xlsx", str(excel)]), 1)
            self.assertTrue(excel.read_bytes().startswith(b"PK"))
            self.assertEqual(main(["check", str(file), "--template","repayment","--xlsx",
                                   str(file), "--no-report"]), 2)
            self.assertEqual(file.read_bytes(),source.read_bytes())
        config = dict(database=dict(type="files",paths=[str(file)]),
                      rules=[dict(type="not_null",table="借据",column="借据号")])
        self.config.write_text(yaml.safe_dump(config),encoding="utf-8")
        self.assertEqual(self.invoke("--xlsx",str(excel)),0)
        self.assertIn("input.xlsx",self.output.read_text(encoding="utf-8"))
        self.assertEqual(self.invoke("--xlsx",str(self.output)),2)

    def test_invalid_numeric_rows_have_data_exit_code_even_without_samples(self):
        config = {"database": {"path": str(self.db)}, "rules": [
            {"type": "range", "table": "items", "column": "label", "min": 0},
        ]}
        self.config.write_text(yaml.safe_dump(config), encoding="utf-8")
        self.assertEqual(self.invoke("--sample", "0"), 1)
        self.assertNotIn("example-row-", self.output.read_text(encoding="utf-8"))

    def test_sample_limit_and_zero(self):
        self.configure("SELECT label FROM items ORDER BY label")
        self.assertEqual(self.invoke("--sample", "1"), 1)
        html = self.output.read_text(encoding="utf-8")
        self.assertIn("example-row-one", html)
        self.assertNotIn("example-row-two", html)
        self.assertEqual(self.invoke("--sample", "0"), 1)
        self.assertNotIn("example-row-", self.output.read_text(encoding="utf-8"))

    def test_negative_sample_rejected(self):
        self.assertEqual(self.invoke("--sample", "-1"), 2)
        self.assertIn("--sample", self.stderr.getvalue())
        self.assertFalse(self.output.exists())

    def test_warn_data_and_execution_error_have_different_exit_codes(self):
        self.configure("SELECT label FROM items", severity="warn")
        self.assertEqual(self.invoke("--no-report"), 0)
        self.assertFalse(self.output.parent.exists())
        for severity in ("warn", "error"):
            with self.subTest(severity=severity):
                self.configure("SELECT * FROM missing_table", severity=severity)
                self.assertEqual(self.invoke(), 2)
                self.assertIn("missing_table", self.output.read_text(encoding="utf-8"))

    def test_no_report_ignores_output_path(self):
        original = self.config.read_bytes()
        self.assertEqual(self.invoke("--no-report", output=self.config), 0)
        self.assertEqual(self.config.read_bytes(), original)

    def test_refuse_overwriting_inputs(self):
        for path in (self.config, self.db):
            with self.subTest(path=path):
                original = path.read_bytes()
                self.assertEqual(self.invoke(output=path), 2)
                self.assertIn("不能覆盖", self.stderr.getvalue())
                self.assertEqual(path.read_bytes(), original)

    def test_refuse_hard_link_to_database(self):
        alias = self.root / "alias.html"
        try:
            os.link(self.db, alias)
        except OSError as exc:
            self.skipTest(f"测试目录不支持硬链接：{exc}")
        self.assertEqual(self.invoke(output=alias), 2)
        self.assertTrue(alias.samefile(self.db))

    def test_refuse_sqlite_journal_path(self):
        wal = Path(f"{self.db}-wal")
        self.assertEqual(self.invoke(output=wal), 2)
        self.assertFalse(wal.exists())

    def test_missing_database_does_not_create_files(self):
        self.db.unlink()
        self.assertEqual(self.invoke(), 2)
        self.assertTrue(self.stderr.getvalue())
        self.assertFalse(self.db.exists())
        self.assertFalse(self.output.exists())

    def test_write_failure_preserves_old_report_and_cleans_up(self):
        self.output.parent.mkdir()
        self.output.write_text("previous report", encoding="utf-8")
        with patch.object(Path, "replace", side_effect=PermissionError("access denied")):
            self.assertEqual(self.invoke(), 2)
        self.assertIn("无法写入", self.stderr.getvalue())
        self.assertEqual(self.output.read_text(encoding="utf-8"), "previous report")
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])

"""演示库与示例 YAML 应始终配套，并只使用虚构数据。"""
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from importlib.resources import files
from pathlib import Path

from fin_data_check.demo import create_demo, demo_config
from fin_data_check.engine import load_config, run_checks
from fin_data_check.report import render_html

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class TestDemo(unittest.TestCase):
    def test_demo_phone_rule_rejects_unicode_digits_and_trailing_newline(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "phones.db"
            with closing(sqlite3.connect(path)) as db:
                db.executescript("""
                    CREATE TABLE customer (phone TEXT);
                    INSERT INTO customer VALUES ('13800138000'), ('1380013800８'),
                      ('13800138000'||char(10));
                """)
            config = demo_config()
            config["database"]["path"] = str(path)
            config["rules"] = [rule for rule in config["rules"] if rule.get("column") == "phone"]
            result = run_checks(config).results[0]
            self.assertEqual((result.status, result.bad_count), ("fail", 2))

    def test_packaged_config_matches_example(self):
        source = EXAMPLES / "demo.yaml"
        packaged = files("fin_data_check").joinpath("demo.yaml")
        self.assertEqual(packaged.read_text(encoding="utf-8"), source.read_text(encoding="utf-8"))
        config = demo_config()
        config["database"]["path"] = "temporary.db"
        self.assertEqual(demo_config(), load_config(source))

    def test_create_demo_preserves_unrelated_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "existing.db"
            path.write_bytes(b"original")
            with self.assertRaises(FileExistsError):
                create_demo(path)
            self.assertEqual(path.read_bytes(), b"original")

    def test_demo_and_existing_file_protection(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "demo.db"
            # 关闭环境变量和 site-packages，验证源码脚本无需安装即可运行。
            command = [
                sys.executable, "-I", "-S", "-X", "utf8",
                str(EXAMPLES / "make_demo_db.py"), str(path),
            ]
            subprocess.run(command, check=True, capture_output=True)
            original = path.read_bytes()
            repeated = subprocess.run(command, capture_output=True, encoding="utf-8")
            self.assertNotEqual(repeated.returncode, 0)
            self.assertIn("文件已存在，未覆盖", repeated.stderr)
            self.assertEqual(path.read_bytes(), original)

            config = demo_config()
            config["database"]["path"] = str(path)
            report = run_checks(config)
            self.assertEqual((report.total, report.passed, report.error_failed), (12, 3, 9))
            self.assertEqual(report.execution_errors, 0)
            page = render_html(report)
            for raw in ("110101199001011234", "13300133000", "钱七"):
                self.assertNotIn(raw, page)
            self.assertIn("C003", page)
            self.assertIn("金额不符", page)
            self.assertIn("-500.0", page)

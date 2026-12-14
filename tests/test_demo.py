"""演示库与示例 YAML 应始终配套，并只使用虚构数据。"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fin_data_check.engine import load_config, run_checks
from fin_data_check.report import render_html

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class TestDemo(unittest.TestCase):
    def test_demo_and_existing_file_protection(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "demo.db"
            command = [sys.executable, "-X", "utf8", str(EXAMPLES / "make_demo_db.py"), str(path)]
            subprocess.run(command, check=True, capture_output=True)
            original = path.read_bytes()
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual(path.read_bytes(), original)

            config = load_config(EXAMPLES / "demo.yaml")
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

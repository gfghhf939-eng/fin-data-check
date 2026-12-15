"""执行引擎的边界条件，MySQL 测试无需驱动和数据库服务。"""
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch

from fin_data_check import engine


class TestEngine(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "测试 #1%20.db"
        self.database = {"path": str(path)}
        with closing(sqlite3.connect(path)) as conn:
            conn.executescript("""
                CREATE TABLE items (id INTEGER PRIMARY KEY, code TEXT);
                INSERT INTO items VALUES (1,'OK'),(2,'bad'),(3,'bad'),
                                         (4,'OK'),(5,'bad'),(6,NULL);
            """)

    def check(self, rule, limit=20, masks=()):
        config = {"database": self.database, "rules": [rule], "mask_columns": list(masks)}
        return engine.run_checks(config, sample_limit=limit).results[0]

    def test_sqlite_uri_and_read_only(self):
        conn, _, _ = engine.connect(self.database)
        with closing(conn):
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM items").fetchone()[0], 6)
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("DELETE FROM items")

    @patch.object(engine, "_BATCH_SIZE", 2)
    def test_count_after_sample_limit(self):
        rule = {"type": "custom_sql", "sql": "SELECT id FROM items ORDER BY id"}
        result = self.check(rule, limit=3)
        self.assertEqual(result.bad_count, 6)
        self.assertEqual(result.sample_rows, [{"id": 1}, {"id": 2}, {"id": 3}])

    @patch.object(engine, "_BATCH_SIZE", 2)
    def test_regex_checks_original_column_before_masking(self):
        rule = {"type": "regex", "table": "items", "column": "items.CODE", "pattern": "^OK$"}
        result = self.check(rule, limit=1, masks=["Code"])
        self.assertEqual(result.bad_count, 3)
        self.assertEqual(result.sample_rows, [{"id": 2, "code": "****"}])

    def test_mask_keeps_null(self):
        result = self.check({"type": "not_null", "table": "items", "column": "code"}, masks=["CODE"])
        self.assertEqual(result.sample_rows, [{"id": 6, "code": None}])

    def test_duplicate_query_columns_require_aliases(self):
        query = "SELECT a.id, b.id{} FROM items a, items b WHERE a.id=1 AND b.id=2"
        result = self.check({"type": "custom_sql", "sql": query.format("")})
        self.assertEqual(result.status, "error")
        self.assertIn("AS", result.error)
        self.assertEqual(result.sample_rows, [])
        aliased = self.check({"type": "custom_sql", "sql": query.format(" AS other_id")})
        self.assertEqual(aliased.sample_rows, [{"id": 1, "other_id": 2}])

    def test_expect_requires_one_cell(self):
        for sql in ("SELECT NULL WHERE 0", "SELECT NULL UNION ALL SELECT 1", "SELECT NULL, 1"):
            with self.subTest(sql=sql):
                result = self.check({"type": "custom_sql", "sql": sql, "expect": None})
                self.assertEqual(result.status, "error")
                self.assertIn("1 行 1 列", result.error)

    def test_expect_null_and_large_integers(self):
        cases = [
            ("SELECT NULL", None, "pass"),
            ("SELECT NULL", "None", "fail"),
            ("SELECT 9007199254740993", 9007199254740992, "fail"),
        ]
        for sql, expect, status in cases:
            with self.subTest(sql=sql, expect=expect):
                result = self.check({"type": "custom_sql", "sql": sql, "expect": expect})
                self.assertEqual(result.status, status)

    def test_expect_hides_values_in_notes_and_samples(self):
        rule = {"type": "custom_sql", "sql": "SELECT code FROM items WHERE id=2", "expect": "OK"}
        for options in ({"limit": 0}, {"masks": ["CODE"]}):
            with self.subTest(options=options):
                result = self.check(rule, **options)
                self.assertEqual(result.status, "fail")
                self.assertNotIn("OK", result.note)
                self.assertNotIn("bad", result.note)
                self.assertNotIn("bad", str(result.sample_rows))


class TestConfigYaml(unittest.TestCase):
    def test_duplicate_keys_and_explicit_merge_override(self):
        source = """database: {path: items.db}
base: &base {type: unique, table: items, column: id}
rules:
  - <<: *base
    column: code
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rules.yaml"
            path.write_text(source, encoding="utf-8")
            rule = engine.load_config(path)["rules"][0]
            self.assertEqual(rule, {"type": "unique", "table": "items", "column": "code"})
            path.write_text(source + "    column: id\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "第 6 行.*column"):
                engine.load_config(path)


class TestMySQL(unittest.TestCase):
    db = {"type": "mysql", "password_env": "FDC_TEST_PASSWORD"}

    def test_missing_password_env(self):
        with patch.dict(os.environ):
            os.environ.pop("FDC_TEST_PASSWORD", None)
            with self.assertRaisesRegex(ValueError, "FDC_TEST_PASSWORD"):
                engine.connect(self.db)

    @patch.dict(os.environ, {"FDC_TEST_PASSWORD": "test-secret"})
    def test_streaming_cursor_and_raw_sql(self):
        driver = ModuleType("pymysql")
        driver.cursors = ModuleType("pymysql.cursors")
        driver.cursors.SSCursor = Mock()
        driver.connect = Mock()
        conn = driver.connect.return_value
        cursor = conn.cursor.return_value
        cursor.description = [("code",)]
        cursor.fetchmany.side_effect = [[("A",), ("B",)], []]
        sql = "SELECT code FROM items WHERE code LIKE 'A%?'"
        config = {"database": self.db, "rules": [{"type": "custom_sql", "sql": sql}]}
        with patch.dict(sys.modules, {"pymysql": driver, "pymysql.cursors": driver.cursors}):
            report = engine.run_checks(config, sample_limit=1)
        kwargs = driver.connect.call_args.kwargs
        self.assertIs(kwargs["cursorclass"], driver.cursors.SSCursor)
        self.assertEqual(kwargs["password"], "test-secret")
        self.assertNotIn("test-secret", report.database_desc)
        cursor.execute.assert_called_once_with(sql)
        self.assertEqual(report.results[0].bad_count, 2)
        self.assertEqual(report.results[0].sample_rows, [{"code": "A"}])
        cursor.close.assert_called_once()
        conn.close.assert_called_once()

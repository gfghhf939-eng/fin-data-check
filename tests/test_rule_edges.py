"""在 SQLite 内存库复现规则边界，并检查 PyMySQL 所需的 SQL 格式。"""
import sqlite3
import unittest

from fin_data_check.rules import RULE_BUILDERS, Rule
from fin_data_check.sqlite_numbers import register_sqlite_functions


def build(**config):
    rule = Rule.from_dict(config)
    return RULE_BUILDERS[rule.type](rule)


RECONCILE = dict(type="cross_table_sum", table="detail", group_by="id", sum_column="amount",
                 ref_table="summary", ref_key="id", ref_column="balance")


class TestRuleQueries(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        register_sqlite_functions(self.db)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE detail (id TEXT, amount REAL, status TEXT DEFAULT '正常');
            CREATE TABLE summary (id TEXT, balance REAL, status TEXT DEFAULT '正常');
        """)

    def query(self, **config):
        q = build(**config)
        return [dict(row) for row in self.db.execute(q.sql, q.params)]

    def test_missing_keys_and_null_amounts(self):
        self.db.executescript("""
            INSERT INTO detail (id, amount) VALUES
              ('D', 0), ('N', NULL), ('M', NULL), ('M', 10), ('B', 0);
            INSERT INTO summary (id, balance) VALUES
              ('S', 0), ('T', 0.001), ('Z', NULL), ('N', 10), ('M', 10), ('B', NULL);
        """)
        rows = self.query(**RECONCILE, tolerance=0.01)
        self.assertEqual({r["key_value"]: r["issue"] for r in rows}, {
            "D": "缺少汇总", "S": "缺少明细", "T": "缺少明细", "Z": "缺少明细",
            "M": "明细金额为空", "N": "明细金额为空", "B": "汇总金额为空",
        })
        self.assertEqual(len(rows), 7)
        self.assertTrue(all(r["diff"] is None for r in rows if "为空" in r["issue"]))

    def test_equal_duplicate_summary_values_are_not_a_match(self):
        self.db.executescript("""
            INSERT INTO detail (id, amount) VALUES ('A', 10);
            INSERT INTO summary (id, balance) VALUES ('A', 10), ('A', 10);
        """)
        rows = self.query(**RECONCILE)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["issue"], "汇总键重复")
        self.assertIsNone(rows[0]["diff"])

    def test_filters_on_both_sides_and_both_join_directions(self):
        self.db.executescript("""
            INSERT INTO detail VALUES
              ('A', 1, '正常'), ('A', 9, '撤销'), ('B', 1, '撤销'), ('C', 1, '正常');
            INSERT INTO summary VALUES
              ('A', 1, '正常'), ('B', 1, '正常'), ('C', 1, '撤销'), ('D', 1, '撤销');
        """)
        rows = self.query(**RECONCILE, where="status = '正常'", ref_where="status = '正常'")
        self.assertCountEqual([(r["key_value"], r["issue"]) for r in rows],
                              [("B", "缺少明细"), ("C", "缺少汇总")])

    def test_tolerance_is_inclusive_but_does_not_round_values(self):
        self.db.executescript("""
            INSERT INTO detail (id, amount) VALUES
              ('A', 100.01), ('B', 99.99), ('C', 100.010001), ('D', 99.989999);
            INSERT INTO summary (id, balance) SELECT id, 100 FROM detail;
        """)
        rows = self.query(**RECONCILE, tolerance="0.01")
        self.assertCountEqual([r["key_value"] for r in rows], ["C", "D"])
        self.assertTrue(all(r["issue"] == "金额不符" for r in rows))

    def test_foreign_key_filter_only_refers_to_source(self):
        self.db.executescript("""
            INSERT INTO detail VALUES ('A', 1, '正常'), ('B', 1, '撤销'), (NULL, 2, '正常');
        """)
        for where in ("status = '正常'", "a.status = '正常'"):
            rows = self.query(type="foreign_key", table="detail", column="id",
                              ref_table="summary", ref_column="id", where=where)
            self.assertEqual([r["id"] for r in rows], ["A"])

    def test_quoted_identifiers_and_numeric_zero(self):
        self.db.executescript("""
            CREATE TABLE [order] ([1] INTEGER, [名称] TEXT);
            INSERT INTO [order] VALUES (0, '中文'), (NULL, '短');
        """)
        rows = self.query(type="not_null", table="main.order", column="order.1")
        self.assertEqual([r["名称"] for r in rows], ["短"])
        rows = self.query(type="length", table="order", column="名称", exact=2)
        self.assertEqual([r["名称"] for r in rows], ["短"])

    def test_numeric_bounds_include_endpoints_and_skip_null(self):
        self.db.execute("INSERT INTO detail (amount) VALUES (NULL), (0), (1), (2)")
        rows = self.query(type="range", table="detail", column="amount", min=0, max=1)
        self.assertEqual([r["amount"] for r in rows], [2])


class TestRuleBuilders(unittest.TestCase):
    def test_mysql_numeric_queries_are_independent_of_sqlite_functions(self):
        for query in (build(type="range", table="detail", column="amount", min=0, max=10),
                      build(**RECONCILE, tolerance="0.01")):
            mysql = query.for_mysql() % tuple(query.params)
            self.assertNotIn("fdc_", mysql)
            self.assertNotIn("?", mysql)

    def test_reject_invalid_parameters(self):
        invalid = [
            dict(type="unique", columns="ab"), dict(type="unique", columns=[]),
            dict(type="unique", column="a", columns=["b"]),
            dict(type="not_null", column="a\n"), dict(type="not_null", column=1),
            dict(type="not_null", column="other.id"), dict(type="not_null", column="a", where=False),
            dict(type="enum", column="a", values=["A", None]),
            dict(type="enum", column="a", values=[float("nan")]),
            dict(type="range", column="a", min=None), dict(type="range", column="a", min=2, max=1),
            dict(type="length", column="a", exact=-1), dict(type="length", column="a", min=1.5),
            dict(type="length", column="a", exact=2, min=3),
            dict(type="foreign_key", column="a", ref_table=None, ref_column="id"),
        ]
        for params in invalid:
            with self.subTest(params=params), self.assertRaises(ValueError):
                build(table="detail", **params)
        for value in (-1, None, True, float("inf"), float("nan"), "abc"):
            with self.subTest(tolerance=value), self.assertRaises(ValueError):
                build(**RECONCILE, tolerance=value)

    def test_mysql_keeps_user_sql_literal_characters(self):
        condition = "status LIKE '%?{x}%' AND LENGTH(status) > 1"
        query = build(type="length", table="detail", column="id", min=2, where=condition)
        mysql_sql = query.for_mysql() % tuple(query.params)
        self.assertIn(condition, mysql_sql)
        self.assertIn("CHAR_LENGTH(", mysql_sql)
        self.assertIn(condition, query.sql)
        self.assertNotIn("CHAR_LENGTH(", query.sql)
        query = build(**RECONCILE, where=condition, ref_where=condition)
        self.assertEqual((query.for_mysql() % tuple(query.params)).count(condition), 4)
        custom = "SELECT '?', '10%', LENGTH('中文')"
        self.assertEqual(build(type="custom_sql", sql=custom).for_mysql(), custom)

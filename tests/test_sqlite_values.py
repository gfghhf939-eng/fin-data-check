"""用实际 SQLite 文件检验存储类型、对账精度和规则边界。"""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fin_data_check.engine import run_checks


RECONCILE = dict(type="cross_table_sum", table="flow", group_by="id", sum_column="amount",
                 ref_table="totals", ref_key="id", ref_column="balance")


class TestSQLiteValues(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "账本.db"
        self.insert("""
            CREATE TABLE flow (id TEXT, amount REAL);
            CREATE TABLE totals (id TEXT, balance REAL);
            CREATE TABLE entries (id TEXT, value TEXT);
        """)

    def insert(self, script):
        with closing(sqlite3.connect(self.path)) as conn:
            conn.executescript(script)

    def check(self, **rule):
        config = {"database": {"path": self.path}, "rules": [rule]}
        result = run_checks(config).results[0]
        self.assertFalse(result.error, result.error)
        return result

    def test_min_only_flags_non_numeric_values_in_real_column(self):
        self.insert("""
            INSERT INTO flow VALUES ('valid', 0), ('null', NULL), ('text', 'abc'),
              ('prefix', '3元'), ('empty', ''), ('blob', x'31'), ('infinite', 1e999);
        """)
        result = self.check(type="range", table="flow", column="amount", min=0)
        self.assertEqual(result.status, "fail")
        self.assertCountEqual([r["id"] for r in result.sample_rows],
                              ["text", "prefix", "empty", "blob", "infinite"])

    def test_text_values_use_numeric_order_including_endpoints(self):
        self.insert("""
            INSERT INTO entries VALUES ('a','2'), ('b','9'), ('c','10'), ('d','100'),
              ('e','1.99'), ('f','2.00'), ('g','+1e1'), ('h',' 08 '), ('i',NULL);
        """)
        result = self.check(type="range", table="entries", column="value", min="2", max=10)
        self.assertCountEqual([r["value"] for r in result.sample_rows], ["1.99", "100"])

    def test_max_only_rejects_partial_numbers_and_keeps_filter(self):
        self.insert("""
            INSERT INTO entries VALUES ('a','-1.5'), ('b','.2'), ('c','12x'), ('d','1_0'),
              ('e','３'), ('f','NaN'), ('g','Infinity'), ('h','  '), ('skip','invalid');
        """)
        result = self.check(type="range", table="entries", column="value",
                            max=20, where="id <> 'skip'")
        self.assertCountEqual([r["id"] for r in result.sample_rows], list("cdefgh"))

    def test_quoted_decimal_limit_preserves_digits_beyond_float_precision(self):
        self.insert("""
            INSERT INTO entries VALUES ('a', '9007199254740993.01'), ('b', '9007199254740993.02');
        """)
        result = self.check(type="range", table="entries", column="value", max="9007199254740993.01")
        self.assertEqual([r["id"] for r in result.sample_rows], ["b"])

    def test_invalid_amounts_do_not_reconcile_as_zero_or_numeric_prefix(self):
        self.insert("""
            INSERT INTO flow VALUES ('A', 10), ('A', 'abc'), ('B', '12x'), ('C', 0),
              ('D', 0), ('E', x'30'), ('F', 10), ('F', 'bad');
            INSERT INTO totals VALUES ('A', 10), ('B', 12), ('C', 'abc'), ('D', ''),
              ('E', 0), ('F', 10);
        """)
        result = self.check(**RECONCILE, tolerance=100, where="id != 'F' OR amount = 10")
        self.assertEqual(result.bad_count, 5)
        self.assertEqual({r["key_value"]: r["issue"] for r in result.sample_rows}, {
            "A": "明细金额非数字", "B": "明细金额非数字", "C": "汇总金额非数字",
            "D": "汇总金额非数字", "E": "明细金额非数字",
        })
        self.assertTrue(all(r["diff"] is None for r in result.sample_rows))

    def test_zero_tolerance_handles_decimal_sums_and_keeps_real_discrepancies(self):
        self.insert("""
            INSERT INTO flow VALUES ('A', 0.1), ('A', 0.2), ('B', 0.01), ('B', 0.02),
              ('C', 1.0000000001), ('D', 1e16), ('D', 0.01), ('D', -1e16);
            INSERT INTO totals VALUES ('A', 0.3), ('B', 0.03), ('C', 1), ('D', 0.01);
        """)
        rows = self.check(**RECONCILE).sample_rows
        self.assertEqual([r["key_value"] for r in rows], ["C"])
        self.assertEqual(float(rows[0]["diff"]), 1e-10)

    def test_tolerance_is_inclusive_in_both_directions_without_rounding(self):
        self.insert("""
            INSERT INTO flow VALUES ('A', 0.1), ('A', 0.2), ('B', -0.1), ('B', -0.2),
              ('C', 0.30000001), ('D', -0.30000001);
            INSERT INTO totals VALUES ('A', 0.29), ('B', -0.29), ('C', 0.29), ('D', -0.29);
        """)
        rows = self.check(**RECONCILE, tolerance="0.01").sample_rows
        self.assertCountEqual([r["key_value"] for r in rows], ["C", "D"])
        self.assertCountEqual([float(r["diff"]) for r in rows], [0.01000001, -0.01000001])

    def test_text_amounts_reconcile_without_losing_cents(self):
        self.insert("""
            CREATE TABLE ledger (id TEXT, balance TEXT);
            INSERT INTO entries VALUES ('A','9007199254740993.01'), ('A','0.02'),
              ('B','9007199254740993.04'), ('C','3e-1');
            INSERT INTO ledger VALUES ('A','9007199254740993.03'), ('B','9007199254740993.03'),
              ('C','0.30');
        """)
        rows = self.check(**dict(RECONCILE, table="entries", sum_column="value",
                                 ref_table="ledger")).sample_rows
        self.assertEqual([r["key_value"] for r in rows], ["B"])
        self.assertEqual(str(rows[0]["diff"]), "0.01")
        self.assertEqual(str(rows[0]["detail_sum"]), "9007199254740993.04")

    def test_sum_beyond_signed_64_bit_still_detects_one_unit(self):
        self.insert("""
            CREATE TABLE cents (id TEXT, amount INTEGER);
            INSERT INTO cents VALUES ('A',9000000000000000000),('A',9000000000000000000),
              ('B',9000000000000000000),('B',9000000000000000000);
            INSERT INTO entries VALUES ('A','18000000000000000000'),('B','18000000000000000001');
        """)
        rows = self.check(**dict(RECONCILE, table="cents", ref_table="entries",
                                 ref_column="value")).sample_rows
        self.assertEqual([(r["key_value"], r["diff"]) for r in rows], [("B", -1)])

    def test_quoted_tolerance_does_not_round_up_to_match(self):
        self.insert("INSERT INTO flow VALUES ('A', 0.01); INSERT INTO totals VALUES ('A', 0);")
        self.assertEqual(self.check(**RECONCILE, tolerance="0.0099999999999999999").bad_count, 1)

    def test_phone_pattern_rejects_final_newline_and_non_ascii_digits(self):
        self.insert("""
            INSERT INTO entries VALUES ('a','13800138000'), ('b','13800138000'||char(10)),
              ('c','138001380０0'), ('d','１３８００１３８０００'), ('e',NULL), ('f','');
        """)
        result = self.check(type="regex", table="entries", column="value", pattern=r"^1[3-9]\d{9}$")
        self.assertCountEqual([r["id"] for r in result.sample_rows], ["b", "c", "d"])

    def test_regex_preserves_substring_and_unicode_word_matching(self):
        self.insert("INSERT INTO entries VALUES ('a','客户甲'), ('b','账户乙');")
        result = self.check(type="regex", table="entries", column="value", pattern="户甲")
        self.assertEqual([r["id"] for r in result.sample_rows], ["b"])
        self.assertTrue(self.check(type="regex", table="entries", column="value", pattern=r"^\w+$").passed)

    def test_regex_keeps_unicode_words_with_ascii_suffix(self):
        self.insert("INSERT INTO entries VALUES ('a','客户01'), ('b','客户０１');")
        result = self.check(type="regex", table="entries", column="value", pattern=r"^\w+\d{2}$")
        self.assertEqual([r["id"] for r in result.sample_rows], ["b"])

    def test_regex_literal_dollar_does_not_force_fullmatch(self):
        self.insert("INSERT INTO entries VALUES ('b','客户$10');")
        self.assertTrue(self.check(type="regex", table="entries", column="value", pattern=r"^客户\$").passed)

    def test_fullwidth_parentheses_in_column(self):
        self.insert("CREATE TABLE 账单 ([金额（元）] TEXT); INSERT INTO 账单 VALUES ('-2');")
        result = self.check(type="range", table="账单", column="账单.金额（元）", min=0)
        self.assertEqual(result.sample_rows, [{"金额（元）": "-2"}])

    def test_leading_comments_before_select_or_with(self):
        for sql in ("-- 核对流水\r\n /* 第二行 */ SELECT '--文字' AS result;",
                    "/* 说明\n 多行 */ -- 注释\nWITH a AS (SELECT '--文字') SELECT * FROM a"):
            with self.subTest(sql=sql):
                self.assertTrue(self.check(type="custom_sql", sql=sql, expect="--文字").passed)

    def test_comments_do_not_allow_non_queries(self):
        for sql in ("-- SELECT\nDELETE FROM flow", "/* SELECT */ UPDATE flow SET id = 'a'",
                    "/* 未闭合 SELECT 1", "-- 仅注释"):
            with self.subTest(sql=sql):
                result = run_checks({"database": {"path": self.path},
                                     "rules": [{"type": "custom_sql", "sql": sql}]}).results[0]
                self.assertEqual(result.status, "error")
                self.assertIn("只允许 SELECT", result.error)

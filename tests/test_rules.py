"""每种规则的通过/失败测试。用 unittest，零额外依赖：

    python -m unittest discover -s tests -v
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fin_data_check.engine import run_checks


class RuleTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp.name) / "test.db")
        conn = sqlite3.connect(self.db_path)
        conn.executescript(
            """
            CREATE TABLE customer (customer_id TEXT, name TEXT, id_card TEXT,
                                   phone TEXT, level TEXT, age INTEGER);
            CREATE TABLE account (account_id TEXT, customer_id TEXT, balance REAL);
            CREATE TABLE flow (customer_id TEXT, amount REAL);
            CREATE TABLE balance (customer_id TEXT, balance REAL);
            INSERT INTO customer VALUES
              ('C1','张三','110101199001011234','13800138000','黄金',30),
              ('C2','李四','310101198505052345','13900139000','白银',25);
            INSERT INTO account VALUES ('A1','C1',100.0),('A2','C2',200.0);
            INSERT INTO flow VALUES ('C1',60.0),('C1',40.0),('C2',200.0);
            INSERT INTO balance VALUES ('C1',100.0),('C2',200.0);
            """
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def insert(self, sql):
        conn = sqlite3.connect(self.db_path)
        conn.execute(sql)
        conn.commit()
        conn.close()

    def check(self, rule: dict):
        config = {
            "database": {"type": "sqlite", "path": self.db_path},
            "rules": [rule],
        }
        return run_checks(config).results[0]


class TestNotNull(RuleTestBase):
    rule = {"name": "姓名非空", "type": "not_null", "table": "customer", "column": "name"}

    def test_pass(self):
        self.assertTrue(self.check(self.rule).passed)

    def test_fail(self):
        self.insert("INSERT INTO customer VALUES ('C3','','x','13800138001','普通',20)")
        result = self.check(self.rule)
        self.assertFalse(result.passed)
        self.assertEqual(result.bad_count, 1)


class TestUnique(RuleTestBase):
    rule = {"name": "身份证唯一", "type": "unique", "table": "customer", "column": "id_card"}

    def test_pass(self):
        self.assertTrue(self.check(self.rule).passed)

    def test_fail(self):
        self.insert(
            "INSERT INTO customer VALUES ('C3','王五','110101199001011234','13800138001','普通',20)"
        )
        self.assertFalse(self.check(self.rule).passed)


class TestRange(RuleTestBase):
    rule = {"name": "年龄范围", "type": "range", "table": "customer",
            "column": "age", "min": 0, "max": 150}

    def test_pass(self):
        self.assertTrue(self.check(self.rule).passed)

    def test_fail(self):
        self.insert("INSERT INTO customer VALUES ('C3','王五','x','13800138001','普通',200)")
        self.assertFalse(self.check(self.rule).passed)


class TestEnum(RuleTestBase):
    rule = {"name": "等级枚举", "type": "enum", "table": "customer",
            "column": "level", "values": ["普通", "白银", "黄金", "钻石"]}

    def test_pass(self):
        self.assertTrue(self.check(self.rule).passed)

    def test_fail(self):
        self.insert("INSERT INTO customer VALUES ('C3','王五','x','13800138001','至尊',20)")
        self.assertFalse(self.check(self.rule).passed)


class TestRegex(RuleTestBase):
    rule = {"name": "手机号格式", "type": "regex", "table": "customer",
            "column": "phone", "pattern": r"^1[3-9]\d{9}$"}

    def test_pass(self):
        self.assertTrue(self.check(self.rule).passed)

    def test_fail(self):
        self.insert("INSERT INTO customer VALUES ('C3','王五','x','12345','普通',20)")
        result = self.check(self.rule)
        self.assertFalse(result.passed)
        self.assertEqual(result.sample_rows[0]["customer_id"], "C3")


class TestLength(RuleTestBase):
    rule = {"name": "身份证18位", "type": "length", "table": "customer",
            "column": "id_card", "exact": 18}

    def test_pass(self):
        self.assertTrue(self.check(self.rule).passed)

    def test_fail(self):
        self.insert("INSERT INTO customer VALUES ('C3','王五','123','13800138001','普通',20)")
        self.assertFalse(self.check(self.rule).passed)


class TestForeignKey(RuleTestBase):
    rule = {"name": "账户客户存在", "type": "foreign_key", "table": "account",
            "column": "customer_id", "ref_table": "customer", "ref_column": "customer_id"}

    def test_pass(self):
        self.assertTrue(self.check(self.rule).passed)

    def test_fail(self):
        self.insert("INSERT INTO account VALUES ('A9','C999',50.0)")
        self.assertFalse(self.check(self.rule).passed)


class TestCrossTableSum(RuleTestBase):
    rule = {"name": "流水对账", "type": "cross_table_sum", "table": "flow",
            "group_by": "customer_id", "sum_column": "amount",
            "ref_table": "balance", "ref_key": "customer_id",
            "ref_column": "balance", "tolerance": 0.01}

    def test_pass(self):
        self.assertTrue(self.check(self.rule).passed)

    def test_fail_amount_mismatch(self):
        self.insert("INSERT INTO flow VALUES ('C1', 1.0)")
        result = self.check(self.rule)
        self.assertFalse(result.passed)
        self.assertEqual(result.bad_count, 1)

    def test_fail_missing_in_summary(self):
        self.insert("INSERT INTO flow VALUES ('C9', 10.0)")
        self.assertFalse(self.check(self.rule).passed)

    def test_fail_missing_in_detail(self):
        self.insert("INSERT INTO balance VALUES ('C8', 10.0)")
        self.assertFalse(self.check(self.rule).passed)


class TestCustomSql(RuleTestBase):
    def test_zero_rows_pass(self):
        rule = {"name": "无负余额", "type": "custom_sql",
                "sql": "SELECT * FROM account WHERE balance < 0"}
        self.assertTrue(self.check(rule).passed)

    def test_zero_rows_fail(self):
        self.insert("INSERT INTO account VALUES ('A9','C1',-1.0)")
        rule = {"name": "无负余额", "type": "custom_sql",
                "sql": "SELECT * FROM account WHERE balance < 0"}
        self.assertFalse(self.check(rule).passed)

    def test_expect_pass(self):
        rule = {"name": "客户数", "type": "custom_sql",
                "sql": "SELECT COUNT(*) FROM customer", "expect": 2}
        self.assertTrue(self.check(rule).passed)

    def test_expect_fail(self):
        rule = {"name": "客户数", "type": "custom_sql",
                "sql": "SELECT COUNT(*) FROM customer", "expect": 99}
        result = self.check(rule)
        self.assertFalse(result.passed)
        self.assertIn("实际值 2", result.note)

    def test_reject_non_select(self):
        rule = {"name": "非法", "type": "custom_sql", "sql": "DELETE FROM customer"}
        result = self.check(rule)
        self.assertFalse(result.passed)
        self.assertIn("只允许 SELECT", result.error)


class TestConfigValidation(RuleTestBase):
    def test_unknown_rule_type(self):
        with self.assertRaises(ValueError):
            self.check({"name": "x", "type": "不存在的类型", "table": "customer"})

    def test_bad_identifier(self):
        result = self.check({"name": "x", "type": "not_null",
                             "table": "customer; DROP TABLE customer", "column": "name"})
        self.assertFalse(result.passed)
        self.assertIn("非法", result.error)


if __name__ == "__main__":
    unittest.main()

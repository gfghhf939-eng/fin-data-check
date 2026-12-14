"""生成报告时区分数据失败与执行错误，并保护 HTML 与控制台输出。"""
import io
import unittest
from contextlib import redirect_stdout

from fin_data_check.engine import CheckReport, RuleResult
from fin_data_check.report import print_summary, render_html
from fin_data_check.rules import Rule


class TestReport(unittest.TestCase):
    def test_html_escapes_config_rows_sql_and_errors(self):
        text = '<script>alert("abc")</script>'
        rule = Rule(text, "custom_sql", description=text)
        report = CheckReport(text, [
            RuleResult(rule, False, 1, [{text: text}], [text], sql=text, note=text),
            RuleResult(rule, False, error=text),
        ], database_desc=text, mask_columns=(text,))
        page = render_html(report)
        self.assertNotIn(text, page)
        self.assertIn('&lt;script&gt;alert(&quot;abc&quot;)&lt;/script&gt;', page)
        self.assertNotIn('<script src=', page)
        self.assertNotIn('stylesheet" href=', page)

    def test_status_counts_and_gbk_console(self):
        blocking = Rule("身份证唯一", "unique")
        warning = Rule("姓名非空", "not_null", severity="warn")
        report = CheckReport("校验", [
            RuleResult(blocking, True),
            RuleResult(blocking, False, bad_count=2),
            RuleResult(warning, False, bad_count=3),
            RuleResult(warning, False, error="缺少表"),
        ])
        page = render_html(report)
        for status in ("pass", "fail", "warn", "error"):
            self.assertEqual(page.count(f'data-status="{status}"'), 1)
        self.assertIn("2 组", page)
        with io.TextIOWrapper(io.BytesIO(), encoding="gbk") as stream:
            with redirect_stdout(stream):
                print_summary(report)
            stream.seek(0)
            summary = stream.read()
        self.assertIn("通过 1，失败 1，警告 1，执行错误 1", summary)

    def test_distinguish_null_empty_and_zero(self):
        row = {"a": None, "b": "", "c": 0}
        result = RuleResult(Rule("样本", "not_null"), False, 12, [row])
        page = render_html(CheckReport("测试", [result]))
        self.assertIn("<em>NULL</em>", page)
        self.assertIn("<em>空字符串</em>", page)
        self.assertIn("<td>0</td>", page)
        self.assertIn("展示 1 / 12", page)

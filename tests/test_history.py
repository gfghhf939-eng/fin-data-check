"""历史只能从本次服务持有的只读副本生成。"""
import base64
import io
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from fin_data_check.imports import import_files
from fin_data_check.web import create_server


RULE = dict(name="余额范围", table="账本", column="金额", type="range", min=0, track_by=["编号"])


class HistoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "store"
        override = patch.dict(os.environ, FDC_DATA_DIR=str(self.home))
        override.start()
        self.addCleanup(override.stop)
        self.restart()

    def restart(self):
        server = create_server(0)
        self.addCleanup(server.server_close)
        self.post = lambda route, **kw: server.dispatch("/api/" + route, kw)
        self.server = server

    def load(self, rows):
        data = ("编号,金额,备注\n" + rows).encode()
        return self.post("files", files=[dict(name="账本.csv", data=base64.b64encode(data).decode())])["id"]

    def save(self, rows, rule=RULE, name="复核", **kwargs):
        config = dict(rules=[rule], mask_columns=kwargs.pop("mask", []))
        return self.post("history/save", id=self.load(rows), config=config, name=name, **kwargs)["id"]

    def test_no_implicit_persistence(self):
        self.assertFalse(self.post("history")["runs"])
        self.assertFalse(self.post("presets")["presets"])
        self.post("check", id=self.load("a,-1,xx"), config=dict(rules=[RULE]), sample=0)
        self.assertFalse(self.home.exists())

    def test_all_statuses_and_restart(self):
        a = self.save("0001,-1,x\n0002,-2,x\n0003,-3,x\n0004,2,x\n0005,-4,x", name="初检")
        self.server.server_close()
        self.restart()
        b = self.save("0004,-6,x\n0003,,x\n0002,-9,x\n0001,2,x")
        args = dict(before=a, after=b)
        out = self.post("history/compare", **args)
        self.assertEqual(out["counts"], {"new": 1, "fixed": 1, "open": 1, "review": 2})
        self.assertEqual([b, a], [r["id"] for r in self.post("history")["runs"]])
        self.assertEqual(len(out["rows"]), 5)
        self.assertEqual(len(self.post("history/compare", status="review", **args)["rows"]), 2)
        self.assertNotIn("0001,-1", str(out))
        data = self.post("history/xlsx", **args)
        book = load_workbook(io.BytesIO(data))
        self.assertEqual(book.sheetnames, ["整改概览", "规则对比", "整改明细"])
        self.assertEqual(book["整改明细"].max_row, 6)
        self.assertIn("已修复", [r[0].value for r in book["整改明细"]])
        self.post("history/delete", id=a)
        self.assertEqual(len(self.post("history")["runs"]), 1)
        with self.assertRaisesRegex(ValueError, "不存在"):
            self.post("history/compare", **args)

    def test_confirmation_requires_unambiguous_key(self):
        a = self.save("a,-1,x\na,1,x\n,-3,x")
        b = self.save("a,2,x\nb,0,x")
        report = self.post("history/compare", before=a, after=b)
        self.assertEqual(report["counts"]["review"], 2)
        self.assertEqual(report["counts"]["fixed"], 0)

    def test_group_and_opaque_query(self):
        rule = dict(type="unique", table="账本", column="编号")
        a = self.save("001,0,x\n001,2,x\n002,2,x", rule)
        b = self.save("001,0,x\n002,2,x", rule)
        self.assertEqual(self.post("history/compare", before=a, after=b)["counts"]["fixed"], 1)
        rule = dict(type="custom_sql", sql="SELECT 编号 FROM 账本 WHERE 金额='bad'", track_by=["编号"])
        a = self.save("001,bad,x", rule)
        b = self.save("001,0,x", rule)
        self.assertEqual(self.post("history/compare", before=a, after=b)["counts"]["review"], 1)

    def test_no_raw_values_or_secret_in_default_storage(self):
        data = "example_sensitive_key,-123456789,SECRET_NOTES"
        a = self.save(data)
        b = self.save(data, mask=["编号"], labels=True)
        for p in self.home.iterdir():
            raw = p.read_bytes()
            for token in ("example_sensitive_key", "-123456789", "SECRET_NOTES"):
                self.assertNotIn(token.encode(), raw)
        out = self.post("history/compare", before=a, after=b)
        self.assertEqual(out["counts"]["open"], 1)
        self.assertNotIn("example_sensitive_key", str(out))
        c = self.save(data, labels=True)
        self.assertIn("example_sensitive_key", str(self.post("history/compare", before=a, after=c)))
        self.assertNotIn("example_sensitive_key", str(self.post("history/compare", before=c, after=b)))

    def test_reject_invalid_runs_and_unrelated_checks(self):
        with self.assertRaisesRegex(ValueError, "执行错误"):
            self.save("a,1,x", dict(RULE, column="无效"))
        self.assertFalse(self.post("history")["runs"])
        a = self.save("a,-1,x")
        b = self.save("a,1,x", dict(RULE, min=10))
        for other in (a, b):
            with self.assertRaises(ValueError):
                self.post("history/compare", before=a, after=other)

    def test_presets_strip_connection_and_survive_restart(self):
        raw = dict(database={"password": "secret"}, rules=[RULE], mask_columns=["编号"])
        key = self.post("presets/save", name="日终", config=raw)["id"]
        self.server.server_close()
        self.restart()
        self.assertEqual(self.post("presets")["presets"][0]["name"], "日终")
        config = self.post("presets/get", id=key)["config"]
        self.assertNotIn("database", config)
        self.assertEqual(config["mask_columns"], ["编号"])
        self.assertEqual(config["rules"], [RULE])
        with self.assertRaisesRegex(ValueError, "同名"):
            self.post("presets/save", name=" 日终 ", config=raw)
        self.post("presets/delete", id=key)
        self.assertFalse(self.post("presets")["presets"])

    def test_repayment_recheck_uses_entire_population(self):
        source = Path(__file__).resolve().parents[1] / "examples" / "repayment.xlsx"
        db = self.post("files", files=[dict(name=source.name, data=base64.b64encode(source.read_bytes()).decode())])
        config = self.post("template", id=db["id"], template="repayment")["config"]
        config["mask_columns"].append("借据号")
        first = self.post("history/save", id=db["id"], config=config, name="初检", labels=True)
        self.assertEqual((first["bad"], first["skipped"], first["passed"]), (4, 5, 9))
        updated = self.home.parent / "corrected.db"
        import_files([(source.name, source.read_bytes())], updated)
        with closing(sqlite3.connect(updated)) as conn, conn:
            conn.execute("UPDATE 还款计划 SET 利息（分）='200' WHERE 借据号='0002' AND 期次='2'")
            conn.execute("UPDATE 还款计划 SET 本期本金（分）='10000' WHERE 借据号='0003' AND 期次='2'")
        db = self.post("database", name=updated.name, data=base64.b64encode(updated.read_bytes()).decode())
        last = self.post("history/save", id=db["id"], config=config, name="复核", labels=True)
        self.assertEqual((last["bad"], last["skipped"], last["passed"]), (0, 0, 16))
        out = self.post("history/compare", before=first["id"], after=last["id"])
        self.assertEqual(out["counts"]["fixed"], 4)
        self.assertEqual([r["rule"][:3] for r in out["rows"]], ["C01", "C04", "C06", "C09"])
        self.assertFalse(any(r["label"] for r in out["rows"]))

    def test_failed_validation_and_size_limits_leave_no_partial_history(self):
        with self.assertRaisesRegex(ValueError, "统计与页面不一致"):
            self.save("x,-1,x", expected=[["pass", 1, 0, 0]])
        with self.assertRaisesRegex(ValueError, "track_by"):
            self.save("x,-1,x", dict(RULE, track_by=["无效"]))
        with patch("fin_data_check.tracking._MAX_KEYS", 1), self.assertRaisesRegex(ValueError, "规则与业务键"):
            self.save("x,1,x\ny,1,x")
        with patch("fin_data_check.tracking._MAX_ISSUES", 1), self.assertRaisesRegex(ValueError, "条异常"):
            self.save("x,-1,x\ny,-1,x")
        self.assertFalse(self.post("history")["runs"])

    def test_pagination_does_not_limit_excel_and_cells_are_inert(self):
        rule = dict(RULE, name="=2+2")
        first = self.save("\n".join(f"{i},-1,x" for i in range(101)), rule, name="=1+1")
        last = self.save("\n".join(f"{i},1,x" for i in range(101)), rule)
        keys = dict(before=first, after=last)
        self.assertEqual(len(self.post("history/compare", **keys)["rows"]), 50)
        self.assertEqual(len(self.post("history/compare", **keys, page=2)["rows"]), 1)
        book = load_workbook(io.BytesIO(self.post("history/xlsx", **keys)))
        self.assertEqual(book["整改明细"].max_row, 102)
        self.assertFalse(any(c.data_type == "f" for sheet in book for row in sheet for c in row))

    def test_missing_detail_or_summary_and_bad_amount(self):
        def save(detail, summary):
            raw = [("流水.csv", "客户号,金额\n" + detail), ("余额.csv", "客户号,余额\n" + summary)]
            db = self.post("files", files=[dict(name=n, data=base64.b64encode(v.encode()).decode()) for n,v in raw])
            config = self.post("template", id=db["id"], template="balance")["config"]
            return self.post("history/save", id=db["id"], config=config, name="流水复核")["id"]
        first = save("001,abc\n002,3", "001,0\n003,4")
        last = save("001,0\n003,4", "001,0\n003,4")
        counts = self.post("history/compare", before=first, after=last)["counts"]
        self.assertEqual(counts, dict(fixed=2, review=1, new=0, open=0))

    def test_filters_do_not_make_an_issue_look_fixed(self):
        rule = dict(RULE, where="备注 = '有效'")
        first = self.save("001,-1,有效\n002,-2,有效", rule)
        last = self.save("001,3,关闭\n002,2,有效", rule)
        counts = self.post("history/compare", before=first, after=last)["counts"]
        self.assertEqual(counts, dict(fixed=1, review=1, new=0, open=0))

    def test_batch_and_audit_skips(self):
        scalar = dict(type="custom_sql", sql="SELECT COUNT(*) FROM 账本", expect=1)
        a = self.save("a,1,x\nb,1,y", scalar)
        b = self.save("a,1,x", scalar)
        self.assertEqual(self.post("history/compare", before=a, after=b)["counts"]["fixed"], 1)
        audit = dict(type="custom_sql", sql="SELECT 编号, 备注 AS fdc_status FROM 账本", audit=True)
        a = self.save("001,1,fail\n1,1,pass", audit)
        b = self.save("1,1,fail\n001,1,skip", audit)
        counts = self.post("history/compare", before=a, after=b)["counts"]
        self.assertEqual(counts, dict(fixed=0, review=1, new=1, open=0))

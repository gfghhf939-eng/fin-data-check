"""在回环地址启动真实 HTTP 服务，使用临时 SQLite 文件验证浏览器接口。"""
import base64
import io
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing, redirect_stderr
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

import yaml

from fin_data_check.cli import main
from fin_data_check.web import create_server


class WebTest(unittest.TestCase):
    def setUp(self):
        self.server = create_server(0)
        self.host, self.port = self.server.server_address
        self.origin = f"http://{self.host}:{self.port}"
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, path, body=None, status=200, **headers):
        method = "GET" if body is None else "POST"
        if method == "POST":
            headers = {"Content-Type": "application/json", "Origin": self.origin, "X-FDC": "1", **headers}
            headers = {k: v for k, v in headers.items() if v is not None}
            if not isinstance(body, bytes):
                body = json.dumps(body).encode()
        with closing(HTTPConnection(self.host, self.port, timeout=5)) as conn:
            conn.request(method, path, body, headers)
            response = conn.getresponse()
            raw = response.read()
            if response.headers.get_content_type().endswith("spreadsheetml.sheet"):
                self.assertEqual(response.status, status)
                return raw
            data = raw.decode()
            self.assertEqual(response.status, status, data[:200])
            self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))
            if response.headers.get_content_type() == "application/json":
                result = json.loads(data)
                if status >= 400:
                    self.assertTrue(result["error"])
                    self.assertNotIn("Traceback", data)
                return result
            return data

    def test_home_and_static_allowlist(self):
        self.assertEqual(self.host, "127.0.0.1")
        self.assertIn("/static/app.js", self.request("/"))
        for asset in ("style.css", "app.js", "editor.js"):
            self.assertTrue(self.request("/static/" + asset))
        self.request("/static/../engine.py", status=404)
        self.request("/demo.yaml", status=404)
        self.request("/api/demo", status=404)

    def test_excel_template_roundtrip(self):
        from openpyxl import load_workbook
        path = Path(__file__).resolve().parents[1] / "examples/repayment.xlsx"
        db = self.request("/api/files", {"files": [
            dict(name=path.name, data=base64.b64encode(path.read_bytes()).decode())]})
        self.assertEqual(set(db["tables"]), {"借据", "还款计划"})
        token = {"id": db["id"]}
        choices = self.request("/api/templates", token)["templates"]
        entry = next(e for e in choices if e["key"] == "repayment")
        config = self.request("/api/template", dict(token, template="repayment", mapping=entry["mapping"]))["config"]
        out = self.request("/api/export", {"name":path.name,"files":[path.name],"config":config})
        self.assertEqual(yaml.safe_load(out["yaml"])["database"], dict(type="files",paths=[path.name]))
        self.assertEqual(self.request("/api/parse",out)["config"],config)
        payload = dict(token,config=config,sample=0)
        res = self.request("/api/check",payload)
        self.assertEqual([r["name"][:3] for r in res["results"] if r["bad_count"]],["C01","C04","C06","C09"])
        self.assertNotIn("0003</td>",res["html"])
        raw = self.request("/api/xlsx",payload)
        with closing(load_workbook(io.BytesIO(raw))) as workbook:
            self.assertIn("0003",str(list(workbook["异常清单"].values)))
            self.assertIn("0003",str(list(workbook["无法复核"].values)))
        self.request("/api/template", dict(token,template="customer",mapping={}),400)
        self.request("/api/templates", dict(id="bad"),410)
        self.request("/api/files", dict(files=[dict(name="a.xls",data="YWJj")]),400)

    def test_browser_origin_and_header_required(self):
        self.request("/", status=403, Host="invalid.example")
        for headers in (
            {"Host": "invalid.example"}, {"Origin": "https://invalid.example"},
            {"Origin": None}, {"X-FDC": None}, {"X-FDC": "0"},
        ):
            with self.subTest(headers=headers):
                self.request("/api/demo", {}, 403, **headers)
        self.request("/api/demo", {}, 415, **{"Content-Type": "text/plain"})

    def test_sqlite_bad_amounts_and_commented_query(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "flow.db"
            with closing(sqlite3.connect(path)) as db:
                db.executescript("""
                    CREATE TABLE flow (id TEXT, [金额（元）] TEXT);
                    INSERT INTO flow VALUES ('A','abc'),('B','0.1'),('B','0.2');
                    CREATE TABLE totals (id TEXT, balance TEXT);
                    INSERT INTO totals VALUES ('A','0'), ('B','0.29');
                """)
            raw = base64.b64encode(path.read_bytes()).decode()
        uploaded = self.request("/api/database", {"name": "flow.db", "data": raw})
        rules = [
            dict(type="range", table="flow", column="金额（元）", min=0),
            dict(type="cross_table_sum", table="flow", group_by="id", sum_column="金额（元）",
                 ref_table="totals", ref_key="id", ref_column="balance", tolerance=0.01),
            dict(type="custom_sql", sql="-- 核对行数\n SELECT COUNT(*) FROM flow", expect=3),
        ]
        result = self.request("/api/check", {"id": uploaded["id"], "config": {"rules": rules}})
        self.assertEqual([(r["status"], r["bad_count"]) for r in result["results"]],
                         [("fail", 1), ("fail", 1), ("pass", 0)])
        self.assertEqual(result["results"][1]["sample_rows"][0]["key_value"], "A")
        self.assertIn("明细金额非数字", result["html"])

    def test_repayment_template_import_and_exact_cent_report(self):
        template = Path(__file__).resolve().parents[1] / "templates" / "repayment_plan" / "check.yaml"
        config = self.request("/api/parse", {"yaml": template.read_text(encoding="utf-8")})["config"]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "repay.db"
            with closing(sqlite3.connect(path)) as db:
                db.executescript("""
                    CREATE TABLE loan (loan_id TEXT, principal_amt INTEGER, rate_bp INTEGER,
                                       term INTEGER, method TEXT);
                    CREATE TABLE repay_plan (loan_id TEXT, period_no INTEGER, due_date TEXT,
                        principal_amt INTEGER, interest_amt INTEGER, total_amt INTEGER, remaining_amt INTEGER);
                    INSERT INTO loan VALUES ('A',2010000,1200,2,'等额本息');
                    INSERT INTO repay_plan VALUES ('A',1,'2027-01-15',999999,20100,1020099,1010001),
                        ('A',2,'2027-02-15',1010001,10100,1020101,0);
                """)
            raw = base64.b64encode(path.read_bytes()).decode()
        upload = self.request("/api/database", {"name": "repay.db", "data": raw})
        output = self.request("/api/check", {"config": config, "id": upload["id"]})
        self.assertEqual([r["name"][:3] for r in output["results"] if r["status"] == "skipped"],
                         ["C10", "C13"])
        issues = [r for r in output["results"] if r["status"] not in ("pass", "skipped")]
        self.assertEqual([(r["name"][:3], r["status"], r["bad_count"]) for r in issues],
                         [("C12", "fail", 1)])
        row = issues[0]["sample_rows"][0]
        self.assertEqual((row["total_amt"], row["minimum_amt"], row["maximum_amt"]),
                         (1020099, 1020100, 1020100))
        self.assertIn("1020099", output["html"])

    def test_demo_and_report(self):
        demo = self.request("/api/demo", {})
        self.assertEqual(demo["name"], "demo.db")
        self.assertIn("phone", demo["tables"]["customer"])
        self.assertNotIn("database", demo["config"])
        result = self.request("/api/check", {"id": demo["id"], "config": demo["config"]})
        self.assertEqual(len(result["results"]), len(demo["config"]["rules"]))
        self.assertEqual({r["status"] for r in result["results"]}, {"pass", "fail"})
        self.assertIn("SQLite: demo.db", result["html"])
        self.assertNotIn("110101199001011234", str(result))

    def test_upload_and_check_use_only_selected_copy(self):
        demo = self.request("/api/demo", {})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ledger.db"
            with closing(sqlite3.connect(path)) as db:
                db.executescript("""
                    CREATE TABLE entries (id INTEGER, name TEXT, attachment BLOB);
                    INSERT INTO entries VALUES (9007199254740993, 'private-name', X'FF01');
                """)
            raw = base64.b64encode(path.read_bytes()).decode()
        uploaded = self.request("/api/database", {"name": "账本.db", "data": raw})
        self.assertNotEqual(uploaded["id"], demo["id"])
        self.assertEqual(uploaded["tables"], {"entries": ["id", "name", "attachment"]})
        config = {
            "database": {"type": "mysql", "password_env": "IGNORED"},
            "mask_columns": ["name"],
            "rules": [{"type": "custom_sql", "sql": "SELECT * FROM entries"}],
        }
        result = self.request("/api/check", {"id": uploaded["id"], "config": config})
        row = result["results"][0]["sample_rows"][0]
        self.assertEqual(row["id"], "9007199254740993")
        self.assertEqual(row["name"], "****")
        self.assertIn("BLOB", row["attachment"])
        self.assertNotIn("private-name", str(result))
        self.assertIn("SQLite: 账本.db", result["html"])
        other = self.request("/api/check", {"id": demo["id"], "config": config})
        self.assertEqual(other["results"][0]["status"], "error")

    def test_expiry_and_cleanup(self):
        with patch("fin_data_check.web._MAX_DATABASES", 2):
            first = self.request("/api/demo", {})
            second = self.request("/api/demo", {})
            folder, _ = self.server.databases[second["id"]]
            selected = {"id": first["id"], "config": first["config"], "sample": 0}
            result = self.request("/api/check", selected)
            self.assertFalse(any(r["sample_rows"] for r in result["results"]))
            self.request("/api/demo", {})
            self.assertFalse(Path(folder.name).exists())
            response = self.request("/api/check", {"id": second["id"]}, 410)
            self.assertIn("过期", response["error"])
            self.request("/api/check", selected)

    def test_skip_broken_view_but_keep_valid_objects(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "views.db"
            with closing(sqlite3.connect(path)) as db:
                db.executescript("""
                    CREATE TABLE items (id INTEGER);
                    CREATE VIEW broken AS SELECT * FROM missing;
                    CREATE VIEW valid AS SELECT id FROM items;
                """)
            raw = base64.b64encode(path.read_bytes()).decode()
        uploaded = self.request("/api/database", {"name": "views.db", "data": raw})
        self.assertEqual(uploaded["tables"], {"items": ["id"], "valid": ["id"]})
        self.assertEqual(len(uploaded["warnings"]), 1)
        self.assertIn("broken", uploaded["warnings"][0])

    def test_check_hides_private_path(self):
        demo = self.request("/api/demo", {})
        rules = [{"type": "custom_sql", "sql": "SELECT file FROM pragma_database_list"}]
        result = self.request("/api/check", {"id": demo["id"], "config": {"rules": rules}})
        self.assertEqual(result["results"][0]["status"], "error")
        directory, _ = self.server.databases[demo["id"]]
        self.assertNotIn(Path(directory.name).name, str(result))

    def test_yaml_round_trip_discards_database_and_credentials(self):
        source = """
title: 本地测试
database: {type: mysql, password: some-secret}
rules:
  - {type: not_null, table: account, column: status}
"""
        config = self.request("/api/parse", {"yaml": source})["config"]
        self.assertNotIn("database", config)
        self.assertNotIn("some-secret", str(config))
        exported = self.request("/api/export", {"config": config, "name": "账本.sqlite"})
        db = yaml.safe_load(exported["yaml"])["database"]
        self.assertEqual(db, {"type": "sqlite", "path": "账本.sqlite"})
        self.assertEqual(self.request("/api/parse", exported)["config"], config)
        self.request("/api/export", {"config": config, "name": "../other.db"}, 400)

    def test_invalid_requests_and_limits(self):
        self.request("/api/demo", b"{", 400)
        self.request("/api/demo", [], 400)
        self.request("/api/unknown", {}, 404)
        self.request("/api/database", {}, 413, **{"Content-Length": "50000000"})
        for data in ("not-base64", "SGVsbG8="):
            self.request("/api/database", {"name": "demo.db", "data": data}, 400)
        for source in ("rules: [", "rules: []", "rules: &loop [*loop]"):
            self.request("/api/parse", {"yaml": source}, 400)
        demo = self.request("/api/demo", {})
        for sample in (True, -1, 101, 1.5):
            self.request("/api/check", {**demo, "sample": sample}, 400)

    def test_yaml_rejects_invalid_rule_fields_and_unsafe_integers(self):
        for wrong in ("name: 12", "type: []", "description: false", "columns: id", "columns: [1]"):
            source = "rules: [{type: unique, table: t, " + wrong + "}]"
            self.request("/api/parse", {"yaml": source}, 400)
        source = "rules: [{type: enum, values: [1, 9007199254740993]}]"
        error = self.request("/api/parse", {"yaml": source}, 400)
        self.assertIn("CLI", error["error"])

    def test_yaml_rejects_repeated_rules_with_line_number(self):
        source = "rules: [{type: unique}]\nrules: [{type: not_null}]"
        error = self.request("/api/parse", {"yaml": source}, 400)
        self.assertRegex(error["error"], "第 2 行.*rules")


class WebCliTest(unittest.TestCase):
    def test_web_command(self):
        with patch("fin_data_check.web.serve") as serve:
            self.assertEqual(main(["web"]), 0)
            serve.assert_called_once_with(8765, open_browser=True)
            self.assertEqual(main(["web", "--port", "9000", "--no-browser"]), 0)
            serve.assert_called_with(9000, open_browser=False)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(["web", "--port", "65536"]), 2)

"""整笔匹配、保守诊断、显示与保存边界。使用真实文件入口和虚构数据。"""

from __future__ import annotations

import base64
import io
import os
import tempfile
import unittest
from contextlib import closing, redirect_stdout, redirect_stderr
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook, Workbook

from fin_data_check.cli import main
from fin_data_check.loan import Loan, Policy, schedule
from fin_data_check.trial import Trial
from fin_data_check.trial_data import example_files
from fin_data_check.web import create_server


def records(loan, policy):
    return [
        dict(
            loan_id=loan.loan_id,
            period_no=r.number,
            due_date=r.due.isoformat(),
            principal_amt=r.principal,
            interest_amt=r.interest,
            total_amt=r.total,
            remaining_amt=r.remaining,
        )
        for r in schedule(loan, policy)
    ]


LOAN = Loan("DEMO-001", 30000, 1200, 3, "等额本金", date(2026, 12, 15))


class ReasonsTest(unittest.TestCase):
    def test_monthly_match_and_preserve_diffs(self):
        t = Trial([(LOAN, Policy("365"))], records(LOAN, Policy()), 0)
        before = (t.summary(), list(t.diffs))
        (item,) = t.findings
        self.assertEqual((item.status, item.differences, item.remaining), ("exact", 6, 0))
        self.assertEqual(item.alternatives, ("按日365 → 按月",))
        self.assertIn("306 分", item.evidence)
        self.assertEqual((t.summary(), t.diffs), before)

    def test_exact_half_keeps_tied_candidates(self):
        loan = replace(LOAN, amount=10050, term=1)
        t = Trial([(loan, Policy())], records(loan, Policy(rounding="floor")), 0)
        (item,) = t.findings
        self.assertEqual(item.status, "ambiguous")
        self.assertEqual(set(item.alternatives), {"四舍五入 → 四舍六入五成双", "四舍五入 → 舍去不足一分"})

    def test_recast_and_daily_annuity(self):
        for loan, a, b, label in [
            (replace(LOAN, amount=10000, rate=0), Policy(), Policy(tail="recast"), "逐期重算"),
            (
                replace(LOAN, method="等额本息", amount=650042),
                Policy("365"),
                Policy("365", "monthly"),
                "按月公式",
            ),
            (LOAN, Policy(), Policy("360"), "按日360"),
        ]:
            t = Trial([(loan, a)], records(loan, b), 0)
            (item,) = t.findings
            self.assertEqual(item.status, "exact")
            self.assertIn(label, item.alternatives[0])

    def test_single_bad_payment_is_not_a_policy_match(self):
        actual = records(LOAN, Policy())
        actual[-1]["total_amt"] += 1
        t = Trial([(LOAN, Policy("365"))], actual, 0)
        self.assertEqual(t.findings[0].status, "review")
        self.assertEqual(t.findings[0].alternatives, ())
        t = Trial([(LOAN, Policy("365"))], actual, 1)
        self.assertEqual((t.findings[0].status, t.findings[0].remaining), ("tolerant", 1))

    def test_all_fields_including_previously_matching_are_checked(self):
        actual = records(LOAN, Policy())
        actual[1]["total_amt"] = 10204
        t = Trial([(LOAN, Policy("365"))], actual, 0)
        self.assertEqual(t.findings[0].status, "review")

    def test_due_day_needs_consistent_month_and_unambiguous_day(self):
        feb = replace(LOAN, start=date(2024, 1, 15), term=1)
        obs = records(replace(feb, due_day=31), Policy())
        t = Trial([(feb, Policy())], obs, 0)
        self.assertEqual(t.findings[0].status, "review")
        self.assertIn("短月", t.findings[0].title)
        obs[0]["due_date"] = "2024-03-01"
        self.assertEqual(Trial([(feb, Policy())], obs, 0).findings[0].status, "review")
        loan = replace(feb, term=2)
        obs = records(replace(loan, due_day=31), Policy("365"))
        (match,) = Trial([(loan, Policy("365"))], obs, 0).findings
        self.assertEqual(match.alternatives, ("每月 15 日 → 31 日",))

    def test_date_and_interest_change_together(self):
        obs = records(replace(LOAN, due_day=16), Policy("365"))
        (f,) = Trial([(LOAN, Policy())], obs, 0).findings
        self.assertEqual(f.status, "exact")
        self.assertIn("16 日", f.alternatives[0])
        self.assertIn("365", f.alternatives[0])

    def test_do_not_infer_from_incomplete_or_malformed_actuals(self):
        rows = records(LOAN, Policy())
        for obs in [
            rows[1:],
            rows + rows[:1],
            rows + [dict(rows[0], period_no=4)],
            [dict(rows[0], interest_amt=None)] + rows[1:],
            [dict(rows[0], due_date="2027-02-30")] + rows[1:],
            rows + [dict(rows[0], period_no="N/A")],
        ]:
            (item,) = Trial([(LOAN, Policy("365"))], obs, 0).findings
            self.assertEqual((item.status, item.alternatives), ("blocked", ()))

    def test_unknown_keys_do_not_contaminate_loan(self):
        rows = records(LOAN, Policy())
        obs = rows + [dict(rows[0], loan_id="secretNew"), dict(rows[0], loan_id="")]
        t = Trial([(LOAN, Policy("365"))], obs, 0, hide=True)
        self.assertEqual([i.status for i in t.findings], ["exact", "blocked"])
        self.assertEqual(t.preview({"loan_index": 0})["total"], 2)
        self.assertNotIn("secretNew", str(t.preview({})))
        self.assertEqual(sum(f.differences for f in t.findings), len(t.diffs))

    def test_no_analysis_when_clean_or_only_scheduling(self):
        for actual in [None, records(LOAN, Policy())]:
            self.assertEqual(Trial([(LOAN, Policy())], actual, 0).preview({})["analysis"]["items"], [])

    def test_inconsistent_period_total_is_not_explained_by_rate(self):
        rows = records(LOAN, Policy())
        rows[1]["total_amt"] += 4
        (finding,) = Trial([(LOAN, Policy("365"))], rows, 1).findings
        self.assertEqual(finding.status, "review")
        self.assertIn("期供与本息", finding.title)
        self.assertIn("第 2 期", finding.evidence)
        self.assertFalse(finding.alternatives)

    def test_paginated_groups_and_invalid_parameters(self):
        loans = [replace(LOAN, loan_id=f"TEST-{i}") for i in range(7)]
        t = Trial(
            [(i, Policy("365")) for i in loans],
            [r for i in loans for r in records(i, Policy())],
            0,
            hide=True,
        )
        second = t.preview({"analysis_page": 1, "loan_index": 7})
        self.assertEqual(len(second["analysis"]["items"]), 2)
        self.assertEqual((second["differences"], second["total"]), (42, 6))
        self.assertNotIn("TEST", str(second))
        for bad in [
            {"analysis_page": -1},
            {"analysis_page": False},
            {"loan_index": 17},
            {"loan_index": True},
        ]:
            with self.assertRaises(ValueError):
                t.preview(bad)


class FileTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name)
        patcher = patch.dict(os.environ, FDC_DATA_DIR=str(self.path / "state"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = create_server(0)
        self.addCleanup(self.server.server_close)

    def api(self, route="trial", **kwargs):
        return self.server.dispatch("/api/" + route, kwargs)

    def upload(self, files):
        data = [dict(name=name, data=base64.b64encode(b).decode()) for name, b in files]
        return self.api("trial/files", files=data)["id"]

    def test_hidden_preview_export_and_unfiltered_history(self):
        req = dict(mode="batch", id=self.api("trial/demo")["id"], hide=True)
        resp = self.api(**req, loan_index=2, kind="日期差异")
        self.assertEqual((resp["total"], resp["differences"]), (0, 16))
        self.assertEqual(resp["analysis"]["counts"], {"exact": 2, "review": 1})
        self.assertNotIn("A02", str(resp))
        with closing(load_workbook(io.BytesIO(self.api("trial/xlsx", **req, loan_index=2)))) as book:
            self.assertEqual((book["原因分析"].max_row, book["差异明细"].max_row), (4, 17))
            self.assertNotIn("A02", str([list(s.values) for s in book]))
            self.assertEqual(book["原因分析"]["G2"].value, "按日365 → 按月")
        cleaned = {
            k: v
            for k, v in resp.items()
            if k not in ("rows", "total", "limit", "page", "analysis", "sources", "units")
        }
        summary = self.api("trial/save", **req, expected=cleaned, name="初检")
        self.assertEqual(summary["bad"], 16)
        self.assertNotIn("alternatives", str(self.api("history/detail", id=summary["id"])))

    def test_cli_explicit_setting_precedence_and_privacy(self):
        args = []
        for name, b in example_files():
            path = self.path / name
            path.write_bytes(b)
            args.append(str(path))
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(main(["trial", *args, "--basis", "360", "--explain", "--hide-id"]), 1)
        self.assertIn("--basis 360 未生效", err.getvalue())
        self.assertNotIn("A02", out.getvalue())
        self.assertIn("按日365 → 按月", out.getvalue())

    def units(self, amount="300.00", rate="12%"):
        a = (
            "借据号,放款本金（元）,年利率（%）,总期数,还款方式,放款日\nL01,"
            + amount
            + ","
            + rate
            + ",1,等额本金,2026-01-15\n"
        )
        b = "借据号,期次,还款日,本期本金（元）,利息（元）,期供（元）,剩余本金（元）\nL01,1,2026-02-15,300,3.00,303.00,0\n"
        return [("a.csv", a.encode()), ("b.csv", b.encode())]

    def test_csv_units_and_roundtrip_in_fen(self):
        for rate in ("12%", "12", "12.00"):
            req = dict(
                id=self.upload(self.units(rate=rate)), mode="batch", amount_unit="yuan", rate_unit="percent"
            )
            result = self.api(**req)
            self.assertEqual((result["differences"], result["matched"]), (0, 1))
            data = self.api("trial/xlsx", **req)
            with closing(load_workbook(io.BytesIO(data))) as book:
                self.assertEqual((book["借据"]["B2"].value, book["借据"]["C2"].value), (30000, 1200))
            self.assertEqual(self.api(id=self.upload([("one.xlsx", data)]), mode="batch")["differences"], 0)

    def test_xlsx_percent_is_explicit(self):
        book = Workbook()
        book.remove(book.active)
        for name, b in self.units():
            ws = book.create_sheet(name[0])
            for row in b.decode().splitlines():
                ws.append(row.split(","))
        book["a"]["C2"] = 0.12
        book["a"]["C2"].number_format = "0.0%"
        raw = io.BytesIO()
        book.save(raw)
        req = dict(id=self.upload([("units.xlsx", raw.getvalue())]), mode="batch", amount_unit="yuan")
        with self.assertRaisesRegex(ValueError, "单位"):
            self.api(**req)
        self.assertEqual(self.api(**req, rate_unit="percent")["differences"], 0)

    def test_mixed_units_or_inexact_conversions_are_rejected(self):
        req = dict(mode="batch", amount_unit="yuan", rate_unit="percent")
        for files in (self.units(amount="300.001"), self.units(rate="12.543%")):
            with self.assertRaisesRegex(ValueError, "两位"):
                self.api(**req, id=self.upload(files))
        with self.assertRaisesRegex(ValueError, "单位"):
            self.api(**req, id=self.upload(example_files()))
        with self.assertRaisesRegex(ValueError, "单位"):
            self.api(mode="batch", id=self.upload(self.units()), amount_unit="dollars")

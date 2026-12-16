"""从真实文件入口复核配对、容差、Excel 和本机整改历史。"""

import base64
import io
import os
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from fin_data_check.cli import main
from fin_data_check.trial_data import example_files
from fin_data_check.web import create_server

HEADER = "借据号,期次,还款日,本期本金（分）,利息（分）,期供（分）,剩余本金（分）\n"
GOOD = [
    "0002,1,2027-01-15,10000,300,10300,20000",
    "0002,2,2027-02-15,10000,200,10200,10000",
    "0002,3,2027-03-15,10000,100,10100,0",
]
SINGLE = {
    "mode": "single",
    "loan": {"loan_id": "0002", "amount": "300", "rate": "12", "term": "3", "method": "等额本金"},
    "settings": {"start": "2026-12-15"},
}
BAD = [GOOD[0], GOOD[1].replace(",200,", ",201,"), GOOD[2]]


class TrialTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "store"
        env = patch.dict(os.environ, FDC_DATA_DIR=str(self.path))
        env.start()
        self.addCleanup(env.stop)
        self.server = create_server(0)
        self.addCleanup(self.server.server_close)

    def post(self, route="trial", **kwargs):
        return self.server.dispatch("/api/" + route, kwargs)

    def upload(self, files):
        return self.post(
            "trial/files", files=[{"name": n, "data": base64.b64encode(b).decode()} for n, b in files]
        )["id"]

    def single(self, rows):
        return dict(SINGLE, id=self.upload([("计划.csv", (HEADER + "\n".join(rows)).encode())]))

    def test_example_against_hand_computed_amounts(self):
        data = self.post("trial/demo")
        opts = {"mode": "batch", "id": data["id"], "mapping": data["schema"]["mapping"]}
        report = self.post(**opts)
        self.assertEqual((report["loans"], report["matched"], report["differences"]), (3, 8, 16))
        self.assertEqual(report["counts"], {"金额差异": 14, "日期差异": 2})
        interest = [r["delta"] for r in report["rows"] if r["field"] == "利息"]
        self.assertEqual(interest, [-6, -4, 8])
        loose = self.post(**opts, tolerance=1)
        self.assertEqual((loose["differences"], loose["within"]), (11, 5))
        self.assertEqual(self.post(**opts, kind="日期差异")["total"], 2)
        self.assertFalse(self.path.exists())

    def test_only_plan_and_algorithm_disclosure(self):
        for algorithm, name, first in (
            ("discount", "按实际天数折现定期供", 30440),
            ("monthly", "按月公式定期供", 30451),
        ):
            body = {
                "loan": {
                    "loan_id": "=2+2",
                    "amount": "600",
                    "rate": "12",
                    "term": "2",
                    "method": "等额本息",
                },
                "settings": {"basis": "365", "annuity": algorithm, "start": "2024-01-31"},
            }
            self.assertFalse(self.post(**body)["compared"])
            with self.assertRaisesRegex(ValueError, "实际还款计划"):
                self.post("trial/save", **body, name="无实际计划")
            with closing(load_workbook(io.BytesIO(self.post("trial/xlsx", **body)))) as book:
                self.assertEqual(book.sheetnames, ["试算口径", "借据", "预期计划", "差异明细"])
                self.assertEqual(book["借据"]["I2"].value, name)
                self.assertIn(name, str(list(book["试算口径"].values)))
                self.assertEqual(book["预期计划"]["F2"].value, first)
                self.assertEqual(book["预期计划"]["A2"].data_type, "s")
                self.assertIn("未导入实际计划", str(list(book["试算口径"].values)))

    def test_duplicate_missing_extra_and_out_of_order(self):
        rows = [GOOD[2], GOOD[0], GOOD[2], GOOD[0].replace(",1,", ",4,")]
        report = self.post(**self.single(rows))
        self.assertEqual(report["counts"], {"缺期": 1, "多期": 1, "重复期": 1})
        self.assertEqual(report["matched"], 1)
        self.assertEqual(self.post(**self.single(GOOD[::-1]))["differences"], 0)

    def test_invalid_fields_not_zero_and_no_contamination(self):
        rows = [
            GOOD[0].replace("20000", "0"),
            GOOD[1].replace(",200,", ",abc,"),
            GOOD[2].replace("2027-03-15", "2027-02-29").replace("10100,0", "10100,"),
        ]
        report = self.post(**self.single(rows), tolerance=1)
        self.assertEqual(report["counts"], {"金额差异": 1, "格式异常": 3})
        self.assertEqual(report["rows"][1]["expected"], 200)
        self.assertEqual(report["rows"][1]["actual"], "abc")
        self.assertIsNone(report["rows"][1]["delta"])

    def test_invalid_keys_and_ignored_other_loans(self):
        rows = [
            *GOOD,
            GOOD[0].replace("0002", "2"),
            GOOD[0].replace("0002", ""),
            GOOD[0].replace(",1,", ",abc,"),
        ]
        result = self.post(**self.single(rows))
        self.assertEqual(result["ignored"], 1)
        self.assertEqual(result["counts"], {"无效定位": 2})

    def test_original_sample_and_legacy_mapping(self):
        src = Path(__file__).resolve().parents[1] / "examples/repayment.xlsx"
        token = self.upload([(src.name, src.read_bytes())])
        with self.assertRaisesRegex(ValueError, "放款日"):
            self.post(id=token, mode="batch")
        report = self.post(id=token, mode="batch", settings={"start": "2026-12-15"})
        self.assertEqual(
            [(r["loan_id"], r["period"], r["field"], r["actual"]) for r in report["rows"]],
            [("0002", 2, "利息", 201), ("0003", 2, "本期本金", "abc")],
        )

    def test_history_fix_review_and_incompatible_policies(self):
        a = self.post("trial/save", **self.single(BAD), name="初检")
        b = self.post("trial/save", **self.single(GOOD), name="复核")
        c = self.post("trial/save", **self.single([GOOD[0], GOOD[2]]), name="缺期")
        d = self.post("trial/save", **self.single(BAD), name="改容差", tolerance=1)
        e = self.post(
            "trial/save",
            **dict(self.single(BAD), settings={"start": "2026-12-15", "basis": "365"}),
            name="改算法",
        )

        def compare(after):
            return self.post("history/compare", before=a["id"], after=after["id"])["counts"]

        self.assertEqual(compare(b), {"new": 0, "fixed": 1, "open": 0, "review": 0})
        self.assertEqual(compare(c), {"new": 1, "fixed": 0, "open": 0, "review": 1})
        for run in (d, e):
            with self.assertRaisesRegex(ValueError, "试算口径"):
                compare(run)
        self.assertEqual(self.post("history/detail", id=b["id"])["run"]["kind"], "trial")

    def test_history_reorder_and_masking(self):
        loan, plan = example_files()
        rows = loan[1].decode("utf-8-sig").splitlines()
        reverse = (rows[0] + "\n" + "\n".join(rows[:0:-1])).encode()
        a = self.post("trial/save", mode="batch", id=self.upload([loan, plan]), name="初检", hide=True)
        b = self.post(
            "trial/save", mode="batch", id=self.upload([(loan[0], reverse), plan]), name="复核", hide=True
        )
        report = self.post("history/compare", before=a["id"], after=b["id"])
        self.assertEqual(report["counts"]["open"], 16)
        self.assertFalse(any(d["label"] for d in report["rows"]))
        with self.assertRaisesRegex(ValueError, "隐藏"):
            self.post("trial/save", **self.single(BAD), name="禁止明文", hide=True, labels=True)
        with closing(
            load_workbook(io.BytesIO(self.post("trial/xlsx", **self.single(BAD), hide=True)))
        ) as book:
            self.assertTrue(all("0002" not in str(list(s.values)) for s in book))
        self.assertNotIn("0002", str(self.post(**self.single(BAD), hide=True)["rows"]))

    def test_reimport_exported_plan(self):
        body = {"mode": "batch", "id": self.post("trial/demo")["id"]}
        data = self.post("trial/xlsx", **body)
        second = {"id": self.upload([("预期.xlsx", data)]), "mode": "batch"}
        new = self.post(**second)
        self.assertEqual((new["matched"], new["differences"]), (8, 0))
        a = self.post("trial/save", **body, name="初检")
        b = self.post("trial/save", **second, name="复核")
        self.assertEqual(self.post("history/compare", before=a["id"], after=b["id"])["counts"]["fixed"], 16)

    def test_reject_incorrect_input(self):
        with self.assertRaisesRegex(ValueError, "Excel"):
            self.post(id=self.post("demo")["id"], mode="batch")
        for name, value in [
            ("amount", "0.001"),
            ("amount", "1e5"),
            ("rate", "3.34%"),
            ("term", "0"),
            ("term", "36.1"),
        ]:
            with self.assertRaises(ValueError):
                self.post(**dict(SINGLE, loan={**SINGLE["loan"], name: value}))
        for tol in (True, 2, -1, "1"):
            with self.assertRaises(ValueError):
                self.post(**SINGLE, tolerance=tol)
        loan, plan = example_files()
        with self.assertRaisesRegex(ValueError, "重复"):
            self.post(mode="batch", id=self.upload([(loan[0], loan[1] + loan[1].splitlines()[1]), plan]))
        with self.assertRaisesRegex(ValueError, "单位"):
            self.post(
                **dict(
                    SINGLE,
                    id=self.upload(
                        [
                            (
                                "计划.csv",
                                (HEADER.replace("本期本金（分）", "本期本金（元）") + GOOD[0]).encode(),
                            )
                        ]
                    ),
                ),
                mapping={
                    "repay_plan": {
                        "source": "计划",
                        "columns": {
                            "loan_id": "借据号",
                            "period_no": "期次",
                            "due_date": "还款日",
                            "principal_amt": "本期本金（元）",
                            "interest_amt": "利息（分）",
                            "total_amt": "期供（分）",
                            "remaining_amt": "剩余本金（分）",
                        },
                    }
                },
            )

    def test_pagination_and_full_export(self):
        rows = [GOOD[0].replace(",1,", f",{n},") for n in range(4, 64)]
        body = self.single(rows)
        self.assertEqual(len(self.post(**body)["rows"]), 50)
        self.assertEqual(len(self.post(**body, page=1)["rows"]), 13)
        with closing(load_workbook(io.BytesIO(self.post("trial/xlsx", **body, kind="缺期")))) as book:
            self.assertEqual(book["差异明细"].max_row, 64)

    def test_masked_review_hides_previous_plain_labels(self):
        a = self.post("trial/save", **self.single(BAD), name="明文历史", labels=True)
        b = self.post("trial/save", **self.single(GOOD), name="脱敏复核", hide=True)
        result = self.post("history/compare", before=a["id"], after=b["id"])
        self.assertEqual(result["counts"]["fixed"], 1)
        self.assertEqual(result["rows"][0]["label"], "")

    def test_different_daily_algorithms_not_comparable(self):
        body = self.single(GOOD)
        body["loan"] = dict(SINGLE["loan"], method="等额本息")
        ids = []
        for algorithm in ("discount", "monthly"):
            body["settings"] = {"start": "2026-12-15", "basis": "365", "annuity": algorithm}
            ids.append(self.post("trial/save", **body, name=algorithm)["id"])
        with self.assertRaisesRegex(ValueError, "试算口径"):
            self.post("history/compare", before=ids[0], after=ids[1])

    def test_cli_roundtrip_and_overwrite_guard(self):
        paths = []
        for name, data in example_files():
            path = self.path.parent / name
            path.write_bytes(data)
            paths.append(str(path))
        output = self.path.parent / "out.xlsx"
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(["trial", *paths, "--xlsx", str(output)]), 1)
            original = output.read_bytes()
            self.assertEqual(main(["trial", str(output)]), 0)
            self.assertEqual(main(["trial", str(output), "--xlsx", str(output)]), 2)
            self.assertEqual(output.read_bytes(), original)
        self.assertFalse(self.path.exists())

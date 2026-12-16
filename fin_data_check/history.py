"""用户主动保存的本机校验历史、自定义模板及整改对比。"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from .engine import RuleResult, run_checks
from .excel import _book
from .rules import Rule
from .tracking import Tracker

_STATES = {"new": "新增", "open": "未修复", "fixed": "已修复", "review": "待复核"}
_PAGE = 50


def _home():
    override = os.getenv("FDC_DATA_DIR")
    if override:
        return Path(override).expanduser()
    root = os.getenv("LOCALAPPDATA" if os.name == "nt" else "XDG_DATA_HOME")
    return (Path(root) if root else Path.home() / ".local" / "share") / "fin-data-check"


def _name(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 64 or not value.isprintable():
        raise ValueError("请填写 1 至 64 个可显示字符作为名称")
    return value.strip()


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


class History:
    def __init__(self):
        self.path = _home() / "history.sqlite3"

    @contextmanager
    def connect(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("PRAGMA secure_delete=ON")
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value BLOB)")
                db.execute("CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, summary TEXT, rules TEXT)")
                db.execute("CREATE TABLE IF NOT EXISTS presets (id TEXT PRIMARY KEY, name TEXT UNIQUE, "
                           "created TEXT, count INTEGER, config TEXT)")
                yield db
        except (sqlite3.Error, OSError) as exc:
            raise ValueError("无法访问本机历史与模板，请检查数据目录权限、空间和文件完整性") from exc

    def list_runs(self):
        if not self.path.exists():
            return {"runs": []}
        with self.connect() as db:
            return {"runs": [json.loads(s) for s, in db.execute("SELECT summary FROM runs ORDER BY rowid DESC")]}

    def list_presets(self):
        if not self.path.exists():
            return {"presets": []}
        with self.connect() as db:
            rows = db.execute("SELECT id, name, created, count FROM presets ORDER BY rowid DESC")
            return {"presets": [dict(id=k, name=n, created=t, count=c) for k, n, t, c in rows]}

    def save_preset(self, name, config):
        name = _name(name)
        key = secrets.token_hex(16)
        with self.connect() as db:
            try:
                db.execute("INSERT INTO presets VALUES (?,?,?,?,?)",
                           (key, name, _now(), len(config["rules"]), _json(config)))
            except sqlite3.IntegrityError as exc:
                raise ValueError("已存在同名模板，请更换名称或先删除旧模板") from exc
        return {"id": key}

    def preset(self, key):
        with self.connect() as db:
            row = db.execute("SELECT config FROM presets WHERE id=?", (key,)).fetchone()
            if not row:
                raise ValueError("模板不存在，请刷新列表")
            return json.loads(row[0])

    def delete(self, key, *, preset=False):
        with self.connect() as db:
            sql = "DELETE FROM presets WHERE id=?" if preset else "DELETE FROM runs WHERE id=?"
            if not db.execute(sql, (key,)).rowcount:
                raise ValueError("记录不存在，请刷新列表")
        return {"deleted": True}

    def _secret(self):
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO settings VALUES ('secret',?)", (secrets.token_bytes(32),))
            return db.execute("SELECT value FROM settings WHERE key='secret'").fetchone()[0]

    def _insert(self, summary, records):
        with self.connect() as db:
            db.execute("INSERT INTO runs VALUES (?,?,?)", (summary["id"], _json(summary), _json(records)))
        return summary

    def save_trial(self, body, trial):
        if not trial.compared:
            raise ValueError("请先导入实际还款计划再保存对比结果")
        if body.get("expected") is not None and body["expected"] != trial.summary():
            raise ValueError("试算结果已变化，请重新对比后再保存")
        name = _name(body.get("name"))
        labels = body.get("labels", False)
        if type(labels) is not bool or (labels and trial.hide):
            raise ValueError("隐藏借据号时不能保存明文定位字段")
        secret = self._secret()
        # 范围仅由预期一侧决定。顺序无关，修复实际行不改变范围。原始合同不写入历史。
        contracts = sorted(
            (
                loan.loan_id,
                loan.amount,
                loan.rate,
                loan.term,
                loan.method,
                loan.start.isoformat(),
                loan.due_day or loan.start.day,
                asdict(p),
            )
            for loan, p in trial.contracts
        )
        raw = _json(["trial_v1", trial.tolerance, contracts]).encode()
        scope = hmac.digest(secret, raw, "sha256").hex()
        tracker = Tracker(secret, labels)
        for field, checks in trial.checks.items():
            rule = Rule(
                "贷款试算 · " + field,
                "custom_sql",
                params={
                    "audit": True,
                    "track_by": ["loan_id", "period_no"],
                    "unit": "期",
                    "reason": field + "与本次预期不一致或无法匹配",
                    "suggestion": "按原试算口径复核借据号、期次及差异明细。",
                },
            )
            result = RuleResult(rule, False, columns=["loan_id", "period_no"], checked_count=0)
            tracker.start(result, {"loan_id"} if trial.hide else set())
            for key, state in checks:
                tracker.record(key, state)
                result.checked_count += int(state != "skip")
                result.skipped_count += int(state == "skip")
                result.bad_count += int(state == "fail")
            result.passed = bool(result.checked_count and not result.skipped_count and not result.bad_count)
            tracker.finish(None, result)
        summary = dict(
            id=secrets.token_hex(16),
            name=name,
            created=_now(),
            scope=scope,
            labels=labels,
            kind="trial",
            policies=list(trial.policies),
            tolerance=trial.tolerance,
            total=len(tracker.rules),
            passed=sum(r["status"] == "pass" for r in tracker.rules),
            bad=len(trial.diffs),
            skipped=sum(r["skipped"] for r in tracker.rules),
        )
        return self._insert(summary, tracker.rules)

    def save(self, body, config, prepare):
        name, labels = _name(body.get("name")), body.get("labels", False)
        if type(labels) is not bool:
            raise ValueError("请确认定位字段保存方式")
        tracker = Tracker(self._secret(), labels)
        report = run_checks(config, sample_limit=0, prepare_connection=prepare, tracker=tracker)
        for r in report.results:
            if r.error:
                raise ValueError(f"执行错误，未保存本次校验。{r.rule.name} · {r.error}")
        expected = body.get("expected")
        actual = [[r.status, r.checked_count, r.bad_count, r.skipped_count] for r in report.results]
        if expected is not None and expected != actual:
            raise ValueError("复核统计与页面不一致，未保存。请重新运行，检查查询是否含随机数或当前时间。")
        summary = dict(id=secrets.token_hex(16), name=name, created=_now(), scope=tracker.scope(config),
                       total=report.total, passed=report.passed, labels=labels,
                       bad=sum(r.bad_count for r in report.results), skipped=sum(r.skipped_count for r in report.results))
        return self._insert(summary,tracker.rules)

    @staticmethod
    def _read(db, key):
        row = db.execute("SELECT summary, rules FROM runs WHERE id=?", (key,)).fetchone()
        if not row:
            raise ValueError("校验历史不存在，请刷新列表")
        return json.loads(row[0]), json.loads(row[1])

    def detail(self, key):
        with self.connect() as db:
            summary, rules = self._read(db, key)
        for rule in rules:
            del rule["entries"]
        return {"run": summary, "rules": rules}

    def compare(self, body, *, excel=False):
        if body.get("before") == body.get("after"):
            raise ValueError("请选择两个不同批次")
        with self.connect() as db:
            before, old = self._read(db, body.get("before"))
            after, new = self._read(db, body.get("after"))
        if before["scope"] != after["scope"]:
            raise ValueError("两次校验的规则、字段映射、定位键或试算口径不同，不能直接对比")
        counts = dict.fromkeys(_STATES, 0)
        rows = []
        by_rule = []
        for x, y in zip(old, new):
            amounts = dict.fromkeys(_STATES, 0)
            for item in _changes(x, y):
                rows.append(item)
                n = max(item["before"], item["after"])
                counts[item["status"]] += n
                amounts[item["status"]] += n
            by_rule.append([x["name"], x["unit"], x["bad"], y["bad"], x["skipped"], y["skipped"], *amounts.values()])
        if excel:
            return _workbook(before, after, counts, rows, by_rule)
        status, page = body.get("status", "all"), body.get("page", 0)
        if type(page) is not int or page < 0 or status not in ("all", *_STATES):
            raise ValueError("请选择有效的分类和页码")
        if status != "all":
            rows = [r for r in rows if r["status"] == status]
        return dict(counts=counts, rows=rows[page*_PAGE:(page+1)*_PAGE],
                    total=len(rows), page=page, limit=_PAGE)


def _changes(old, new):
    """逐键核对覆盖范围。未命中异常查询本身不能证明记录已通过。"""
    a, b = old["entries"], new["entries"]
    keys = dict.fromkeys(k for side in (b, a) for k, v in side.items() if v[1])
    empty = [0, 0, 0, ""]
    for key in keys:
        x, y = a.get(key, empty), b.get(key, empty)
        state = "review"
        if not key:
            note = "缺少稳定定位字段"
        elif x[0] > 1 or y[0] > 1:
            note = "定位键重复，无法逐条匹配"
        elif not x[1]:
            state, note = "new", "本次首次发现"
        elif y[1]:
            state, note = "open", "同一定位键仍有异常"
        elif y[2]:
            note = "本次跳过，需补齐前置数据"
        elif y[0] == 1:
            state, note = "fixed", "本次已校验并通过"
        elif new["checked"] is None:
            note = "查询仅返回异常，无法确认通过"
        else:
            note = "本次未找到原记录，请核对范围和定位键"
        ref = "整批" if key == "batch" else key[:12].upper() or "无定位键"
        label = "" if old["hidden"] or new["hidden"] else y[3] or x[3]
        source = new if y[1] else old
        yield dict(status=state, rule=source["name"], ref=ref, label=label,
                   before=x[1], after=y[1], note=note, reason=source["reason"], suggestion=source["suggestion"])


def _workbook(before, after, counts, rows, by_rule):
    if len(rows) > 50_000 or sum(sum(len(v) for v in r.values() if isinstance(v, str)) for r in rows) > 12_000_000:
        raise ValueError("整改明细超过 5 万行或 1200 万字符，请按较小批次复核")
    summary = [["基准批次", before["name"], before["created"]], ["复核批次", after["name"], after["created"]],
               ["基准异常", before["bad"], "包含警告"], ["复核异常", after["bad"], "包含警告"]]
    notes = ["本次首次发现", "两次均存在", "同一定位键本次明确通过", "缺失、跳过、键不明确等。重复键按两次较大异常数计"]
    summary.extend([_STATES[k], n, note] for (k, n), note in zip(counts.items(), notes))
    if after.get("kind") == "trial":
        summary.append(["试算金额容差",after["tolerance"],"单位为分，仅适用于金额。"])
        summary.extend(["试算口径",n,label] for n,label in enumerate(after["policies"],1))
    details = ([_STATES[r["status"]], r["rule"], r["ref"], r["label"], r["before"], r["after"],
                r["note"], r["reason"], r["suggestion"], "", ""] for r in rows)
    return _book([
        ("整改概览", ["指标", "结果", "说明"], summary),
        ("规则对比", ["规则名称", "单位", "基准异常", "复核异常", "基准跳过", "复核跳过", *_STATES.values()], by_rule),
        ("整改明细", ["状态", "规则名称", "定位码", "定位字段", "基准异常", "复核异常", "判定依据",
                  "异常原因", "修复建议", "负责人", "处理备注"], details),
    ])

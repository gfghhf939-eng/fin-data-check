"""从旧版文件导入器的临时副本中读取试算字段。只允许已存在的列名与工作表。"""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from datetime import date
from importlib.resources import files

from .imports import quote
from .loan import ANNUITY, BASIS, ROUNDING, TAIL, Loan, Policy
from .templates import _TABLES, _match, _normalize, catalog

EXTRA = {
    "start": ["放款日", "放款日期", "loan_date", "start_date"],
    "due_day": ["约定还款日", "每月还款日"],
    "basis": ["计息口径"],
    "annuity": ["按日等额本息算法"],
    "rounding": ["舍入方式"],
    "tail": ["尾差处理"],
}
OPTIONS = {"basis": BASIS, "annuity": ANNUITY, "rounding": ROUNDING, "tail": TAIL}
MAX_PLAN = 10000
MAX_ACTUAL = 20000


def example_files():
    return [
        (name, files("fin_data_check").joinpath(name).read_bytes())
        for name in ("trial_loans.csv", "trial_actual.csv")
    ]


def fields(tables):
    entry = next(c for c in catalog(tables) if c["key"] == "repayment")
    for t in entry["tables"]:
        required = list(t["fields"])
        for k in required:
            aliases = _TABLES[t["key"]][1][k]
            if k.endswith("_amt"):
                options = aliases + [a.replace("（分）", "（元）") for a in aliases]
            elif k == "rate_bp":
                options = aliases + ["年利率（%）", "年利率（百分数）", "利率（%）"]
            else:
                continue
            for name, cols in tables.items():
                t["matches"][name][k] = _match(cols, k, options)
        spec = entry["mapping"][t["key"]]
        if not spec["source"]:
            full = [n for n in tables if all(t["matches"][n][k] for k in required)]
            if len(full) == 1:
                spec["source"] = full[0]
        if t["key"] == "loan":
            t["fields"].update({k: names[0] for k, names in EXTRA.items()})
            for name, cols in tables.items():
                t["matches"][name].update({k: _match(cols, k, names) for k, names in EXTRA.items()})
    for t in entry["tables"]:
        spec = entry["mapping"][t["key"]]
        spec["columns"] = t["matches"].get(spec["source"], {}).copy()
    return {"tables": entry["tables"], "mapping": entry["mapping"], "optional": list(EXTRA)}


def _rows(db, tables, spec, schema, amount_unit, rate_unit):
    if not isinstance(spec, dict):
        raise ValueError(f"请选择{schema['label']}及对应字段")
    name, cols = spec.get("source"), spec.get("columns")
    if not isinstance(name, str) or name not in tables or not isinstance(cols, dict):
        raise ValueError(f"请选择{schema['label']}及对应字段")
    use = {}
    for field, label in schema["fields"].items():
        source = cols.get(field)
        if field in EXTRA and not source:
            continue
        if not isinstance(source, str) or source not in tables[name]:
            raise ValueError(f"请匹配「{name}」的「{label}」")
        if source in use.values():
            raise ValueError(f"「{name}」中的「{source}」重复匹配")
        unit = _normalize(source)
        if field.endswith("_amt"):
            if unit.endswith(("万元", "千元", "角", "厘")):
                raise ValueError(f"「{source}」单位不支持，请统一换成元或分")
            if (unit.endswith("元") and amount_unit != "yuan") or (
                unit.endswith("分") and amount_unit != "fen"
            ):
                raise ValueError(f"「{source}」与金额单位不符，请统一选用元或分")
        if field == "rate_bp":
            if (("%" in unit or "百分" in unit) and rate_unit != "percent") or (
                unit.endswith(("bp", "bps", "基点")) and rate_unit != "bp"
            ):
                raise ValueError(f"「{source}」与年利率单位不符，请核对百分数或基点")
            if "‰" in unit or "千分" in unit:
                raise ValueError(f"「{source}」单位不支持，请使用百分数或基点")
        use[field] = source
    select = ", ".join(quote(c) for c in use.values())
    limit = MAX_PLAN if schema["key"] == "loan" else MAX_ACTUAL
    for n, row in enumerate(db.execute(f"SELECT {select} FROM {quote(name)}"), 1):
        if n > limit:
            raise ValueError(f"「{name}」超过 {limit} 行，请拆分后重试")
        record = dict(zip(use, row))
        for k, v in record.items():
            if k == "rate_bp" and isinstance(v, str) and v.endswith(("%", "％")):
                if rate_unit != "percent":
                    raise ValueError(f"「{name}」第 {n} 条含百分号，请将年利率单位选为百分数")
                v = v[:-1]
            if (k.endswith("_amt") and amount_unit == "yuan") or (k == "rate_bp" and rate_unit == "percent"):
                try:
                    record[k] = _scaled(v, use[k])
                except ValueError as exc:
                    if schema["key"] == "loan" or (isinstance(v, str) and re.fullmatch(r"\d+(\.\d+)?", v)):
                        raise ValueError(f"「{name}」第 {n} 条 · {exc}") from exc
                    # 实际计划中空白或非数字保留给逐字段格式检查。
        yield record


def integer(value, name):
    if type(value) is int:
        return value
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,15}(?:\.0{1,8})?", value):
        raise ValueError(f"{name}必须是非负整数")
    return int(value.split(".")[0])


def _scaled(value, name):
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?", value):
        raise ValueError(f"{name}须为非负数，最多两位小数")
    whole, _, frac = value.partition(".")
    return int(whole) * 100 + int(frac.ljust(2, "0"))


def iso_date(value):
    if isinstance(value, str) and len(value) == 10:
        try:
            d = date.fromisoformat(value)
            if value == d.isoformat():
                return d
        except ValueError:
            pass
    raise ValueError("日期须为有效的 YYYY-MM-DD")


def _contract(row, settings):
    try:
        start = iso_date(row.get("start", settings.get("start")))
    except ValueError as e:
        raise ValueError("放款日缺失或无效，请填写放款日或匹配表中日期") from e
    day = row.get("due_day", settings.get("due_day"))
    loan = Loan(
        row.get("loan_id"),
        integer(row.get("principal_amt"), "放款本金"),
        integer(row.get("rate_bp"), "年利率"),
        integer(row.get("term"), "总期数"),
        row.get("method"),
        start,
        None if day in ("", None) else integer(day, "约定还款日"),
    )
    values = {}
    for key, options in OPTIONS.items():
        raw = row.get(key, settings.get(key, getattr(Policy(), key)))
        if key == "annuity" and loan.method == "等额本金" and raw == "不适用（等额本金）":
            raw = "discount"
        value = next((k for k, v in options.items() if raw == k or raw == v), None)
        if not value:
            raise ValueError(f"「{EXTRA[key][0]}」无效，允许 " + " / ".join(options.values()))
        values[key] = value
    # 与当前产品无关的下拉框不应改变历史范围，特别是重新导入导出的逐笔参数时。
    if loan.method == "等额本金" or values["basis"] == "monthly":
        values["annuity"] = "monthly"
    return loan, Policy(**values)


def _contracts(records, settings):
    seen, contracts, count = set(), [], 0
    for n, row in enumerate(records, 1):
        try:
            loan, policy = _contract(row, settings)
        except ValueError as e:
            raise ValueError(f"借据第 {n} 条 · {e}") from e
        if loan.loan_id in seen:
            raise ValueError(f"借据第 {n} 条与其他借据号重复，无法唯一定位")
        seen.add(loan.loan_id)
        count += loan.term
        if count > MAX_PLAN:
            raise ValueError(f"预期计划超过 {MAX_PLAN} 期，请将借据拆分为多批")
        contracts.append((loan, policy))
    if not contracts:
        raise ValueError("借据表为空，无法生成预期计划")
    return contracts


def read_inputs(body, path=None, tables=None):
    mode = body.get("mode", "single")
    settings = body.get("settings", {})
    if mode not in ("single", "batch") or not isinstance(settings, dict):
        raise ValueError("请选择试算模式并核对计息口径")
    if mode == "single":
        loan = body.get("loan")
        if not isinstance(loan, dict):
            raise ValueError("请填写借据参数")
        row = {
            "loan_id": loan.get("loan_id"),
            "principal_amt": _scaled(loan.get("amount"), "放款本金（元）"),
            "rate_bp": _scaled(loan.get("rate"), "年利率（%）"),
            "term": loan.get("term"),
            "method": loan.get("method"),
        }
        contracts = _contracts([row], settings)
    if path is None:
        if mode == "batch":
            raise ValueError("请导入借据表和实际计划表")
        return contracts, None, {}, {}
    amount_unit = body.get("amount_unit", "fen")
    rate_unit = body.get("rate_unit", "bp")
    if amount_unit not in ("fen", "yuan") or rate_unit not in ("bp", "percent"):
        raise ValueError("金额单位仅支持分、元，年利率单位仅支持基点、百分数")
    units = {"amount": "金额用元" if amount_unit == "yuan" else "金额用分"}
    sources = {}
    schema = fields(tables)
    mapping = body.get("mapping", schema["mapping"])
    if not isinstance(mapping, dict):
        raise ValueError("请核对字段映射")
    loan_schema, plan_schema = schema["tables"]
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if mode == "batch":
            contracts = _contracts(
                _rows(db, tables, mapping.get("loan"), loan_schema, amount_unit, rate_unit), settings
            )
            units["rate"] = "年利率用百分数" if rate_unit == "percent" else "年利率用基点"
            sources = {k: v[0] for k, v in EXTRA.items() if mapping["loan"]["columns"].get(k)}
            if isinstance(mapping.get("repay_plan"), dict) and mapping["loan"]["source"] == mapping[
                "repay_plan"
            ].get("source"):
                raise ValueError("借据表与实际计划表须分开")
        actual = list(_rows(db, tables, mapping.get("repay_plan"), plan_schema, amount_unit, rate_unit))
    return contracts, actual, sources, units

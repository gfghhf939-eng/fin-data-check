"""内置业务模板和字段映射。仅在当前只读连接中创建临时视图。"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from importlib.resources import files

import yaml

from .imports import quote

_LOAN_ID = ["借据号", "借据编号", "借款编号", "贷款编号", "贷款合同号", "合同号"]
_CUSTOMER_ID = ["客户号", "客户编号", "客户ID", "客户编码"]
_TABLES = {
    "loan": (["借据", "借据表", "贷款借据", "贷款信息"], {
        "loan_id": _LOAN_ID, "principal_amt": ["放款本金（分）", "借据本金（分）", "本金（分）", "放款金额（分）"],
        "rate_bp": ["年利率（基点）", "年利率（BP）", "利率（基点）", "利率（BP）"],
        "term": ["总期数", "期数", "贷款期数", "借款期数"], "method": ["还款方式", "还款类型"],
    }),
    "repay_plan": (["还款计划", "还款计划表", "计划表", "repayment_plan"], {
        "loan_id": _LOAN_ID, "period_no": ["期次", "还款期次", "期号", "期序"],
        "due_date": ["还款日", "应还日期", "还款日期", "到期日", "应还日"],
        "principal_amt": ["本期本金（分）", "本金（分）", "应还本金（分）"],
        "interest_amt": ["利息（分）", "本期利息（分）", "应还利息（分）"],
        "total_amt": ["期供（分）", "应还总额（分）", "本息合计（分）", "还款金额（分）"],
        "remaining_amt": ["剩余本金（分）", "本金余额（分）", "剩余余额（分）"],
    }),
    "account_flow": (["流水", "账户流水", "交易流水", "明细", "流水明细"], {
        "customer_id": _CUSTOMER_ID, "amount": ["金额", "发生额", "交易金额", "流水金额"],
    }),
    "customer_balance": (["余额", "客户余额", "汇总", "余额表"], {
        "customer_id": _CUSTOMER_ID, "balance": ["余额", "客户余额", "汇总金额"],
    }),
    "customer": (["客户资料", "客户", "客户表", "客户信息"], {
        "customer_id": _CUSTOMER_ID, "name": ["姓名", "客户名称", "客户姓名"],
        "phone": ["手机号", "手机号码", "电话", "联系电话", "手机", "mobile"],
    }),
}
_TEMPLATES = {
    "repayment": ("还款计划", "检查期次、本金、利息、期供和余额。金额用整数分，年利率用基点，12% 填 1200。",
                  ["loan", "repay_plan"]),
    "balance": ("流水余额对账", "按客户号汇总明细，与余额表逐组比较。两表使用相同单位，默认容差为 0。",
                ["account_flow", "customer_balance"]),
    "customer": ("客户资料", "检查客户号、姓名和手机号，默认隐藏姓名和手机号。", ["customer"]),
}
_NUMERIC = {"term", "period_no", "principal_amt", "rate_bp", "interest_amt", "remaining_amt", "total_amt"}


def _required(table, column):
    return {"type": "not_null", "table": table, "column": column,
            "name": f"{_TABLES[table][0][0]}的{_TABLES[table][1][column][0]}不能为空"}


def _rules(key):
    if key == "repayment":
        return yaml.safe_load(files("fin_data_check").joinpath("repayment.yaml").read_text(encoding="utf-8"))["rules"]
    if key == "balance":
        return [
            _required("account_flow", "customer_id"), _required("customer_balance", "customer_id"),
            dict(name="每位客户只能有一条汇总", type="unique", table="customer_balance", column="customer_id"),
            dict(name="流水合计应等于客户余额", type="cross_table_sum", table="account_flow",
                 group_by="customer_id", sum_column="amount", ref_table="customer_balance",
                 ref_key="customer_id", ref_column="balance", tolerance=0),
        ]
    return [
        *[_required("customer", c) for c in ("customer_id", "name", "phone")],
        dict(name="客户号不能重复", type="unique", table="customer", column="customer_id"),
        dict(name="手机号须为 11 位半角数字", type="regex", table="customer",
             column="phone", pattern=r"^1[3-9][0-9]{9}\Z"),
    ]


def _normalize(value):
    return re.sub(r"[\s()_-]", "", unicodedata.normalize("NFKC", value).casefold())


def _match(options, key, aliases):
    known = {_normalize(k) for k in [key, *aliases]}
    hits = [item for item in options if _normalize(item) in known]
    return hits[0] if len(hits) == 1 else ""


def catalog(tables):
    result = []
    for key, (title, description, required) in _TEMPLATES.items():
        specs, mapping = [], {}
        for target in required:
            aliases, fields = _TABLES[target]
            matches = {table: {c: _match(cols, c, hints) for c, hints in fields.items()}
                       for table, cols in tables.items()}
            source = _match(tables, target, aliases)
            if not source:
                full = [t for t in tables if all(matches[t].values())]
                source = full[0] if len(full) == 1 else ""
            specs.append(dict(key=target, label=aliases[0], matches=matches,
                              fields={c: hints[0] for c, hints in fields.items()}))
            mapping[target] = dict(source=source, columns=matches.get(source, {}).copy())
        result.append(dict(key=key, title=title, description=description, tables=specs,
                           count=len(_rules(key)), mapping=mapping))
    return result


def _validate(key, tables, mapping):
    if not isinstance(key, str) or key not in _TEMPLATES:
        raise ValueError("未知业务模板")
    required = _TEMPLATES[key][2]
    if not isinstance(mapping, dict) or set(mapping) != set(required):
        raise ValueError("请为模板选择所有数据表")
    used = set()
    for target in required:
        fields = _TABLES[target][1]
        entry = mapping[target]
        if not isinstance(entry, dict):
            raise ValueError("字段映射格式有误")
        src, cols = entry.get("source"), entry.get("columns")
        if not isinstance(src, str) or src not in tables or src in used:
            raise ValueError(f"请为「{_TABLES[target][0][0]}」选择独立的数据表")
        used.add(src)
        if not isinstance(cols, dict) or set(cols) != set(fields):
            raise ValueError(f"请匹配「{src}」全部必需字段")
        for c, source in cols.items():
            if not isinstance(source, str) or source not in tables[src]:
                raise ValueError(f"请匹配「{src}」中的「{fields[c][0]}」")
            if key == "repayment":
                unit = _normalize(source)
                if (c.endswith("_amt") and unit.endswith("元")) or (c == "rate_bp" and "%" in unit):
                    raise ValueError(f"「{source}」单位不匹配，请先换算为{fields[c][0]}")
        if len(set(cols.values())) != len(cols):
            raise ValueError(f"「{src}」存在重复匹配的字段")


def template_config(key, tables, mapping=None):
    if mapping is None:
        mapping = next((e["mapping"] for e in catalog(tables) if e["key"] == key), None)
    _validate(key, tables, mapping)
    return dict(title=_TEMPLATES[key][0] + "校验报告", template=key, mapping=mapping,
                mask_columns=["name", "phone"] if key == "customer" else [], rules=_rules(key))


def _integer(value):
    # 只转换可以精确表示的整数字符串。绝不将任意文本 CAST 为 0。
    if isinstance(value, str) and re.fullmatch(r"[+-]?[0-9]{1,20}(?:\.0+)?", value):
        n = int(value.split(".")[0])
        if -(2**63) <= n < 2**63:
            return n
    return value


def apply_mapping(db, key, mapping, masked):
    if not isinstance(mapping, dict):
        raise ValueError("业务模板缺少字段映射")
    db.execute("PRAGMA trusted_schema = OFF")
    tables = {}
    available = {row[0] for row in db.execute(
        "SELECT name FROM main.sqlite_master WHERE type IN ('table','view') AND name NOT GLOB 'sqlite_*'")}
    for spec in mapping.values():
        name = spec.get("source") if isinstance(spec, dict) else None
        if isinstance(name, str) and name in available:
            tables[name] = [col for col, in db.execute("SELECT name FROM pragma_table_info(?, 'main')", (name,))]
    _validate(key, tables, mapping)
    db.create_function("fdc_integer", 1, lru_cache(maxsize=1024, typed=True)(_integer), deterministic=True)
    for target, spec in mapping.items():
        expressions = []
        for col, src in spec["columns"].items():
            if src.casefold() in masked or col.casefold() in masked:
                masked.update((src.casefold(), col.casefold()))
            raw = quote(src)
            expr = f"fdc_integer({raw})" if col in _NUMERIC else raw
            expressions.append(f"{expr} AS {quote(col)}")
        db.execute(f"CREATE TEMP VIEW {quote(target)} AS SELECT {', '.join(expressions)} "
                   f"FROM main.{quote(spec['source'])}")

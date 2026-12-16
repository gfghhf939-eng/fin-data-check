"""校验规则定义与 SQL 生成。

多数规则通过 SQL 查出不合规行。正则校验和自定义单值比对
在 engine 中继续处理查询结果。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable

from .sqlite_numbers import decimal_value, sql_number

# 标识符（表名/列名）白名单校验，防止配置里混入 SQL 注入。
_IDENT_PART = r"[A-Za-z0-9_\u4e00-\u9fff（）]+"
_IDENT_RE = re.compile(rf"{_IDENT_PART}(?:\.{_IDENT_PART})?")
_SQL_COMMENT = re.compile(r"(?:--[^\n]*(?:\n|$)|/\*.*?\*/)\s*", re.DOTALL)


def check_ident(name: str, what: str = "标识符") -> str:
    if not isinstance(name, str) or not _IDENT_RE.fullmatch(name):
        raise ValueError(f"非法的{what}: {name!r}（只允许字母、数字、下划线、中文、全角括号和点）")
    return name


def _table(name: str) -> str:
    """SQLite 和 MySQL 均支持反引号，避免关键字或纯数字被当成表达式。"""
    return ".".join(f"`{part}`" for part in check_ident(name, "表名").split("."))


def _column(name: str, table: str) -> str:
    prefix, _, column = check_ident(name, "列名").rpartition(".")
    if prefix and prefix.casefold() != table.split(".")[-1].casefold():
        raise ValueError(f"列名 {name!r} 与表名 {table!r} 不匹配")
    return f"`{column}`"


@dataclass
class Rule:
    """一条校验规则。"""

    name: str                       # 规则名称（报告中显示）
    type: str                       # 规则类型
    table: str = ""                 # 目标表（custom_sql 可为空）
    column: str = ""                # 目标列（部分规则不需要）
    params: dict[str, Any] = field(default_factory=dict)
    severity: str = "error"         # error / warn
    description: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Rule":
        if not isinstance(raw, dict):
            raise ValueError(f"规则必须是字典，得到: {raw!r}")
        for key in ("table", "column"):
            if key in raw and not isinstance(raw[key], str):
                raise ValueError(f"规则的 {key} 必须是字符串")
        known = {"name", "type", "table", "column", "severity", "description"}
        params = {k: v for k, v in raw.items() if k not in known}
        rule = cls(
            name=str(raw.get("name") or raw.get("type") or "未命名规则"),
            type=str(raw.get("type") or ""),
            table=raw.get("table", ""),
            column=raw.get("column", ""),
            params=params,
            severity=str(raw.get("severity") or "error"),
            description=str(raw.get("description") or ""),
        )
        if rule.type not in RULE_BUILDERS:
            raise ValueError(
                f"规则「{rule.name}」类型未知: {rule.type!r}，"
                f"支持的类型: {', '.join(sorted(RULE_BUILDERS))}"
            )
        if rule.severity not in ("error", "warn"):
            raise ValueError(f"规则「{rule.name}」severity 只能是 error 或 warn")
        return rule


@dataclass
class CheckQuery:
    """规则生成的查询：sql 查不合规行，params 为绑定参数。"""

    sql: str
    params: list[Any] = field(default_factory=list)
    # custom_sql 期望值模式：sql 返回单值，与 expect 比较，不等则失败
    expect: Any = None
    expect_mode: bool = False
    _mysql_sql: str = field(default="", repr=False)

    def for_mysql(self) -> str:
        """返回适用于 PyMySQL 的 SQL。无绑定参数时直接执行原文。"""
        return self._mysql_sql or self.sql


def _bound(template: str, params: list[Any], *, mysql_template: str = "", **clauses: str) -> CheckQuery:
    # 仅在工具生成的模板里转换占位符和函数。用户的筛选条件最后插入，
    # 其中的 ? 和 LENGTH(...) 保持原样，% 则按 PyMySQL 参数格式转义。
    mysql = (mysql_template or template).replace("?", "%s").replace("LENGTH(", "CHAR_LENGTH(")
    escaped = {key: value.replace("%", "%%") for key, value in clauses.items()}
    return CheckQuery(template.format(**clauses), params, _mysql_sql=mysql.format(**escaped))


def _need(rule: Rule, *fields: str) -> None:
    for f in fields:
        if not getattr(rule, f):
            raise ValueError(f"规则「{rule.name}」({rule.type}) 缺少必填项: {f}")


def _param(rule: Rule, key: str) -> Any:
    if key not in rule.params:
        raise ValueError(f"规则「{rule.name}」({rule.type}) 缺少参数: {key}")
    return rule.params[key]


def _where(rule: Rule, prefix: str = "AND", key: str = "where") -> str:
    """可选的 SQL 过滤条件，仅用于可信配置。"""
    if key not in rule.params:
        return ""
    condition = rule.params[key]
    if not isinstance(condition, str) or not condition.strip():
        raise ValueError(f"规则「{rule.name}」{key} 必须是非空 SQL 字符串")
    return f" {prefix} ({condition})"


def _build_not_null(rule: Rule) -> CheckQuery:
    _need(rule, "table", "column")
    t, c = _table(rule.table), _column(rule.column, rule.table)
    # MySQL 中数值 0 与空字符串比较可能相等。
    sql = f"SELECT * FROM {t} WHERE ({c} IS NULL OR LENGTH({c}) = 0){_where(rule)}"
    return CheckQuery(sql)


def _build_unique(rule: Rule) -> CheckQuery:
    _need(rule, "table")
    t = _table(rule.table)
    cols = rule.params.get("columns", [rule.column] if rule.column else [])
    if not isinstance(cols, list) or not cols or ("columns" in rule.params and rule.column):
        raise ValueError(f"规则「{rule.name}」(unique) 请指定 column 或非空列表 columns，二选一")
    col_list = ", ".join(_column(c, rule.table) for c in cols)
    where_sql = _where(rule, "WHERE")
    sql = (
        f"SELECT {col_list}, COUNT(*) AS dup_count FROM {t}{where_sql} "
        f"GROUP BY {col_list} HAVING COUNT(*) > 1"
    )
    return CheckQuery(sql)


def _number(rule: Rule, key: str, value: Any) -> Decimal:
    number = decimal_value(value)
    if number is None:
        raise ValueError(f"规则「{rule.name}」{key} 必须是有限数值")
    return number


def _build_bounds(rule: Rule) -> CheckQuery:
    _need(rule, "table", "column")
    t, c = _table(rule.table), _column(rule.column, rule.table)
    length = rule.type == "length"
    operators = {"min": "<", "max": ">"}
    if length:
        operators["exact"] = "<>"
    bounds = {k: _number(rule, k, rule.params[k]) for k in operators if k in rule.params}
    if not bounds:
        raise ValueError(f"规则「{rule.name}」({rule.type}) 需要指定 {' / '.join(operators)}")
    if length and any(n.as_tuple().exponent != 0 or n < 0 for n in bounds.values()):
        raise ValueError(f"规则「{rule.name}」长度必须是非负整数")
    lo, hi = bounds.get("min", -math.inf), bounds.get("max", math.inf)
    if lo > hi or ("exact" in bounds and not lo <= bounds["exact"] <= hi):
        raise ValueError(f"规则「{rule.name}」上下界冲突，请检查 {' / '.join(operators)}")
    expr = f"LENGTH({c})" if length else c
    conds = " OR ".join(f"{expr} {operators[key]} ?" for key in bounds)
    sql = f"SELECT * FROM {t} WHERE {c} IS NOT NULL AND ({conds}){{where}}"
    params = [sql_number(n) for n in bounds.values()]
    if length:
        return _bound(sql, params, where=_where(rule))
    # SQLite 列的类型亲和性可能触发字典序比较。只把未配置的边界写成 NULL。
    lower = "?" if "min" in bounds else "NULL"
    upper = "?" if "max" in bounds else "NULL"
    sqlite_sql = (
        f"SELECT * FROM {t} WHERE {c} IS NOT NULL "
        f"AND fdc_outside({c}, {lower}, {upper}){{where}}"
    )
    return _bound(sqlite_sql, params, mysql_template=sql, where=_where(rule))


def _build_enum(rule: Rule) -> CheckQuery:
    _need(rule, "table", "column")
    t, c = _table(rule.table), _column(rule.column, rule.table)
    values = _param(rule, "values")
    if not isinstance(values, list) or not values:
        raise ValueError(f"规则「{rule.name}」(enum) values 必须是非空列表")
    if any(v is None or (isinstance(v, float) and not math.isfinite(v)) for v in values):
        raise ValueError(f"规则「{rule.name}」(enum) values 不得含 NULL 或非有限数值")
    placeholders = ", ".join("?" for _ in values)
    sql = (
        f"SELECT * FROM {t} WHERE {c} IS NOT NULL "
        f"AND {c} NOT IN ({placeholders}){{where}}"
    )
    return _bound(sql, list(values), where=_where(rule))


def _build_regex(rule: Rule) -> CheckQuery:
    """SQL 查询非空行，引擎逐行用 Python 正则匹配。"""
    _need(rule, "table", "column")
    t, c = _table(rule.table), _column(rule.column, rule.table)
    pattern = _param(rule, "pattern")
    if not isinstance(pattern, str):
        raise ValueError(f"规则「{rule.name}」pattern 必须是字符串")
    re.compile(pattern)  # 提前暴露正则写错
    sql = f"SELECT * FROM {t} WHERE {c} IS NOT NULL AND LENGTH({c}) > 0{_where(rule)}"
    return CheckQuery(sql)


def _build_foreign_key(rule: Rule) -> CheckQuery:
    """外键存在性：本表 column 的值必须在 ref_table.ref_column 中存在。"""
    _need(rule, "table", "column")
    t, c = _table(rule.table), _column(rule.column, rule.table)
    ref = _param(rule, "ref_table")
    ref_table = _table(ref)
    ref_column = _column(_param(rule, "ref_column"), ref)
    base = f"SELECT a.* FROM {t} a WHERE a.{c} IS NOT NULL{_where(rule)} AND "
    # 导入的表通常没有索引。SQLite 可一次建好参照集合，避免为每条明细重扫全表。
    # 显式剔除 NULL，否则一个空键会使所有不匹配的 NOT IN 条件变为 UNKNOWN。
    sql = base + f"a.{c} NOT IN (SELECT {ref_column} FROM {ref_table} WHERE {ref_column} IS NOT NULL)"
    mysql = base + f"NOT EXISTS (SELECT 1 FROM {ref_table} b WHERE a.{c} = b.{ref_column})"
    return CheckQuery(sql, _mysql_sql=mysql)


def _build_cross_table_sum(rule: Rule) -> CheckQuery:
    """跨表汇总对账：A 表按 group_by 汇总 sum_column，应等于 B 表对应金额。

    配置示例：
      type: cross_table_sum
      table: account_flow        # 明细表 A
      group_by: customer_id      # 分组键
      sum_column: amount         # A 表汇总列
      ref_table: customer_balance  # 汇总表 B
      ref_key: customer_id       # B 表键列
      ref_column: balance        # B 表金额列
      tolerance: 0.01            # 允许误差（可选，默认 0）
    查出对不上的分组（A 有 B 无、B 有 A 无、金额不等都算失败）。
    """
    _need(rule, "table")
    t = _table(rule.table)
    group_by = _column(_param(rule, "group_by"), rule.table)
    amount = _column(_param(rule, "sum_column"), rule.table)
    ref = _param(rule, "ref_table")
    ref_table = _table(ref)
    ref_key = _column(_param(rule, "ref_key"), ref)
    ref_column = _column(_param(rule, "ref_column"), ref)
    tolerance = _number(rule, "tolerance", rule.params.get("tolerance", 0))
    if tolerance < 0:
        raise ValueError(f"规则「{rule.name}」tolerance 不能为负数")

    def statement(*, sqlite: bool) -> str:
        # SQLite 两侧都用同一聚合器验证金额。COUNT 区分缺失与无法解析的值。
        # 汇总键重复时不能随意取其中一个金额，即使各行都恰好等于明细之和。
        total = f"fdc_sum({amount})" if sqlite else f"SUM({amount})"
        balance = f"fdc_sum({ref_column})" if sqlite else f"MAX({ref_column})"
        summary = (
            f"SELECT {ref_key} AS k, COUNT(*) AS n, COUNT({ref_column}) AS amounts, "
            f"CASE WHEN COUNT(*) = 1 THEN {balance} END AS balance "
            f"FROM {ref_table}{{ref_where}} GROUP BY {ref_key}"
        )
        diff = "fdc_diff(a.total, b.balance)" if sqlite else "a.total - b.balance"
        missing = "fdc_diff(0, b.balance)" if sqlite else "-b.balance"
        outside = (f"fdc_outside({diff}, ?, ?)" if sqlite else
                   "a.total < b.balance + ? OR a.total > b.balance + ?")
        return f"""
SELECT a.k AS key_value,
       a.total AS detail_sum,
       b.balance AS summary_value,
       CASE WHEN b.k IS NULL THEN a.total ELSE {diff} END AS diff,
       CASE WHEN b.k IS NULL THEN '缺少汇总'
            WHEN b.n > 1 THEN '汇总键重复'
            WHEN a.has_null THEN '明细金额为空'
            WHEN b.amounts = 0 THEN '汇总金额为空'
            WHEN a.total IS NULL THEN '明细金额非数字'
            WHEN b.balance IS NULL THEN '汇总金额非数字'
            ELSE '金额不符' END AS issue
FROM (SELECT {group_by} AS k,
             COUNT({amount}) < COUNT(*) AS has_null,
             CASE WHEN COUNT({amount}) = COUNT(*) THEN {total} END AS total
      FROM {t}{{where}} GROUP BY {group_by}) a
LEFT JOIN ({summary}) b ON a.k = b.k
WHERE b.k IS NULL OR a.total IS NULL OR b.balance IS NULL
   OR {outside}
UNION ALL
SELECT b.k, NULL, b.balance, {missing}, '缺少明细'
FROM ({summary}) b
LEFT JOIN (SELECT DISTINCT {group_by} AS k FROM {t}{{where}}) a ON a.k = b.k
WHERE a.k IS NULL
""".strip()

    limits = [sql_number(tolerance.copy_negate()), sql_number(tolerance)]
    return _bound(statement(sqlite=True), limits, mysql_template=statement(sqlite=False),
                  where=_where(rule, "WHERE"), ref_where=_where(rule, "WHERE", "ref_where"))


def _build_custom_sql(rule: Rule) -> CheckQuery:
    """自定义 SQL：默认期望 0 行；给了 expect 则期望单值等于 expect。"""
    sql = _param(rule, "sql")
    if not isinstance(sql, str):
        raise ValueError(f"规则「{rule.name}」sql 必须是字符串")
    # 只跳过开头的完整注释，保留字符串字面量及查询内部原文。
    sql = sql.strip().rstrip(";")
    start = 0
    while comment := _SQL_COMMENT.match(sql, start):
        start = comment.end()
    sql = sql[start:]
    if not re.match(r"(?i)^(select|with)\b", sql):
        raise ValueError(f"规则「{rule.name}」(custom_sql) 只允许 SELECT 查询")
    audit = rule.params.get("audit", False)
    if not isinstance(audit, bool) or (audit and "expect" in rule.params):
        raise ValueError("audit 必须为布尔值，逐行复核不能与 expect 同用")
    if "expect" in rule.params:
        return CheckQuery(sql, expect=rule.params["expect"], expect_mode=True)
    return CheckQuery(sql)


def coverage_sql(rule: Rule, *, skipped_rows=False, tracking=None) -> str:
    """内置规则按实际筛选范围计数。分组规则与原查询保持相同的键和 NULL 语义。"""
    table = _table(rule.table)
    where = _where(rule, "WHERE")
    if rule.type == "unique":
        cols = rule.params.get("columns", [rule.column])
        keys = ", ".join(_column(c, rule.table) for c in cols)
        if tracking is not None:
            return f"SELECT {keys} FROM {table}{where} GROUP BY {keys}"
        return f"SELECT COUNT(*), 0 FROM (SELECT 1 FROM {table}{where} GROUP BY {keys}) g"
    if rule.type == "cross_table_sum":
        ref = rule.params["ref_table"]
        key = _column(rule.params["group_by"], rule.table)
        other = _column(rule.params["ref_key"], ref)
        detail = f"SELECT DISTINCT {key} AS k FROM {table}{where}"
        summary = f"SELECT DISTINCT {other} AS k FROM {_table(ref)}{_where(rule, 'WHERE', 'ref_where')}"
        if tracking is not None:
            return (f"SELECT k FROM ({detail}) UNION ALL "
                    f"SELECT b.k FROM ({summary}) b LEFT JOIN ({detail}) a ON a.k = b.k WHERE a.k IS NULL")
        return (f"SELECT (SELECT COUNT(*) FROM ({detail}) d) + "
                f"(SELECT COUNT(*) FROM ({summary}) b LEFT JOIN ({detail}) a "
                "ON a.k = b.k WHERE a.k IS NULL), 0")
    if tracking is not None:
        from .imports import quote
        alias = " a" if rule.type == "foreign_key" else ""
        return f"SELECT {', '.join(quote(c) for c in tracking)} FROM {table}{alias}{where}"
    if rule.type == "not_null":
        return f"SELECT COUNT(*), 0 FROM {table}{where}"
    col = _column(rule.column, rule.table)
    if rule.type == "foreign_key":
        table += " a"
    condition = f"{col} IS NULL"
    if rule.type == "regex":
        condition += f" OR LENGTH({col}) = 0"
    if skipped_rows:
        return f"SELECT * FROM {table} WHERE ({condition}){_where(rule)}"
    skipped = f"COUNT(CASE WHEN {condition} THEN 1 END)"
    return f"SELECT COUNT(*) - {skipped}, {skipped} FROM {table}{where}"


RULE_BUILDERS: dict[str, Callable[[Rule], CheckQuery]] = {
    "not_null": _build_not_null,
    "unique": _build_unique,
    "range": _build_bounds,
    "enum": _build_enum,
    "regex": _build_regex,
    "length": _build_bounds,
    "foreign_key": _build_foreign_key,
    "cross_table_sum": _build_cross_table_sum,
    "custom_sql": _build_custom_sql,
}

RULE_DESCRIPTIONS: dict[str, str] = {
    "not_null": "非空校验：字段不能为 NULL 或空字符串",
    "unique": "唯一校验：字段（或字段组合）不能重复",
    "range": "数值范围：字段值必须在 min ~ max 之间",
    "enum": "枚举校验：字段值必须在给定集合内",
    "regex": "格式校验：字段值必须匹配正则（如身份证、手机号、日期）",
    "length": "长度校验：字符串长度满足 min / max / exact",
    "foreign_key": "外键存在性：本表字段值必须在参照表中存在",
    "cross_table_sum": "跨表汇总对账：明细表分组汇总应等于汇总表金额",
    "custom_sql": "自定义 SQL：期望查出 0 行，或单值等于 expect",
}

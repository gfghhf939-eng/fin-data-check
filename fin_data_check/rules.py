"""校验规则定义与 SQL 生成。

每条规则最终都生成一条「查出不合规行」的 SQL：
- 查询结果为空（0 行）=> 校验通过
- 查询结果非空 => 校验失败，结果行就是问题数据样本

这样所有规则的判定逻辑统一，新增规则只需要写一个生成 SQL 的函数。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

# 标识符（表名/列名）白名单校验，防止配置里混入 SQL 注入。
# 允许：字母、数字、下划线、点（schema.table）、中文。
_IDENT_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fff]+(\.[A-Za-z0-9_\u4e00-\u9fff]+)?$")


def check_ident(name: str, what: str = "标识符") -> str:
    if not isinstance(name, str) or not _IDENT_RE.match(name):
        raise ValueError(f"非法的{what}: {name!r}（只允许字母、数字、下划线、中文和点）")
    return name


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
        known = {"name", "type", "table", "column", "severity", "description"}
        params = {k: v for k, v in raw.items() if k not in known}
        rule = cls(
            name=str(raw.get("name") or raw.get("type") or "未命名规则"),
            type=str(raw.get("type") or ""),
            table=str(raw.get("table") or ""),
            column=str(raw.get("column") or ""),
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


def _need(rule: Rule, *fields: str) -> None:
    for f in fields:
        if not getattr(rule, f):
            raise ValueError(f"规则「{rule.name}」({rule.type}) 缺少必填项: {f}")


def _param(rule: Rule, key: str) -> Any:
    if key not in rule.params:
        raise ValueError(f"规则「{rule.name}」({rule.type}) 缺少参数: {key}")
    return rule.params[key]


def _where(rule: Rule) -> str:
    """可选的 where 过滤条件（原样拼入，由配置作者负责）。"""
    w = rule.params.get("where")
    return f" AND ({w})" if w else ""


def _build_not_null(rule: Rule) -> CheckQuery:
    _need(rule, "table", "column")
    t, c = check_ident(rule.table, "表名"), check_ident(rule.column, "列名")
    sql = f"SELECT * FROM {t} WHERE ({c} IS NULL OR {c} = ''){_where(rule)}"
    return CheckQuery(sql)


def _build_unique(rule: Rule) -> CheckQuery:
    _need(rule, "table")
    t = check_ident(rule.table, "表名")
    cols = rule.params.get("columns") or ([rule.column] if rule.column else None)
    if not cols:
        raise ValueError(f"规则「{rule.name}」(unique) 需要 column 或 columns")
    cols = [check_ident(c, "列名") for c in cols]
    col_list = ", ".join(cols)
    where = rule.params.get("where")
    where_sql = f" WHERE ({where})" if where else ""
    sql = (
        f"SELECT {col_list}, COUNT(*) AS dup_count FROM {t}{where_sql} "
        f"GROUP BY {col_list} HAVING COUNT(*) > 1"
    )
    return CheckQuery(sql)


def _build_range(rule: Rule) -> CheckQuery:
    _need(rule, "table", "column")
    t, c = check_ident(rule.table, "表名"), check_ident(rule.column, "列名")
    conds, params = [], []
    if "min" in rule.params:
        conds.append(f"{c} < ?")
        params.append(rule.params["min"])
    if "max" in rule.params:
        conds.append(f"{c} > ?")
        params.append(rule.params["max"])
    if not conds:
        raise ValueError(f"规则「{rule.name}」(range) 需要 min 和/或 max")
    sql = f"SELECT * FROM {t} WHERE {c} IS NOT NULL AND ({' OR '.join(conds)}){_where(rule)}"
    return CheckQuery(sql, params)


def _build_enum(rule: Rule) -> CheckQuery:
    _need(rule, "table", "column")
    t, c = check_ident(rule.table, "表名"), check_ident(rule.column, "列名")
    values = _param(rule, "values")
    if not isinstance(values, list) or not values:
        raise ValueError(f"规则「{rule.name}」(enum) values 必须是非空列表")
    placeholders = ", ".join("?" for _ in values)
    sql = (
        f"SELECT * FROM {t} WHERE {c} IS NOT NULL "
        f"AND {c} NOT IN ({placeholders}){_where(rule)}"
    )
    return CheckQuery(sql, list(values))


def _build_regex(rule: Rule) -> CheckQuery:
    """正则格式校验：在 Python 侧匹配，兼容所有数据库。

    SQL 查出该列非空的去重值与行标识，引擎逐行用 re 匹配。
    这里生成取数 SQL，匹配逻辑见 engine._run_regex。
    """
    _need(rule, "table", "column")
    t, c = check_ident(rule.table, "表名"), check_ident(rule.column, "列名")
    pattern = _param(rule, "pattern")
    re.compile(pattern)  # 提前暴露正则写错
    where = rule.params.get("where")
    where_sql = f" AND ({where})" if where else ""
    sql = f"SELECT * FROM {t} WHERE {c} IS NOT NULL AND {c} <> ''{where_sql}"
    return CheckQuery(sql)


def _build_length(rule: Rule) -> CheckQuery:
    _need(rule, "table", "column")
    t, c = check_ident(rule.table, "表名"), check_ident(rule.column, "列名")
    conds, params = [], []
    if "min" in rule.params:
        conds.append(f"LENGTH({c}) < ?")
        params.append(int(rule.params["min"]))
    if "max" in rule.params:
        conds.append(f"LENGTH({c}) > ?")
        params.append(int(rule.params["max"]))
    if "exact" in rule.params:
        conds.append(f"LENGTH({c}) <> ?")
        params.append(int(rule.params["exact"]))
    if not conds:
        raise ValueError(f"规则「{rule.name}」(length) 需要 min / max / exact 之一")
    sql = f"SELECT * FROM {t} WHERE {c} IS NOT NULL AND ({' OR '.join(conds)}){_where(rule)}"
    return CheckQuery(sql, params)


def _build_foreign_key(rule: Rule) -> CheckQuery:
    """外键存在性：本表 column 的值必须在 ref_table.ref_column 中存在。"""
    _need(rule, "table", "column")
    t, c = check_ident(rule.table, "表名"), check_ident(rule.column, "列名")
    ref_table = check_ident(str(_param(rule, "ref_table")), "参照表名")
    ref_column = check_ident(str(_param(rule, "ref_column")), "参照列名")
    sql = (
        f"SELECT a.* FROM {t} a LEFT JOIN {ref_table} b "
        f"ON a.{c} = b.{ref_column} "
        f"WHERE a.{c} IS NOT NULL AND b.{ref_column} IS NULL"
    )
    # where 过滤作用于本表时需带别名，单独处理
    w = rule.params.get("where")
    if w:
        sql += f" AND ({w})"
    return CheckQuery(sql)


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
    t = check_ident(rule.table, "表名")
    group_by = check_ident(str(_param(rule, "group_by")), "分组列名")
    sum_column = check_ident(str(_param(rule, "sum_column")), "汇总列名")
    ref_table = check_ident(str(_param(rule, "ref_table")), "参照表名")
    ref_key = check_ident(str(_param(rule, "ref_key")), "参照键列名")
    ref_column = check_ident(str(_param(rule, "ref_column")), "参照金额列名")
    tolerance = float(rule.params.get("tolerance", 0))
    # 全外连接的便携写法：LEFT JOIN UNION ALL 反向 LEFT JOIN
    sql = f"""
SELECT a.{group_by} AS key_value,
       a.total AS detail_sum,
       b.{ref_column} AS summary_value,
       (a.total - COALESCE(b.{ref_column}, 0)) AS diff
FROM (SELECT {group_by}, SUM({sum_column}) AS total FROM {t} GROUP BY {group_by}) a
LEFT JOIN {ref_table} b ON a.{group_by} = b.{ref_key}
WHERE b.{ref_key} IS NULL OR ABS(a.total - b.{ref_column}) > ?
UNION ALL
SELECT b.{ref_key} AS key_value,
       NULL AS detail_sum,
       b.{ref_column} AS summary_value,
       (0 - b.{ref_column}) AS diff
FROM {ref_table} b
LEFT JOIN (SELECT {group_by} FROM {t} GROUP BY {group_by}) a
  ON a.{group_by} = b.{ref_key}
WHERE a.{group_by} IS NULL AND ABS(b.{ref_column}) > ?
""".strip()
    return CheckQuery(sql, [tolerance, tolerance])


def _build_custom_sql(rule: Rule) -> CheckQuery:
    """自定义 SQL：默认期望 0 行；给了 expect 则期望单值等于 expect。"""
    sql = str(_param(rule, "sql")).strip().rstrip(";")
    if not re.match(r"(?is)^\s*(select|with)\b", sql):
        raise ValueError(f"规则「{rule.name}」(custom_sql) 只允许 SELECT 查询")
    if "expect" in rule.params:
        return CheckQuery(sql, expect=rule.params["expect"], expect_mode=True)
    return CheckQuery(sql)


RULE_BUILDERS: dict[str, Callable[[Rule], CheckQuery]] = {
    "not_null": _build_not_null,
    "unique": _build_unique,
    "range": _build_range,
    "enum": _build_enum,
    "regex": _build_regex,
    "length": _build_length,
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

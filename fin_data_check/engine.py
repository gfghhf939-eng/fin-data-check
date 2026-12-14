"""校验引擎：连接数据库、逐条执行规则、收集结果。

数据库支持：
- sqlite：标准库 sqlite3，开箱即用（演示与测试）
- mysql：可选依赖 pymysql（pip install fin-data-check[mysql]）
扩展其他数据库：在 connect() 里加一个分支，返回 DB-API 2.0 连接即可，
占位符差异由 _adapt_placeholders 处理（? -> %s）。
"""
from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .rules import RULE_BUILDERS, Rule


@dataclass
class RuleResult:
    rule: Rule
    passed: bool
    bad_count: int = 0                       # 不合规行数（或期望不符时为 1）
    sample_rows: list[dict[str, Any]] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    sql: str = ""
    error: str = ""                          # 执行出错时的信息
    duration_ms: float = 0.0
    note: str = ""                           # 附加说明（如期望值模式的实际值）


@dataclass
class CheckReport:
    title: str
    results: list[RuleResult]
    database_desc: str = ""

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.passed)

    @property
    def failed(self) -> int:
        return self.total - self.passed

    @property
    def error_failed(self) -> int:
        return sum(1 for r in self.results if not r.passed and r.rule.severity == "error")


def load_config(path: str | Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        config = yaml.safe_load(f)
    if not isinstance(config, dict):
        raise ValueError(f"配置文件格式错误: {path}")
    if "database" not in config:
        raise ValueError("配置文件缺少 database 段")
    if not config.get("rules"):
        raise ValueError("配置文件缺少 rules 段（至少一条规则）")
    return config


def connect(db_config: dict[str, Any]):
    """按配置连接数据库，返回 (连接, 占位符风格, 描述)。"""
    db_type = str(db_config.get("type") or "sqlite").lower()
    if db_type == "sqlite":
        path = db_config.get("path")
        if not path:
            raise ValueError("sqlite 配置需要 path")
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)  # 只读，防误改数据
        conn.row_factory = sqlite3.Row
        return conn, "?", f"SQLite: {path}"
    if db_type == "mysql":
        try:
            import pymysql
            import pymysql.cursors
        except ImportError as e:
            raise RuntimeError(
                "连接 MySQL 需要 pymysql：pip install fin-data-check[mysql]"
            ) from e
        conn = pymysql.connect(
            host=db_config.get("host", "127.0.0.1"),
            port=int(db_config.get("port", 3306)),
            user=db_config.get("user"),
            password=db_config.get("password", ""),
            database=db_config.get("database"),
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=int(db_config.get("connect_timeout", 10)),
        )
        desc = f"MySQL: {db_config.get('host')}:{db_config.get('port', 3306)}/{db_config.get('database')}"
        return conn, "%s", desc
    raise ValueError(f"不支持的数据库类型: {db_type}（支持 sqlite / mysql）")


def _adapt_placeholders(sql: str, placeholder: str) -> str:
    if placeholder == "?":
        return sql
    return sql.replace("?", placeholder)


def _fetch_dicts(cursor) -> tuple[list[str], list[dict[str, Any]]]:
    rows = cursor.fetchall()
    if not rows:
        cols = [d[0] for d in cursor.description] if cursor.description else []
        return cols, []
    first = rows[0]
    if isinstance(first, dict):
        return list(first.keys()), rows
    cols = [d[0] for d in cursor.description]
    return cols, [dict(zip(cols, row)) for row in rows]


def run_checks(config: dict[str, Any], sample_limit: int = 20) -> CheckReport:
    rules = [Rule.from_dict(r) for r in config["rules"]]
    conn, placeholder, db_desc = connect(config["database"])
    results: list[RuleResult] = []
    try:
        for rule in rules:
            results.append(_run_rule(conn, placeholder, rule, sample_limit))
    finally:
        conn.close()
    return CheckReport(
        title=str(config.get("title") or "数据校验报告"),
        results=results,
        database_desc=db_desc,
    )


def _run_rule(conn, placeholder: str, rule: Rule, sample_limit: int) -> RuleResult:
    start = time.perf_counter()
    try:
        query = RULE_BUILDERS[rule.type](rule)
        sql = _adapt_placeholders(query.sql, placeholder)
        cursor = conn.cursor()
        cursor.execute(sql, query.params)
        columns, rows = _fetch_dicts(cursor)

        if rule.type == "regex":
            pattern = re.compile(str(rule.params["pattern"]))
            bad = [r for r in rows if not pattern.search(str(r.get(rule.column, "")))]
            return RuleResult(
                rule=rule, passed=not bad, bad_count=len(bad),
                sample_rows=bad[:sample_limit], columns=columns, sql=query.sql,
                duration_ms=(time.perf_counter() - start) * 1000,
            )

        if query.expect_mode:
            actual = None
            if rows:
                actual = next(iter(rows[0].values()))
            ok = _values_equal(actual, query.expect)
            return RuleResult(
                rule=rule, passed=ok, bad_count=0 if ok else 1,
                sample_rows=[] if ok else rows[:sample_limit],
                columns=columns, sql=query.sql,
                duration_ms=(time.perf_counter() - start) * 1000,
                note=f"期望值 {query.expect!r}，实际值 {actual!r}",
            )

        return RuleResult(
            rule=rule, passed=not rows, bad_count=len(rows),
            sample_rows=rows[:sample_limit], columns=columns, sql=query.sql,
            duration_ms=(time.perf_counter() - start) * 1000,
        )
    except Exception as e:  # 单条规则出错不中断整体校验
        return RuleResult(
            rule=rule, passed=False, error=f"{type(e).__name__}: {e}",
            duration_ms=(time.perf_counter() - start) * 1000,
        )


def _values_equal(actual: Any, expect: Any) -> bool:
    if isinstance(actual, (int, float)) and isinstance(expect, (int, float)):
        return abs(float(actual) - float(expect)) < 1e-9
    return str(actual) == str(expect)

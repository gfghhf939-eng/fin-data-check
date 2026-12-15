"""从只读连接逐条执行校验，统计全部异常，仅保留有限样本。"""
from __future__ import annotations

import os
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

import yaml

from .repayment import register_repayment_functions
from .rules import RULE_BUILDERS, CheckQuery, Rule
from .sqlite_numbers import register_sqlite_functions

_BATCH_SIZE = 512


@dataclass
class RuleResult:
    rule: Rule
    passed: bool
    bad_count: int = 0
    sample_rows: list[dict[str, Any]] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    sql: str = ""
    error: str = ""
    duration_ms: float = 0.0
    note: str = ""

    @property
    def status(self) -> str:
        if self.error:
            return "error"
        if self.passed:
            return "pass"
        return "warn" if self.rule.severity == "warn" else "fail"


@dataclass
class CheckReport:
    title: str
    results: list[RuleResult]
    database_desc: str = ""
    mask_columns: tuple[str, ...] = ()

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed(self) -> int:
        return sum(r.passed for r in self.results)

    @property
    def failed(self) -> int:
        """保留原接口，返回所有未通过的规则数（含警告与执行错误）。"""
        return self.total - self.passed

    @property
    def error_failed(self) -> int:
        return sum(r.status == "fail" for r in self.results)

    @property
    def warn_failed(self) -> int:
        return sum(r.status == "warn" for r in self.results)

    @property
    def execution_errors(self) -> int:
        return sum(r.status == "error" for r in self.results)


def _validate_config(config: dict[str, Any]) -> None:
    if not isinstance(config, dict) or not isinstance(config.get("database"), dict):
        raise ValueError("配置文件需要 database 字典")
    if not isinstance(config.get("rules"), list) or not config["rules"]:
        raise ValueError("rules 必须是至少含一条规则的列表")
    masks = config.get("mask_columns", [])
    if not isinstance(masks, list) or any(not isinstance(c, str) or not c.strip() for c in masks):
        raise ValueError("mask_columns 必须是列名列表")


class _ConfigLoader(yaml.SafeLoader):
    def compose_mapping_node(self, anchor):
        # 在展开 << 合并之前检查同一层的显式键，允许覆盖从模板继承的默认值。
        node = super().compose_mapping_node(anchor)
        seen = set()
        for key, _ in node.value:
            if not isinstance(key, yaml.ScalarNode):
                continue
            identity = (key.tag, key.value)
            if identity in seen:
                raise ValueError(f"YAML 第 {key.start_mark.line + 1} 行存在重复键 {key.value!r}")
            seen.add(identity)
        return node


def load_yaml(source: str) -> Any:
    return yaml.load(source, Loader=_ConfigLoader)


def load_config(path: str | Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        config = load_yaml(f.read())
    _validate_config(config)
    return config


def _mysql_password(db_config: dict[str, Any]) -> str:
    if "password_env" not in db_config:
        return db_config.get("password", "")
    if "password" in db_config:
        raise ValueError("password_env 和 password 只能配置一个")
    key = db_config["password_env"]
    if not isinstance(key, str) or not key.strip() or not os.getenv(key):
        raise ValueError(f"MySQL 密码环境变量 {key!r} 未设置或为空")
    return os.environ[key]


def connect(db_config: dict[str, Any]):
    """按配置连接数据库，返回 (连接, 占位符风格, 描述)。"""
    db_type = str(db_config.get("type") or "sqlite").lower()
    if db_type == "sqlite":
        path = db_config.get("path")
        if not path:
            raise ValueError("sqlite 配置需要 path")
        # as_uri 会转义路径中的 #、% 等 URI 特殊字符。
        uri = Path(path).resolve().as_uri()
        conn = sqlite3.connect(f"{uri}?mode=ro", uri=True)
        register_sqlite_functions(conn)
        register_repayment_functions(conn)
        return conn, "?", f"SQLite: {path}"
    if db_type == "mysql":
        password = _mysql_password(db_config)
        try:
            import pymysql
            import pymysql.cursors
        except ImportError as e:
            raise RuntimeError(
                "连接 MySQL 需要 pymysql：pip install fin-data-check[mysql]"
            ) from e
        host = db_config.get("host", "127.0.0.1")
        port = int(db_config.get("port", 3306))
        conn = pymysql.connect(
            host=host,
            port=port,
            user=db_config.get("user"),
            password=password,
            database=db_config.get("database"),
            charset="utf8mb4",
            cursorclass=pymysql.cursors.SSCursor,
            init_command="SET SESSION TRANSACTION READ ONLY",
            connect_timeout=int(db_config.get("connect_timeout", 10)),
        )
        return conn, "%s", f"MySQL: {host}:{port}/{db_config.get('database')}"
    raise ValueError(f"不支持的数据库类型: {db_type}（支持 sqlite / mysql）")


def run_checks(
    config: dict[str, Any],
    sample_limit: int = 20,
    *,
    prepare_connection: Callable[[Any], None] | None = None,
) -> CheckReport:
    """执行规则。可在首条查询之前为当前连接设置额外的资源限制。"""
    _validate_config(config)
    if type(sample_limit) is not int or sample_limit < 0:
        raise ValueError("sample_limit 必须是非负整数")
    rules = [Rule.from_dict(r) for r in config["rules"]]
    masks = tuple(c.strip() for c in config.get("mask_columns", []))
    masked = {c.casefold() for c in masks}
    conn, placeholder, db_desc = connect(config["database"])
    with closing(conn):
        if prepare_connection is not None:
            prepare_connection(conn)
        results = [_run_rule(conn, placeholder, rule, sample_limit, masked) for rule in rules]
    return CheckReport(
        title=str(config.get("title") or "数据校验报告"),
        results=results,
        database_desc=db_desc,
        mask_columns=masks,
    )


def _run_rule(conn, placeholder: str, rule: Rule, limit: int, masked: set[str]) -> RuleResult:
    start = time.perf_counter()
    result = RuleResult(rule=rule, passed=False)
    try:
        query = RULE_BUILDERS[rule.type](rule)
        sql = query.for_mysql() if placeholder == "%s" else query.sql
        result.sql = sql
        with closing(conn.cursor()) as cursor:
            if query.params:
                cursor.execute(sql, query.params)
            else:
                cursor.execute(sql)
            if not cursor.description:
                raise ValueError("校验 SQL 必须返回查询结果")
            result.columns = [col[0] for col in cursor.description]
            if query.expect_mode:
                _check_scalar(cursor, result, query, limit, masked)
            else:
                _collect_rows(cursor, result, limit, masked)
        result.passed = result.bad_count == 0
    except Exception as e:  # 单条规则出错不中断其余校验，不把部分计数当作完整结果。
        result = RuleResult(rule, False, sql=result.sql, error=f"{type(e).__name__}: {e}")
    result.duration_ms = (time.perf_counter() - start) * 1000
    return result


def _sample(columns, row, masked: set[str]) -> dict[str, Any]:
    return {
        col: "****" if col.casefold() in masked and val not in (None, "") else val
        for col, val in zip(columns, row)
    }


def _regex_matcher(source: str):
    pattern = re.compile(source)
    # 两端显式锚定的格式要消费整个字段。转义的 \$ 仍表示美元符号。
    if not source.startswith("^") or not re.search(r"(?<!\\)(?:\\\\)*\$$", source):
        return pattern.search
    if not re.search(r"(?<!\\)(?:\\\\)*\\d", source):
        return pattern.fullmatch

    def matches(value: str) -> bool:
        # 数字格式只接受半角十进制数字。保留 \w 等对中文字符的匹配能力。
        if not value.isascii() and any(ch.isdecimal() and not ch.isascii() for ch in value):
            return False
        return pattern.fullmatch(value) is not None

    return matches


def _collect_rows(cursor, result: RuleResult, limit: int, masked: set[str]) -> None:
    if len(result.columns) != len(set(result.columns)):
        raise ValueError("查询结果列名重复，请用 AS 为同名列指定不同的别名")
    rule = result.rule
    matches = None
    if rule.type == "regex":
        matches = _regex_matcher(rule.params["pattern"])
        column = rule.column.rsplit(".", 1)[-1].casefold()
        index = [name.casefold() for name in result.columns].index(column)

    # 全量计数，只有要展示的样本才转换成字典。
    while batch := cursor.fetchmany(_BATCH_SIZE):
        if matches is not None:
            batch = [row for row in batch if not matches(str(row[index]))]
        result.bad_count += len(batch)
        remaining = limit - len(result.sample_rows)
        if remaining > 0:
            result.sample_rows.extend(_sample(result.columns, row, masked) for row in batch[:remaining])


def _check_scalar(cursor, result: RuleResult, query: CheckQuery, limit: int, masked: set[str]) -> None:
    rows = cursor.fetchmany(2)
    if len(rows) != 1 or len(result.columns) != 1:
        raise ValueError("custom_sql 配置 expect 时必须恰好返回 1 行 1 列")
    actual = rows[0][0]
    result.bad_count = int(not _values_equal(actual, query.expect))
    if result.columns[0].casefold() in masked:
        result.note = "期望值与实际值已隐藏"
    elif limit:
        result.note = f"期望值 {query.expect!r}，实际值 {actual!r}"
    if result.bad_count and limit:
        result.sample_rows.append(_sample(result.columns, rows[0], masked))


def _values_equal(actual: Any, expect: Any) -> bool:
    if actual is None or expect is None:
        return actual is expect
    numbers = (int, float, Decimal)
    if isinstance(actual, numbers) and isinstance(expect, numbers):
        if not isinstance(actual, float) and not isinstance(expect, float):
            return actual == expect
        if isinstance(actual, bool) or isinstance(expect, bool):
            return actual == expect
        # 保留原有浮点误差容限，避免把大整数转为浮点后丢失精度。
        return abs(Decimal(str(actual)) - Decimal(str(expect))) < Decimal("1e-9")
    return str(actual) == str(expect)

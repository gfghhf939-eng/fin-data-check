"""校验历史的业务键与覆盖范围。仅在用户明确要求保存时启用。"""
from __future__ import annotations

import hashlib
import hmac
import json

from .rules import coverage_sql

_MAX_KEYS = 300_000
_MAX_ISSUES = 50_000


def _keys(result):
    rule = result.rule
    cols = result.columns
    if rule.type == "unique":
        return cols[:-1]  # 最后一列是重复次数
    if rule.type == "cross_table_sum":
        return ["key_value"]
    if rule.type == "custom_sql" and "expect" in rule.params:
        return []
    if "track_by" in rule.params:
        keys = rule.params["track_by"]
        if (not isinstance(keys, list) or not keys or any(not isinstance(k, str) or k not in cols for k in keys)
                or len(set(keys)) != len(keys)):
            raise ValueError("track_by 须为查询结果中不重复的字段名列表")
        return keys
    names = {c.casefold(): c for c in cols}
    for identity in (("loan_id", "period_no"), ("id",), ("flow_id",), ("account_id",),
                     ("loan_id",), ("customer_id",), ("借据号", "期次"), ("借据号",),
                     ("客户号",), ("编号",)):
        if all(k in names for k in identity):
            return [names[k] for k in identity]
    return []


def _encoded(values):
    # 保留字符串前导零和类型，避免 "001"、"1" 与 1 合并。
    return json.dumps(values, ensure_ascii=False, separators=(",", ":"),
                      default=lambda x: {"blob": x.hex()}).encode()


def _short(value, limit=256):
    text = str(value)
    return text if len(text) <= limit else text[:limit-1] + "…"


class Tracker:
    """逐条规则收集键的 [覆盖数, 异常数, 跳过数, 可选定位信息]，不保存整行。"""

    def __init__(self, secret, labels):
        self.secret = secret
        self.labels = labels
        self.rules = []
        self.size = self.issues = self.label_bytes = 0

    def start(self, result, masked):
        rule = result.rule
        self.keys = _keys(result)
        self.indices = [result.columns.index(c) for c in self.keys]
        self.hidden = any(c.casefold() in masked for c in self.keys)
        self.custom = rule.type == "custom_sql"
        self.single = self.custom and ("expect" in rule.params or
                                       (rule.params.get("audit") and result.unit == "批" and not self.keys))
        self.entries = {}

    def _entry(self, values):
        if self.single:
            token = "batch"
        elif not values or any(v is None or v == b"" or isinstance(v, str) and not v.strip() for v in values):
            token = ""
        else:
            token = hmac.digest(self.secret, _encoded(values), "sha256")[:16].hex()
        if token not in self.entries:
            self.size += 1
            if self.size > _MAX_KEYS:
                raise ValueError("单次历史超过 30 万个规则与业务键组合，请缩小范围")
            self.entries[token] = [0, 0, 0, ""]
        return self.entries[token]

    def record(self, row, status):
        values = [row[i] for i in self.indices]
        entry = self._entry(values)
        # 内置规则的查询只返回异常，完成查询后再从相同范围读取所有键。
        if self.custom:
            entry[0] += 1
        if status == "skip":
            entry[2] += 1
        elif status == "fail":
            self.issues += 1
            if self.issues > _MAX_ISSUES:
                raise ValueError("单次历史超过 5 万条异常，请缩小范围")
            entry[1] += 1
            if self.labels and not self.hidden and values and all(
                    not isinstance(v, bytes) and v is not None and str(v).strip() for v in values):
                entry[3] = _short(" · ".join(f"{k}={_short(v, 80)}" for k, v in zip(self.keys, values)), 160)
                self.label_bytes += len(entry[3].encode())
                if self.label_bytes > 4_000_000:
                    raise ValueError("定位字段超过 4 MB，请取消保留明文定位字段")

    def finish(self, cursor, result):
        if not self.custom:
            total = result.checked_count + result.skipped_count
            if self.keys:
                cursor.execute(coverage_sql(result.rule, tracking=self.keys))
                while batch := cursor.fetchmany(512):
                    for values in batch:
                        self._entry(values)[0] += 1
            elif self.entries:
                self.entries[""][0] = total
            if self.keys and (sum(v[0] for v in self.entries.values()) != total or
                              any(v[1]+v[2] > v[0] for v in self.entries.values())):
                raise ValueError("定位键与校验范围不一致，请检查筛选条件或改用稳定的业务键")
        self.rules.append(dict(
            name=_short(result.rule.name), status=result.status, unit=_short(result.unit, 24),
            checked=result.checked_count, bad=result.bad_count, skipped=result.skipped_count,
            keys=self.keys, hidden=self.hidden, single=self.single, reason=_short(result.reason),
            suggestion=_short(result.suggestion), entries=self.entries,
        ))

    def scope(self, config):
        # 同一映射可以换文件。字段、规则参数、顺序或定位方式变化后不能直接对比。
        columns = {name: spec["columns"] for name, spec in config.get("mapping", {}).items()}
        definition = [config.get("template"), columns, config["rules"], [r["keys"] for r in self.rules]]
        raw = json.dumps(definition, ensure_ascii=False, sort_keys=True).encode()
        return hashlib.sha256(raw).hexdigest()

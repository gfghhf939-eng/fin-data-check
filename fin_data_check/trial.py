"""独立生成预期计划，再按借据号与期次比较。差额一律按实际减预期。"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cached_property

from . import diagnosis
from .excel import _book
from .loan import ANNUITY, BASIS, ROUNDING, TAIL, schedule
from .trial_data import integer, iso_date, read_inputs

COLUMNS = {
    "due_date": "还款日",
    "principal_amt": "本期本金",
    "interest_amt": "利息",
    "total_amt": "期供",
    "remaining_amt": "剩余本金",
}
STRUCTURE = "期次结构"
MAX_ISSUES = 50000
PAGE_SIZE = 50


def _brief(value):
    if value is None or value == "":
        return "（空）"
    text = str(value)
    return text if len(text) <= 120 else text[:119] + "…"


def _algorithm(loan, policy):
    if loan.method == "等额本金":
        return "不适用（等额本金）"
    return ANNUITY["monthly" if policy.basis == "monthly" else policy.annuity]


def _policy_name(loan, policy):
    terms = [BASIS[policy.basis]]
    if policy.basis != "monthly" and loan.method == "等额本息":
        terms.append(_algorithm(loan, policy))
    return " · ".join([*terms, ROUNDING[policy.rounding], TAIL[policy.tail]])


@dataclass(frozen=True)
class Difference:
    loan_id: str
    period: int | str
    kind: str
    field: str
    expected: str | int
    actual: str | int
    delta: int | None
    note: str


class Trial:
    def __init__(self, contracts, actual, tolerance, *, single=False, hide=False):
        if type(tolerance) is not int or tolerance not in (0, 1):
            raise ValueError("金额容差仅允许 0 或 1 分")
        if type(hide) is not bool:
            raise ValueError("请确认借据号显示设置")
        self.contracts = contracts
        self.tolerance = tolerance
        self.hide = hide
        self.compared = actual is not None
        self.expected = {}
        self.diffs = []
        self.diff_indices = []
        self.issue_counts = defaultdict(Counter)
        self.observed = {}
        self._indices = {}
        self.sources = {}
        self.units = {}
        self.checks = {field: [] for field in (STRUCTURE, *COLUMNS.values())}
        self.ignored = self.matched = self.within = self.actual_count = 0
        self.policies = Counter()
        self._ids = {}
        for n, (loan, policy) in enumerate(contracts, 1):
            self._indices[loan.loan_id] = n
            self._ids[loan.loan_id] = f"借据{n:04}" if hide else loan.loan_id
            try:
                periods = schedule(loan, policy)
            except ValueError as e:
                raise ValueError(f"借据第 {n} 条 · {e}") from e
            for row in periods:
                self.expected[loan.loan_id, row.number] = row
            self.policies[_policy_name(loan, policy)] += 1
        if self.compared:
            self._compare(actual, single)
        self.counts = Counter(d.kind for d in self.diffs)

    def _id(self, key):
        if not key:
            return "（无效借据号）"
        return self._ids.get(key, "（未知借据）" if self.hide else _brief(key))

    def _add(self, key, kind, field, expected, actual, note, delta=None):
        if len(self.diffs) >= MAX_ISSUES:
            raise ValueError("差异明细超过 5 万条，请缩小批次，避免导出不完整结果")
        self.diffs.append(Difference(self._id(key[0]), key[1], kind, field, expected, actual, delta, note))
        self.diff_indices.append(self._indices.get(key[0], 0))
        self.issue_counts[key[0] if key[0] in self._indices else None][kind] += 1

    def _compare(self, actual, single):
        groups = defaultdict(list)
        for n, row in enumerate(actual, 1):
            key = row.get("loan_id")
            if (
                not isinstance(key, str)
                or not key.strip()
                or key != key.strip()
                or len(key) > 64
                or not key.isprintable()
            ):
                self._add(("", "—"), "无效定位", "借据号", "有效编号", "无效", f"实际计划第 {n} 条，无法定位")
                self.checks[STRUCTURE].append((("", None), "fail"))
                continue
            if single and key not in self._ids:
                self.ignored += 1
                continue
            try:
                period = integer(row.get("period_no"), "期次")
                if period < 1:
                    raise ValueError
            except ValueError:
                self._add(
                    (key, "—"),
                    "无效定位",
                    "期次",
                    "正整数",
                    _brief(row.get("period_no")),
                    f"实际计划第 {n} 条",
                )
                self.checks[STRUCTURE].append(((key, None), "fail"))
                continue
            groups[key, period].append(row)
        self.actual_count = len(actual) - self.ignored
        # 整期无法唯一对齐时只报一条结构差异，字段状态记为跳过。
        for key in sorted(self.expected.keys() | groups.keys()):
            r, records = self.expected.get(key), groups.get(key, [])
            issue = None
            if len(records) > 1:
                issue = ("重复期", "唯一记录", f"{len(records)} 条", "先核对重复记录，不猜测对应行")
            elif not r:
                issue = ("多期" if key[0] in self._ids else "无对应借据", "无", "有", "核对借据号和总期数")
            elif not records:
                issue = ("缺期", "有", "无", "实际计划中没有这一期")
            self.checks[STRUCTURE].append((key, "fail" if issue else "pass"))
            if issue:
                self._add(key, issue[0], STRUCTURE, *issue[1:])
                if r:
                    for label in COLUMNS.values():
                        self.checks[label].append((key, "skip"))
                continue
            self.matched += 1
            values = [r.due.isoformat(), r.principal, r.interest, r.total, r.remaining]
            observed = []
            for (field, label), expected in zip(COLUMNS.items(), values):
                raw = records[0][field]
                status = "pass"
                try:
                    value = iso_date(raw).isoformat() if field == "due_date" else integer(raw, label)
                except ValueError:
                    status = "fail"
                    self._add(
                        key,
                        "格式异常",
                        label,
                        expected,
                        _brief(raw),
                        "须为有效 YYYY-MM-DD" if field == "due_date" else "须为非负整数分，不按零处理",
                    )
                else:
                    observed.append(value)
                    if field == "due_date":
                        if value != expected:
                            status = "fail"
                            self._add(
                                key, "日期差异", label, expected, value, "按约定还款日比较，不适用金额容差"
                            )
                    else:
                        delta = value - expected
                        if abs(delta) > self.tolerance:
                            status = "fail"
                            note = {
                                "principal_amt": "核对本金分摊和尾差方式",
                                "interest_amt": "核对期初余额、天数及计息口径",
                                "total_amt": "核对定期供算法和当期本息",
                                "remaining_amt": "核对累计还本金额",
                            }[field]
                            self._add(key, "金额差异", label, expected, value, note, delta)
                        elif delta:
                            self.within += 1
                self.checks[label].append((key, status))
            if len(observed) == len(values):
                self.observed[key] = tuple(observed)

    @cached_property
    def findings(self):
        return diagnosis.diagnose(self) if self.diffs else []

    def summary(self):
        return {
            "loans": len(self.contracts),
            "periods": len(self.expected),
            "compared": self.compared,
            "actual": self.actual_count,
            "matched": self.matched,
            "ignored": self.ignored,
            "tolerance": self.tolerance,
            "within": self.within,
            "policies": dict(self.policies),
            "counts": dict(self.counts),
            "differences": len(self.diffs),
        }

    def preview(self, body):
        page = body.get("page", 0)
        kind = body.get("kind", "")
        if (
            type(page) is not int
            or page < 0
            or not isinstance(kind, str)
            or (kind and kind not in self.counts)
        ):
            raise ValueError("无效的差异分类或页码")
        selected = body.get("loan_index")
        if selected is not None and (type(selected) is not int or selected not in self.diff_indices):
            raise ValueError("请选择有差异的借据")
        items = [
            d
            for d, idx in zip(self.diffs, self.diff_indices)
            if (not kind or d.kind == kind) and (selected is None or idx == selected)
        ]
        return dict(
            **self.summary(),
            analysis=diagnosis.preview(self.findings, body.get("analysis_page", 0)),
            sources=self.sources,
            units=self.units,
            page=page,
            limit=PAGE_SIZE,
            total=len(items),
            rows=[vars(item) for item in items[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]],
        )

    def xlsx(self):
        summary = [
            ["用途", "试算结果仅表示与指定口径的差异，请结合合同和系统配置复核。"],
            ["比对状态", "已逐字段对比" if self.compared else "仅生成预期计划，未导入实际计划"],
            ["金额与利率", "整数分，年利率用基点。100 基点为 1%。"],
            ["计息方式", "按月为年利率除以 12。按日为年利率乘实际天数，再除以固定 360 或 365。"],
            ["日期约定", "放款次月首还，含起日不含止日，短月取月末，次月恢复原约定日。不顺延节假日。"],
            [
                "期供算法",
                "折现按各期实际天数求年金现值。月公式按年利率除以 12 定期供。按日时两者均按日算利息。",
            ],
            ["舍入时点", "每期利息、定期供或定额本金分别舍入到分，余额按已入账本金递推。"],
            [
                "尾差处理",
                "末期结清保持前期定额。逐期重算按剩余本金和剩余期限重新定额。两者最后一期均结清。",
            ],
            ["本次口径", "每笔参数、还款方式与适用的期供算法见「借据」表。"],
            *[[f"选用口径 · {count} 笔", label] for label, count in self.policies.items()],
            ["适用范围", "固定利率、每月一期，不包含提前还款、罚息和节假日调整。"],
            ["金额容差（分）", self.tolerance],
            [
                "比较方式",
                "仅报告绝对差额大于容差的金额，差额为实际减预期。日期、缺期、重复、格式异常不适用容差。",
            ],
            ["借据号", "已用本次序号替换" if self.hide else "原始借据号"],
            ["借据数", len(self.contracts)],
            ["预期期数", len(self.expected)],
            ["对齐期数", self.matched],
            ["单笔模式排除其他借据行数", self.ignored],
            ["容差内非零金额项", self.within],
            ["差异条数", len(self.diffs) if self.compared else "未比较"],
            *[[k, v] for k, v in self.counts.items()],
        ]
        terms = (
            [
                self._id(loan.loan_id),
                loan.amount,
                loan.rate,
                loan.term,
                loan.method,
                loan.start.isoformat(),
                loan.due_day or loan.start.day,
                BASIS[p.basis],
                _algorithm(loan, p),
                ROUNDING[p.rounding],
                TAIL[p.tail],
            ]
            for loan, p in self.contracts
        )
        plan = (
            [
                self._id(k),
                r.number,
                r.due.isoformat(),
                r.principal,
                r.interest,
                r.total,
                r.remaining,
                r.days,
                r.opening,
            ]
            for (k, _), r in self.expected.items()
        )
        changes = (
            [d.loan_id, d.period, d.kind, d.field, d.expected, d.actual, d.delta, d.note] for d in self.diffs
        )
        if self.units:
            summary.append(
                ["文件输入单位", "，".join(self.units.values()) + "。报告金额均为整数分，利率均为基点。"]
            )
        if self.sources:
            summary.append(["表内优先字段", "、".join(self.sources.values())])
        if self.compared:
            summary.append(
                [
                    "原因分析",
                    "只列有差异的借据。候选须整笔吻合，优先非零差额最少、改动最少的口径。仅供复核，不改变原结果。",
                ]
            )
        sheets = [
            ("试算口径", ["项目", "口径或结果"], summary),
            (
                "借据",
                [
                    "借据号",
                    "放款本金（分）",
                    "年利率（基点）",
                    "总期数",
                    "还款方式",
                    "放款日",
                    "约定还款日",
                    "计息口径",
                    "按日等额本息算法",
                    "舍入方式",
                    "尾差处理",
                ],
                terms,
            ),
            (
                "预期计划",
                [
                    "借据号",
                    "期次",
                    "还款日",
                    "本期本金（分）",
                    "利息（分）",
                    "期供（分）",
                    "剩余本金（分）",
                    "期间天数",
                    "期初本金（分）",
                ],
                plan,
            ),
            (
                "差异明细",
                [
                    "借据号",
                    "期次",
                    "差异类型",
                    "字段",
                    "预期值（金额为分）",
                    "实际值（金额为分）",
                    "实际减预期（分）",
                    "复核提示",
                ],
                changes,
            ),
        ]
        if self.compared:
            sheets.append(
                (
                    "原因分析",
                    [
                        "借据号",
                        "匹配状态",
                        "可能原因",
                        "合同期数",
                        "原差异项",
                        "复核证据",
                        "候选调整（仅供复核）",
                        "候选非零金额项",
                        "核对建议",
                    ],
                    diagnosis.excel_rows(self.findings),
                )
            )
        return _book(sheets)


def run_trial(body, path=None, tables=None):
    contracts, actual, sources, units = read_inputs(body, path, tables)
    result = Trial(
        contracts,
        actual,
        body.get("tolerance", 0),
        single=body.get("mode", "single") == "single",
        hide=body.get("hide", False),
    )
    result.sources, result.units = sources, units
    return result

"""按整笔借据验证备选口径。只读已对齐的实际值，不改正式试算或历史。"""

from __future__ import annotations

from calendar import monthrange
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
from itertools import product

from .loan import ANNUITY, BASIS, ROUNDING, TAIL, Policy, schedule

STATUS = {
    "exact": "逐项吻合",
    "tolerant": "容差内吻合",
    "ambiguous": "多种可能",
    "review": "需人工复核",
    "blocked": "先核对数据",
}
PAGE = 5


@dataclass(frozen=True)
class Finding:
    index: int
    loan_id: str
    status: str
    title: str
    periods: int
    differences: int
    evidence: str
    suggestion: str
    alternatives: tuple = ()
    remaining: int | None = None  # 候选下仍非零的金额字段数，含容差以内


def policies(method):
    """等额本金 18 种、等额本息 30 种。无关的期供算法不重复枚举。"""
    for basis, rounding, tail in product(BASIS, ROUNDING, TAIL):
        algorithms = ANNUITY if basis != "monthly" and method == "等额本息" else ("monthly",)
        for algorithm in algorithms:
            yield Policy(basis, algorithm, rounding, tail)


def _possible_days(expected, actual):
    # 仅调整固定还款日，不移动周期。短月的最后一天可能来自多个约定日。
    possible = set(range(1, 32))
    for row, values in zip(expected, actual):
        d = date.fromisoformat(values[0])
        if (d.year, d.month) != (row.due.year, row.due.month):
            return []
        last = monthrange(d.year, d.month)[1]
        possible.intersection_update(range(d.day, 32) if d.day == last else [d.day])
        if not possible:
            return []
    return sorted(possible)


def _changes(loan, policy, day, other):
    old_day = loan.due_day or loan.start.day
    changes = []
    if old_day != day:
        changes.append(("还款日", f"每月 {old_day} 日 → {day} 日"))
    if policy.basis != other.basis:
        changes.append(("计息口径", f"{BASIS[policy.basis]} → {BASIS[other.basis]}"))
    if loan.method == "等额本息" and other.basis != "monthly":
        if policy.basis == "monthly":
            # 切换为按日时需要同时交代日计息下的期供算法。
            changes[-1] = ("计息口径", changes[-1][1] + "，" + ANNUITY[other.annuity])
        elif policy.annuity != other.annuity:
            changes.append(("期供算法", f"{ANNUITY[policy.annuity]} → {ANNUITY[other.annuity]}"))
    for attr, title, labels in (("rounding", "舍入", ROUNDING), ("tail", "尾差", TAIL)):
        old, new = getattr(policy, attr), getattr(other, attr)
        if new != old:
            changes.append((title, f"{labels[old]} → {labels[new]}"))
    return changes


def _residual(rows, actual, tolerance):
    count = 0
    for r, values in zip(rows, actual):
        if r.due.isoformat() != values[0]:
            return None
        for forecast, value in zip((r.principal, r.interest, r.total, r.remaining), values[1:]):
            if abs(forecast - value) > tolerance:
                return None
            count += forecast != value
    return count


def _evidence(expected, actual, tolerance):
    fields = ("本期本金", "利息", "期供", "剩余本金")
    for r, values in zip(expected, actual):
        if r.due.isoformat() != values[0]:
            return f"第 {r.number} 期还款日，预期 {r.due.isoformat()}，实际 {values[0]}"
        for field, forecast, value in zip(
            fields, (r.principal, r.interest, r.total, r.remaining), values[1:]
        ):
            if abs(forecast - value) > tolerance:
                return f"第 {r.number} 期{field}，预期 {forecast} 分，实际 {value} 分，相差 {value - forecast:+d} 分"
    return ""


def _review_tip(expected, actual):
    shifts = [a[1] - r.principal for r, a in zip(expected, actual)]
    if any(shifts) and sum(shifts) == 0 and shifts[-1]:
        return f"本金合计一致，末期本金相差 {shifts[-1]:+d} 分。请核对本金分摊和末期调差。"
    if any(a[3] != a[1] + a[2] for a in actual):
        return "实际期供与本息之和不一致。请先复核本息拆分和额外费用。"
    return "请核对放款日、利率、合同约定和实际计划，检查是否有提前还款或不规则期次。"


def _analyze(loan, policy, expected, actual, tolerance):
    evidence = _evidence(expected, actual, tolerance)
    # 如果实际期供与本息之和的差已经超过三个字段的容差总和，
    # 任何符合本息加总恒等式的备选计划都不可能整笔匹配。
    for period, (_, principal, interest, total, _) in enumerate(actual, 1):
        gap = total - principal - interest
        if abs(gap) > 3 * tolerance:
            return dict(
                status="review",
                title="期供与本息之和不一致",
                evidence=f"第 {period} 期实际期供 {total} 分，本息合计 {principal + interest} 分，相差 {gap:+d} 分",
                suggestion="请先核对本息拆分、额外费用或字段映射。",
            )
    day = loan.due_day or loan.start.day
    if any(r.due.isoformat() != a[0] for r, a in zip(expected, actual)):
        candidates = _possible_days(expected, actual)
        if len(candidates) != 1:
            if candidates:
                return dict(
                    status="review",
                    title="短月无法确定约定日",
                    evidence=evidence,
                    suggestion=f"每月 {candidates[0]} 至 31 日均可得到这些日期。请核对合同还款日。",
                )
            return dict(
                status="review",
                title="日期不符合固定还款日",
                evidence=evidence,
                suggestion="请核对放款日、还款周期、节假日顺延和不规则首期。",
            )
        day = candidates[0]

    candidate_loan = replace(loan, due_day=day)
    matches = []
    # 先试改变项少的口径。有精确匹配后不再枚举更复杂的解释。
    options = []
    for p in policies(loan.method):
        changes = _changes(loan, policy, day, p)
        if changes:
            options.append((len(changes), changes, p))
    options.sort(key=lambda option: option[0])
    best = None
    for cost, changes, p in options:
        if best is not None and best[0] == 0 and cost > best[1]:
            break
        try:
            candidate = schedule(candidate_loan, p)
        except ValueError:
            # 例如某个备选口径提前耗尽本金，不影响原始试算。
            continue
        residual = _residual(candidate, actual, tolerance)
        if residual is None:
            continue
        rank = (residual, cost)
        if best is None or rank < best:
            best, matches = rank, []
        if rank == best:
            matches.append(changes)
    if not matches:
        return dict(
            status="review",
            title="未找到整笔吻合的口径",
            evidence=evidence,
            suggestion=_review_tip(expected, actual),
        )

    residual, _ = best
    labels = tuple(" · ".join(v for _, v in changes) for changes in matches)
    if len(matches) > 1:
        status, title = "ambiguous", f"{len(matches)} 种口径并列"
        tip = "多个候选同样符合数据，无法唯一判断。请核对合同及系统参数。"
    else:
        status = "tolerant" if residual else "exact"
        title = "、".join(k for k, _ in matches[0]) + "可能不同"
        tip = "请核对合同与系统配置。候选结果不会改动原始差异。"
    return dict(
        status=status, title=title, evidence=evidence, suggestion=tip, alternatives=labels, remaining=residual
    )


def diagnose(trial):
    """仅处理有差异的借据。无法定位的行不接入任何其他借据的计算。"""
    result = []
    for index, (loan, policy) in enumerate(trial.contracts, 1):
        key = loan.loan_id
        kinds = trial.issue_counts.get(key)
        if not kinds:
            continue
        count = sum(kinds.values())
        bad = [f"{k} {n} 项" for k, n in kinds.items() if k not in ("金额差异", "日期差异")]
        if bad:
            info = dict(
                status="blocked",
                title="记录不完整或格式异常",
                evidence="、".join(bad),
                suggestion="先补齐期次、去重并修正格式，再按整笔计划复核。",
            )
        else:
            keys = [(key, i) for i in range(1, loan.term + 1)]
            info = _analyze(
                loan,
                policy,
                [trial.expected[k] for k in keys],
                [trial.observed[k] for k in keys],
                trial.tolerance,
            )
        result.append(Finding(index, trial._id(key), periods=loan.term, differences=count, **info))
    if None in trial.issue_counts:
        kinds = trial.issue_counts[None]
        result.append(
            Finding(
                0,
                "未关联记录",
                "blocked",
                "无有效借据可关联",
                0,
                sum(kinds.values()),
                "、".join(f"{k} {n} 项" for k, n in kinds.items()),
                "请核对借据号、前导零及借据表完整性。",
            )
        )
    return sorted(result, key=lambda f: list(STATUS).index(f.status))


def preview(findings, page):
    if type(page) is not int or page < 0:
        raise ValueError("原因分析页码无效")
    return dict(
        page=page,
        limit=PAGE,
        total=len(findings),
        counts=dict(Counter(f.status for f in findings)),
        items=[dict(**vars(f), label=STATUS[f.status]) for f in findings[page * PAGE : (page + 1) * PAGE]],
    )


def excel_rows(findings):
    for f in findings:
        yield [
            f.loan_id,
            STATUS[f.status],
            f.title,
            f.periods,
            f.differences,
            f.evidence,
            " / ".join(f.alternatives) or "无",
            f.remaining,
            f.suggestion,
        ]

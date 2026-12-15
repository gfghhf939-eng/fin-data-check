"""离线 HTML 报告和控制台摘要。所有来自配置与数据库的文本均做 HTML 转义。"""
from __future__ import annotations

from datetime import datetime
from html import escape
from importlib.resources import files

from . import __version__
from .engine import CheckReport, RuleResult
from .rules import RULE_DESCRIPTIONS

_LABELS = {"pass": "通过", "fail": "失败", "warn": "警告", "error": "执行错误", "skipped": "无法复核"}


def _issue_count(result: RuleResult) -> str:
    if result.error:
        return "未完成"
    if not result.bad_count:
        return "0"
    return f"{result.bad_count:,} {result.unit}"


def _cell(value) -> str:
    if value is None:
        return '<em>NULL</em>'
    if value == "":
        return '<em>空字符串</em>'
    return escape(str(value))


def _samples(result: RuleResult, skipped=False) -> str:
    rows = result.skipped_rows if skipped else result.sample_rows
    if not rows:
        return ""
    cols = result.columns or list(rows[0])
    head = "".join(f'<th scope="col">{escape(c)}</th>' for c in cols)
    body = "".join(
        "<tr>" + "".join(f"<td>{_cell(row.get(c))}</td>" for c in cols) + "</tr>"
        for row in rows
    )
    label, count = ("无法复核样本", result.skipped_count) if skipped else ("问题样本", result.bad_count)
    caption = f"{label} · 展示 {len(rows):,} / {count:,}"
    return (f'<div class="scroll"><table><caption>{caption}</caption>'
            f'<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')


def _rule_html(result: RuleResult, expanded: bool = False) -> str:
    rule = result.rule
    status = result.status
    target = rule.table
    if rule.column:
        target += "." + rule.column.rsplit(".", 1)[-1]
    elif rule.type == "cross_table_sum":
        target += " → " + str(rule.params.get("ref_table", ""))
    desc = rule.description or RULE_DESCRIPTIONS.get(rule.type, "")
    parts = [
        f'<details class="rule {status}" data-status="{status}" data-skips="{result.skipped_count}"'
        f'{" open" if expanded else ""}>',
        '<summary class="row">',
        f'<span class="badge">{_LABELS[status]}</span>',
        f'<strong>{escape(rule.name)}<small>{escape(result.coverage)}</small></strong>',
        f'<code class="target">{escape(target or rule.type)}</code>',
        f'<span class="amount">{escape(_issue_count(result))}</span>',
        f'<span class="duration">{result.duration_ms:.1f} ms</span></summary>',
        '<div class="detail">',
        f'<div class="desc"><code>{escape(rule.type)}</code> {escape(desc)}</div>',
    ]
    if result.error:
        parts.append(f'<p class="err">{escape(result.error)}</p>')
    if result.note:
        parts.append(f'<p>{escape(result.note)}</p>')
    for label, text in (("异常原因", result.reason), ("无法复核", result.skip_reason), ("修复建议", result.suggestion)):
        if text:
            parts.append(f"<p><b>{label}</b>　{escape(text)}</p>")
    parts.extend((_samples(result), _samples(result, skipped=True)))
    if result.sql:
        parts.append(
            '<details class="sql"><summary>查看校验 SQL</summary>'
            f'<pre>{escape(result.sql)}</pre></details>'
        )
    parts.append("</div></details>")
    return "\n".join(parts)


def render_html(report: CheckReport) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rate = report.passed * 100 / report.total if report.total else 0
    counts = {"pass": report.passed, "fail": report.error_failed,
              "warn": report.warn_failed, "error": report.execution_errors, "skipped": report.skipped}
    metrics = "".join(
        f'<div class="stat {status}"><dt>{_LABELS[status]}</dt><dd>{count:,}</dd></div>'
        for status, count in counts.items()
    )
    filters = "".join(
        f'<button type="button" data-filter="{status}" aria-pressed="false">{label}</button>'
        for status, label in _LABELS.items()
    )
    partial = sum(r.skipped_count > 0 for r in report.results)
    if partial:
        filters += f'<button type="button" data-filter="partial" aria-pressed="false">含跳过 {partial}</button>'
    first = next((r for r in report.results if not r.passed), None)
    rules = "\n".join(_rule_html(r, expanded=r is first) for r in report.results)
    mask_note = ""
    if report.mask_columns:
        mask_note = "样本脱敏字段 · " + escape(", ".join(report.mask_columns))
    assets = files("fin_data_check")
    css = assets.joinpath("report.css").read_text(encoding="utf-8")
    script = assets.joinpath("report.js").read_text(encoding="utf-8")
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(report.title)}</title>
<style>{css}</style>
</head>
<body>
<header><div class="wrap bar">
  <span class="brand"><svg viewBox="0 0 32 32" aria-hidden="true">
    <rect width="32" height="32" rx="8" fill="currentColor"/>
    <path d="M7 19v5m6-9v9m6-5v5M7 11l6-4 6 5 6-7" fill="none" stroke="white"
          stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>fin-data-check</span>
  <button type="button" class="js" id="print">打印报告</button>
</div></header>
<main class="wrap">
  <h1>{escape(report.title)}</h1>
  <div class="meta"><span>{escape(report.database_desc)}</span><time>{now}</time></div>
  <section class="panel overview" aria-label="校验概览">
    <div class="rate" style="--rate:{rate:.2f}%"><strong>{rate:.0f}%</strong>通过率</div>
    <dl><div class="stat total"><dt>规则总数</dt><dd>{report.total:,}</dd></div>{metrics}</dl>
  </section>
  <div class="section-title"><h2>规则明细</h2><span>{mask_note}</span></div>
  <section class="panel" aria-label="规则明细">
    <div class="tools js">
      <div class="filters" role="group" aria-label="按状态筛选">
        <button type="button" data-filter="all" aria-pressed="true">全部</button>{filters}
      </div>
      <label class="search"><svg viewBox="0 0 20 20" aria-hidden="true">
        <circle cx="8" cy="8" r="5.5"/><path d="M12 12l6 6"/></svg>
        <input type="search" id="search" aria-label="搜索规则、类型或表名" placeholder="搜索规则或表名">
      </label>
      <button type="button" id="toggle">全部展开</button>
    </div>
    <div class="row headings" aria-hidden="true"><span>状态</span><span>校验规则</span>
      <span>校验对象</span><span>问题数</span><span>耗时</span></div>
    {rules}
    <p id="empty" hidden>没有符合条件的规则，请调整筛选或搜索内容。</p>
    <div class="end"><span id="shown" aria-live="polite">共 {report.total} 条规则</span>
      <span>样本仅供定位，以源数据为准</span></div>
  </section>
</main>
<footer>fin-data-check · v{escape(__version__)}</footer>
<script>{script}</script>
</body>
</html>
"""


def print_summary(report: CheckReport) -> None:
    print(f"\n{report.title}")
    print(f"数据库：{report.database_desc}")
    print("-" * 60)
    for result in report.results:
        extra = ""
        if result.error:
            extra = f"（{result.error}）"
        elif result.bad_count:
            extra = f"（不合规 {_issue_count(result)}）"
        print(f"[{_LABELS[result.status]}] {result.rule.name}{extra}　{result.coverage}")
        if result.suggestion:
            print(f"  {result.reason} {result.skip_reason} 修复建议　{result.suggestion}")
    print("-" * 60)
    print(f"共 {report.total} 条规则：通过 {report.passed}，失败 {report.error_failed}，"
          f"警告 {report.warn_failed}，执行错误 {report.execution_errors}，无法复核 {report.skipped}")

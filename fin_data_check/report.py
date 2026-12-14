"""HTML 报告生成：标准库拼装，无重型框架依赖。"""
from __future__ import annotations

import html
from datetime import datetime

from .engine import CheckReport, RuleResult
from .rules import RULE_DESCRIPTIONS

_CSS = """
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
 margin:0;background:#f5f6f8;color:#1f2328}
.wrap{max-width:1080px;margin:0 auto;padding:32px 20px 64px}
h1{font-size:26px;margin:0 0 6px}
.meta{color:#6a737d;font-size:14px;margin-bottom:24px}
.cards{display:flex;gap:16px;flex-wrap:wrap;margin-bottom:28px}
.card{flex:1;min-width:150px;background:#fff;border-radius:12px;padding:18px 20px;
 box-shadow:0 1px 3px rgba(0,0,0,.06)}
.card .num{font-size:32px;font-weight:700}
.card .label{color:#6a737d;font-size:14px;margin-top:2px}
.card.ok .num{color:#1a7f37}.card.bad .num{color:#cf222e}
.rule{background:#fff;border-radius:12px;padding:18px 20px;margin-bottom:16px;
 box-shadow:0 1px 3px rgba(0,0,0,.06);border-left:5px solid #1a7f37}
.rule.fail{border-left-color:#cf222e}
.rule.warn{border-left-color:#bf8700}
.rule h2{font-size:17px;margin:0 0 4px;display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.badge{font-size:12px;padding:2px 10px;border-radius:999px;color:#fff;background:#1a7f37}
.badge.fail{background:#cf222e}.badge.warn{background:#bf8700}
.tag{font-size:12px;color:#57606a;background:#eef1f4;padding:2px 8px;border-radius:6px}
.desc{color:#57606a;font-size:14px;margin:4px 0 10px}
table{border-collapse:collapse;width:100%;font-size:13px;margin-top:10px}
th,td{border:1px solid #e1e4e8;padding:6px 10px;text-align:left;word-break:break-all}
th{background:#f6f8fa}
details{margin-top:10px}summary{cursor:pointer;color:#0969da;font-size:13px}
pre{background:#f6f8fa;border-radius:8px;padding:12px;overflow-x:auto;font-size:12.5px}
.err{color:#cf222e;font-size:14px}
.foot{color:#8b949e;font-size:12px;text-align:center;margin-top:36px}
"""


def _esc(value) -> str:
    if value is None:
        return '<span style="color:#8b949e">NULL</span>'
    return html.escape(str(value))


def _rule_html(result: RuleResult) -> str:
    rule = result.rule
    if result.passed:
        cls, badge, badge_text = "", "badge", "✓ 通过"
    elif rule.severity == "warn":
        cls, badge, badge_text = "warn", "badge warn", "⚠ 警告"
    else:
        cls, badge, badge_text = "fail", "badge fail", "✗ 失败"

    target = rule.table + (f".{rule.column}" if rule.column else "")
    desc = rule.description or RULE_DESCRIPTIONS.get(rule.type, "")
    parts = [
        f'<div class="rule {cls}">',
        f'<h2>{html.escape(rule.name)} <span class="{badge}">{badge_text}</span>'
        f'<span class="tag">{html.escape(rule.type)}</span>'
        + (f'<span class="tag">{html.escape(target)}</span>' if target else "")
        + "</h2>",
        f'<p class="desc">{html.escape(desc)}'
        + (f' ｜ 不合规 {result.bad_count} 行' if not result.passed and not result.error else "")
        + (f' ｜ {html.escape(result.note)}' if result.note else "")
        + f' ｜ 耗时 {result.duration_ms:.0f} ms</p>',
    ]
    if result.error:
        parts.append(f'<p class="err">执行出错：{html.escape(result.error)}</p>')
    if result.sample_rows:
        cols = result.columns or list(result.sample_rows[0].keys())
        head = "".join(f"<th>{html.escape(str(c))}</th>" for c in cols)
        body = "".join(
            "<tr>" + "".join(f"<td>{_esc(row.get(c))}</td>" for c in cols) + "</tr>"
            for row in result.sample_rows
        )
        more = ""
        if result.bad_count > len(result.sample_rows):
            more = f'<p class="desc">仅展示前 {len(result.sample_rows)} 行，共 {result.bad_count} 行不合规。</p>'
        parts.append(f"<table><tr>{head}</tr>{body}</table>{more}")
    if result.sql:
        parts.append(
            f"<details><summary>查看校验 SQL</summary>"
            f"<pre>{html.escape(result.sql)}</pre></details>"
        )
    parts.append("</div>")
    return "\n".join(parts)


def render_html(report: CheckReport) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rate = f"{report.passed / report.total * 100:.0f}%" if report.total else "-"
    rules_html = "\n".join(_rule_html(r) for r in report.results)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(report.title)}</title>
<style>{_CSS}</style>
</head>
<body>
<div class="wrap">
<h1>{html.escape(report.title)}</h1>
<p class="meta">校验时间：{now} ｜ 数据库：{html.escape(report.database_desc)}</p>
<div class="cards">
  <div class="card"><div class="num">{report.total}</div><div class="label">规则总数</div></div>
  <div class="card ok"><div class="num">{report.passed}</div><div class="label">通过</div></div>
  <div class="card bad"><div class="num">{report.failed}</div><div class="label">失败</div></div>
  <div class="card"><div class="num">{rate}</div><div class="label">通过率</div></div>
</div>
{rules_html}
<p class="foot">由 fin-data-check 生成 · 报告中的问题行仅为样本，请以源数据为准</p>
</div>
</body>
</html>
"""


def print_summary(report: CheckReport) -> None:
    print(f"\n{report.title}")
    print(f"数据库：{report.database_desc}")
    print("-" * 60)
    for r in report.results:
        if r.passed:
            mark = "✓ 通过"
        elif r.rule.severity == "warn":
            mark = "⚠ 警告"
        else:
            mark = "✗ 失败"
        extra = ""
        if r.error:
            extra = f"（出错：{r.error}）"
        elif not r.passed:
            extra = f"（不合规 {r.bad_count} 行）"
        print(f"{mark}  {r.rule.name}{extra}")
    print("-" * 60)
    print(f"共 {report.total} 条规则：通过 {report.passed}，失败 {report.failed}")

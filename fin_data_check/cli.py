"""命令行入口：fin-data-check run 配置文件.yaml [-o 报告.html]

退出码：0 = 全部通过（warn 失败不影响）；1 = 有 error 级规则失败；2 = 配置/连接错误。
适合接入 CI 或定时任务：校验不通过时任务自动标红。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .engine import load_config, run_checks
from .report import print_summary, render_html
from .rules import RULE_DESCRIPTIONS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fin-data-check",
        description="轻量级中文数据校验工具：YAML 写规则，批量校验，输出 HTML 报告。",
    )
    parser.add_argument("--version", action="version", version=f"fin-data-check {__version__}")
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", help="按配置文件执行校验")
    run.add_argument("config", help="YAML 配置文件路径")
    run.add_argument("-o", "--output", default="report.html", help="HTML 报告输出路径（默认 report.html）")
    run.add_argument("--sample", type=int, default=20, help="每条失败规则最多展示的问题行数（默认 20）")
    run.add_argument("--no-report", action="store_true", help="不生成 HTML 报告，只打印控制台摘要")

    sub.add_parser("rules", help="列出支持的规则类型")

    args = parser.parse_args(argv)

    if args.command == "rules":
        for name, desc in RULE_DESCRIPTIONS.items():
            print(f"{name:<16} {desc}")
        return 0

    if args.command != "run":
        parser.print_help()
        return 2

    try:
        config = load_config(args.config)
        report = run_checks(config, sample_limit=args.sample)
    except Exception as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2

    print_summary(report)
    if not args.no_report:
        out = Path(args.output)
        out.write_text(render_html(report), encoding="utf-8")
        print(f"HTML 报告已生成：{out.resolve()}")
    return 1 if report.error_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

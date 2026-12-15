"""命令行入口：fin-data-check run 配置文件.yaml [-o 报告.html]

退出码：0 = 通过或仅有数据警告；1 = 有 error 级数据问题；2 = 配置、连接、执行或输出错误。
适合接入 CI 或定时任务：校验不通过时任务自动标红。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import __version__
from .engine import load_config, run_checks
from .report import print_summary, render_html
from .rules import RULE_DESCRIPTIONS


def _check_output(output: Path, config_path: Path, database: dict) -> None:
    """拒绝覆盖输入文件，包括通过符号链接或硬链接指向同一文件的路径。"""
    sources = [config_path]
    if str(database.get("type") or "sqlite").lower() == "sqlite" and database.get("path"):
        db = Path(database["path"]).resolve()
        # SQLite 的事务日志和共享内存文件也属于数据库。
        sources.extend(Path(f"{db}{suffix}") for suffix in ("", "-wal", "-shm", "-journal"))
    if output.is_dir():
        raise ValueError(f"报告输出路径是目录，请指定文件名：{output}")
    target = output.resolve()
    for source in sources:
        if target == source.resolve() or (target.exists() and source.exists() and target.samefile(source)):
            raise ValueError(f"报告不能覆盖配置文件或 SQLite 数据库：{source}")


def _write_report(output: Path, content: str) -> None:
    """先写同目录临时文件，成功后再替换旧报告。"""
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False)
    tmp_path = Path(tmp.name)
    try:
        with tmp:
            tmp.write(content)
        tmp_path.replace(output)
    finally:
        tmp_path.unlink(missing_ok=True)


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
    run.add_argument("--sample", type=int, default=20, help="每条失败规则的样本上限（默认 20，0 仅统计）")
    run.add_argument("--no-report", action="store_true", help="不生成 HTML 报告，只打印控制台摘要")

    web = sub.add_parser("web", help="启动本机 SQLite 校验页面")
    web.add_argument("--port", type=int, default=8765, help="本机端口（默认 8765，0 自动分配）")
    web.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")

    sub.add_parser("rules", help="列出支持的规则类型")

    args = parser.parse_args(argv)

    if args.command == "web":
        from .web import serve

        try:
            serve(args.port, open_browser=not args.no_browser)
        except (OSError, ValueError) as e:
            print(f"无法启动本机页面：{e}", file=sys.stderr)
            return 2
        return 0

    if args.command == "rules":
        for name, desc in RULE_DESCRIPTIONS.items():
            print(f"{name:<16} {desc}")
        return 0

    if args.command != "run":
        parser.print_help()
        return 2

    if args.sample < 0:
        print("错误：--sample 必须是非负整数", file=sys.stderr)
        return 2

    out = Path(args.output)
    try:
        config = load_config(args.config)
        if not args.no_report:
            _check_output(out, Path(args.config), config["database"])
        report = run_checks(config, sample_limit=0 if args.no_report else args.sample)
    except Exception as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2

    print_summary(report)
    if not args.no_report:
        try:
            _write_report(out, render_html(report))
        except (OSError, UnicodeError) as e:
            print(f"错误：无法写入 HTML 报告 {out}，{e}", file=sys.stderr)
            return 2
        print(f"HTML 报告已生成：{out.resolve()}")
    if report.execution_errors:
        return 2
    return 1 if report.error_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

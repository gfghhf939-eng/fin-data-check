"""命令行入口：fin-data-check run 配置文件.yaml [-o 报告.html]

退出码：0 = 通过或仅有数据警告；1 = 有 error 级数据问题；2 = 配置、连接、执行或输出错误。
适合接入 CI 或定时任务：校验不通过时任务自动标红。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from . import __version__
from .engine import load_config, run_checks
from .excel import IssueExport
from .imports import import_files, MAX_BYTES, MAX_FILES
from .report import print_summary, render_html
from .rules import RULE_DESCRIPTIONS
from .templates import template_config


def _check_output(output: Path, config_path: Path | None, database: dict) -> None:
    """拒绝覆盖输入文件，包括通过符号链接或硬链接指向同一文件的路径。"""
    sources = [config_path] if config_path else []
    if database.get("type") == "files":
        sources.extend(Path(p) for p in database["paths"])
    if str(database.get("type") or "sqlite").lower() == "sqlite" and database.get("path"):
        db = Path(database["path"]).resolve()
        # SQLite 的事务日志和共享内存文件也属于数据库。
        sources.extend(Path(f"{db}{suffix}") for suffix in ("", "-wal", "-shm", "-journal"))
    if output.is_dir():
        raise ValueError(f"报告输出路径是目录，请指定文件名：{output}")
    target = output.resolve()
    for source in sources:
        if target == source.resolve() or (target.exists() and source.exists() and target.samefile(source)):
            raise ValueError(f"报告不能覆盖配置文件或 SQLite 数据库、输入表格：{source}")


def _write_report(output: Path, content: str | bytes) -> None:
    """先写同目录临时文件，成功后再替换旧报告。"""
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile(mode="wb", dir=output.parent, delete=False)
    tmp_path = Path(tmp.name)
    try:
        with tmp:
            tmp.write(content.encode("utf-8") if isinstance(content, str) else content)
        tmp_path.replace(output)
    finally:
        tmp_path.unlink(missing_ok=True)


def _execute(args, out):
    source = Path(args.config) if args.command == "run" else None
    config = load_config(source) if source else {"database": {"type": "files", "paths": args.files}}
    database = config["database"]
    excel = Path(args.xlsx) if args.xlsx else None
    if database.get("type") == "files":
        names = database.get("paths")
        if not isinstance(names, list) or not 1 <= len(names) <= MAX_FILES or not all(
                isinstance(p, str) and p.strip() for p in names):
            raise ValueError("database.paths 需要 1 至 32 个 Excel 或 CSV 文件路径")
    if not args.no_report:
        _check_output(out, source, database)
    if excel:
        _check_output(excel, source, database)
        if not args.no_report and (excel.resolve() == out.resolve() or
                (excel.exists() and out.exists() and excel.samefile(out))):
            raise ValueError("HTML 和 Excel 输出路径不能相同")
        if excel.suffix.lower() != ".xlsx":
            raise ValueError("请指定 .xlsx 输出路径")
    export = IssueExport() if excel else None
    with TemporaryDirectory() as folder:
        if database.get("type") == "files":
            paths = [Path(p) for p in names]
            if sum(p.stat().st_size for p in paths) > MAX_BYTES:
                raise ValueError("文件合计不能超过 32 MiB")
            db = Path(folder) / "data.db"
            tables = import_files([(p.name, p.read_bytes()) for p in paths], db)
            if not source:
                config = template_config(args.template, tables)
            config["database"] = {"type": "sqlite", "path": str(db)}
        report = run_checks(config, sample_limit=0 if args.no_report else args.sample,
                            capture=export.add if export else None)
        if database.get("type") == "files":
            report.database_desc = "本机文件 · " + "、".join(p.name for p in paths)
    if export and not report.execution_errors:
        _write_report(excel, export.xlsx(report))
        print(f"Excel 清单已生成：{excel.resolve()}")
    return report


def _trial(args):
    from .diagnosis import STATUS
    from .trial import run_trial
    if not 1 <= len(args.files) <= MAX_FILES:
        raise ValueError("请选择 1 至 32 个 Excel 或 CSV 文件")
    paths = [Path(name) for name in args.files]
    if any(p.suffix.lower() not in (".xlsx", ".csv") for p in paths):
        raise ValueError("试算仅使用 Excel 或 CSV 文件")
    if sum(p.stat().st_size for p in paths) > MAX_BYTES:
        raise ValueError("文件合计不能超过 32 MiB")
    if args.xlsx:
        output = Path(args.xlsx)
        _check_output(output, None, dict(type="files", paths=args.files))
        if output.suffix.lower() != ".xlsx":
            raise ValueError("请指定 .xlsx 输出路径")
    settings = {k: getattr(args, k) for k in ("basis", "annuity", "rounding", "tail", "start", "due_day")
                if getattr(args, k) is not None}
    with TemporaryDirectory() as folder:
        db = Path(folder) / "data.db"
        tables = import_files([(p.name, p.read_bytes()) for p in paths], db, allow_percent=True)
        result = run_trial(
            dict(mode="batch", settings=settings, tolerance=args.tolerance, hide=args.hide_id,
                 amount_unit=args.amount_unit, rate_unit=args.rate_unit), db, tables
        )
    print("输入单位：" + "，".join(result.units.values()))
    if result.sources:
        print("采用借据表中的" + "、".join(result.sources.values()) + "。")
        for key in result.sources:
            if key in settings:
                print(f"提示：--{key.replace('_', '-')} {settings[key]} 未生效，表内字段优先。", file=sys.stderr)
    if args.xlsx:
        _write_report(output, result.xlsx())
        print(f"试算报告已生成：{output.resolve()}")
    print(
        f"{len(result.contracts)} 笔借据，已对齐 {result.matched} / {len(result.expected)} 期，"
        f"共 {len(result.diffs)} 处差异。请按合同口径复核。"
    )
    for label, count in result.counts.items():
        print(f"{label} {count}")
    if args.explain and result.diffs:
        print("原因分析 · 仅供核对合同，未修改试算结果")
        for f in result.findings:
            print(f"[{STATUS[f.status]}] {f.loan_id} · {f.title} · {f.differences} 项差异")
            print(f"  {f.evidence}")
            if f.alternatives:
                residual = f"仍有 {f.remaining} 项非零金额差，在容差内" if f.remaining else f"{f.periods} 期逐项吻合"
                print(f"  候选：{' / '.join(f.alternatives)}。{residual}。")
            print(f"  {f.suggestion}")
    return int(bool(result.diffs))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fin-data-check",
        description="独立试算贷款并分析逐期差异，校验 Excel、CSV 和数据库，导出 Excel 与 HTML 报告。",
    )
    parser.add_argument("--version", action="version", version=f"fin-data-check {__version__}")
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", help="按配置文件执行校验")
    run.add_argument("config", help="YAML 配置文件路径")
    check = sub.add_parser("check", help="直接按业务模板校验 XLSX 或 CSV")
    check.add_argument("files", nargs="+", help="一个或多个文件")
    check.add_argument("--template", choices=["repayment", "balance", "customer"], required=True)
    trial = sub.add_parser("trial", help="独立试算并逐期对比 Excel 或 CSV。借据表已映射的口径列优先。")
    trial.add_argument("files", nargs="+", help="借据表与实际还款计划")
    trial.add_argument("--start", help="未提供放款日列时使用，YYYY-MM-DD")
    trial.add_argument("--due-day", type=int, help="每月还款日，默认与放款日同日")
    trial.add_argument("--basis", choices=["monthly", "360", "365"], help="默认按月，表内口径优先")
    trial.add_argument(
        "--annuity", choices=["discount", "monthly"], help="按日等额本息定期供算法，默认折现"
    )
    trial.add_argument(
        "--rounding", choices=["half_up", "half_even", "floor"], help="舍入方式，默认四舍五入"
    )
    trial.add_argument("--tail", choices=["last", "recast"], help="默认末期结清，可选逐期重算")
    trial.add_argument("--amount-unit", choices=["fen", "yuan"], default="fen", help="两表金额单位，默认分")
    trial.add_argument("--rate-unit", choices=["bp", "percent"], default="bp", help="年利率单位，默认基点")
    trial.add_argument("--explain", action="store_true", help="逐笔列出可能原因、证据及核对建议")
    trial.add_argument("--tolerance", type=int, choices=[0, 1], default=0, help="金额容差，单位分")
    trial.add_argument("--hide-id", action="store_true", help="用临时序号替换借据号")
    trial.add_argument("--xlsx", help="导出完整口径、借据、预期计划和差异")
    for command in (run, check):
        command.add_argument(
            "-o", "--output", default="report.html", help="HTML 报告输出路径（默认 report.html）"
        )
        command.add_argument(
            "--sample", type=int, default=20, help="每类 HTML 样本上限（默认 20，0 仅统计）"
        )
        command.add_argument("--no-report", action="store_true", help="不生成 HTML 报告")
        command.add_argument("--xlsx", help="另存完整异常与跳过清单，不受样本数限制")

    web = sub.add_parser("web", help="启动本机 SQLite 校验页面")
    web.add_argument("--port", type=int, default=8765, help="本机端口（默认 8765，0 自动分配）")
    web.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")

    sub.add_parser("rules", help="列出支持的规则类型")

    args = parser.parse_args(argv)

    if args.command == "trial":
        try:
            return _trial(args)
        except (OSError, ValueError) as exc:
            print(f"试算未完成：{exc}",file=sys.stderr)
            return 2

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

    if args.command not in ("run", "check"):
        parser.print_help()
        return 2

    if args.sample < 0:
        print("错误：--sample 必须是非负整数", file=sys.stderr)
        return 2

    out = Path(args.output)
    try:
        report = _execute(args, out)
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

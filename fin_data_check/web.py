"""仅供本机浏览器使用的 SQLite 校验服务。所有数据库都是临时副本。"""
from __future__ import annotations

import base64
import json
import math
import secrets
import sqlite3
import threading
import time
import webbrowser
from collections import OrderedDict
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from .demo import create_demo, demo_config
from .engine import load_yaml, run_checks
from .excel import IssueExport, MIME
from .history import History
from .imports import import_files, MAX_FILES
from .report import render_html
from .rules import Rule
from .templates import catalog, template_config
from .trial import run_trial
from .trial_data import example_files, fields as trial_fields

_MIB = 1024 * 1024
_MAX_DB = 32 * _MIB
_MAX_DATABASES = 5
_ASSETS = {
    "/": ("index.html", "text/html"),
    "/static/style.css": ("style.css", "text/css"),
    "/static/app.js": ("app.js", "text/javascript"),
    "/static/editor.js": ("editor.js", "text/javascript"),
    "/static/history.js": ("history.js", "text/javascript"),
    "/static/history.css": ("history.css", "text/css"),
    "/static/trial.js": ("trial.js", "text/javascript"),
    "/static/trial.css": ("trial.css", "text/css"),
}


class _RequestError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _filename(name: str) -> str:
    if (not isinstance(name, str) or not name.strip() or len(name) > 255 or
            name in (".", "..") or not name.isprintable() or any(c in name for c in "/\\:")):
        raise ValueError("请提供数据库文件名，不要包含路径")
    return name


def _config(raw: dict) -> dict:
    """只传递页面可编辑的字段，永不采用导入配置中的连接信息。"""
    if not isinstance(raw, dict):
        raise ValueError("配置应为包含 rules 的映射")
    rules = raw.get("rules")
    if not isinstance(rules, list) or not 1 <= len(rules) <= 200:
        raise ValueError("请配置 1 至 200 条规则")
    for rule in rules:
        Rule.from_dict(rule)
        for key in ("name", "type", "description", "ref_table", "ref_column",
                    "group_by", "sum_column", "ref_key"):
            if key in rule and not isinstance(rule[key], str):
                raise ValueError(f"规则的 {key} 必须是字符串")
        columns = rule.get("columns", [])
        if not isinstance(columns, list) or not all(isinstance(c, str) for c in columns):
            raise ValueError("规则的 columns 必须是列名列表")
        if "track_by" in rule:
            keys = rule["track_by"]
            if (not isinstance(keys, list) or not keys or
                    any(not isinstance(k, str) or not k.strip() for k in keys) or len(set(keys)) != len(keys)):
                raise ValueError("规则的 track_by 必须是不重复的非空列名列表")
    masks = raw.get("mask_columns", [])
    if not isinstance(masks, list) or any(not isinstance(c, str) or not c.strip() for c in masks):
        raise ValueError("mask_columns 必须是列名列表")
    config = {"title": str(raw.get("title") or "数据校验报告"), "mask_columns": masks, "rules": rules}
    if "mapping" in raw or "template" in raw:
        if not isinstance(raw.get("template"), str) or not isinstance(raw.get("mapping"), dict):
            raise ValueError("请同时提供模板名称与字段映射")
        config.update(template=raw["template"], mapping=raw["mapping"])
    return config


def _check_numbers(value) -> None:
    if isinstance(value, (dict, list)):
        for child in value.values() if isinstance(value, dict) else value:
            _check_numbers(child)
    elif isinstance(value, (int, float)) and abs(value) >= 2**53:
        raise ValueError("配置中的数值超出浏览器安全整数范围，请使用命令行 CLI 运行原 YAML")


def _parse(source: str) -> dict:
    if not isinstance(source, str):
        raise ValueError("请提供 YAML 文本")
    try:
        # 避免递归别名或少量别名在转换为 JSON 时展开为巨量内容。
        if any(isinstance(event, yaml.AliasEvent) for event in yaml.parse(source, Loader=yaml.SafeLoader)):
            raise ValueError("网页导入不支持 YAML 别名，请先展开规则")
        config = _config(load_yaml(source))
        _check_numbers(config)
        return config
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f"（第 {mark.line + 1} 行，第 {mark.column + 1} 列）" if mark else ""
        raise ValueError(f"YAML 格式错误{where}，请检查缩进和引号") from e


def _tables(path: Path) -> tuple[dict, list[str]]:
    tables, warnings = {}, []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema = OFF")
        names = db.execute(
            "SELECT name, type FROM sqlite_master WHERE type IN ('table','view') "
            "AND name NOT GLOB 'sqlite_*' ORDER BY name"
        )
        for name, kind in names:
            try:
                fields = db.execute("SELECT name FROM pragma_table_info(?)", (name,))
                tables[name] = [col for col, in fields]
            except sqlite3.OperationalError:
                if kind != "view":
                    raise
                warnings.append(f"无法读取视图「{name}」的字段，已跳过该视图。")
    return tables, warnings


def _prepare(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA query_only = ON")
    db.execute("PRAGMA trusted_schema = OFF")
    if hasattr(db, "setlimit"):  # Python 3.11+
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 2 * _MIB)
    deadline = time.monotonic() + 30
    db.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)

    def authorize(action, *args):
        # 不允许通过自定义查询枚举临时文件路径、附加其他数据库。
        if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH, sqlite3.SQLITE_PRAGMA):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    db.set_authorizer(authorize)


def _cell(value):
    if isinstance(value, bytes):
        return f"[BLOB · {len(value)} 字节]"
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, int) and abs(value) >= 2**53:
        return str(value)  # 避免浏览器将大整数舍入
    if isinstance(value, str) and len(value) > 4096:
        return value[:4096] + "…（已截断）"
    return value


def _check(body: dict, path: Path, name: str, *, xlsx=False) -> dict | bytes:
    sample = body.get("sample", 20)
    if type(sample) is not int or not 0 <= sample <= 100:
        raise ValueError("每条规则的样本数必须是 0 至 100 的整数")
    config = _config(body.get("config"))
    config["database"] = {"type": "sqlite", "path": str(path)}
    export = IssueExport() if xlsx else None
    report = run_checks(config, sample_limit=0 if export else sample, prepare_connection=_prepare,
                        capture=export.add if export else None)
    if export:
        return export.xlsx(report)
    report.database_desc = (f"本机文件 · {name}" if name.lower().endswith((".xlsx", ".csv"))
                            else f"SQLite: {name}")
    results = []
    for r in report.results:
        if r.error == "OperationalError: interrupted":
            r.error = "已超过网页校验时间限制，请缩小查询范围或使用命令行运行"
        r.sample_rows = [{k: _cell(v) for k, v in row.items()} for row in r.sample_rows]
        r.skipped_rows = [{k: _cell(v) for k, v in row.items()} for row in r.skipped_rows]
        r.note = _cell(r.note)
        results.append({
            "name": r.rule.name, "type": r.rule.type, "table": r.rule.table,
            "status": r.status, "bad_count": r.bad_count, "columns": r.columns,
            "sample_rows": r.sample_rows, "sql": r.sql, "note": r.note,
            "checked_count": r.checked_count, "skipped_count": r.skipped_count,
            "coverage": r.coverage, "skipped_rows": r.skipped_rows, "unit": r.unit,
            "reason": r.reason, "skip_reason": r.skip_reason, "suggestion": r.suggestion,
            "error": r.error, "duration_ms": r.duration_ms,
        })
    return {"html": render_html(report), "results": results}


class _Server(ThreadingHTTPServer):
    def __init__(self, port: int):
        self.lock = threading.Lock()
        self.databases = OrderedDict()
        self.sheet_tables = {}
        self.history = History()
        super().__init__(("127.0.0.1", port), _Handler)

    def server_close(self):
        super().server_close()
        with self.lock:
            while self.databases:
                self._evict()

    def _evict(self):
        token, (directory, _) = self.databases.popitem(last=False)
        self.sheet_tables.pop(token,None)
        directory.cleanup()

    def _load(self, name: str, data: bytes | None = None, *, sheets=None, trial=False) -> dict:
        directory = TemporaryDirectory(prefix="fin-data-check-")
        path = Path(directory.name) / "data.db"
        try:
            if sheets is not None:
                import_files(sheets, path, allow_percent=trial)
            elif data is None:
                create_demo(path)
            else:
                path.write_bytes(data)
            tables, warnings = _tables(path)
        except Exception:
            directory.cleanup()
            raise
        token = secrets.token_urlsafe(24)
        self.databases[token] = (directory, name)
        if sheets is not None:
            self.sheet_tables[token] = tables
        if len(self.databases) > _MAX_DATABASES:
            self._evict()
        return {"id": token, "name": name, "tables": tables, "warnings": warnings}

    def dispatch(self, route: str, body: dict) -> dict | bytes:
        if route == "/api/demo":
            return {**self._load("demo.db"), "config": _config(demo_config())}
        if route in ("/api/trial", "/api/trial/xlsx", "/api/trial/save"):
            token = body.get("id")
            path = tables = None
            if "id" in body:
                if not isinstance(token, str) or token not in self.sheet_tables:
                    raise ValueError("试算仅使用导入的 Excel 或 CSV，请重新选择文件")
                self.databases.move_to_end(token)
                path = Path(self.databases[token][0].name) / "data.db"
                tables = self.sheet_tables[token]
            trial = run_trial(body, path, tables)
            if route.endswith("/xlsx"):
                return trial.xlsx()
            if route.endswith("/save"):
                return self.history.save_trial(body, trial)
            return trial.preview(body)
        if route == "/api/trial/demo":
            db = self._load("3 笔虚构借据", sheets=example_files())
            return {**db, "schema": trial_fields(db["tables"])}
        if route == "/api/trial/fields":
            token = body.get("id")
            if not isinstance(token, str) or token not in self.sheet_tables:
                raise ValueError("表格已过期，请重新选择 Excel 或 CSV")
            self.databases.move_to_end(token)
            return trial_fields(self.sheet_tables[token])
        if route in ("/api/files", "/api/trial/files"):
            inputs = body.get("files")
            if not isinstance(inputs, list) or not 1 <= len(inputs) <= MAX_FILES:
                raise ValueError("请选择 1 至 32 个 Excel 或 CSV 文件")
            sheets = []
            for item in inputs:
                if not isinstance(item, dict) or not isinstance(item.get("data"), str):
                    raise ValueError("文件格式无效")
                sheets.append((_filename(item.get("name")), base64.b64decode(item["data"], validate=True)))
            names = [name for name, _ in sheets]
            db = self._load("、".join(names), sheets=sheets, trial=route == "/api/trial/files")
            if route == "/api/trial/files":
                db["schema"] = trial_fields(db["tables"])
            return {**db, "files": names}
        if route == "/api/database":
            name = _filename(body.get("name"))
            data = body.get("data")
            if not isinstance(data, str):
                raise ValueError("请选择 SQLite 文件")
            try:
                raw = base64.b64decode(data, validate=True)
            except ValueError as e:
                raise ValueError("文件编码无效，请重新选择数据库") from e
            if len(raw) > _MAX_DB:
                raise _RequestError(413, "SQLite 文件不可超过 32 MiB")
            if not raw.startswith(b"SQLite format 3\x00"):
                raise ValueError("请选择有效的 SQLite 3 数据库")
            return self._load(name, raw)
        if route == "/api/history":
            return self.history.list_runs()
        if route == "/api/history/detail":
            return self.history.detail(body.get("id"))
        if route in ("/api/history/compare", "/api/history/xlsx"):
            return self.history.compare(body, excel=route.endswith("/xlsx"))
        if route == "/api/presets":
            return self.history.list_presets()
        if route == "/api/presets/save":
            return self.history.save_preset(body.get("name"), _config(body.get("config")))
        if route == "/api/presets/get":
            return {"config": _config(self.history.preset(body.get("id")))}
        if route in ("/api/history/delete", "/api/presets/delete"):
            return self.history.delete(body.get("id"), preset=route == "/api/presets/delete")
        if route in ("/api/check", "/api/xlsx", "/api/templates", "/api/template", "/api/history/save"):
            token = body.get("id")
            if not isinstance(token, str) or token not in self.databases:
                raise _RequestError(410, "数据库已过期，请重新选择文件或加载演示数据")
            self.databases.move_to_end(token)
            directory, name = self.databases[token]
            path = Path(directory.name) / "data.db"
            if route == "/api/history/save":
                config = _config(body.get("config"))
                config["database"] = {"type": "sqlite", "path": str(path)}
                return self.history.save(body, config, _prepare)
            if route == "/api/templates":
                return {"templates": catalog(_tables(path)[0])}
            if route == "/api/template":
                config = template_config(body.get("template"), _tables(path)[0], body.get("mapping"))
                return {"config": _config(config)}
            return _check(body, path, name, xlsx=route == "/api/xlsx")
        if route == "/api/parse":
            return {"config": _parse(body.get("yaml"))}
        if route == "/api/export":
            config = _config(body.get("config"))
            if "files" in body:
                names = body["files"]
                if not isinstance(names, list) or not 1 <= len(names) <= MAX_FILES:
                    raise ValueError("文件名列表无效")
                db = {"type": "files", "paths": [_filename(n) for n in names]}
            else:
                db = {"type": "sqlite", "path": _filename(body.get("name"))}
            fields = {"title": config.pop("title"), "database": db, **config}
            return {"yaml": yaml.safe_dump(fields, allow_unicode=True, sort_keys=False)}
        raise _RequestError(404, "接口不存在")


class _Handler(BaseHTTPRequestHandler):
    timeout = 15

    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            pass  # 用户在请求完成前关闭页面

    def log_message(self, *args):
        pass  # 不记录本地请求与数据

    def _send(self, status: int, content: bytes, mime: str = "application/json"):
        self.send_response(status)
        self.send_header("Content-Type", mime if mime == MIME else mime + "; charset=utf-8")
        if mime == MIME:
            self.send_header("Content-Disposition", 'attachment; filename="issues.xlsx"')
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(content)

    def send_error(self, code, message=None, explain=None):
        if code == 501:
            code, message = 405, "不支持该请求方法"
        self._send(code, json.dumps({"error": message or "请求无效"}).encode())
        if self.command == "POST" and code in (403, 413, 415):
            # 先返回错误，再丢弃一小段未读正文。Windows 在正文到达前关连接会重置响应。
            # 只读一次，不按被拒绝的 Content-Length 分配内存或等待完整上传。
            self.connection.settimeout(0.1)
            self.rfile.read1(65536)

    def _local(self) -> bool:
        port = self.server.server_port
        suffix = "" if port == 80 else f":{port}"
        host = self.headers.get("Host")
        if host not in ("127.0.0.1" + suffix, "localhost" + suffix) or self.headers.get_all("Host") != [host]:
            self.send_error(403, "仅允许本机访问")
            return False
        if self.command == "POST" and (
            self.headers.get_all("Origin") != ["http://" + host] or self.headers.get_all("X-FDC") != ["1"]
        ):
            self.send_error(403, "请从本机校验页面发起请求")
            return False
        return True

    def do_GET(self):
        if not self._local():
            return
        asset = _ASSETS.get(self.path.partition("?")[0])
        if not asset:
            return self.send_error(404, "文件不存在")
        name, mime = asset
        try:
            content = files("fin_data_check").joinpath("static").joinpath(name).read_bytes()
        except OSError:
            return self.send_error(404, "缺少页面资源，请检查安装文件")
        self._send(200, content, mime)

    def _read(self) -> dict:
        if self.headers.get_content_type() != "application/json":
            raise _RequestError(415, "请提交 JSON 数据")
        lengths = self.headers.get_all("Content-Length", [])
        if "Transfer-Encoding" in self.headers or len(lengths) != 1 or not lengths[0].isdigit():
            raise ValueError("请求长度无效")
        length = int(lengths[0])
        if self.path in ("/api/database", "/api/files", "/api/trial/files"):
            if length > 4 * ((_MAX_DB + 2) // 3) + 8192:
                raise _RequestError(413, "数据文件合计不可超过 32 MiB")
        elif length > _MIB:
            raise _RequestError(413, "配置请求不可超过 1 MiB")
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(body, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return body

    def do_POST(self):
        if not self._local():
            return
        try:
            body = self._read()
            # 其他标签的上传不会在校验期间淘汰当前数据库。
            with self.server.lock:
                result = self.server.dispatch(self.path, body)
            if isinstance(result, bytes):
                return self._send(200, result, MIME)
            data = json.dumps(result, ensure_ascii=False, default=str, allow_nan=False).encode()
            if len(data) > 16 * _MIB:
                raise _RequestError(413, "结果过大，请减少规则或样本数")
        except _RequestError as e:
            return self.send_error(e.status, str(e))
        except (json.JSONDecodeError, UnicodeError, RecursionError, OverflowError):
            return self.send_error(400, "数据格式无效或嵌套过深")
        except ValueError as e:
            return self.send_error(400, str(e))
        except sqlite3.Error:
            return self.send_error(400, "无法读取 SQLite 数据库，请检查文件是否完整、未加密")
        except (OSError, TypeError):
            return self.send_error(400, "无法处理数据，请检查文件和配置")
        self._send(200, data)


def create_server(port: int = 8765) -> _Server:
    if not 0 <= port <= 65535:
        raise ValueError("端口必须在 0 至 65535 之间")
    return _Server(port)


def serve(port: int = 8765, *, open_browser: bool = True) -> None:
    with create_server(port) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"本机校验页面 {url}  （按 Ctrl+C 停止）", flush=True)
        if open_browser:
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass

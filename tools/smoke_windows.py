"""从发布 ZIP 启动真实 EXE。用虚构文件核验 Windows 入口、导出和退出。"""
from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes as wt
from contextlib import closing, contextmanager
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, ProxyHandler, build_opener
from zipfile import ZipFile

from openpyxl import load_workbook


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def windows(binary: Path):
    """只检查本次临时解压路径的进程，避免触碰其他工作台窗口。"""
    user = ctypes.WinDLL("user32")
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel.OpenProcess.restype = wt.HANDLE
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    kernel.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    user.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    result = {}

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def visit(hwnd, _):
        caption = ctypes.create_unicode_buffer(512)
        user.GetWindowTextW(hwnd, caption, len(caption))
        if "fin-data-check" not in caption.value.lower():
            return True
        pid = wt.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if handle:
            try:
                path = ctypes.create_unicode_buffer(32768)
                size = wt.DWORD(len(path))
                if (kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size))
                        and Path(path.value) == binary):
                    result[hwnd] = caption.value
            finally:
                kernel.CloseHandle(handle)
        return True

    user.EnumWindows(visit, 0)
    return result


def _start(binary, scratch):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PYTHON", "VIRTUAL_ENV", "TCL_", "TK_", "_PYI_"))}
    system = Path(os.environ["SYSTEMROOT"])
    env.update(PATH=os.pathsep.join([str(system / "System32"), str(system)]),
               TEMP=str(scratch), TMP=str(scratch), FDC_DATA_DIR=str(scratch / "校验历史"))
    require(not shutil.which("python.exe", path=env["PATH"]), "测试环境中的 PATH 仍包含 Python")
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = subprocess.SW_HIDE
    # 工作目录也与程序目录分开，避免依赖源码树和外部相对路径。
    return subprocess.Popen([str(binary), "--no-browser"], cwd=scratch, env=env, startupinfo=info)


def _close(binary):
    for hwnd in windows(binary):
        ctypes.windll.user32.PostMessageW(wt.HWND(hwnd), 0x0010, 0, 0)  # WM_CLOSE


@contextmanager
def portable(archive):
    with tempfile.TemporaryDirectory(prefix="校验工具 Windows ") as temp:
        base = Path(temp).resolve()
        scratch = base / "临时 数据"
        scratch.mkdir()
        with ZipFile(archive) as z:
            require(z.testzip() is None, "发布包 CRC 校验失败")
            z.extractall(base)
        binary, = base.glob("*/fin-data-check.exe")
        launcher = _start(binary, scratch)
        try:
            deadline = time.monotonic() + 45
            while True:
                titles = windows(binary)
                match = re.search(r"127\.0\.0\.1:(\d+)", " ".join(titles.values()))
                if match:
                    break
                require(launcher.poll() is None and time.monotonic() < deadline,
                        f"工作台未就绪，退出码 {launcher.poll()}，标题 {titles}")
                time.sleep(0.2)
            url = f"http://{match[0]}"
            print("EXE ready", url, binary.name, flush=True)
            second = _start(binary, scratch)
            try:
                require(second.wait(timeout=25) == 0, "二次启动未正常退出")
            except subprocess.TimeoutExpired:
                _close(binary)
                second.wait(timeout=15)
                raise
            require(launcher.poll() is None and titles == windows(binary), "二次启动产生了重复的窗口")
            print("PASS launch from Unicode path, no Python on PATH, single instance", flush=True)
            yield url, binary.parent
        finally:
            _close(binary)
            code = launcher.wait(timeout=30)
        require(code == 0, f"工作台退出码异常 {code}")
        require(not list(scratch.rglob("data.db")), "正常退出后仍有临时数据库")
        print("PASS clean shutdown", flush=True)


def verify(origin, folder):
    http = build_opener(ProxyHandler({}))

    def post(endpoint, body):
        req = Request(f"{origin}/api/{endpoint}", json.dumps(body).encode(),
                      headers={"Origin": origin, "X-FDC": "1", "Content-Type": "application/json"})
        with http.open(req, timeout=12) as response:
            return response.read() if endpoint.endswith("xlsx") else json.load(response)

    with http.open(origin + "/", timeout=10) as page:
        require("数据校验工作台" in page.read().decode(), "缺少应用页面")
    for name in ("app.js", "editor.js", "style.css", "history.js", "history.css","trial.js","trial.css"):
        with http.open(f"{origin}/static/{name}", timeout=10) as response:
            require(response.read(), f"缺少静态资源 {name}")
    demo = post("demo", {})
    result = post("check", {"id": demo["id"], "config": demo["config"]})
    require(len(result["results"]) == 12, "内置演示异常")
    require(not post("history", {})["runs"], "普通校验不得自动保存历史")
    preset = post("presets/save", dict(name="测试模板", config=demo["config"]))
    require(post("presets/get", preset)["config"] == demo["config"], "模板回读异常")
    post("presets/delete", preset)
    runs = [
        post("history/save", dict(id=demo["id"], config=demo["config"], name=n)) for n in ("初检", "复核")
    ]
    pair = dict(before=runs[0]["id"], after=runs[1]["id"])
    counts = post("history/compare", pair)["counts"]
    require(counts["open"] > 0 and not counts["new"] and not counts["fixed"], "历史对比不一致")
    with closing(load_workbook(BytesIO(post("history/xlsx", pair)))) as report:
        require(report.sheetnames == ["整改概览", "规则对比", "整改明细"], "缺少整改工作表")
    for run in runs:
        post("history/delete", {"id": run["id"]})
    print("PASS history, presets and remediation workbook", flush=True)
    example = post("trial/demo", {})
    request = dict(id=example["id"], mode="batch")
    result = post("trial", request)
    require(result["differences"] == 16 and result["matched"] == 8, "试算示例差异不一致")
    require(post("trial", dict(request, tolerance=1))["differences"] == 11, "试算容差异常")
    report = post("trial/xlsx", request)
    with closing(load_workbook(BytesIO(report))) as wb:
        require(wb.sheetnames == ["试算口径", "借据", "预期计划", "差异明细", "原因分析"], "试算报告缺表")
        require(wb["原因分析"].max_row == 4 and "按日365 → 按月" in wb["原因分析"]["G2"].value,
                "试算差异原因分析不完整")
        require(wb["差异明细"].max_row == 17 and wb["预期计划"].max_row == 9, "试算报告明细不完整")
    first = post("trial/save", dict(request, name="贷款初检"))
    fixed = post(
        "trial/files", dict(files=[dict(name="预期.xlsx", data=base64.b64encode(report).decode())])
    )
    next_run = post("trial/save", dict(id=fixed["id"], mode="batch", name="贷款复核"))
    compare = post("history/compare",dict(before=first["id"],after=next_run["id"]))
    require(compare["counts"]["fixed"]==16, "试算复核结果有误")
    for run in (first,next_run):
        post("history/delete",dict(id=run["id"]))
    print("PASS independent schedules, both tolerances, full workbook and 16 verified fixes",flush=True)
    for key, names, expected in (
        ("repayment", ["repayment.xlsx"], (9, 4, 3, 4, 5)),
        ("balance", ["流水.csv", "余额.csv"], (3, 1, 0, 4, 0)),
        ("customer", ["客户资料.csv"], (2, 3, 0, 3, 0)),
    ):
        inputs = [folder / "examples" / n for n in names]
        raw = [p.read_bytes() for p in inputs]
        db = post("files", {"files": [{"name": n, "data": base64.b64encode(data).decode()}
                                       for n, data in zip(names, raw)]})
        token = {"id": db["id"]}
        mapping = next(t["mapping"] for t in post("templates", token)["templates"] if t["key"] == key)
        cfg = post("template", dict(token, template=key, mapping=mapping))["config"]
        request = dict(token, config=cfg, sample=0)
        result = post("check", request)
        states = [r["status"] for r in result["results"]]
        require("<tbody>" not in result["html"] and "error" not in states, "报告样本或规则执行出错")
        with closing(load_workbook(BytesIO(post("xlsx", request)))) as wb:
            require(wb.sheetnames == ["校验概览", "异常清单", "无法复核"], "导出工作表不完整")
            actual = (states.count("pass"), states.count("fail"), states.count("skipped"),
                      wb["异常清单"].max_row-1, wb["无法复核"].max_row-1)
            require(actual == expected, f"{key} 结果有误 {actual}")
            if key == "customer":
                text = str(list(wb["异常清单"].values))
                require("****" in text and "演示乙" not in text and "138000" not in text, "脱敏验证失败")
        require(raw == [p.read_bytes() for p in inputs], "示例原文件被改变")
        print("PASS", key, actual, flush=True)


if __name__ == "__main__":
    zip_path = Path(sys.argv[1]) if sys.argv[1:] else Path(__file__).resolve().parents[1] / "dist/fin-data-check-windows-x64.zip"
    with portable(zip_path) as session:
        verify(*session)

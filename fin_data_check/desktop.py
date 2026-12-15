"""Windows 免安装版。服务仅绑定回环地址，窗口负责浏览器启动和正常退出。"""
from __future__ import annotations

import ctypes
import hashlib
import os
import sys
import threading
import webbrowser
from contextlib import contextmanager
from pathlib import Path

from . import __version__
from .web import create_server


@contextmanager
def running_server():
    with create_server(0) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1},
                                  name="workbench", daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def instance(binary: Path):
    """同一登录会话、同一程序路径只保留一个窗口。进程退出后系统自动释放事件。"""
    from ctypes import wintypes as wt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateEventW
    create.argtypes = [wt.LPVOID, wt.BOOL, wt.BOOL, wt.LPCWSTR]
    create.restype = wt.HANDLE
    kernel.SetEvent.argtypes = [wt.HANDLE]
    kernel.SetEvent.restype = wt.BOOL
    wait = kernel.WaitForSingleObject
    wait.argtypes = [wt.HANDLE, wt.DWORD]
    wait.restype = wt.DWORD
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    key = os.path.normcase(str(binary.resolve())).encode("utf-8")
    name = "Local\\fin-data-check-" + hashlib.sha256(key).hexdigest()
    ctypes.set_last_error(0)
    event = create(None, False, False, name)
    error = ctypes.get_last_error()
    if not event:
        raise ctypes.WinError(error)
    try:
        if error == 183:  # ERROR_ALREADY_EXISTS
            if not kernel.SetEvent(event):
                raise ctypes.WinError(ctypes.get_last_error())
            yield None
        else:
            yield lambda: wait(event, 0) == 0
    finally:
        kernel.CloseHandle(event)


def open_page(url: str) -> bool:
    try:
        return webbrowser.open(url)
    except (OSError, webbrowser.Error):
        return False


def _window(server, activated, auto_open):
    import tkinter as tk

    host, port = server.server_address
    url = f"http://{host}:{port}/"
    root = tk.Tk()
    root.withdraw()
    root.title(f"fin-data-check v{__version__}  ·  {host}:{port}")
    root.resizable(False, False)
    root.protocol("WM_DELETE_WINDOW", root.quit)
    if getattr(sys, "frozen", False):
        try:
            root.iconbitmap(default=sys.executable)
        except tk.TclError:
            pass
    green, ink, muted = "#096952", "#153735", "#506661"
    font = "Microsoft YaHei UI"
    root.configure(bg="white")
    body = tk.Frame(root, bg="white", padx=26, pady=22)
    body.pack(fill="both", expand=True)

    def label(parent, text, size=10, color=ink, bold=False):
        return tk.Label(parent, text=text, bg="white", fg=color, anchor="w", padx=0, pady=0,
                        font=(font, size, "bold" if bold else "normal"))

    title = tk.Frame(body, bg="white")
    title.pack(fill="x")
    label(title, "数据校验工作台", 15, bold=True).pack(side="left")
    label(title, "●  本机运行中", 10, green, True).pack(side="right")
    label(body, "请保留此窗口。关闭窗口会停止服务并清理临时数据。", color=muted).pack(
        anchor="w", pady=(8, 15))
    url_line = tk.Frame(body, bg="#edf7f3", padx=10, pady=8)
    url_line.pack(fill="x")
    address = tk.Entry(url_line, width=28, font=("Consolas", 12), fg=green, bd=0,
                       readonlybackground="#edf7f3", relief="flat")
    address.insert(0, url)
    address.configure(state="readonly")
    address.pack(side="left", fill="x", expand=True)
    notice = label(body, "将上方地址粘贴到浏览器即可打开工作台。", 9, muted)
    notice.pack(anchor="w", pady=(9, 18))

    def copy():
        root.clipboard_clear()
        root.clipboard_append(url)
        notice.config(text="已复制本机地址，请粘贴到浏览器地址栏。", fg=green)

    def browse():
        if open_page(url):
            notice.config(text="已请求打开默认浏览器。没有自动打开时，请复制地址。", fg=muted)
        else:
            notice.config(text="无法自动打开浏览器，请复制上方地址手动访问。", fg="#9a5419")

    def button(parent, text, command, bg, fg, side, pad=10):
        tk.Button(parent, text=text, command=command, bg=bg, fg=fg, activebackground=bg,
                  activeforeground=fg, relief="flat", bd=0, padx=pad, pady=6,
                  cursor="hand2", font=(font, 10, "bold")).pack(side=side)

    button(url_line, "复制地址", copy, "#edf7f3", green, "right", 4)
    bottom = tk.Frame(body, bg="white")
    bottom.pack(fill="x")
    button(bottom, "打开工作台", browse, green, "white", "left", 20)
    button(bottom, "停止并退出", root.quit, "#eff3f4", ink, "right", 16)

    def poll():
        if activated():
            root.deiconify()
            root.lift()
            notice.config(text="工作台已在运行。可回到原网页或点击下方按钮重新打开。", fg=green)
        root.after(300, poll)

    root.update_idletasks()
    x = max(0, (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2)
    y = max(0, (root.winfo_screenheight() - root.winfo_reqheight()) // 3)
    root.geometry(f"+{x}+{y}")
    root.deiconify()
    if auto_open:
        root.after(200, browse)
    root.after(300, poll)
    try:
        root.mainloop()
    finally:
        root.destroy()


def main():
    if sys.platform != "win32":
        raise SystemExit("请使用 python -m fin_data_check web")
    try:
        # 使用系统缩放，避免 Windows 将窗口内文本作为位图放大。
        ctypes.windll.user32.SetProcessDPIAware()
        with instance(Path(sys.executable)) as activated:
            if activated is not None:
                with running_server() as server:
                    _window(server, activated, "--no-browser" not in sys.argv[1:])
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(None, f"工作台运行失败，请检查本机临时目录和可用端口。\n\n{exc}",
                                        "fin-data-check", 0x10)
        return 1
    return 0

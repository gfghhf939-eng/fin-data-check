"""在 Windows x64 的独立构建环境中生成 GUI 单文件及面向使用者的 ZIP。"""
from __future__ import annotations

import hashlib
import platform
import re
import subprocess
import sys
import tempfile
from importlib.metadata import distribution
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
PACKAGE = ROOT / "fin_data_check"
OUTPUT = ROOT / "dist"
NAME = "fin-data-check"
ASSETS = ("demo.yaml", "repayment.yaml", "report.css", "report.js", "static/index.html",
          "static/app.js", "static/editor.js", "static/style.css", "static/history.js", "static/history.css",
          "static/trial.js", "static/trial.css", "trial_loans.csv", "trial_actual.csv")
SAMPLES = ("repayment.xlsx", "客户资料.csv", "流水.csv", "余额.csv")


def version():
    source = (PACKAGE / "__init__.py").read_text(encoding="utf-8")
    number = re.search(r'__version__ = "(\d+\.\d+\.\d+)"', source).group(1)
    if f'version = "{number}"' not in (ROOT / "pyproject.toml").read_text(encoding="utf-8"):
        raise ValueError("项目版本号不一致")
    return number


def _resource(number):
    parts = tuple(map(int, number.split("."))) + (0,)
    return f"""VSVersionInfo(
    ffi=FixedFileInfo(filevers={parts}, prodvers={parts}, mask=0x3f, flags=0,
                      OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
    kids=[StringFileInfo([StringTable('080404B0', [
        StringStruct('FileDescription', '金融数据校验工作台'),
        StringStruct('FileVersion', '{number}'),
        StringStruct('InternalName', '{NAME}'),
        StringStruct('OriginalFilename', '{NAME}.exe'),
        StringStruct('ProductName', '{NAME}'),
        StringStruct('ProductVersion', '{number}')
    ])]), VarFileInfo([VarStruct('Translation', [2052, 1200])])])
"""


def freeze(number):
    if sys.platform != "win32" or sys.maxsize <= 2**32 or platform.machine().lower() not in ("amd64", "x86_64"):
        raise SystemExit("请使用 Windows x64 与 64 位 Python 构建")
    import tkinter  # 确认构建环境安装了 Tcl/Tk
    OUTPUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="fdc-build-") as folder:
        tmp = Path(folder)
        resource = tmp / "version.txt"
        resource.write_text(_resource(number), encoding="utf-8")
        args = [sys.executable, "-m", "PyInstaller", "--onefile", "--windowed",
                "--name", NAME, "--noconfirm", "--noupx", "--log-level", "WARN",
                "--distpath", str(OUTPUT), "--workpath", str(tmp / "build"), "--specpath", str(tmp),
                "--paths", str(ROOT), "--version-file", str(resource), "--icon", str(TOOLS / "fin-data-check.ico"),
                "--exclude-module", "pymysql", "--exclude-module", "numpy", "--exclude-module", "lxml"]
        for relative in ASSETS:
            path = PACKAGE / relative
            args.extend(["--add-data", f"{path}:{path.parent.relative_to(ROOT).as_posix()}"])
        subprocess.run([*args, str(TOOLS / "windows_entry.py")], cwd=ROOT, check=True)
    return OUTPUT / f"{NAME}.exe"


def _licenses():
    base = Path(sys.base_prefix)
    yield "Python.txt", base / "LICENSE.txt"
    yield "Tcl-Tk.txt", next((base / "tcl").glob("tk*/license.terms"))
    for project in ("PyYAML", "defusedxml", "PyInstaller"):
        dist = distribution(project)
        entry = next(f for f in dist.files if f.name.upper() in ("LICENSE", "COPYING.TXT")
                     and ".dist-info" in str(f))
        yield f"{project}.txt", Path(dist.locate_file(entry))
    for filename in ("openpyxl-AUTHORS.rst", "openpyxl-LICENCE.rst", "et_xmlfile-AUTHORS.txt",
                     "et_xmlfile-LICENCE.python", "et_xmlfile-LICENCE.rst"):
        yield filename, TOOLS / "licenses" / filename


def package(binary, number):
    prefix = f"{NAME}-{number}-windows-x64/"
    dest = OUTPUT / f"{NAME}-windows-x64.zip"
    guide = (TOOLS / "windows-quickstart.txt").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(dir=OUTPUT) as folder:
        staging = Path(folder) / dest.name
        with ZipFile(staging, "w", compression=ZIP_DEFLATED) as z:
            z.write(binary, prefix + binary.name)
            z.writestr(prefix + "使用说明.txt", guide.replace("\n", "\r\n").encode("utf-8-sig"))
            z.write(ROOT / "docs" / "quickstart.gif", prefix + "操作演示.gif")
            z.write(ROOT / "LICENSE", prefix + "LICENSE")
            for sample in SAMPLES:
                z.write(ROOT / "examples" / sample, prefix + "examples/" + sample)
            for sample in ("trial_loans.csv", "trial_actual.csv"):
                z.write(PACKAGE / sample, prefix + "examples/" + sample)
            for name, path in _licenses():
                z.write(path, prefix + "licenses/" + name)
        with ZipFile(staging) as z:
            if z.testzip() is not None:
                raise ValueError("压缩包校验失败")
        staging.replace(dest)
    return dest


if __name__ == "__main__":
    number = version()
    binary = freeze(number)
    archive = package(binary, number)
    for path in (binary, archive):
        print(hashlib.sha256(path.read_bytes()).hexdigest(), path.name)

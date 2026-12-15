@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
set "runner="
set "base="
if exist ".venv\Scripts\python.exe" call :probe .venv\Scripts\python.exe
if not defined runner call :probe python
if not defined runner call :probe py -3
if defined runner goto run
if not defined base (
    echo 未找到 Python 3.9 或更高版本。请安装 Python 后重试。
    goto failed
)

echo 缺少或需要更新表格读取、YAML 依赖。可在此项目的 .venv 中安装，不修改系统 Python。
choice /C YN /M "是否创建或复用 .venv 并联网安装 PyYAML、openpyxl 和 defusedxml？"
if not "%errorlevel%"=="1" goto cancel
if not exist ".venv" %base% -X utf8 -m venv .venv || goto failed
set "runner=.venv\Scripts\python.exe"
%runner% -c "import sys; sys.exit(sys.prefix == sys.base_prefix or sys.version_info < (3,9))" >nul 2>&1
if errorlevel 1 (
    echo 此项目的 .venv 不可用。请检查目录和 Python 版本后重试。
    goto failed
)
%runner% -X utf8 -m pip --isolated install --disable-pip-version-check --no-cache-dir "PyYAML>=5.4" "openpyxl>=3.1.5,<4" "defusedxml>=0.7.1" || goto failed

:run
echo 工作台仅在本机运行。使用时请保留此窗口，按 Ctrl+C 停止服务。
set "option="
if /I "%~1"=="--no-browser" set "option=--no-browser"
%runner% -X utf8 -m fin_data_check web --port 0 %option%
if errorlevel 1 goto failed
popd
exit /b 0

:probe
%* -c "import sys; sys.exit(sys.version_info < (3,9))" >nul 2>&1 || exit /b 0
if not defined base set "base=%*"
%* -c "import yaml, openpyxl, defusedxml, sys; sys.exit(tuple(map(int, openpyxl.__version__.split('.')[:3])) < (3,1,5) or tuple(map(int, yaml.__version__.split('.')[:2])) < (5,4))" >nul 2>&1 && set "runner=%*"
exit /b 0

:failed
echo 工作台启动失败，请查看上方提示。
pause
:cancel
popd
exit /b 1

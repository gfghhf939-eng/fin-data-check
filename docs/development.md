# 开发、测试与打包

[← 返回项目首页](../README.md) · [更新记录](../CHANGELOG.md)

## 开发与测试

```bash
python -m pip install -e .
python -m unittest discover -s tests -v
```

[自动测试配置](../.github/workflows/tests.yml) 通过 [checkout](https://github.com/actions/checkout) 和 [setup-python](https://github.com/actions/setup-python) 在 Linux 与 Windows 上安装项目并测试安装后的包。SQLite 测试使用临时数据库。MySQL 测试覆盖 SQL 生成、环境变量和模拟游标，实际部署前请在目标 MySQL 实例验证。

### 构建 Windows x64 免安装版

在 Windows x64 上使用带 Tcl/Tk 的 64 位 Python 3.11 和独立的虚拟环境。以下命令在源码根目录执行。

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r tools/requirements-windows.txt
.\.venv\Scripts\python.exe tools/build_windows.py
.\.venv\Scripts\python.exe tools/smoke_windows.py
```

`dist/fin-data-check-windows-x64.zip` 包含单文件 EXE、六份虚构示例文件、使用说明、演示与许可证。验证脚本会解压 ZIP，在没有 Python 命令的 PATH 中启动桌面版，检查重复启动、三套模板、独立试算、历史复核、导出与关闭清理。发布时保留此 ZIP 文件名，首页按钮会指向最新正式版的同名附件。

### 构建 Python 单文件版

安装项目后执行 `python tools/build_web.py`，生成 `dist/fin-data-check-web.pyz`。运行 `python dist/fin-data-check-web.pyz` 即可启动工作台。单文件版包含 PyYAML、openpyxl、et_xmlfile、defusedxml 的纯 Python 实现和许可证，需要本机 Python 解释器。默认自动选择空闲端口，也可添加 `trial`、`check` 或 `run` 使用命令行。

## 代码签名政策

Windows 发布构建见 [GitHub Actions](../.github/workflows/release-windows.yml)。标签构建只上传工作流产物，维护者仍需检查测试和发布附件。正式发布前请核对来源与文件摘要。当前工作流未配置代码签名，本地构建默认未签名。

## 怎样复核试算引擎

[组合测试](../tests/test_policy_matrix.py) 使用独立的十进制现金流折现公式生成 7 期预期值，包括 2024 年 2 月 29 日和短月之后的还款日恢复。等额本金覆盖 18 组，等额本息覆盖 30 组。每组先核对全部字段，再改变基准口径，验证原因分析能找到完整匹配。

[原因分析测试](../tests/test_diagnosis.py) 还覆盖多解、容差、无法关联的记录、借据号隐藏、跨页筛选、输出完整性和文件单位。所有样本均为虚构数据。欢迎通过 Issue 提供可以复现问题的最小样例，请勿提交业务文件。

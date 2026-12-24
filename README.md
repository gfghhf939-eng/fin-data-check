# fin-data-check · 贷款试算与金融数据校验

[![Python tests](https://github.com/gfghhf939-eng/fin-data-check/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/gfghhf939-eng/fin-data-check/actions/workflows/tests.yml)
[![版本](https://img.shields.io/badge/version-v0.7.0-08765a)](CHANGELOG.md)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-306998)
[![MIT License](https://img.shields.io/badge/license-MIT-08765a)](LICENSE)

导入 Excel 或 CSV，按借据约定独立生成还款计划，逐期比对本金、利息、期供、剩余本金和还款日。**v0.7.0 会尝试不同计算口径，找出哪些设置能解释整笔差异。**

[![下载 Windows x64 免安装版](docs/download-windows.svg)](https://github.com/gfghhf939-eng/fin-data-check/releases/latest/download/fin-data-check-windows-x64.zip)

[直接看示例报告](docs/example-report.md) · [15 秒操作演示](docs/quickstart.gif) · [下载与发布说明](https://github.com/gfghhf939-eng/fin-data-check/releases) · [使用指南](docs/guide.md)

## 16 条规则都通过了，第一期利息为什么还差 6 分？

示例借据 **A02** 的本金为 300 元，年利率 12%，首期 31 天。常规还款模板按月核对利息，实际计划里的 3.00 元能通过校验。借据表约定按日计息，按 365 天折算后，首期利息是 3.06 元。

| 期次 | 期初本金 | 实际利息 | 按日 365 试算 | 实际减试算 |
| --- | ---: | ---: | ---: | ---: |
| 1 | 300 元 | 300 分 | 306 分 | −6 分 |
| 2 | 200 元 | 200 分 | 204 分 | −4 分 |
| 3 | 100 元 | 100 分 | 92 分 | +8 分 |

改用按月计息重算，三期的利息和期供共 6 项差异全部消失。下一步可以直接核对合同和系统的计息设置。**候选口径只用于解释样本，原始结果保持不变。**

![试算工作台按借据列出计息口径、还款日和本金分摊的复核建议](docs/trial.png)

## 在本机试一遍

1. 完整解压 `fin-data-check-windows-x64.zip`，双击 `fin-data-check.exe`，保留启动窗口。Windows 64 位免安装版自带运行环境，无需安装 Python 或 Excel。
2. 打开「贷款试算」→「载入示例」。3 笔虚构借据共 8 期，0 分容差下有 14 项金额差异、2 项日期差异。
3. 在 A02 右侧点「查看 6 项」，逐期核对证据。点击「导出 Excel」获取全批预期计划、原始差异和原因分析。

<details>
<summary>从源码运行或用命令行复现示例</summary>

使用 Python 3.9 或以上版本，在项目根目录执行以下命令。

```bash
python -m pip install .
python -m fin_data_check web
```

也可直接用同一对 CSV 对比常规模板和独立试算。

```bash
python -m fin_data_check check --template repayment fin_data_check/trial_loans.csv fin_data_check/trial_actual.csv --no-report
python -m fin_data_check trial fin_data_check/trial_loans.csv fin_data_check/trial_actual.csv --explain --xlsx reports/trial.xlsx
```

第一条命令通过全部 16 条规则，退出码为 `0`。第二条命令发现示例中预设的 16 项差异，退出码为 `1`。执行未完成时返回 `2`。

</details>

## 选择适合你的检查

| 想核对什么 | 用哪个入口 | 参考 |
| --- | --- | --- |
| 利息、还款日、舍入与尾差 | 贷款试算，支持单笔或两表批量导入 | [试算口径与单位](docs/trial.md) |
| 还款计划是否自洽、流水与余额是否一致、客户字段是否完整 | 导入数据，选择业务模板 | [工作台与整改跟踪](docs/guide.md) |
| SQLite 或 MySQL 数据、定时检查、自定义 SQL | YAML 配置和命令行，MySQL 需安装可选依赖 | [规则与命令](docs/rules.md) |

试算适用于固定利率、次月首还、每月一期的常规计划。提前还款、逾期罚息及节假日顺延需另行核对。工作台在本机运行，导出的报告可能包含金额、日期和标识符，分享前请检查脱敏设置。

[更新记录](CHANGELOG.md) · [开发、测试与构建](docs/development.md) · [反馈问题](https://github.com/gfghhf939-eng/fin-data-check/issues) · [MIT 许可证](LICENSE)

Local loan schedule comparison, discrepancy analysis and financial data checks. Run on Windows or use the Python CLI. Please use synthetic data when reporting issues.

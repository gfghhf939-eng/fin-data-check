# 更新记录

[返回项目首页](README.md) · [下载与历次发布](https://github.com/gfghhf939-eng/fin-data-check/releases)

## v0.7.0 · 试算差异原因分析

- 新增整笔借据的候选口径验证，比较计息、期供算法、舍入、尾差和固定还款日。并列候选同时展示，输入不完整时先提示核对数据。
- 新增按借据查看逐期差异。试算比对工作簿增加「原因分析」表，原四张表保持原顺序。仅生成预期计划时仍为四张表。
- 文件试算支持显式选择元或分、百分数或基点。普通模板的单位要求不变。工作台标明表内列优先，命令行提示被覆盖的参数。
- 命令行新增 `--explain`、`--amount-unit` 和 `--rate-unit`。既有退出码、默认容差和历史复核口径保持不变。
- 新增 [48 组计算组合测试](tests/test_policy_matrix.py)、[原因分析回归测试](tests/test_diagnosis.py)和[可直接阅读的报告](docs/example-report.md)。

## 历史版本

| 版本 | 主要更新 |
| --- | --- |
| [v0.6.0](https://github.com/gfghhf939-eng/fin-data-check/releases/tag/v0.6.0) | 独立生成还款计划并逐期比较 |
| [v0.5.0](https://github.com/gfghhf939-eng/fin-data-check/releases/tag/v0.5.0) | 本机历史、规则模板、整改对比与导出 |
| [v0.4.1](https://github.com/gfghhf939-eng/fin-data-check/releases/tag/v0.4.1) | Windows x64 免安装版 |
| [v0.4.0](https://github.com/gfghhf939-eng/fin-data-check/releases/tag/v0.4.0) | Excel、CSV、业务模板与异常清单 |
| [v0.3.2](https://github.com/gfghhf939-eng/fin-data-check/releases/tag/v0.3.2) | 还款计划校验模板 |
| [v0.3.1](https://github.com/gfghhf939-eng/fin-data-check/releases/tag/v0.3.1) | SQLite 数值与对账修复 |
| [v0.3.0](https://github.com/gfghhf939-eng/fin-data-check/releases/tag/v0.3.0) | 本地数据校验工作台 |
| [v0.2.0](https://github.com/gfghhf939-eng/fin-data-check/releases/tag/v0.2.0) | 可筛选的离线报告和对账改进 |

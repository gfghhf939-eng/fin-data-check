# fin-data-check · 金融数据校验工具

[![Python tests](https://github.com/gfghhf939-eng/fin-data-check/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/gfghhf939-eng/fin-data-check/actions/workflows/tests.yml)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-306998)
[![MIT License](https://img.shields.io/badge/license-MIT-08765a)](LICENSE)

**在本机检查客户资料、账户余额和跨表流水。** 用网页配置 9 类校验规则，或从命令行批量执行 YAML。每次运行都能查看异常数量、问题样本和校验 SQL，结果可导出为单个离线 HTML 文件。

Validate financial data and reconcile transactions with account balances. Configure checks in a local SQLite dashboard or use YAML and the CLI for SQLite and MySQL. Export a standalone HTML report.

![工作台显示演示库的 12 条规则、通过率和各表的异常分布](docs/workbench.png)

## 打开工作台

需要 Python 3.9 或更高版本。**Windows 用户**可下载源码并解压，双击 [start-web.cmd](start-web.cmd)。缺少 PyYAML 时，启动脚本会询问是否在项目的 `.venv` 中安装。也可以在项目根目录执行以下命令。

```bash
python -m pip install .
python -m fin_data_check web
```

浏览器会打开本机页面，自动校验内置的虚构演示库。点击“失败”，搜索“对账”，展开“流水汇总与客户余额对账”，即可看到客户 C003 的流水合计为 2,000，余额为 2,500，差额为 −500。

默认地址为 `http://127.0.0.1:8765/`。端口被占用时可加 `--port 0` 自动选择空闲端口，或加 `--no-browser` 只打印访问地址。按 `Ctrl+C` 停止服务。

### 用自己的 SQLite 数据做检查

1. 进入“数据源”，选择或拖入已保存并关闭的 SQLite 文件。工作台只读取临时副本。切换库前请导出需要保留的配置。
2. 在“规则配置”里新建规则，按表选列，填写范围、枚举值或对账条件。也可以导入可信 YAML，网页会忽略其中的数据库连接信息。
3. 回到“校验概览”，按需修改“校验设置”。选择自己的库后，默认只统计数量。开启样本前先指定需要脱敏的结果列。
4. 点击“运行校验”，按状态、表名或关键词定位异常。用“导出报告”保存完整 HTML，用“导出 YAML”保存规则。刷新页面会重置为演示库。

工作台仅在本机回环地址提供服务。每个 SQLite 文件上限 32 MiB，每次运行最多 200 条规则，每条最多显示 100 个样本。最多保留最近使用的 5 份临时副本，服务正常停止时清理。较大的库、MySQL 和自动化任务请使用命令行。

## 命令行演示

在项目根目录执行以下命令。第一次运行时生成虚构的演示库，已有 `examples/demo.db` 就跳过第二步。

```bash
python -m pip install .
python examples/make_demo_db.py
python -m fin_data_check run examples/demo.yaml -o report.html
```

用浏览器打开 `report.html`。**演示故意放入了异常，预期退出码是 1**。12 条规则中，3 条通过、9 条失败、0 条警告、0 条执行错误。可以试着筛选“失败”，搜索“对账”，再展开这一条规则。

| 客户号 | 流水合计 | 汇总余额 | 差额（流水减余额） | 原因 |
| --- | ---: | ---: | ---: | --- |
| C003 | 2,000.00 | 2,500.00 | −500.00 | 金额不符 |

完整示例见 [demo.yaml](examples/demo.yaml)，数据来源见 [make_demo_db.py](examples/make_demo_db.py)。生成脚本会拒绝覆盖已有文件。

![在离线报告中按失败状态和对账关键词定位 C003 的差额](docs/report.png)

## 编写 YAML 配置

将下方内容保存为 `check.local.yaml`，修改库路径和表字段，再执行 `fin-data-check run check.local.yaml -o reports/check.html`。相对路径按运行命令时的工作目录解析。

```yaml
title: 账户与流水核对
database:
  type: sqlite
  path: examples/demo.db

mask_columns: [name, id_card, phone]

rules:
  - name: 客户姓名不能为空
    type: not_null
    table: customer
    column: name

  - name: 正常账户余额不能为负
    type: range
    table: account
    column: balance
    min: 0
    where: "status = '正常'"

  - name: 流水汇总与客户余额对账
    type: cross_table_sum
    table: account_flow
    group_by: customer_id
    sum_column: amount
    ref_table: customer_balance
    ref_key: customer_id
    ref_column: balance
    tolerance: 0.01
```

### 对账时怎样判断异常

- `where` 先筛选明细，`ref_where` 先筛选汇总。核对某个账期时，按各自表的日期字段分别设置条件，确保两边范围一致。
- 按 `group_by` 汇总后，任一侧缺少对应记录都会报错，包括只有汇总且余额为零的情况。汇总键重复或金额为 NULL 也会标记异常。
- `tolerance` 默认为 0，不能为负。两侧都有有效金额时，只有差额绝对值**大于**容差才失败。工具不会先把差额四舍五入到分。
- 展开样本可见 `key_value`、`detail_sum`、`summary_value`、`diff` 和 `issue`。缺一侧记录时以零计算差额。金额为空、金额非数字或汇总键重复时，差额为 NULL。

### SQLite 如何检查数值

`range` 和 `cross_table_sum` 都按数值处理整数、有限实数及完整的十进制文本，接受两端空白、正负号、小数和科学计数法。空串、纯空白、`12元`、`NaN`、`Infinity`、全角数字和二进制内容都会被标为异常。`range` 跳过 NULL，对账会报告金额为空。明细中只要有一条非法金额，整组就无法通过对账。

| 检查 | 数据 | 结果 |
| --- | --- | --- |
| 范围 `[2, 10]` | TEXT 列中的 `'9'` 和 `'100'` | 仅 `'100'` 超出范围 |
| 对账，容差 0 | 明细 `10`、`'abc'`，汇总 `10` | 明细金额非数字 |
| 对账，容差 0 | 明细 `0.1`、`0.2`，汇总 `0.3` | 通过 |
| 对账，容差 `0.01` | 明细 `0.1`、`0.2`，汇总 `0.29` | 通过，差额刚好等于容差 |
| 对账，容差 `0.01` | 明细 `0.30000001`，汇总 `0.29` | 金额不符，差额 `0.01000001` |

对账按每笔金额的十进制值累加、相减和比较。REAL 按读出的浮点数的十进制表示处理，写入数据库之前或写入过程中已经丢失的精度无法恢复。精确到分时，推荐两边统一存整数分，也可以用十进制文本。高精度的 YAML 上下限和容差请加引号，例如 `tolerance: '0.0099999999999999999'`。

为限制极端指数的计算量，数字文本去掉两端空白后最多 2080 个字符，整数和小数部分展开后各最多 1024 位。报告中的 `fdc_sum`、`fdc_diff`、`fdc_outside` 是工具在本次 SQLite 连接上注册的函数。自行执行这些 SQL 时需先调用 `fin_data_check.sqlite_numbers.register_sqlite_functions(conn)`。MySQL 使用数据库原生运算，建议金额列使用 `DECIMAL` 或整数分。

## 规则速查

| 类型 | 检查内容 | 主要参数 |
| --- | --- | --- |
| `not_null` | 查找 NULL 或空字符串 | `table`、`column` |
| `unique` | 按重复的键分组计数，NULL 也参与分组 | `table`，再选 `column` 或非空列表 `columns` |
| `range` | 数值范围，两端均包含 | `table`、`column`、`min` 或 `max` |
| `enum` | 值必须在给定集合内 | `table`、`column`、`values`（非空列表，不能含 NULL） |
| `regex` | Python 正则搜索，`^…$` 格式按整串匹配 | `table`、`column`、`pattern` |
| `length` | 按字符数检查长度 | `table`、`column`、`min`、`max` 或 `exact` |
| `foreign_key` | 本表字段值在参照表存在 | `table`、`column`、`ref_table`、`ref_column` |
| `cross_table_sum` | 对比每组明细合计和唯一一条汇总金额 | 见上方配置 |
| `custom_sql` | 默认期望 0 行。设置 `expect` 时必须恰好返回 1 行 1 列 | `sql`，可选 `expect` |

`range`、`enum`、`regex`、`length` 和 `foreign_key` 都跳过 NULL。`regex` 也跳过空字符串。必填字段应同时配置 `not_null`。唯一性和对账按异常组计数，其他多行查询按异常行计数。

手机号推荐写成 `pattern: '^1[3-9][0-9]{9}\Z'`，末尾换行和全角数字都无法通过。旧配置中以 `^` 开头、以未转义的 `$` 结尾的表达式按完整字段匹配。此类表达式若包含 `\d`，字段中的十进制数字必须是半角数字。`\w` 仍能匹配汉字。其余表达式沿用 Python 的 `re.search` 语义。

每条规则都可以写 `name`、`description` 和 `severity`。默认级别为 `error`。表名和列名支持中文及全角括号，如 `金额（元）`。内置规则可用 `where` 过滤本表。`custom_sql` 直接在查询中写条件，`SELECT` 或 `WITH` 前可写多行 `--` 或 `/* … */` 注释。

同一层的 YAML 键不能重复。联表查询返回多个同名列时，请用 `AS` 区分各列，否则工具会提示执行错误。网页导入不支持 YAML 别名，导出的 `database.path` 只保留所选文件名。用命令行执行导出的配置时，请检查路径是否正确。

## 业务规则模板

**[还款计划校验](templates/repayment_plan/README.md)** 自 v0.3.2 提供。模板用 16 条规则复核等额本息和等额本金，包括日期、期次、本金余额、利息、期供及空批次。示例含 4 组正常借据和 13 组虚构异常。此模板要求 SQLite 3.25+。

在源码根目录生成演示库并运行校验。预期有 3 条通过、12 条失败、1 条警告，退出码为 1。

```bash
python templates/repayment_plan/make_data.py
python -m fin_data_check run templates/repayment_plan/check.yaml -o reports/repayment.html
```

也可以在工作台选择 `templates/repayment_plan/repay.db`，然后导入同目录的 [check.yaml](templates/repayment_plan/check.yaml)。升级时请一起替换程序和模板。旧版 YAML 中的自定义 SQL 不会自动更新。

## 命令行与自动化

```bash
fin-data-check rules
fin-data-check --version
fin-data-check run examples/demo.yaml --sample 5 -o reports/check.html
fin-data-check run examples/demo.yaml --sample 0
fin-data-check run examples/demo.yaml --no-report
```

| 退出码 | 含义 |
| --- | --- |
| `0` | 全部通过，或只有 `warn` 级的数据问题 |
| `1` | 至少一条 `error` 级规则查出了异常数据 |
| `2` | 配置、连接、执行或报告写入出错，优先于 `1` |

单条 SQL 执行出错后会继续检查后续规则。即使出错的规则是 `warn` 级，也会返回 `2`。已经得到的结果仍会写进报告。

- `--sample N` 每条规则最多保留 N 条问题样本，默认 20。设为 0 时仍统计全部异常，不输出样本或单值比对的具体值。筛选和折叠只改变显示，HTML 文件中仍包含生成时保留的样本。
- `--no-report` 只打印摘要。生成报告时会创建父目录，并先写临时文件再替换旧报告。输出路径不能指向 YAML 配置、SQLite 数据库或其事务日志。
- 引擎每批读取 512 行，MySQL 使用非缓冲游标。`--sample` 限制内存中的样本数，数据库仍需完成查询和分组，正则校验仍要读取所有候选行。

## MySQL 和敏感字段

在源码根目录运行 `python -m pip install ".[mysql]"`。在操作系统或 CI 中设置密码环境变量 `FIN_DB_PASSWORD`，然后替换配置中的 `database` 段。

```yaml
database:
  type: mysql
  host: 127.0.0.1
  port: 3306
  user: readonly_user
  password_env: FIN_DB_PASSWORD
  database: your_db
```

`password_env` 和原有的 `password` 只能选一个。环境变量缺失或为空时会停止连接。SQLite 以只读模式打开，MySQL 连接会请求只读事务。请使用只读账号，并只运行可信配置，`where`、`ref_where` 和 `custom_sql` 中的 SQL 会交给数据库执行。

**分享报告前请先检查内容。** `mask_columns` 是可选的顶层字段，默认不隐藏。它按查询结果中的列名匹配，忽略大小写，将非空值替换为 `****`。NULL 和空字符串保留，便于定位缺失值。

- 如果使用自定义别名，或对账分组键需要隐藏，请把相应的结果列名（例如 `key_value`）也加入列表。
- 列脱敏不处理规则说明、数据库路径、SQL 文本和错误消息。不要在这些位置写入密码或真实身份信息。
- 请勿提交包含真实数据的库文件、配置或报告。`*.local.yaml`、`reports/` 和默认的 `report.html` 已加入 `.gitignore`。

## 开发与测试

```bash
python -m pip install -e .
python -m unittest discover -s tests -v
```

[自动测试配置](.github/workflows/tests.yml) 通过 [checkout](https://github.com/actions/checkout) 和 [setup-python](https://github.com/actions/setup-python) 在 Linux 与 Windows 上安装项目并测试安装后的包。SQLite 测试使用临时数据库。MySQL 测试覆盖 SQL 生成、环境变量和模拟游标，实际部署前请在目标 MySQL 实例验证。

### 构建单文件版

安装项目后执行 `python tools/build_web.py`，生成 `dist/fin-data-check-web.pyz`。运行 `python dist/fin-data-check-web.pyz` 即可启动工作台。单文件版包含 PyYAML 的纯 Python 实现及许可证，仍需本机 Python 解释器。启动时自动选择空闲端口。

## 后续计划

- PostgreSQL 与 Oracle 支持
- CSV / Excel 导出和历史结果对比
- 征信、反洗钱与监管报送的虚构规则样例

欢迎提交 Issue 与 PR。示例请使用虚构数据。

[MIT 许可证](LICENSE)

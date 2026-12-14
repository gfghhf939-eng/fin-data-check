# fin-data-check · 金融数据校验工具

用 YAML 配置客户资料、账户余额和流水对账规则。一次运行即可得到**异常总数、问题样本和校验 SQL**。报告是单个离线 HTML 文件，可以按状态筛选，搜索规则或表名，展开查看明细。

支持 Python 3.9+。SQLite 使用标准库，基础依赖只有 PyYAML。连接 MySQL 时另装 PyMySQL。

## 先跑一次示例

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

## 换成自己的数据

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
- `tolerance` 默认为 0，不能为负。两侧都有有效金额时，差额绝对值等于容差仍通过。SQLite 的 REAL 按浮点数计算，要求精确到分时，建议两边统一存整数分并用相同单位设置容差。
- 展开样本可见 `key_value`、`detail_sum`、`summary_value`、`diff` 和 `issue`。缺一侧记录时以零计算差额，金额缺失或汇总键重复时差额可为 NULL。

## 规则速查

| 类型 | 检查内容 | 主要参数 |
| --- | --- | --- |
| `not_null` | 查找 NULL 或空字符串 | `table`、`column` |
| `unique` | 按重复的键分组计数，NULL 也参与分组 | `table`，再选 `column` 或非空列表 `columns` |
| `range` | 数值范围，两端均包含 | `table`、`column`、`min` 或 `max` |
| `enum` | 值必须在给定集合内 | `table`、`column`、`values`（非空列表，不能含 NULL） |
| `regex` | 使用 Python 正则搜索，整串匹配时加 `^` 和 `$` | `table`、`column`、`pattern` |
| `length` | 按字符数检查长度 | `table`、`column`、`min`、`max` 或 `exact` |
| `foreign_key` | 本表字段值在参照表存在 | `table`、`column`、`ref_table`、`ref_column` |
| `cross_table_sum` | 对比每组明细合计和唯一一条汇总金额 | 见上方配置 |
| `custom_sql` | 默认期望 0 行。设置 `expect` 时必须恰好返回 1 行 1 列 | `sql`，可选 `expect` |

`range`、`enum`、`regex`、`length` 和 `foreign_key` 都跳过 NULL。`regex` 也跳过空字符串。必填字段应同时配置 `not_null`。唯一性和对账按异常组计数，其他多行查询按异常行计数。

每条规则都可以写 `name`、`description` 和 `severity`。默认级别为 `error`。内置规则可用 `where` 过滤本表，`custom_sql` 直接在查询中写条件。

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

## 后续计划

- PostgreSQL 与 Oracle 支持
- CSV / Excel 导出和历史结果对比
- 征信、反洗钱与监管报送的虚构规则样例

欢迎提交 Issue 与 PR。示例请使用虚构数据。

[MIT 许可证](LICENSE)

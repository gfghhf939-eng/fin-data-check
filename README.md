# fin-data-check · 数据校验小工具

轻量级中文数据校验工具，面向金融测试人员：**用 YAML 写校验规则，批量跑库，输出一页看懂的 HTML 报告。**

## 解决什么问题

金融系统测试里，数据质量校验是绕不开的活：字段不能为空、身份证号不能重复、金额不能为负、状态字段只能是那几个枚举值、明细流水汇总要和余额表对得上……

传统做法是手写一堆 SQL 逐条跑，查完还要自己整理结果，重复、费时、容易漏。

fin-data-check 把这些常见校验做成现成规则：你在 YAML 里声明「查什么」，工具负责生成 SQL、批量执行、把不合规的数据行整理进 HTML 报告。查出问题行 = 校验失败，报告里直接能看到是哪几行、错在哪。

## 特性

- **规则即配置**：YAML 写规则，不用写代码，测试人员友好
- **9 种常用规则**：非空、唯一、数值范围、枚举、正则格式、长度、外键存在性、跨表汇总对账、自定义 SQL
- **HTML 报告**：通过/失败一目了然，失败规则附问题数据样本和校验 SQL，可直接发给开发定位
- **只读连接**：SQLite 以只读模式打开，校验过程不会改动数据
- **退出码友好**：有 error 级规则失败时退出码为 1，可接入 CI / 定时任务自动标红
- **依赖极少**：只需要 PyYAML；MySQL 支持为可选依赖

## 快速开始

```bash
# 安装（开发模式）
pip install -e .

# 生成演示数据库（虚构数据，故意埋了几条不合规记录）
python examples/make_demo_db.py

# 跑示例校验，生成 HTML 报告
fin-data-check run examples/demo.yaml -o report.html
```

运行后控制台打印摘要，`report.html` 用浏览器打开即可查看。演示数据里埋了手机号格式错误、身份证重复、余额为负、对账差异等问题，报告中既有通过也有失败，方便直观看到效果。

也可以不安装直接运行：

```bash
python -m fin_data_check run examples/demo.yaml -o report.html
```

## 配置示例

```yaml
title: 客户数据校验

database:
  type: sqlite
  path: examples/demo.db

rules:
  - name: 客户姓名不能为空
    type: not_null
    table: customer
    column: name

  - name: 手机号格式校验
    type: regex
    table: customer
    column: phone
    pattern: '^1[3-9]\d{9}$'

  - name: 账户余额不能为负
    type: range
    table: account
    column: balance
    min: 0

  - name: 流水汇总与客户余额对账
    type: cross_table_sum
    table: account_flow        # 明细表
    group_by: customer_id      # 分组键
    sum_column: amount         # 明细汇总列
    ref_table: customer_balance
    ref_key: customer_id
    ref_column: balance
    tolerance: 0.01            # 允许误差
```

完整示例见 [`examples/demo.yaml`](examples/demo.yaml)。

## 规则说明

| 类型 | 说明 | 主要参数 |
| --- | --- | --- |
| `not_null` | 非空：字段不能为 NULL 或空字符串 | `table`, `column` |
| `unique` | 唯一：字段或字段组合不能重复 | `table`, `column` 或 `columns`（列表） |
| `range` | 数值范围 | `table`, `column`, `min` / `max` |
| `enum` | 枚举：值必须在集合内 | `table`, `column`, `values`（列表） |
| `regex` | 正则格式（身份证、手机号、日期等） | `table`, `column`, `pattern` |
| `length` | 字符串长度 | `table`, `column`, `min` / `max` / `exact` |
| `foreign_key` | 外键存在性：本表值必须在参照表存在 | `table`, `column`, `ref_table`, `ref_column` |
| `cross_table_sum` | 跨表汇总对账：明细分组汇总 = 汇总表金额 | `table`, `group_by`, `sum_column`, `ref_table`, `ref_key`, `ref_column`, `tolerance` |
| `custom_sql` | 自定义 SQL：期望 0 行，或单值等于 `expect` | `sql`, `expect`（可选） |

通用参数：

- `name`：规则名称，显示在报告里（必填建议写清业务含义）
- `severity`：`error`（默认）或 `warn`；warn 失败只警告，不影响退出码
- `description`：规则说明，显示在报告里
- `where`：可选过滤条件，如 `where: "status = '正常'"`，只校验符合条件的数据

查看全部规则：`fin-data-check rules`

## 数据库支持

**SQLite**（开箱即用，适合演示、测试和本地数据文件）：

```yaml
database:
  type: sqlite
  path: /path/to/data.db
```

**MySQL**（可选依赖）：

```bash
pip install fin-data-check[mysql]
```

```yaml
database:
  type: mysql
  host: 127.0.0.1
  port: 3306
  user: readonly_user
  password: "******"
  database: your_db
```

> 建议使用只读账号连接生产/测试库。配置文件含密码时请勿提交到代码仓库，可用环境变量注入（路线图已规划）。

其他数据库（PostgreSQL、Oracle 等）在代码结构上已预留扩展点，欢迎提 PR。

## 命令行

```bash
fin-data-check run 配置文件.yaml [-o 报告.html] [--sample 20] [--no-report]
fin-data-check rules     # 列出支持的规则
fin-data-check --version
```

退出码：`0` 全部通过（warn 失败不影响）；`1` 有 error 级规则失败；`2` 配置或连接错误。

## 运行测试

```bash
python -m unittest discover -s tests -v
```

## 路线图

- [ ] PostgreSQL / Oracle 支持
- [ ] 配置文件环境变量注入（密码不落盘）
- [ ] 报告导出 Excel / CSV
- [ ] 规则模板库：征信、反洗钱、监管报送等场景的现成规则包
- [ ] 校验结果历史对比（本次 vs 上次，新增/已修复问题）
- [ ] 定时校验 + 企业微信/钉钉通知

## 贡献

欢迎 Issue 和 PR，尤其是：新的规则类型、更多数据库支持、真实场景的规则模板（请勿提交任何真实客户数据，示例一律使用虚构数据）。

## 许可证

MIT

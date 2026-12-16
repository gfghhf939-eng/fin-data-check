# fin-data-check · 金融数据校验工具

[![Python tests](https://github.com/gfghhf939-eng/fin-data-check/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/gfghhf939-eng/fin-data-check/actions/workflows/tests.yml)
![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-306998)
[![MIT License](https://img.shields.io/badge/license-MIT-08765a)](LICENSE)

**用借据参数独立生成预期还款计划，与实际计划逐期比对。** 导入 Excel 或 CSV，定位到借据、期次和字段，查看相差多少分。工作台在本机运行，也可校验流水、余额和客户资料，保存模板并跟踪整改。

[![下载 Windows x64 免安装版](docs/download-windows.svg)](https://github.com/gfghhf939-eng/fin-data-check/releases/latest/download/fin-data-check-windows-x64.zip)

Windows 64 位用户请选择 **`fin-data-check-windows-x64.zip`**。无需安装 Python 或 Excel。也可以[查看所有版本和发布说明](https://github.com/gfghhf939-eng/fin-data-check/releases)。

## 第一次使用

1. **完整解压**下载的 ZIP，双击 `fin-data-check.exe`。保留启动窗口，等待浏览器自动打开。
2. **导入示例**。点击“导入数据”，选择 `examples/repayment.xlsx`。确认“还款计划”模板匹配了 12 个字段。示例全为虚构数据，可勾选展示样本并点击“应用并校验”。
3. **定位并导出**。点“失败”，展开 C09，可以看到借据 `0002` 第 2 期的利息是 201 分，按规则应为 200 分。点击“导出异常 Excel”获取完整清单。

### 15 秒操作演示

![从导入双工作表、核对字段、筛选失败到定位一分钱差异并导出 Excel](docs/quickstart.gif)

<details>
<summary>如何修正示例，再验证 16 条规则全部通过</summary>

先另存一份示例，在“还款计划”工作表里改两处。金额单位均为分。

| 单元格 | 借据与期次 | 字段 | 原值 | 改为 |
| --- | --- | --- | --- | --- |
| E5 | 0002 第 2 期 | 利息 | 201 | 200 |
| D8 | 0003 第 2 期 | 本期本金 | abc | 10000 |

保存并重新导入副本，再点“应用并校验”。原数据触发 4 条失败、3 条无法复核，修正后 16 条规则均应通过。

</details>

## v0.6.0 · 贷款试算

打开“贷款试算”，点击“载入示例”。3 笔虚构借据共 8 期，在普通还款模板下 16 条规则全部通过。指定合同口径后，独立试算可定位 **14 处金额差异和 2 处日期差异**。容差改为 1 分后，仍有 11 处差异。差异表示与本次假设不同，请结合合同与系统配置复核。

![按借据号和期次查看试算差异](docs/trial.png)

| 示例 | 约定 | 实际计划 | 0 分容差下的差异 |
| --- | --- | --- | --- |
| A01 | 100 元，零利率，3 期，等额本金，四舍五入 | 前两期各还 3334 分本金 | 本金、期供和剩余本金共 8 项 |
| A02 | 300 元，12%，等额本金，按日 365 | 利息按月计算 | 3 期利息与期供共 6 项 |
| A03 | 等额本息，每月 15 日还款 | 每月 16 日还款 | 2 个还款日 |

**单笔输入**以元和百分数填写，12% 填 `12`，金额和利率最多两位小数。未导入实际表时，可直接导出预期计划。导入后只对比指定借据号，其他借据的排除数量在页面和报告中列明。

**批量导入**选择借据和实际计划两张表，或复用工作台已导入的 Excel / CSV。在“核对字段”中确认表名、字段和单位。文件统一用整数分、年利率基点，12% 填 `1200`。借据号应为文本，保留前导零。

- 借据表参见 [trial_loans.csv](fin_data_check/trial_loans.csv)。必填借据号、放款本金、年利率、总期数、还款方式。放款日由表格或页面提供，不能从实际计划反推。合约各不相同时，可增加约定还款日、计息口径、按日等额本息算法、舍入方式、尾差处理列。表内已匹配列优先，批量共用设置时可取消相应列的匹配。
- 计划表参见 [trial_actual.csv](fin_data_check/trial_actual.csv)。按借据号和期次对齐，比较还款日、本期本金、利息、期供、剩余本金。缺期、多期、重复期、无对应借据和无效定位单独列出，无法唯一匹配时不展开五条字段差异。金额非法或为空会列为格式异常。
- **差额 = 实际 − 预期**。默认容差 0 分。选择 1 分时仅忽略绝对值不超过 1 分的金额差，日期、结构及格式差异仍保留。网页只展示差异，筛选和翻页不影响 Excel 导出的全部明细。
- Excel 包含试算口径、逐笔借据参数、预期计划、差异明细。导入自己的文件时默认隐藏借据号，用本次临时序号替换。导出文件包含金额和日期，请妥善保管。
- 点击“保存到历史”，只记录定位摘要与统计。需要保存明文定位字段时另行勾选。复核时请使用相同借据参数、口径和容差，仅替换待测的实际计划。旧版模板与试算分别记录，历史兼容 v0.5.0。原有差异在缺期或重复期下会保留为待复核。

### 如何选择计算口径

| 选项 | 本版约定 |
| --- | --- |
| 日期 | 次月首还，每月一期。默认放款日同日，可指定每月 1–31 日。短月取月末，次月恢复约定日。计息天数按含起日、不含止日计算 |
| 计息 | 按月为年利率除以 12，按日为年利率乘实际天数再除以固定 360 或 365。期初余额只由预期计划递推 |
| 还款 | 等额本金按期数分摊本金。等额本息按选择的期供减去当期利息求本金。零利率按本金分期 |
| 按日等额本息 | `discount` 按每期实际天数折现求等额期供。`monthly` 先按月公式定期供。两者均按实际天数计算当期利息 |
| 舍入 | 定额本金或期供、每期利息各自舍入到分。可选四舍五入、四舍六入五成双、舍去不足一分 |
| 尾差 | `last` 保持前期定额，末期偿还全部剩余本金。`recast` 每期按剩余本金和剩余期数重算定额，将尾差分摊到后续各期，最后结清 |

月供公式可对照[泉州市住房公积金管理中心的计算说明](https://qzgjj.quanzhou.gov.cn/bsfw/bmfw/dkjsq/)。按日折现采用每期实际利率 `rᵢ`，从最后一期向前递推 `Dᵢ = (1 + Dᵢ₊₁) / (1 + rᵢ)`，其中 `Dₙ₊₁ = 0`，定期供为本金除以 `D₁`。用整数分数运算，在约定步骤舍入。

例如 2024-01-31 放款 600 元，年利率 12%，两期等额本息，按日 365、四舍五入、末期结清。2 月 29 日与 3 月 31 日对应 29 天和 31 天。折现法两期应还 304.40 和 304.39 元，月公式法为 304.51 和 304.28 元。请按合同选择，报告会写明所选算法。

本版适用固定利率的常规计划，期限 1–600 期。暂不涉及提前还款、逾期罚息和节假日顺延。试算仅接收 Excel 或 CSV，无需直连数据库。单批最多 1 万个预期期次、2 万条实际记录及 5 万条差异。参数会导致非末期本金为负或提前耗尽余额时，程序提示核对口径。

### 命令行复现

在安装项目后的源码根目录中执行以下命令，示例故意包含差异。Windows ZIP 内的两份 CSV 放在 `examples` 目录。

```bash
fin-data-check trial fin_data_check/trial_loans.csv fin_data_check/trial_actual.csv --xlsx trial.xlsx
fin-data-check trial examples/repayment.xlsx --start 2026-12-15 --tolerance 1 --xlsx check.xlsx
```

可用 `--basis monthly|360|365`、`--annuity discount|monthly`、`--rounding half_up|half_even|floor`、`--tail last|recast`、`--due-day 15` 设置默认值。借据表已匹配的列优先，`--hide-id` 隐藏报告中的借据号。退出码 0 表示未发现差异，1 表示发现差异，2 表示执行未完成。命令行不保存历史。

## v0.5.0 · 对比两次校验

1. 初检后在“校验概览”点击“保存到历史”，将批次命名为“还款计划 · 初检”。保存时会对当前只读副本重新校验，不受样本上限影响。如果出现执行错误或统计与页面不一致，本次不会保存。
2. 修改副本并重新导入。用相同模板校验，再保存一个复核批次。自定义规则可以在“规则配置”里点击“保存模板”，下次从“我的模板”载入。载入前请确认数据表、字段和脱敏设置，载入后手动运行。
3. 在“校验历史”选择复核批次和较早的基准批次。点击分类可筛选明细，趋势图可切换异常数和规则通过率，最多展示最近 8 次同规则的校验。
4. 点击“导出整改报告”下载含“整改概览”“规则对比”“整改明细”的 Excel。明细包含全部分类，并留有负责人和处理备注两列供填写。

![还款计划示例分两次修正，异常数从 4 降至 2，再降至 0](docs/history.png)

### 哪些异常算已修复

只对比同一业务范围内、规则及顺序、映射列和定位字段都一致的批次。更换文件不会自动判断业务是否相同。每个异常按规则与定位键匹配，包含警告。多条规则可能命中同一条数据，异常数不能当作客户数。

| 分类 | 判定条件 |
| --- | --- |
| 新增 | 本次出现异常，基准批次没有同一定位键的异常 |
| 未修复 | 同一定位键两次均有异常，金额等非定位字段发生变化也能匹配 |
| 已修复 | 基准批次有异常，复核批次中同一定位键已实际校验并通过 |
| 待复核 | 原记录消失、被筛除或跳过，查询仅返回异常而无法确认通过，或缺少可靠的定位键。重复键按两次较大的异常数计 |

内置模板按借据号、借据号与期次、客户号等定位。唯一性校验和对账按分组键跟踪，单值查询按整批跟踪。普通规则可在编辑器“更多设置”填写历史定位字段，或在 YAML 的单条规则中指定 `track_by: [loan_id, period_no]`，名称要与查询结果列名一致。留空会尝试识别常用编号。编号类型和前导零应保持一致。自定义查询若需确认逐行通过，请用 `audit: true` 并返回全部记录及最后一列 `fdc_status`。

### 本机留存范围

- 普通校验不自动保存历史。手动保存的历史含批次名、规则名称、原因、建议、计数和各定位键的带密钥摘要，不包含原始表、样本、数据库路径或 SQL 正文。只有勾选保留定位字段时，才会额外保存异常记录未脱敏的定位值。请勿在规则说明、批次名等文本中写入个人信息。
- “保存模板”会单独保存报告标题、规则（包括自定义 SQL 和筛选条件）、字段映射及脱敏设置，忽略数据库连接配置。只保存可信配置，检查 SQL 中是否有敏感常量。
- 本机库未加密，定位摘要的密钥也在本机库中。请妥善保护当前系统账号。Windows 默认文件为 `%LOCALAPPDATA%\fin-data-check\history.sqlite3`，其他系统在 `$XDG_DATA_HOME/fin-data-check` 或 `~/.local/share/fin-data-check` 下。启动前设置 `FDC_DATA_DIR` 可指定目录。历史和模板在退出后保留，可从对应列表逐条删除。导出文件需单独管理。
- 单批历史最多保存 30 万个规则与定位键组合、5 万条异常。明文定位值合计上限 4 MB。整改 Excel 最多 5 万行明细、1200 万字符，超出上限会提示缩小范围。历史和模板管理在网页与 Windows 工作台提供，命令行校验不会写入历史。

## 常见问题

**下载后找不到 EXE？** 在[发布页](https://github.com/gfghhf939-eng/fin-data-check/releases/latest)展开 Assets，选择 `fin-data-check-windows-x64.zip`。GitHub 自动生成的 Source code 压缩包供开发使用。

**浏览器没有自动打开？** 保持启动窗口运行，点击“打开工作台”，或把“复制地址”得到的本机地址粘贴到浏览器。同一个 EXE 再次启动会唤回原窗口。地址的端口由程序自动分配。

**如何停用？** 先导出需要的报告和 YAML，再回到启动窗口点“停止并退出”。只关闭浏览器标签页时服务会继续运行。重新打开网页不会恢复原标签页的配置。

**能否不联网使用？** Windows 免安装版自带运行环境和示例。校验用的临时副本在正常退出时清理，主动保存的历史、模板和导出的文件会保留。分享前检查脱敏设置，异常 Excel 包含所有异常及跳过明细，即使网页设置只显示统计。

**Excel 提示无法导入？** 请用 `.xlsx`，把公式核实后粘贴为值，长编号按文本保存。每张表第一行非空内容应为字段名。还款金额用整数分，年利率用基点。12% 填 1200。

**使用 macOS、Linux 或 MySQL？** 请使用下方的 Python 版。MySQL 通过命令行运行，需另装可选依赖。

Check Excel workbooks, CSV files and SQLite databases locally. Match fields to business templates or define checks in YAML. Export an offline HTML report and an Excel workbook with exceptions and skipped records. MySQL is available through the CLI.

![工作台显示演示库的 12 条规则、通过率和各表的异常分布](docs/workbench.png)

## 从源码启动工作台

需要 Python 3.9 或更高版本。**Windows 用户**可下载源码并解压，双击 [start-web.cmd](start-web.cmd)。缺少依赖时，脚本会询问是否在项目的 `.venv` 中安装。也可以在项目根目录执行以下命令。

```bash
python -m pip install .
python -m fin_data_check web
```

浏览器会打开本机页面，自动校验内置的虚构演示库。点击“失败”，搜索“对账”，展开“流水汇总与客户余额对账”，即可看到客户 C003 的流水合计为 2,000，余额为 2,500，差额为 −500。

默认地址为 `http://127.0.0.1:8765/`。端口被占用时可加 `--port 0` 自动选择空闲端口，或加 `--no-browser` 只打印访问地址。按 `Ctrl+C` 停止服务。

### 先试一份 Excel

1. 选择“导入数据”，打开 [双工作表示例](examples/repayment.xlsx)。数据全部虚构，故意保留了几处问题。
2. 工作台自动打开“模板中心”。确认“借据”“还款计划”两表共 12 个字段。借据号保留前导零，金额单位为分，年利率单位为基点。
3. 勾选“在网页和 HTML 中展示样本”，点击“应用并校验”。示例的 16 条规则应有 9 条通过、4 条失败、3 条无法复核。
4. 展开 C09，查看借据 `0002` 第 2 期的利息差异。再看 C07，借据 `0003` 第 2 期的本金是 `abc`，因此有 2 期余额无法复核。
5. 点击“导出异常 Excel”，得到校验概览、异常清单、无法复核三张表。示例有 4 条异常和 5 条跳过明细。同一笔数据可能触发多条规则。

![模板中心匹配两张工作表](docs/templates.png)

| 模板 | 命令行标识 | 输入要求 |
| --- | --- | --- |
| 还款计划 | `repayment` | 借据和还款计划两张表，金额为整数分，年利率 12% 写成 1200 基点 |
| 流水余额对账 | `balance` | 流水表的客户号、金额和余额表的客户号、余额。两边使用同一单位，默认容差 0 |
| 客户资料 | `customer` | 客户号、姓名、手机号。默认隐藏姓名和手机号 |

可以多选 `.xlsx` 和 `.csv`。每个非空工作表或 CSV 文件导入为一张同名表，CSV 表名不含扩展名。第一行非空内容是表头，列名和表名不能重复。名称有歧义时请手动匹配。模板通过临时视图映射，原文件不会被修改。关闭模板中心后仍可自行配置规则。更换模板会替换规则和脱敏设置。

- CSV 需用英文逗号，支持 UTF-8（含 BOM）和 GB18030。空单元格按 NULL 处理，整行为空时跳过。导入后原字段按文本保存，模板仅对期次、分、基点等整数字段作精确转换。
- Excel 请先把公式粘贴为值，修正错误单元格，将百分比换成规定单位。日期会转成 `YYYY-MM-DD`，带非零时间的内容保留时间。请将长编号和高精度金额在源文件中存成文本，已被 Excel 舍入的数字无法还原。纯零补位格式如 `000000` 可保留前导零。
- 一批最多 32 份文件、32 张表、32 MiB、25 万行和 200 万个单元格。每表最多 256 列，每份工作簿展开后限 96 MiB。超限请分批处理，旧版 `.xls` 请先另存为 `.xlsx`。

### 用自己的 SQLite 数据做检查

1. 进入“数据源”，选择或拖入已保存并关闭的 SQLite 文件。工作台只读取临时副本。切换库前请导出需要保留的配置。
2. 在“规则配置”里新建规则，按表选列，填写范围、枚举值或对账条件。也可以导入可信 YAML，网页会忽略其中的数据库连接信息。
3. 回到“校验概览”，按需修改“校验设置”。选择自己的库后，默认只统计数量。开启样本前先指定需要脱敏的结果列。
4. 点击“运行校验”，按状态、表名或关键词定位异常。用“导出报告”保存完整 HTML，用“导出 YAML”保存规则。刷新页面会重置为演示库。

工作台仅在本机回环地址提供服务。每个 SQLite 文件上限 32 MiB，每次运行最多 200 条规则，每条最多显示 100 个样本。最多保留最近使用的 5 份临时副本，服务正常停止时清理。较大的库、MySQL 和自动化任务请使用命令行。

## 命令行演示

导入文件可直接使用模板，命令行自动匹配与网页一致。需要手动匹配时，先在网页应用模板，再到“规则配置”导出 YAML。导出文件保留 `template` 和 `mapping`，`database.type` 为 `files` 时，`database.paths` 按命令运行目录解析。将配置和原始文件放在同一目录运行，或手动修改路径。

```bash
python -m fin_data_check check examples/repayment.xlsx --template repayment --xlsx reports/issues.xlsx -o reports/plan.html
python -m fin_data_check check examples/流水.csv examples/余额.csv --template balance --no-report --xlsx reports/对账.xlsx
python -m fin_data_check check examples/客户资料.csv --template customer --xlsx reports/客户异常.xlsx
python -m fin_data_check run checks.yaml --xlsx reports/issues.xlsx
```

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
| `custom_sql` | 默认期望 0 行。设置 `expect` 时必须恰好返回 1 行 1 列 | `sql`，可选 `expect` 或 `audit` |

`range`、`enum`、`regex`、`length` 和 `foreign_key` 都跳过 NULL。`regex` 也跳过空字符串。必填字段应同时配置 `not_null`。唯一性和对账按异常组计数，其他多行查询按异常行计数。

手机号推荐写成 `pattern: '^1[3-9][0-9]{9}\Z'`，末尾换行和全角数字都无法通过。旧配置中以 `^` 开头、以未转义的 `$` 结尾的表达式按完整字段匹配。此类表达式若包含 `\d`，字段中的十进制数字必须是半角数字。`\w` 仍能匹配汉字。其余表达式沿用 Python 的 `re.search` 语义。

每条规则都可以写 `name`、`description` 和 `severity`。默认级别为 `error`。表名和列名支持中文及全角括号，如 `金额（元）`。内置规则可用 `where` 过滤本表。`custom_sql` 直接在查询中写条件，`SELECT` 或 `WITH` 前可写多行 `--` 或 `/* … */` 注释。

同一层的 YAML 键不能重复。联表查询返回多个同名列时，请用 `AS` 区分各列，否则工具会提示执行错误。网页导入不支持 YAML 别名，导出的 `database.path` 只保留所选文件名。用命令行执行导出的配置时，请检查路径是否正确。

## 怎么看校验数量和跳过数量

v0.4.0 包含 v0.3.3 的复核状态改进。已校验数包含确认异常的记录。按行、分组或单值分别计数，不能跨规则相加当作客户数。`where` 排除的行不进入统计。

- 确认异常优先显示“失败”或“警告”。规则既有异常又有跳过记录时，点击“含跳过”也能找到它。
- 没有确认异常，但有记录缺少前置数据，或没有适用记录时，显示“无法复核”。例如只有等额本息时，等额本金公式没有适用记录。此时跳过数为 0，详情会注明原因。
- 执行错误意味着查询未完成。普通 `custom_sql` 只能知道返回了多少条异常，无法推算总量，会显示“校验总量未知”。`expect` 计为 1 项。
- 要逐行核算自定义 SQL，可用 `audit: true`，让查询返回所有适用记录，最后一列命名为 `fdc_status`，值为 `pass`、`fail` 或 `skip`。可添加 `reason`、`skip_reason`、`suggestion` 和 `unit`。可参考 [还款模板](templates/repayment_plan/check.yaml)。`audit` 与 `expect` 不能同时使用。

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
| `0` | 没有阻断性异常，可能有警告或无法复核的规则 |
| `1` | 至少一条 `error` 级规则查出了异常数据 |
| `2` | 配置、连接、执行或报告写入出错，优先于 `1` |

单条 SQL 执行出错后会继续检查后续规则。即使出错的规则是 `warn` 级，也会返回 `2`。已经得到的结果仍会写进报告。

- `--sample N` 限制每条规则的异常样本、跳过样本各最多 N 条，默认 20。设为 0 时 HTML 仅显示统计与说明。筛选和折叠只改变显示，HTML 文件中仍包含生成时保留的样本。
- `--xlsx 文件名.xlsx` 显式导出完整的异常和跳过明细，**即使样本数为 0 也会导出明细**。网页导出会在同一个本机副本上重新执行所有规则，忽略页面筛选。输出沿用列脱敏，源字段写为文本，二进制内容只记录大小。若含执行错误或清单超限会中止导出，不会截取前几行冒充完整结果。明细合计限 5 万条、50 万个源字段值、约 1200 万个源字符，每张表最多 512 列。
- `--no-report` 关闭 HTML 输出，仍可指定 `--xlsx`。生成报告时会创建父目录，并先写临时文件再替换旧报告。输出路径不能指向 YAML 配置、表格输入、SQLite 数据库或其事务日志。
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

安装项目后执行 `python tools/build_web.py`，生成 `dist/fin-data-check-web.pyz`。运行 `python dist/fin-data-check-web.pyz` 即可启动工作台。单文件版包含 PyYAML、openpyxl、et_xmlfile、defusedxml 的纯 Python 实现和许可证，需要本机 Python 解释器。默认自动选择空闲端口，也可添加 `check` 或 `run` 使用命令行。

## 代码签名政策

Windows 正式发布使用 [GitHub Actions 构建工作流](.github/workflows/release-windows.yml)。工作流从公开源码构建，运行测试和 Windows 启动验证，上传 ZIP 作为工作流 artifact。发布前应核对附件与工作流产物。维护者负责代码编写、审查与发布审批，并逐一批准正式版本的签名请求。当前工作流未接入自动签名，本机构建的测试包默认未签名。

Free code signing provided by SignPath.io, certificate by SignPath Foundation（申请中，批准后生效）。

本工具完全在本机运行，不收集、不上传任何用户数据；导入的文件与校验结果只保存在用户自己的电脑上。

## 后续计划

- PostgreSQL 与 Oracle 支持
- 征信、反洗钱与监管报送的虚构规则样例

欢迎提交 Issue 与 PR。示例请使用虚构数据。

[MIT 许可证](LICENSE)

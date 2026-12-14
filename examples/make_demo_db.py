"""生成演示用 SQLite 数据库（全部为虚构数据）。

故意埋入几条不合规数据，让校验报告里既有通过也有失败：
- 客户表：1 条手机号格式错误、1 条身份证号长度不对、1 条客户等级非法、1 条姓名为空
- 账户表：1 条余额为负、1 条账户状态非法、1 条客户号在客户表不存在（孤儿数据）
- 流水表与余额表：1 个客户汇总对不上（对账差异）

用法：python examples/make_demo_db.py [输出路径，默认 examples/demo.db]
"""
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

SCHEMA = """
CREATE TABLE customer (
    customer_id   TEXT PRIMARY KEY,
    name          TEXT,
    id_card       TEXT,
    phone         TEXT,
    level         TEXT,   -- 客户等级：普通/白银/黄金/钻石
    open_date     TEXT
);
CREATE TABLE account (
    account_id    TEXT PRIMARY KEY,
    customer_id   TEXT,
    balance       REAL,
    status        TEXT    -- 账户状态：正常/冻结/销户
);
CREATE TABLE account_flow (
    flow_id       INTEGER PRIMARY KEY,
    customer_id   TEXT,
    amount        REAL
);
CREATE TABLE customer_balance (
    customer_id   TEXT PRIMARY KEY,
    balance       REAL
);
"""

CUSTOMERS = [
    # customer_id, name, id_card, phone, level, open_date
    ("C001", "张三", "110101199001011234", "13800138000", "黄金", "2024-01-15"),
    ("C002", "李四", "310101198505052345", "13900139000", "白银", "2024-03-20"),
    ("C003", "王五", "440101199212123456", "13700137000", "普通", "2024-06-01"),
    ("C004", "赵六", "110101199001011234", "13600136000", "钻石", "2024-07-11"),  # 身份证与 C001 重复
    ("C005", "钱七", "320101199508084567", "12345", "黄金", "2024-08-23"),          # 手机号格式错误
    ("C006", "孙八", "1234567890", "13500135000", "白银", "2024-09-09"),            # 身份证长度不对
    ("C007", "周九", "510101198811115678", "13400134000", "至尊", "2024-10-30"),    # 等级非法
    ("C008", "", "610101199303036789", "13300133000", "普通", "2024-11-18"),        # 姓名为空
]

ACCOUNTS = [
    # account_id, customer_id, balance, status
    ("A001", "C001", 15000.00, "正常"),
    ("A002", "C002", 8200.50, "正常"),
    ("A003", "C003", -300.00, "正常"),     # 余额为负
    ("A004", "C004", 50000.00, "异常"),     # 状态非法
    ("A005", "C999", 1000.00, "正常"),      # 客户不存在（孤儿数据）
]

FLOWS = [
    # flow_id, customer_id, amount
    (1, "C001", 10000.00),
    (2, "C001", 5000.00),    # C001 流水汇总 15000，与余额表一致
    (3, "C002", 8200.50),    # C002 一致
    (4, "C003", 2000.00),    # C003 流水汇总 2000，余额表写 2500，对不上
]

BALANCES = [
    ("C001", 15000.00),
    ("C002", 8200.50),
    ("C003", 2500.00),       # 与流水汇总差 500
]


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("demo.db")
    try:
        out.touch(exist_ok=False)
    except FileExistsError:
        raise SystemExit(f"文件已存在，未覆盖：{out}。可直接复用演示库，或指定新路径。")
    with closing(sqlite3.connect(out)) as conn, conn:
        conn.executescript(SCHEMA)
        conn.executemany("INSERT INTO customer VALUES (?,?,?,?,?,?)", CUSTOMERS)
        conn.executemany("INSERT INTO account VALUES (?,?,?,?)", ACCOUNTS)
        conn.executemany("INSERT INTO account_flow VALUES (?,?,?)", FLOWS)
        conn.executemany("INSERT INTO customer_balance VALUES (?,?)", BALANCES)
    print(f"演示数据库已生成：{out}（虚构数据，含故意埋入的不合规记录）")


if __name__ == "__main__":
    main()

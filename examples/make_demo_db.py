"""生成虚构演示库。用法：python examples/make_demo_db.py [输出路径]"""
import sys
from pathlib import Path

# 从源码目录直接运行时，优先使用本项目的演示模块。
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fin_data_check.demo import create_demo


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("demo.db")
    try:
        create_demo(out)
    except FileExistsError:
        raise SystemExit(f"文件已存在，未覆盖：{out}。可直接复用演示库，或指定新路径。")
    print(f"演示数据库已生成：{out}（虚构数据，含故意埋入的不合规记录）")


if __name__ == "__main__":
    main()

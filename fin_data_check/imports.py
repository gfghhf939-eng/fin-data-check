"""把 CSV 和 XLSX 读入一次性 SQLite 数据库。表头行之前的空行不计入数据。"""
from __future__ import annotations

import csv
import io
import math
import re
import sqlite3
import zipfile
from contextlib import closing
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

MAX_BYTES = 32 * 1024 * 1024
MAX_FILES = 32
MAX_ROWS = 250_000
MAX_COLS = 256
MAX_CELLS = 2_000_000


def quote(name: str) -> str:
    if not isinstance(name, str) or not name or "\0" in name:
        raise ValueError("表名和列名必须为非空文本")
    return '"' + name.replace('"', '""') + '"'


def _csv_rows(data: bytes):
    for charset in ("utf-8-sig", "gb18030"):
        try:
            text = data.decode(charset)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("请将 CSV 另存为 UTF-8 或 GB18030 编码")
    if "\0" in text:
        raise ValueError("CSV 含有空字节，请另存为 UTF-8 文本")
    try:
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        for row in reader:
            yield reader.line_num, [x if x != "" else None for x in row]
    except csv.Error as e:
        raise ValueError(f"CSV 第 {reader.line_num} 行格式有误，请检查引号或过长字段") from e


def _excel_cell(cell, allow_percent=False):
    v = cell.value
    if v is None or v == "":
        return None
    if cell.data_type in ("f", "e"):
        raise ValueError(f"{cell.coordinate} 是公式或错误单元格，请复核后粘贴为值再导入")
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == time.min else v.isoformat(sep=" ")
    if isinstance(v, (date, time)):
        return v.isoformat()
    if type(v) is bool:
        return str(v).upper()
    if isinstance(v, (float, int)):
        if not math.isfinite(v) or abs(v) >= 10**15:
            raise ValueError(f"{cell.coordinate} 数字过长或无效，请从原始来源按文本导入长编号和高精度金额")
        fmt = cell.number_format or ""
        if "%" in fmt:
            if allow_percent:
                return format((Decimal(str(v)) * 100).normalize(), "f") + "%"
            raise ValueError(f"{cell.coordinate} 是百分比，请先转换成模板要求的单位，例如 12% 写成 1200 基点")
        if re.fullmatch("0{2,128}", fmt) and int(v) == v:
            return str(int(v)).zfill(len(fmt))
        return str(v)
    return str(v)


def _excel_rows(sheet, allow_percent=False):
    # 部分导出器写错 dimension，不能据此截断尾行或尾列。
    sheet.reset_dimensions()
    for n, row in enumerate(sheet.iter_rows(), 1):
        if n > MAX_ROWS + 1 or len(row) > MAX_COLS:
            raise ValueError(f"工作表超出 {MAX_ROWS} 行或 {MAX_COLS} 列，请删除多余格式或分批导入")
        yield n, [_excel_cell(cell, allow_percent) for cell in row]


def _sheets(filename, data, allow_percent=False):
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        yield Path(filename).stem, _csv_rows(data)
        return
    if suffix != ".xlsx":
        raise ValueError("仅支持 .xlsx 和逗号分隔的 .csv，旧版 .xls 请另存为 .xlsx")
    from openpyxl import load_workbook
    stream = io.BytesIO(data)
    try:
        with zipfile.ZipFile(stream) as z:
            if len(z.infolist()) > 2048 or sum(p.file_size for p in z.infolist()) > 96 * 1024**2:
                raise ValueError("工作簿展开后过大，请拆分文件")
            if "xl/workbook.xml" not in z.namelist():
                raise ValueError("缺少工作簿内容，请另存为 .xlsx")
        with closing(load_workbook(stream, read_only=True, data_only=False, keep_links=False)) as book:
            if len(book.worksheets) > MAX_FILES:
                raise ValueError("最多支持 32 张工作表")
            for sheet in book.worksheets:
                yield sheet.title, _excel_rows(sheet, allow_percent)
    except ValueError:
        raise
    except Exception as e:
        raise ValueError("无法读取工作簿，请检查是否损坏、加密或不是 .xlsx 文件") from e
    finally:
        stream.close()


def _load_table(db, tables, name, rows, budget, *, csv_file):
    name = name.strip()
    if not name or name.lower().startswith("sqlite_") or not name.isprintable():
        raise ValueError("表名为空、含控制字符或使用了 SQLite 保留前缀")
    if name.casefold() in {k.casefold() for k in tables}:
        raise ValueError(f"表名「{name}」重复，请重命名工作表或 CSV 文件")
    header = None
    for n, values in rows:
        if not values or all(x is None for x in values):
            continue
        if not csv_file:
            while values and values[-1] is None:
                values.pop()
        if header is None:
            header = [str(x or "").strip() for x in values]
            if len(header) > MAX_COLS:
                raise ValueError(f"最多支持 {MAX_COLS} 列")
            if any(not c or not c.isprintable() for c in header):
                raise ValueError(f"第 {n} 行表头含空列名或控制字符")
            if len(set(c.casefold() for c in header)) != len(header):
                raise ValueError(f"第 {n} 行表头存在重复列名")
            if len(tables) >= MAX_FILES:
                raise ValueError("一次最多导入 32 张表")
            tables[name] = header
            columns = ", ".join(quote(c) + " TEXT" for c in header)
            db.execute(f"CREATE TABLE {quote(name)} ({columns})")
            add = f"INSERT INTO {quote(name)} VALUES ({','.join('?' for _ in header)})"
            continue
        if len(values) > len(header) or (csv_file and len(values) != len(header)):
            raise ValueError(f"第 {n} 行与表头列数不一致")
        budget[0] += 1
        budget[1] += len(header)
        if budget[0] > MAX_ROWS or budget[1] > MAX_CELLS:
            raise ValueError("一次最多导入 25 万条数据、200 万个单元格，请拆分文件")
        db.execute(add, values + [None] * (len(header) - len(values)))
    if header is None and csv_file:
        raise ValueError("CSV 为空，缺少表头")


def import_files(files: list[tuple[str, bytes]], path: Path, *, allow_percent=False) -> dict:
    if not 1 <= len(files) <= MAX_FILES or sum(len(data) for _, data in files) > MAX_BYTES:
        raise ValueError("请选择 1 至 32 个文件，合计不超过 32 MiB")
    tables, budget = {}, [0, 0]
    path.touch(exist_ok=False)
    try:
        with closing(sqlite3.connect(path)) as db, db:
            for filename, data in files:
                name = ""
                try:
                    with closing(_sheets(filename, data, allow_percent)) as sheets:
                        for name, rows in sheets:
                            _load_table(db, tables, name, rows, budget,
                                        csv_file=filename.lower().endswith(".csv"))
                except ValueError as e:
                    raise ValueError(f"{filename} {name}　{e}") from e
                except Exception as e:
                    raise ValueError(f"{filename} {name}　无法读取数据，请确认格式正确") from e
            if not tables:
                raise ValueError("没有含表头的工作表")
        return tables
    except Exception:
        path.unlink(missing_ok=True)
        raise

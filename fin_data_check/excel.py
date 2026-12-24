"""运行时导出 OOXML 异常清单。源数据始终是纯文本，不能变成 Excel 公式。"""
from __future__ import annotations

from io import BytesIO
import re
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZIP_DEFLATED

from .report import _LABELS

MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006"
_STYLE = f"""<styleSheet xmlns="{_NS}">
<fonts count="2"><font><sz val="11"/><color rgb="FF203B37"/><name val="Microsoft YaHei"/></font>
<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Microsoft YaHei"/></font></fonts>
<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FF096952"/><bgColor indexed="64"/></patternFill></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFEDF7F4"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="3">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center"/></xf>
<xf numFmtId="0" fontId="0" fillId="3" borderId="0" xfId="0" applyFill="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>"""


def _column(i):
    value = ""
    while i:
        i, digit = divmod(i-1, 26)
        value = chr(65 + digit) + value
    return value


def _text(value):
    if isinstance(value, bytes):
        return f"[BLOB · {len(value)} 字节]"
    if value is None:
        return "[NULL]"
    return str(value) if value != "" else "[空字符串]"


def _cell(ref, value, style):
    if type(value) is int:
        return f'<c r="{ref}" s="{style}"><v>{value}</v></c>'
    s = str(value)
    if len(s) > 32767:
        raise ValueError("单个字段超过 Excel 的 32767 字符上限，请缩短字段后重试")
    s = re.sub(r"_(?=x[0-9a-fA-F]{4}_)", "_x005F_", s)
    s = re.sub(r"[\x00-\x08\x0b-\x0d\x0e-\x1f\ufffe\uffff]", lambda m: f"_x{ord(m[0]):04X}_", s)
    return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{escape(s)}</t></is></c>'


def _sheet(archive, name, headers, rows):
    if len(headers) > 512:
        raise ValueError("导出字段合计超过 512 列，请拆分规则后导出")
    with archive.open(name, "w") as output:
        def write(s):
            output.write(s.encode("utf-8"))
        write(f'<worksheet xmlns="{_NS}"><sheetViews><sheetView workbookViewId="0" showGridLines="0">'
              '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
              '</sheetView></sheetViews><cols>')
        widths = {"规则名称": 44, "修复建议": 48, "异常原因": 42, "跳过原因": 42, "issue": 42,
                  "已校验": 15, "跳过": 12, "异常": 12, "单位": 10, "状态": 15,
                  "定位字段": 38, "判定依据": 42, "说明": 56, "结果": 32, "处理备注": 36,
                  "口径或结果": 85, "按日等额本息算法": 34, "复核提示": 42, "实际值（金额为分）": 28}
        widths.update({"复核证据": 55, "可能原因": 35, "候选调整（仅供复核）": 70, "核对建议": 55})
        for i, title in enumerate(headers, 1):
            width = widths.get(title, max(20, min(45, len(title)*2 + 5)))
            write(f'<col min="{i}" max="{i}" width="{width}" customWidth="1"/>')
        write('</cols><sheetData>')
        cols = [_column(i+1) for i in range(len(headers))]

        def row(n, values):
            style = 1 if n == 1 else (2 if n % 2 == 0 else 0)
            write(f'<row r="{n}" ht="{28 if n == 1 else 48}" customHeight="1">')
            for i, value in enumerate(values):
                if value is not None:
                    write(_cell(cols[i]+str(n), value, style))
            write('</row>')

        row(1, headers)
        n = 1
        for n, values in enumerate(rows, 2):
            row(n, values)
        write(f'</sheetData><autoFilter ref="A1:{cols[-1]}{n}"/>'
              '<pageSetup orientation="landscape" fitToWidth="1" fitToHeight="0"/></worksheet>')


def _book(sheets):
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        types = [f'<Types xmlns="{_PKG}/content-types">',
                 '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
                 '<Default Extension="xml" ContentType="application/xml"/>',
                 f'<Override PartName="/xl/workbook.xml" ContentType="{MIME}.main+xml"/>',
                 '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>']
        book = [f'<workbook xmlns="{_NS}" xmlns:r="{_REL}"><bookViews><workbookView/></bookViews><sheets>']
        rels = [f'<Relationships xmlns="{_PKG}/relationships">',
                f'<Relationship Id="style" Type="{_REL}/styles" Target="styles.xml"/>']
        archive.writestr("_rels/.rels", f'<Relationships xmlns="{_PKG}/relationships">'
                         f'<Relationship Id="rId1" Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        archive.writestr("xl/styles.xml", _STYLE)
        for i, (title, headers, rows) in enumerate(sheets, 1):
            path = f"worksheets/sheet{i}.xml"
            types.append(f'<Override PartName="/xl/{path}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
            book.append(f'<sheet name="{title}" sheetId="{i}" r:id="rId{i}"/>')
            rels.append(f'<Relationship Id="rId{i}" Type="{_REL}/worksheet" Target="{path}"/>')
            _sheet(archive, "xl/"+path, headers, rows)
        archive.writestr("[Content_Types].xml", "".join(types)+"</Types>")
        archive.writestr("xl/workbook.xml", "".join(book)+"</sheets></workbook>")
        archive.writestr("xl/_rels/workbook.xml.rels", "".join(rels)+"</Relationships>")
    return output.getvalue()


class IssueExport:
    """与页面样本分开收集。超过限制或执行中断时拒绝产生不完整的清单。"""

    def __init__(self, max_rows=50_000):
        self.max_rows = max_rows
        self.cells = self.chars = 0
        self.issues, self.skips = [], []

    def add(self, result, record, skipped):
        self.cells += len(record)
        self.chars += sum(len(v) if isinstance(v, (str, bytes)) else 20 for v in record.values())
        if (len(self.issues) + len(self.skips) >= self.max_rows or self.cells > 500_000
                or self.chars > 12_000_000):
            raise ValueError("清单过大，请拆分数据或规则后导出")
        (self.skips if skipped else self.issues).append((result, record))

    def xlsx(self, report):
        if report.execution_errors:
            error = next(r.error for r in report.results if r.error)
            raise ValueError(f"校验未完成，无法导出完整清单。{error}")
        if (sum(r.bad_count for r in report.results) != len(self.issues)
                or sum(r.skipped_count for r in report.results) != len(self.skips)):
            raise ValueError("校验数和明细数不一致，请检查筛选条件后重新运行")
        summary = (["规则名称", "状态", "单位", "已校验", "跳过", "异常", "异常原因", "跳过原因", "修复建议"],
                   ([r.rule.name, _LABELS[r.status], r.unit, r.checked_count if r.checked_count is not None else "未知",
                     r.skipped_count, r.bad_count, r.reason, r.skip_reason, r.suggestion] for r in report.results))

        def details(items, skipped):
            cols = list(dict.fromkeys(c for _, data in items for c in data))
            headers = ["规则名称", "状态", "跳过原因" if skipped else "异常原因", "修复建议"]
            headers.extend("原始_"+c if c in headers else c for c in cols)

            def rows():
                for r, data in items:
                    state = "无法复核" if skipped else _LABELS[r.status]
                    reason = r.skip_reason if skipped else str(data.get("issue") or r.reason)
                    yield [r.rule.name, state, reason, r.suggestion,
                           *(_text(data[c]) if c in data else None for c in cols)]
            return headers, rows()

        return _book([("校验概览", *summary), ("异常清单", *details(self.issues, False)),
                      ("无法复核", *details(self.skips, True))])

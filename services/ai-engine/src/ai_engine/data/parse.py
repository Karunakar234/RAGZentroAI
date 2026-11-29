"""CSV and XLSX into tables of strings. Untrusted input: bounded sizes, no formulas evaluated, XML parsed
with defusedxml, ZIP archives checked before reading (entries, total size, encryption)."""

import csv
import io
import re
import zipfile
from dataclasses import dataclass, field

from defusedxml import ElementTree

MAX_BYTES = 20 * 1024 * 1024
MAX_ROWS = 100_000
MAX_COLUMNS = 100
MAX_CELL = 10_000
MAX_SHEETS = 20
MAX_XLSX_UNCOMPRESSED = 200 * 1024 * 1024
MAX_XLSX_ENTRIES = 2_000

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"


class DataFileError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ParsedTable:
    name: str
    headers: list[str]
    rows: list[list[str | None]] = field(default_factory=list)


def _cell(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.replace("\x00", "").strip()
    return value[:MAX_CELL] if value else None


def _table(name: str, raw_rows: list[list[str | None]]) -> ParsedTable | None:
    rows = [r for r in raw_rows if any(c for c in r)]
    if not rows:
        return None
    width = min(MAX_COLUMNS, max(len(r) for r in rows))
    header = [
        (c or "").strip() or f"column {i + 1}" for i, c in enumerate((rows[0] + [None] * width)[:width])
    ]
    body = [(r + [None] * width)[:width] for r in rows[1:]]
    if len(body) > MAX_ROWS:
        raise DataFileError("too_large", f"A table may have at most {MAX_ROWS:,} rows.")
    return ParsedTable(name, header, body)


def parse_csv(data: bytes, name: str) -> list[ParsedTable]:
    if len(data) > MAX_BYTES:
        raise DataFileError("too_large", "Data files may be at most 20 MB.")
    if b"\x00" in data[:65_536]:
        raise DataFileError("content_mismatch", "The file contains binary data, not CSV text.")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DataFileError("content_mismatch", "CSV files must be UTF-8 encoded.") from exc
    sample = text[:65_536]
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    csv.field_size_limit(MAX_CELL * 2)
    rows: list[list[str | None]] = []
    try:
        for i, row in enumerate(csv.reader(io.StringIO(text), dialect)):
            if i > MAX_ROWS + 1:
                raise DataFileError("too_large", f"A table may have at most {MAX_ROWS:,} rows.")
            rows.append([_cell(c) for c in row[: MAX_COLUMNS + 1]])
    except csv.Error as exc:
        raise DataFileError("corrupt_file", "The CSV file could not be read.") from exc
    table = _table(name, rows)
    if table is None:
        raise DataFileError("no_data", "The file contains no rows.")
    return [table]


def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Z]+", ref or "")
    n = 0
    for ch in letters.group(0) if letters else "":
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def parse_xlsx(data: bytes) -> list[ParsedTable]:
    if len(data) > MAX_BYTES:
        raise DataFileError("too_large", "Data files may be at most 20 MB.")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise DataFileError("content_mismatch", "The file is not a valid XLSX workbook.") from exc
    with z:
        infos = z.infolist()
        if len(infos) > MAX_XLSX_ENTRIES or sum(i.file_size for i in infos) > MAX_XLSX_UNCOMPRESSED:
            raise DataFileError("too_large", "The workbook expands to too much data.")
        if any(i.flag_bits & 0x1 for i in infos):
            raise DataFileError("encrypted", "Password-protected workbooks are not supported.")
        names = {i.filename for i in infos}
        if "xl/workbook.xml" not in names:
            raise DataFileError("content_mismatch", "The file is a ZIP archive but not an Excel workbook.")
        try:
            shared: list[str] = []
            if "xl/sharedStrings.xml" in names:
                for si in ElementTree.fromstring(z.read("xl/sharedStrings.xml")).iter(f"{NS}si"):
                    shared.append("".join(t.text or "" for t in si.iter(f"{NS}t")))
            rels: dict[str, str] = {}
            if "xl/_rels/workbook.xml.rels" in names:
                for rel in ElementTree.fromstring(z.read("xl/_rels/workbook.xml.rels")).iter(
                    f"{PKG_REL_NS}Relationship"
                ):
                    rels[rel.get("Id", "")] = rel.get("Target", "")
            tables: list[ParsedTable] = []
            sheets = list(ElementTree.fromstring(z.read("xl/workbook.xml")).iter(f"{NS}sheet"))[:MAX_SHEETS]
            for n, sheet in enumerate(sheets, start=1):
                target = rels.get(sheet.get(f"{REL_NS}id", ""), f"worksheets/sheet{n}.xml").lstrip("/")
                path = target if target.startswith("xl/") else f"xl/{target}"
                if path not in names:
                    continue
                rows: list[list[str | None]] = []
                for row in ElementTree.fromstring(z.read(path)).iter(f"{NS}row"):
                    if len(rows) > MAX_ROWS + 1:
                        raise DataFileError("too_large", f"A table may have at most {MAX_ROWS:,} rows.")
                    cells: list[str | None] = []
                    for c in row.iter(f"{NS}c"):
                        idx = _col_index(c.get("r", "")) if c.get("r") else len(cells)
                        if idx >= MAX_COLUMNS or idx < 0:
                            continue
                        kind, v = c.get("t"), c.find(f"{NS}v")
                        if kind == "s" and v is not None and (v.text or "").isdigit():
                            value: str | None = (
                                shared[int(v.text or 0)] if int(v.text or 0) < len(shared) else None
                            )
                        elif kind == "inlineStr":
                            value = "".join(t.text or "" for t in c.iter(f"{NS}t"))
                        elif kind == "b" and v is not None:
                            value = "true" if v.text == "1" else "false"
                        else:  # numbers and cached formula results (formulas are never evaluated)
                            value = v.text if v is not None else None
                        cells += [None] * (idx - len(cells))
                        cells.append(_cell(value))
                    rows.append(cells)
                table = _table(sheet.get("name") or f"sheet {n}", rows)
                if table is not None:
                    tables.append(table)
        except DataFileError:
            raise
        except Exception as exc:  # defusedxml forbidden constructs, malformed XML, bad indexes
            raise DataFileError("corrupt_file", "The workbook could not be read.") from exc
    if not tables:
        raise DataFileError("no_data", "The workbook contains no rows.")
    return tables


def parse_data_file(data: bytes, filename: str) -> list[ParsedTable]:
    lower = filename.lower()
    stem = filename.rsplit(".", 1)[0]
    if lower.endswith((".csv", ".tsv")):
        return parse_csv(data, stem)
    if lower.endswith(".xlsx"):
        if data.startswith(b"\xd0\xcf\x11\xe0"):  # an OLE container: how Excel stores encrypted workbooks
            raise DataFileError("encrypted", "Password-protected workbooks are not supported.")
        if not data.startswith(b"PK\x03\x04"):
            raise DataFileError("content_mismatch", "The file is not a valid XLSX workbook.")
        return parse_xlsx(data)
    raise DataFileError("unsupported_type", "Data files must be .csv, .tsv or .xlsx.")

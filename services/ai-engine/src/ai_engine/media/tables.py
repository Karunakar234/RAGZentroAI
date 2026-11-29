"""Tables as structured rows: from DOCX (exact) and from PDF text laid out in columns (heuristic)."""

import re
from dataclasses import dataclass, field

MAX_COLUMNS = 20
MAX_ROWS = 2_000
MIN_ROWS = 3  # header + 2 rows
CELL_GAP = re.compile(r"\s{2,}")


@dataclass
class Table:
    header: list[str]
    rows: list[list[str]] = field(default_factory=list)

    def width(self) -> int:
        return len(self.header)

    def render(self, rows: list[list[str]] | None = None) -> str:
        """Markdown-style text: the header is repeated in every chunk of a long table."""

        def line(cells: list[str]) -> str:
            return "| " + " | ".join(c.replace("|", "/") for c in cells) + " |"

        body = rows if rows is not None else self.rows
        return "\n".join([line(self.header), line(["---"] * self.width()), *(line(r) for r in body)])


def from_cells(rows: list[list[str]]) -> Table | None:
    rows = [[" ".join(c.split()) for c in r][:MAX_COLUMNS] for r in rows if any(c.strip() for c in r)][
        :MAX_ROWS
    ]
    if len(rows) < 2:
        return None
    width = max(len(r) for r in rows)
    if width < 2:
        return None
    padded = [r + [""] * (width - len(r)) for r in rows]
    return Table(padded[0], padded[1:])


def find_layout_tables(text: str) -> tuple[str, list[Table]]:
    """In text extracted with its layout kept (columns separated by runs of spaces), find runs of at
    least MIN_ROWS consecutive lines that split into the same number (>= 2) of cells. Returns the text
    without those lines, and the tables. A heuristic: it finds simple grid tables, not merged cells."""
    lines = text.split("\n")
    cells = [[c for c in CELL_GAP.split(line.strip()) if c] for line in lines]
    keep: list[str] = []
    tables: list[Table] = []
    i = 0
    while i < len(lines):
        n = len(cells[i])
        j = i
        while j < len(lines) and n >= 2 and len(cells[j]) == n:
            j += 1
        if n >= 2 and j - i >= MIN_ROWS:
            table = from_cells(cells[i:j])
            if table is not None:
                tables.append(table)
                i = j
                continue
        keep.append(lines[i])
        i += 1
    return "\n".join(keep), tables

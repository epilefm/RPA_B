"""Leitura dos arquivos baixados (e tabelas da página) → DataFrame, tratando CÉLULAS MESCLADAS.

Cada leitor devolve (linhas, mesclas). Mescla = (linha0, col0, linha1, col1), base 0, inclusiva.
`frame_from_rows` então:
  1. preenche a área mesclada com o valor do canto superior esquerdo
     (ex.: a mesma Data/Linha valendo para várias linhas → todas recebem o valor);
  2. reconhece linhas de TÍTULO/GRUPO (uma mescla ocupando quase a largura toda):
     antes do cabeçalho → título (ignorado); depois → vira a coluna "Grupo" das linhas seguintes;
  3. junta cabeçalho em VÁRIOS NÍVEIS ("Quantidade" sobre "Planejada | Realizada" →
     "Quantidade Planejada", "Quantidade Realizada");
  4. remove cabeçalhos repetidos (quebra de página) e linhas de Total/Subtotal.
Formatos: .xlsx · .xls (binário) · "Excel 2003 XML" · .xls que é HTML (colspan/rowspan) · CSV.
"""
from __future__ import annotations

import csv
import io
import re
from html.parser import HTMLParser
from pathlib import Path

import pandas as pd

from ..treatment import unique_columns

Merge = tuple[int, int, int, int]
_TOTAL_ROW = re.compile(r"^(sub\s*-?\s*total|total\s+geral|totais|total|soma|sum)\b", re.I)
XLSX_FULL_LIMIT = 25 * 1024 * 1024   # acima disso lê em modo econômico (sem informação de mescla)


def _blank(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, float) and pd.isna(v))


def _norm(v) -> str:
    return "" if _blank(v) else " ".join(str(v).split())


def _texty(row: list) -> bool:
    """Linha com cara de cabeçalho: só textos (nada de número/data)."""
    vals = [v for v in row if not _blank(v)]
    if len(vals) < 2:
        return False
    texts = sum(1 for v in vals if isinstance(v, str) and not re.fullmatch(r"[-+]?[\d.,]+%?", v.strip()))
    return texts / len(vals) >= 0.8


# =========================================================================== montagem da tabela

def frame_from_rows(rows: list[list], merges: list[Merge] | None = None) -> pd.DataFrame:
    rows = [list(r) if r is not None else [] for r in rows]
    merges = [m for m in (merges or []) if m[0] < len(rows)]
    width = max([len(r) for r in rows] + [m[3] + 1 for m in merges] + [0])
    if width == 0:
        return pd.DataFrame()
    rows = [r + [None] * (width - len(r)) for r in rows]
    original = [list(r) for r in rows]          # antes de preencher (para contar células reais)

    # 1) linhas de título/grupo: uma única mescla horizontal ocupando ≥ 60% da largura
    wide: dict[int, str] = {}
    for r0, c0, r1, c1 in merges:
        if r0 == r1 and (c1 - c0 + 1) >= max(2, 0.6 * width) and not _blank(original[r0][c0]):
            if all(_blank(original[r0][c]) for c in range(width) if not c0 <= c <= c1):
                wide[r0] = _norm(original[r0][c0])

    # 2) preenche as áreas mescladas com o valor do canto superior esquerdo
    for r0, c0, r1, c1 in merges:
        v = original[r0][c0]
        for r in range(r0, min(r1, len(rows) - 1) + 1):
            for c in range(c0, min(c1, width - 1) + 1):
                rows[r][c] = v

    while rows and all(_blank(c) for c in rows[-1]):
        rows.pop()
    if not rows:
        return pd.DataFrame()

    # 3) cabeçalho: 1ª linha "larga" (ignorando títulos mesclados)
    candidates = [i for i in range(min(len(rows), 60)) if i not in wide]
    widths = {i: sum(0 if _blank(c) else 1 for c in rows[i]) for i in candidates}
    maxw = max(widths.values(), default=0)
    if maxw == 0:
        return pd.DataFrame()
    h = next(i for i in candidates if widths[i] >= max(2, 0.6 * maxw) or widths[i] == maxw)

    # 4) cabeçalho em vários níveis: mesclas que começam no cabeçalho indicam linhas de baixo
    h_end = h
    changed = True
    while changed:
        changed = False
        for r0, c0, r1, c1 in merges:
            if not (h <= r0 <= h_end) or r0 in wide:
                continue
            new_end = h_end
            if r1 > r0:                                    # célula de cabeçalho com 2+ linhas
                new_end = max(new_end, r1)
            elif c1 > c0 and r0 == h_end and r0 + 1 < len(rows):
                below = rows[r0 + 1]
                sub = [below[c] for c in range(c0, c1 + 1)]
                # grupo ("Quantidade") com sub-títulos diferentes embaixo
                if _texty(below) and all(not _blank(v) for v in sub) and \
                        len({_norm(v) for v in sub}) > 1 and _norm(sub[0]) != _norm(original[r0][c0]):
                    new_end = max(new_end, r0 + 1)
            if new_end != h_end and new_end < len(rows):
                h_end, changed = new_end, True

    names: list[str] = []
    for c in range(width):
        parts: list[str] = []
        for r in range(h, h_end + 1):
            s = _norm(rows[r][c])
            if s and (not parts or parts[-1] != s):
                parts.append(s)
        names.append(" ".join(parts))
    n = max([c + 1 for c, nm in enumerate(names) if nm] + [0])
    if n == 0:
        return pd.DataFrame()
    header_last = [_norm(rows[h_end][c]) for c in range(n)]

    # 5) dados (com grupo vindo das linhas mescladas de seção)
    data, groups, orig_filled = [], [], []
    group, has_group = None, False
    for r in range(h_end + 1, len(rows)):
        if r in wide:
            group, has_group = wide[r], True
            continue
        row = rows[r][:n]
        if all(_blank(c) for c in row):
            continue
        if [_norm(c) for c in row] == header_last:
            continue   # cabeçalho repetido (quebra de página)
        data.append(row)
        groups.append(group)
        orig_filled.append(sum(0 if _blank(c) else 1 for c in original[r][:n]))

    # 6) linhas de Total / Subtotal não são registros
    keep = []
    for i, row in enumerate(data):
        first = next((_norm(c) for c in row if not _blank(c)), "")
        keep.append(not (_TOTAL_ROW.match(first) and orig_filled[i] < n))
    data = [r for r, k in zip(data, keep) if k]
    groups = [g for g, k in zip(groups, keep) if k]

    cols = unique_columns([nm or f"coluna_{i + 1}" for i, nm in enumerate(names[:n])])
    df = pd.DataFrame(data, columns=cols, dtype=object)
    if has_group:
        df.insert(0, unique_columns(["Grupo"] + cols)[0], groups)
    return df.infer_objects()


# =========================================================================== leitores

def _xlsx_grid(raw: bytes) -> tuple[list[list], list[Merge]]:
    from openpyxl import load_workbook
    full = len(raw) <= XLSX_FULL_LIMIT
    wb = load_workbook(io.BytesIO(raw), read_only=not full, data_only=True)
    ws = max(wb.worksheets, key=lambda s: s.max_row or 0)
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    merges: list[Merge] = []
    if full:
        merges = [(m.min_row - 1, m.min_col - 1, m.max_row - 1, m.max_col - 1) for m in ws.merged_cells.ranges]
    return rows, merges


def _xls_grid(raw: bytes) -> tuple[list[list], list[Merge]]:
    import xlrd
    try:
        book = xlrd.open_workbook(file_contents=raw, formatting_info=True)
    except Exception:  # noqa: BLE001 - alguns .xls não suportam formatting_info
        book = xlrd.open_workbook(file_contents=raw)
    sheet = max(book.sheets(), key=lambda s: s.nrows)
    rows = []
    for r in range(sheet.nrows):
        row = []
        for c in range(sheet.ncols):
            cell = sheet.cell(r, c)
            if cell.ctype == xlrd.XL_CELL_DATE:
                try:
                    row.append(xlrd.xldate_as_datetime(cell.value, book.datemode))
                    continue
                except Exception:  # noqa: BLE001
                    pass
            row.append(None if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK) else cell.value)
        rows.append(row)
    merges = [(rlo, clo, rhi - 1, chi - 1) for rlo, rhi, clo, chi in getattr(sheet, "merged_cells", [])]
    return rows, merges


def spreadsheetml_grid(raw: bytes) -> tuple[list[list], list[Merge]]:
    """'Excel 2003 XML': ss:Index pula colunas; ss:MergeAcross / ss:MergeDown são as mesclas."""
    import xml.etree.ElementTree as ET
    ns = "{urn:schemas-microsoft-com:office:spreadsheet}"
    root = ET.fromstring(raw)
    best: tuple[list[list], list[Merge]] = ([], [])
    for table in root.iter(f"{ns}Table"):
        grid: dict[tuple[int, int], object] = {}
        taken: set[tuple[int, int]] = set()
        merges: list[Merge] = []
        r = -1
        for row in table.iter(f"{ns}Row"):
            idx = row.get(f"{ns}Index")
            r = int(idx) - 1 if idx and idx.isdigit() else r + 1
            c = 0
            for cell in row.iter(f"{ns}Cell"):
                cidx = cell.get(f"{ns}Index")
                if cidx and cidx.isdigit():
                    c = int(cidx) - 1
                while (r, c) in taken:
                    c += 1
                data = cell.find(f"{ns}Data")
                grid[(r, c)] = data.text if data is not None else None
                across = int(cell.get(f"{ns}MergeAcross", "0") or 0)
                down = int(cell.get(f"{ns}MergeDown", "0") or 0)
                for i in range(down + 1):
                    for j in range(across + 1):
                        taken.add((r + i, c + j))
                if across or down:
                    merges.append((r, c, r + down, c + across))
                c += across + 1
        if not grid:
            continue
        nrows = max(k[0] for k in grid) + 1
        ncols = max(k[1] for k in grid) + 1
        rows = [[grid.get((i, j)) for j in range(ncols)] for i in range(nrows)]
        if len(rows) > len(best[0]):
            best = (rows, merges)
    return best


class _TableParser(HTMLParser):
    """Tabelas HTML com colspan/rowspan expandidos em grade (senão as colunas se deslocam)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[tuple[str, int, int]]]] = []
        self._stack: list[list[list[tuple[str, int, int]]]] = []
        self._row: list | None = None
        self._cell: list[str] | None = None
        self._span = (1, 1)

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            t: list = []
            self.tables.append(t)
            self._stack.append(t)
        elif tag == "tr" and self._stack:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            a = dict(attrs)

            def num(k):
                try:
                    return max(1, int(str(a.get(k) or "1").strip() or 1))
                except ValueError:
                    return 1
            self._cell, self._span = [], (num("rowspan"), num("colspan"))
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append((" ".join("".join(self._cell).split()), *self._span))
            self._cell = None
        elif tag == "tr" and self._row is not None and self._stack:
            self._stack[-1].append(self._row)
            self._row = None
        elif tag == "table" and self._stack:
            self._stack.pop()

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def _spans_to_grid(table: list[list[tuple[str, int, int]]]) -> tuple[list[list], list[Merge]]:
    grid: dict[tuple[int, int], object] = {}
    taken: set[tuple[int, int]] = set()
    merges: list[Merge] = []
    for r, row in enumerate(table):
        c = 0
        for text, rs, cs in row:
            while (r, c) in taken:
                c += 1
            grid[(r, c)] = text
            for i in range(rs):
                for j in range(cs):
                    taken.add((r + i, c + j))
            if rs > 1 or cs > 1:
                merges.append((r, c, r + rs - 1, c + cs - 1))
            c += cs
    if not grid:
        return [], []
    nrows = max(max(k[0] for k in taken), len(table) - 1) + 1
    ncols = max(k[1] for k in taken) + 1
    return [[grid.get((i, j)) for j in range(ncols)] for i in range(nrows)], merges


def html_grid(text: str) -> tuple[list[list], list[Merge]]:
    p = _TableParser()
    p.feed(text)
    if not p.tables:
        return [], []
    return _spans_to_grid(max(p.tables, key=len))


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def guess_delimiter(text: str) -> str:
    """Escolhe o separador que dá o MESMO número de colunas no maior número de linhas.
    (Contar caracteres erra quando a vírgula também é decimal: '1,5;2,3'.)"""
    lines = [ln for ln in text.splitlines() if ln.strip()][:40]
    best, best_score = ";", -1
    for d in (";", "\t", ",", "|"):          # empate → preferência pt-BR
        counts = [len(r) for r in csv.reader(io.StringIO("\n".join(lines)), delimiter=d)]
        if not counts:
            continue
        common = max(set(counts), key=counts.count)
        if common < 2:
            continue
        score = counts.count(common)
        if score > best_score:
            best, best_score = d, score
    return best


def read_file(path: Path) -> pd.DataFrame:
    """Lê o arquivo baixado: .xlsx, .xls (binário, XML 2003 ou HTML disfarçado) ou CSV/TXT."""
    raw = path.read_bytes()
    if raw[:2] == b"PK":
        return frame_from_rows(*_xlsx_grid(raw))
    if raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return frame_from_rows(*_xls_grid(raw))
    text = _decode(raw)
    if "urn:schemas-microsoft-com:office:spreadsheet" in text[:5000]:
        return frame_from_rows(*spreadsheetml_grid(raw))
    if "<table" in text[:200000].lower():
        rows, merges = html_grid(text)
        if rows:
            return frame_from_rows(rows, merges)
    return frame_from_rows(list(csv.reader(io.StringIO(text), delimiter=guess_delimiter(text))))


_PAGE_TABLE_JS = """el => {
  const t = el.tagName === 'TABLE' ? el : el.querySelector('table');
  if (!t) return {rows: [], merges: []};
  const grid = [], merges = [];
  [...t.rows].forEach((tr, r) => {
    grid[r] = grid[r] || [];
    let c = 0;
    [...tr.cells].forEach(cell => {
      while (grid[r][c] !== undefined) c++;
      const rs = Math.max(1, cell.rowSpan || 1), cs = Math.max(1, cell.colSpan || 1);
      for (let i = 0; i < rs; i++) for (let j = 0; j < cs; j++) {
        grid[r + i] = grid[r + i] || [];
        grid[r + i][c + j] = (i === 0 && j === 0) ? cell.innerText.trim() : null;
      }
      if (rs > 1 || cs > 1) merges.push([r, c, r + rs - 1, c + cs - 1]);
      c += cs;
    });
  });
  return {rows: grid.map(row => Array.from(row, v => v === undefined ? null : v)), merges};
}"""


def read_page_table(locator) -> pd.DataFrame:
    """Tabela da tela, respeitando colspan/rowspan (cabeçalhos agrupados, células mescladas)."""
    res = locator.evaluate(_PAGE_TABLE_JS)
    return frame_from_rows(res.get("rows", []), [tuple(m) for m in res.get("merges", [])])

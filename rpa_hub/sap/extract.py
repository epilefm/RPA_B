"""Extração de dados da tela do SAP → pandas.DataFrame.

Métodos:
  grid_export  exporta a grade ALV para arquivo local (rápido p/ grandes volumes)
  grid_direct  lê célula a célula pela API de scripting (sem arquivos)
  list_pc      relatórios em lista clássica (%pc → arquivo local)
  table        GuiTableControl (tabelas de tela, ex.: itens de documento)
  auto         detecta: grade → exporta (fallback leitura direta); senão lista
"""
from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path

import pandas as pd

from ..models import ExtractConfig
from ..paths import temp_dir
from .gui import Log, SapError, children, find, status_bar, wait_idle

_CONTAINER_TYPES = {
    "GuiMainWindow", "GuiModalWindow", "GuiUserArea", "GuiContainerShell", "GuiCustomControl",
    "GuiSplitterShell", "GuiSimpleContainer", "GuiScrollContainer", "GuiDockShell",
    "GuiTabStrip", "GuiTab", "GuiShell", "GuiSplitter", "GuiBox",
}

FORMAT_RADIO = ("wnd[1]/usr/subSUBSCREEN_STEPLOOP:SAPLSPO5:0150/sub:SAPLSPO5:0150/"
                "radSPOPLI-SELFLAG[0,0]")   # 0,0 = "Não convertido"


# --------------------------------------------------------------------------- localizar

def find_grid(session, target: str = ""):
    if target:
        obj = find(session, target, 10)
        return obj if obj is not None and _is_grid(obj) else None
    stack = [find(session, "wnd[0]")]
    while stack:
        obj = stack.pop()
        if obj is None:
            continue
        if _is_grid(obj):
            return obj
        try:
            if obj.Type not in _CONTAINER_TYPES:
                continue
        except Exception:
            continue
        stack.extend(reversed(children(obj)))
    return None


def _is_grid(obj) -> bool:
    try:
        return obj.Type == "GuiShell" and obj.SubType == "GridView"
    except Exception:
        return False


def _is_table(obj) -> bool:
    try:
        return obj.Type == "GuiTableControl"
    except Exception:
        return False


def find_table_control(session, target: str = ""):
    if target:
        obj = find(session, target, 10)
        return obj if obj is not None and _is_table(obj) else None
    usr = find(session, "wnd[0]/usr")
    stack = children(usr) if usr is not None else []
    while stack:
        obj = stack.pop()
        if _is_table(obj):
            return obj
        try:
            if obj.Type in _CONTAINER_TYPES:
                stack.extend(children(obj))
        except Exception:
            continue
    return None


# --------------------------------------------------------------------------- arquivo local

def _save_local_file(session, log: Log) -> Path:
    """Responde aos pop-ups 'Gravar lista em arquivo' e devolve o caminho gerado."""
    wait_idle(session)
    radio = find(session, FORMAT_RADIO, 10)
    if radio is not None:
        radio.select()
        session.findById("wnd[1]/tbar[0]/btn[0]").press()
        wait_idle(session)
    path_field = find(session, "wnd[1]/usr/ctxtDY_PATH", 15)
    if path_field is None:
        _, text = status_bar(session)
        raise SapError(f"A janela de salvar arquivo do SAP não apareceu. {text}")
    folder = temp_dir()
    name = f"sap_{uuid.uuid4().hex[:10]}.txt"
    out = folder / name
    path_field.text = str(folder) + "\\"
    session.findById("wnd[1]/usr/ctxtDY_FILENAME").text = name
    enc = find(session, "wnd[1]/usr/ctxtDY_FILE_ENCODING")
    if enc is not None:
        try:
            enc.text = "4110"   # UTF-8
        except Exception:
            pass
    session.findById("wnd[1]/tbar[0]/btn[0]").press()   # Gerar
    wait_idle(session)
    # espera o arquivo terminar de ser escrito
    deadline, last = time.time() + 300, -1
    while time.time() < deadline:
        if out.exists():
            size = out.stat().st_size
            if size == last and size > 0:
                break
            last = size
        time.sleep(0.6)
    if not out.exists():
        raise SapError("O SAP não gerou o arquivo de exportação (verifique a segurança do SAP "
                       "GUI: permitir acesso a arquivos na pasta do RPA Hub).")
    log("info", f"Arquivo exportado ({out.stat().st_size / 1024:.0f} KB)")
    return out


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            txt = raw.decode(enc)
            if enc == "utf-16" and "|" not in txt and "\t" not in txt:
                continue
            return txt
        except UnicodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def parse_text_export(text: str) -> pd.DataFrame:
    """Interpreta o formato 'não convertido' (|col|col|) e 'texto com tabulação'."""
    header: list[str] | None = None
    rows: list[list[str]] = []
    for line in text.splitlines():
        s = line.rstrip("\r\n")
        if not s.strip():
            continue
        stripped = s.strip()
        if stripped.startswith("|"):
            if set(stripped) <= set("|-+ "):
                continue
            cells = stripped.strip("|").split("|")
        elif "\t" in s:
            cells = s.split("\t")
            if len([c for c in cells if c.strip()]) < 1:
                continue
        else:
            continue
        cells = [c.strip() for c in cells]
        if header is None:
            if len(cells) < 2 and "\t" not in s and "|" not in stripped[1:]:
                continue
            header = cells
            continue
        if cells == header:          # cabeçalho repetido a cada página
            continue
        if len(cells) < len(header):
            cells += [""] * (len(header) - len(cells))
        elif len(cells) > len(header):
            if any(c for c in cells[len(header):]):
                continue             # linha de outro bloco (lista hierárquica)
            cells = cells[:len(header)]
        rows.append(cells)
    if header is None:
        return pd.DataFrame()
    from ..treatment import unique_columns
    return pd.DataFrame(rows, columns=unique_columns(header), dtype=object)


# --------------------------------------------------------------------------- métodos

def grid_export(session, grid, log: Log) -> pd.DataFrame:
    try:
        grid.pressToolbarContextButton("&MB_EXPORT")
        grid.selectContextMenuItem("&PC")
    except Exception:
        log("info", "Botão de exportar não disponível — usando %pc")
        session.findById("wnd[0]/tbar[0]/okcd").text = "%pc"
        session.findById("wnd[0]").sendVKey(0)
    path = _save_local_file(session, log)
    try:
        return parse_text_export(_read_text(path))
    finally:
        _cleanup(path)


def grid_direct(grid, log: Log, max_rows: int = 0,
                stop: threading.Event | None = None) -> pd.DataFrame:
    try:
        cols = [str(c) for c in grid.ColumnOrder]
    except Exception:
        order = grid.ColumnOrder
        cols = [str(order.ElementAt(i)) for i in range(order.Count)]
    titles = []
    for c in cols:
        title = c
        for getter in (lambda: grid.GetDisplayedColumnTitle(c),
                       lambda: grid.GetColumnTitles(c)[0]):
            try:
                t = getter()
                if t:
                    title = str(t)
                    break
            except Exception:
                continue
        titles.append(title)
    total = int(grid.RowCount)
    if max_rows:
        total = min(total, max_rows)
    visible = max(int(getattr(grid, "VisibleRowCount", 0) or 0), 20)
    log("info", f"Lendo {total} linhas × {len(cols)} colunas direto da grade…")
    data = []
    for r in range(total):
        if r % visible == 0:
            if stop is not None and stop.is_set():
                break
            grid.firstVisibleRow = r
        data.append([grid.GetCellValue(r, c) for c in cols])
    from ..treatment import unique_columns
    return pd.DataFrame(data, columns=unique_columns(titles), dtype=object)


def list_pc(session, log: Log) -> pd.DataFrame | None:
    session.findById("wnd[0]/tbar[0]/okcd").text = "%pc"
    session.findById("wnd[0]").sendVKey(0)
    wait_idle(session)
    if find(session, "wnd[1]", 5) is None:
        return None
    path = _save_local_file(session, log)
    try:
        return parse_text_export(_read_text(path))
    finally:
        _cleanup(path)


def table_control(session, tbl, log: Log, max_rows: int = 0) -> pd.DataFrame:
    tbl_id = tbl.Id.split("/app/")[-1]
    tbl_id = tbl_id[tbl_id.index("wnd["):] if "wnd[" in tbl_id else tbl_id
    cols = tbl.Columns
    titles = [str(cols.ElementAt(i).Title or f"col{i}") for i in range(cols.Count)]
    total = int(tbl.RowCount)
    if max_rows:
        total = min(total, max_rows)
    visible = int(tbl.VisibleRowCount) or 1
    data, r = [], 0
    log("info", f"Lendo table control: {total} linhas…")
    while r < total:
        tbl.VerticalScrollbar.Position = r
        wait_idle(session)
        tbl = session.findById(tbl_id)
        for i in range(visible):
            if r + i >= total:
                break
            row = []
            for c in range(len(titles)):
                try:
                    row.append(str(tbl.GetCell(i, c).Text))
                except Exception:
                    row.append("")
            data.append(row)
        r += visible
    from ..treatment import unique_columns
    return pd.DataFrame(data, columns=unique_columns(titles), dtype=object)


def _cleanup(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _close_info_popup(session, log: Log) -> str:
    wnd = find(session, "wnd[1]")
    if wnd is None:
        return ""
    from .gui import _popup_text
    text = _popup_text(session)
    log("warn", f"Pop-up do SAP: {text}")
    try:
        wnd.sendVKey(0)
        wait_idle(session)
    except Exception:
        pass
    return text


def extract(session, cfg: ExtractConfig, log: Log,
            stop: threading.Event | None = None) -> tuple[pd.DataFrame, str]:
    """Retorna (dados, observação)."""
    if cfg.method == "none":
        return pd.DataFrame(), "Sem extração configurada"
    note = _close_info_popup(session, log)
    method = cfg.method
    if method in ("auto", "grid_export", "grid_direct"):
        grid = find_grid(session, cfg.target)
        if grid is not None:
            if method == "grid_direct":
                return grid_direct(grid, log, cfg.max_rows, stop), ""
            try:
                log("info", "Grade ALV encontrada — exportando…")
                return grid_export(session, grid, log), ""
            except Exception as exc:  # noqa: BLE001
                log("warn", f"Exportação falhou ({exc}); lendo direto da grade…")
                if find(session, "wnd[1]"):
                    try:
                        session.findById("wnd[1]").close()
                    except Exception:
                        pass
                return grid_direct(grid, log, cfg.max_rows, stop), ""
        if method != "auto":
            _, text = status_bar(session)
            return pd.DataFrame(), note or text or "Nenhuma grade ALV na tela (sem dados?)"
    if method in ("auto", "table"):
        tbl = find_table_control(session, cfg.target if method == "table" else "")
        if tbl is not None:
            return table_control(session, tbl, log, cfg.max_rows), ""
        if method == "table":
            return pd.DataFrame(), "Table control não encontrado"
    _, text = status_bar(session)
    df = list_pc(session, log)
    if df is None:
        return pd.DataFrame(), note or text or "Nenhum dado na tela para extrair"
    return df, ""

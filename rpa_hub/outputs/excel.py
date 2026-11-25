"""Gravação em Excel com cabeçalho formatado, filtro, painel congelado e larguras ajustadas."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from ..variables import render_filename


def write_excel(df: pd.DataFrame, folder: str, pattern: str, robot_name: str,
                overwrite: bool) -> tuple[Path, str]:
    """Retorna (caminho, aviso)."""
    out_dir = Path(folder)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = render_filename(pattern if not overwrite or pattern else "{robo}", robot_name)
    if not name.lower().endswith(".xlsx"):
        name += ".xlsx"
    path = out_dir / name
    warning = ""
    if path.exists() and not overwrite:
        path = path.with_stem(f"{path.stem}_{datetime.now():%H%M%S}")
    try:
        _write(df, path, robot_name)
    except PermissionError:
        # arquivo aberto no Excel → grava ao lado em vez de falhar
        alt = path.with_stem(f"{path.stem}_{datetime.now():%Y%m%d_%H%M%S}")
        _write(df, alt, robot_name)
        warning = f"'{path.name}' estava aberto no Excel — salvo como '{alt.name}'."
        path = alt
    return path, warning


def _write(df: pd.DataFrame, path: Path, sheet: str) -> None:
    sheet_name = (sheet[:31] or "Dados").translate(str.maketrans({c: "_" for c in "[]:*?/\\"}))
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=sheet_name)
        ws = writer.sheets[sheet_name]
        header_fill = PatternFill("solid", fgColor="1F3A5F")
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill
            cell.alignment = Alignment(vertical="center")
        ws.freeze_panes = "A2"
        if ws.max_row > 1 and ws.max_column > 0:
            ws.auto_filter.ref = ws.dimensions
        sample = df.head(300)
        for idx, col in enumerate(df.columns, start=1):
            lengths = [len(str(col))] + [len(str(v)) for v in sample[col].tolist() if v is not None]
            ws.column_dimensions[get_column_letter(idx)].width = min(max(lengths) + 2, 60)
            values = sample[col].dropna().tolist()[:50]
            if pd.api.types.is_datetime64_any_dtype(df[col]) or (values and all(hasattr(v, "year") for v in values)):
                # com hora diferente de 00:00 mostra também a hora (antes a hora sumia)
                has_time = any(getattr(v, "hour", 0) or getattr(v, "minute", 0) or getattr(v, "second", 0)
                               for v in values)
                fmt = "DD/MM/YYYY HH:MM:SS" if has_time else "DD/MM/YYYY"
                if has_time:
                    ws.column_dimensions[get_column_letter(idx)].width = max(
                        ws.column_dimensions[get_column_letter(idx)].width or 0, 20)
                for row in ws.iter_rows(min_row=2, min_col=idx, max_col=idx):
                    row[0].number_format = fmt

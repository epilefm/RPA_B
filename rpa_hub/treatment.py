"""Tratamento automático dos dados que vêm do SAP — elimina o "tratar no Excel".

- Remove espaços, colunas vazias e linhas totalmente vazias
- Converte números no formato SAP (1.234,56 · 1,234.56 · 150- negativo)
- Converte datas (23.11.2026 · 23/11/2026 · 2026-11-23)
- Mantém códigos com zeros à esquerda como texto (material 000000000012345)
- Gera nomes de coluna seguros para banco de dados
"""
from __future__ import annotations

import re
import unicodedata

import pandas as pd

from .models import ExtractConfig

_NUM_COMMA = re.compile(r"^-?\d{1,3}(\.\d{3})*(,\d+)?-?$|^-?\d+(,\d+)?-?$")
_NUM_DOT = re.compile(r"^-?\d{1,3}(,\d{3})*(\.\d+)?-?$|^-?\d+(\.\d+)?-?$")
_DATE_PATTERNS = [
    (re.compile(r"^\d{2}\.\d{2}\.\d{4}$"), "%d.%m.%Y"),
    (re.compile(r"^\d{2}/\d{2}/\d{4}$"), "%d/%m/%Y"),
    (re.compile(r"^\d{4}-\d{2}-\d{2}$"), "%Y-%m-%d"),
    (re.compile(r"^\d{2}-\d{2}-\d{4}$"), "%d-%m-%Y"),
]


def unique_columns(cols: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for c in cols:
        c = (str(c).strip() or "coluna")
        if c in seen:
            seen[c] += 1
            out.append(f"{c}_{seen[c]}")
        else:
            seen[c] = 1
            out.append(c)
    return out


def db_column_name(name: str) -> str:
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    s = re.sub(r"[^0-9a-zA-Z]+", "_", s).strip("_").lower()
    if not s:
        s = "coluna"
    if s[0].isdigit():
        s = f"c_{s}"
    return s[:60]


def db_columns(cols: list[str]) -> list[str]:
    return unique_columns([db_column_name(c) for c in cols])


def _to_number(value: str, decimal_sep: str):
    v = value.strip().replace(" ", "").removesuffix("%")   # "90%" → 90 (o número que aparece na tela)
    neg = v.endswith("-")
    if neg:
        v = "-" + v[:-1].lstrip("-")
    if decimal_sep == ",":
        v = v.replace(".", "").replace(",", ".")
    else:
        v = v.replace(",", "")
    return float(v)


def _convert_numeric(series: pd.Series, decimal_sep: str) -> pd.Series:
    values = series.dropna().astype(str).str.strip()
    values = values[values != ""]
    if values.empty:
        return series
    pattern = _NUM_COMMA if decimal_sep == "," else _NUM_DOT
    # códigos com zero à esquerda (ex.: 000123) continuam texto
    if values.str.match(r"^0\d+$").any():
        return series
    if not values.map(lambda x: bool(pattern.match(x.replace(" ", "").removesuffix("%")))).all():
        return series
    converted = series.map(
        lambda x: None if _blank(x) else _to_number(str(x), decimal_sep))
    converted = pd.Series(pd.to_numeric(converted, errors="coerce"), index=series.index)
    nonnull = converted.dropna()
    if not nonnull.empty and (nonnull % 1 == 0).all() and nonnull.abs().max() < 2**53:
        return converted.astype("Int64")
    return converted


def _convert_dates(series: pd.Series) -> pd.Series:
    values = series.dropna().astype(str).str.strip()
    values = values[(values != "") & (values != "00.00.0000")]
    if values.empty:
        return series
    for rx, fmt in _DATE_PATTERNS:
        if values.map(lambda x: bool(rx.match(x))).all():
            cleaned = [None if _blank(x) or str(x).strip() == "00.00.0000" else str(x).strip()
                       for x in series.tolist()]
            parsed = pd.to_datetime(pd.Series(cleaned, index=series.index, dtype=object),
                                    format=fmt, errors="coerce")
            return pd.Series([d.date() if not pd.isna(d) else None for d in parsed],
                             index=series.index, dtype=object)
    return series


def _blank(x) -> bool:
    if x is None:
        return True
    if isinstance(x, str):
        return x.strip() == ""
    try:
        return bool(pd.isna(x))
    except (TypeError, ValueError):
        return False


def _is_text(s: pd.Series) -> bool:
    return s.dtype == object or pd.api.types.is_string_dtype(s)


def clean(df: pd.DataFrame, cfg: ExtractConfig, decimal_sep: str = ",") -> pd.DataFrame:
    if df is None or df.empty:
        return df if df is not None else pd.DataFrame()
    df = df.copy()
    df.columns = unique_columns([str(c) for c in df.columns])
    # trabalha tudo como 'object' (pandas 3 usa dtype 'str' por padrão)
    for col in df.columns:
        if _is_text(df[col]):
            s = pd.Series([None if _blank(x) else x for x in df[col].tolist()],
                          index=df.index, dtype=object)
            if cfg.strip_text:
                s = s.map(lambda x: x.strip() if isinstance(x, str) else x)
            df[col] = s
    if cfg.drop_empty_columns:
        empty = [c for c in df.columns if all(_blank(x) for x in df[c].tolist())]
        df = df.drop(columns=empty)
    # remove linhas 100% vazias
    if len(df.columns):
        mask = df.apply(lambda r: all(_blank(v) for v in r), axis=1).astype(bool)
        df = df[~mask].reset_index(drop=True)
    for col in df.columns:
        s = df[col]
        if not _is_text(s):
            continue
        if cfg.convert_dates:
            new = _convert_dates(s)
            if new is not s:
                df[col] = new
                continue
        if cfg.convert_numbers:
            df[col] = _convert_numeric(s, decimal_sep)
    return df

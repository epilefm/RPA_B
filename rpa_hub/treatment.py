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

from .models import ColumnRule, ExtractConfig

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


# --------------------------------------------------------------------------- escolha de colunas

RESERVED_COLUMNS = {"coletado_em", "criado_em", "atualizado_em"}   # colunas de controle do robô

_DATETIME_FORMATS = ["%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M",
                     "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M",
                     "%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"]


def _parse_number(v, decimal_sep: str):
    if _blank(v) or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    try:
        return _to_number(s, decimal_sep)
    except ValueError:
        try:
            return float(s.replace(" ", "").replace(",", "."))
        except ValueError:
            return None


def _parse_datetime(v):
    from datetime import date, datetime
    if _blank(v):
        return None
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime(v.year, v.month, v.day)
    s = str(v).strip()
    if s in ("00.00.0000", "00/00/0000"):
        return None
    for fmt in _DATETIME_FORMATS:
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    try:
        ts = pd.to_datetime(s, dayfirst=True, errors="coerce")
    except (ValueError, TypeError):
        return None
    return None if pd.isna(ts) else ts.to_pydatetime()


def _as_text(v):
    from datetime import date, datetime
    if _blank(v):
        return None
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, datetime):   # inclui pd.Timestamp
        return v.strftime("%d/%m/%Y %H:%M:%S") if (v.hour or v.minute or v.second) else v.strftime("%d/%m/%Y")
    if isinstance(v, date):
        return v.strftime("%d/%m/%Y")
    return str(v)


def convert_type(s: pd.Series, typ: str, decimal_sep: str = ",") -> pd.Series:
    """Força o tipo escolhido pelo usuário; o que não converter fica vazio (nunca derruba o robô)."""
    if typ in ("", "auto"):
        return s
    vals = s.tolist()
    if typ == "text":
        return pd.Series([_as_text(v) for v in vals], index=s.index, dtype=object)
    if typ in ("int", "number"):
        nums = pd.Series(pd.to_numeric(pd.Series([_parse_number(v, decimal_sep) for v in vals],
                                                 index=s.index, dtype=object), errors="coerce"),
                         index=s.index)
        if typ == "int":
            nums = nums.round()
            ok = nums.dropna()
            if len(ok) and ok.abs().max() >= 2**53:
                return nums
            return nums.astype("Int64")
        return nums.astype("float64")
    if typ == "date":
        parsed = [_parse_datetime(v) for v in vals]
        return pd.Series([d.date() if d is not None else None for d in parsed], index=s.index, dtype=object)
    if typ == "datetime":
        parsed = [_parse_datetime(v) for v in vals]
        return pd.Series(pd.to_datetime(pd.Series(parsed, index=s.index, dtype=object), errors="coerce"),
                         index=s.index)
    return s


def _match_source(rule_source: str, cols: list[str], by_norm: dict[str, str]) -> str | None:
    """Acha a coluna mesmo se o sistema mudou maiúsculas, acento ou espaços no cabeçalho."""
    if rule_source in cols:
        return rule_source
    return by_norm.get(db_column_name(rule_source))


def apply_columns(df: pd.DataFrame, rules: list[ColumnRule], new_policy: str = "ignore",
                  decimal_sep: str = ",", seen: list[str] | None = None
                  ) -> tuple[pd.DataFrame, list[tuple[str, str]]]:
    """Monta o resultado final com as colunas escolhidas, na ordem, com o nome e o tipo definidos.

    `seen` = todas as colunas que vieram do sistema (inclusive as vazias que o tratamento removeu).
    Retorna (df, avisos) — avisos são (nível, mensagem) para o log do robô."""
    notes: list[tuple[str, str]] = []
    if df is None or not rules:
        return (df if df is not None else pd.DataFrame()), notes
    cols = [str(c) for c in df.columns]
    by_norm: dict[str, str] = {}
    for c in cols:
        by_norm.setdefault(db_column_name(c), c)
    seen_norm = {db_column_name(c) for c in (seen or [])} | set(by_norm)

    used: set[str] = set()
    parts: list[tuple[str, pd.Series]] = []
    missing: list[str] = []
    for rule in rules:
        src = _match_source(rule.source, cols, by_norm)
        if src:
            used.add(src)
        if not rule.keep:
            continue
        if src is not None:
            s = df[src]
        else:
            s = pd.Series([None] * len(df), index=df.index, dtype=object)
            if db_column_name(rule.source) not in seen_norm:
                missing.append(rule.source)
        parts.append((rule.final_name, convert_type(s, rule.type, decimal_sep)))

    new = [c for c in cols if c not in used]
    if new:
        shown = ", ".join(new[:8]) + (f" e mais {len(new) - 8}" if len(new) > 8 else "")
        if new_policy == "include":
            parts += [(c, df[c]) for c in new]
            notes.append(("info", f"Coluna(s) nova(s) incluída(s) no final: {shown}"))
        else:
            notes.append(("info", f"{len(new)} coluna(s) que não estão na sua escolha foram ignoradas: {shown}. "
                                  "Para salvar alguma, abra Destino → Escolher colunas."))
    if missing:
        notes.append(("warn", "Coluna(s) escolhida(s) não vieram nesta coleta e ficaram vazias: "
                              + ", ".join(missing[:8])
                              + ". O layout ou a variante mudou no sistema?"))
    if not parts:
        notes.append(("warn", "Nenhuma coluna marcada para salvar — abra Destino → Escolher colunas."))
        return pd.DataFrame(), notes
    names = unique_columns([n for n, _ in parts])
    out = pd.DataFrame({n: s.reset_index(drop=True) for n, (_, s) in zip(names, parts)})
    return out, notes


def duplicate_db_names(names: list[str]) -> dict[str, list[str]]:
    """Nomes diferentes que viram a MESMA coluna no banco (ex.: 'Qtd.' e 'qtd')."""
    groups: dict[str, list[str]] = {}
    for n in names:
        groups.setdefault(db_column_name(n), []).append(n)
    return {k: v for k, v in groups.items() if len(v) > 1}

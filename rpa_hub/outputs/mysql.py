"""Gravação direta no MySQL — cria a tabela sozinho e ajusta colunas novas.

Modos:
  replace  apaga e regrava na MESMA transação (quem consulta nunca vê a tabela vazia)
  append   acumula (histórico) — use a coluna coletado_em para filtrar a última carga
  upsert   INSERT … ON DUPLICATE KEY UPDATE pelas colunas-chave
           (criado_em / atualizado_em / coletado_em; opcional: apagar o que sumiu)
"""
from __future__ import annotations

import hashlib
import math
from datetime import date, datetime

import pandas as pd
import pymysql

from ..models import MySqlProfile
from ..treatment import db_column_name, db_columns

TS_COLUMN = "coletado_em"
CREATED = "criado_em"        # upsert: 1a vez que a linha apareceu
UPDATED = "atualizado_em"    # upsert: ultima vez que algum valor MUDOU
CHUNK = 1000


def connect(profile: MySqlProfile, password: str, with_db: bool = True):
    return pymysql.connect(
        host=profile.host, port=int(profile.port or 3306), user=profile.user, password=password,
        database=profile.database if with_db and profile.database else None,
        charset="utf8mb4", autocommit=False, connect_timeout=10, read_timeout=600,
        write_timeout=600)


def test_connection(profile: MySqlProfile, password: str) -> str:
    conn = connect(profile, password, with_db=False)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT VERSION()")
            row = cur.fetchone()
            version = row[0] if row else "?"
            if profile.database:
                cur.execute("SHOW DATABASES LIKE %s", (profile.database,))
                if not cur.fetchone():
                    return f"Conectado (MySQL {version}), mas o banco '{profile.database}' não existe."
        return f"Conectado — MySQL {version}"
    finally:
        conn.close()


def _q(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def _sql_type(series: pd.Series, is_key: bool) -> str:
    s = series.dropna()
    if pd.api.types.is_bool_dtype(series):
        return "TINYINT(1)"
    if pd.api.types.is_integer_dtype(series):
        return "BIGINT"
    if pd.api.types.is_float_dtype(series):
        return "DOUBLE"
    if pd.api.types.is_datetime64_any_dtype(series):
        return "DATETIME"
    if len(s) and all(isinstance(v, datetime) for v in s.head(50)):
        return "DATETIME"
    if len(s) and all(isinstance(v, date) for v in s.head(50)):
        return "DATE"
    max_len = int(s.astype(str).str.len().max()) if len(s) else 0
    if is_key:
        return "VARCHAR(191)"
    if max_len > 1000:
        return "TEXT"
    return "VARCHAR(255)" if max_len <= 255 else "VARCHAR(1000)"


def _py(v):
    if v is None:
        return None
    if isinstance(v, float) and math.isnan(v):
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime()
    if hasattr(v, "item"):
        return v.item()
    return v


_TEXT_TYPES = {"varchar", "char"}
_INT_TYPES = {"tinyint", "smallint", "mediumint", "int", "bigint"}
_NUM_TYPES = _INT_TYPES | {"double", "float", "decimal"}


def _is_date_like(s: pd.Series) -> bool:
    if pd.api.types.is_datetime64_any_dtype(s):
        return True
    vals = s.dropna().head(200)
    return len(vals) > 0 and all(isinstance(v, (date, datetime, pd.Timestamp)) for v in vals)


def _widen_columns(cur, table: str, data: pd.DataFrame, key_cols: list[str], ts_cols: set) -> list[str]:
    """A tabela nasce com o tamanho/tipo da 1ª coleta. Se hoje vier um texto maior, um texto numa
    coluna que era número ou um decimal numa coluna inteira, ajusta a coluna em vez de falhar."""
    cur.execute("SELECT COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s", (table,))
    info = {str(r[0]).lower(): (str(r[1]).lower(), r[2]) for r in cur.fetchall()}
    changes: list[str] = []
    for c in data.columns:
        if c in ts_cols or c.lower() not in info:
            continue
        s = data[c].dropna()
        if s.empty:
            continue
        dtype, maxlen = info[c.lower()]
        new_type = None
        numeric = pd.api.types.is_numeric_dtype(data[c]) and not pd.api.types.is_bool_dtype(data[c])
        if dtype in _TEXT_TYPES:
            need = int(s.astype(str).str.len().max())
            if maxlen is not None and need > int(maxlen):
                if c in key_cols:
                    new_type = f"VARCHAR({min(max(need, 191), 768)})"
                else:
                    new_type = "TEXT" if need > 1000 else f"VARCHAR({max(need, 255) if need <= 255 else 1000})"
        elif dtype in _NUM_TYPES:
            if not numeric:
                need = int(s.astype(str).str.len().max())
                new_type = f"VARCHAR({max(255, need)})" if need <= 1000 else "TEXT"
            elif dtype in _INT_TYPES and pd.api.types.is_float_dtype(data[c]) and not (s % 1 == 0).all():
                new_type = "DOUBLE"
        elif dtype in ("date", "datetime", "timestamp") and not _is_date_like(data[c]):
            new_type = "VARCHAR(255)"
        if new_type:
            cur.execute(f"ALTER TABLE {_q(table)} MODIFY COLUMN {_q(c)} {new_type} NULL")
            changes.append(f"{c} → {new_type}")
    return changes


def _ensure_unique(cur, table: str, key_cols: list[str]) -> None:
    """Garante um índice único exatamente nas colunas-chave (troca se a chave mudou)."""
    cur.execute(
        "SELECT INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) "
        "FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s "
        "AND NON_UNIQUE = 0 GROUP BY INDEX_NAME", (table,))
    wanted = [k.lower() for k in key_cols]
    found = False
    for name, cols in cur.fetchall():
        cols_l = [c.lower() for c in str(cols).split(",")]
        if cols_l == wanted:
            found = True
        elif str(name).startswith("uk_rpa"):
            cur.execute(f"ALTER TABLE {_q(table)} DROP INDEX {_q(name)}")   # chave antiga do robô
    if found:
        return
    name = "uk_rpa_" + hashlib.md5(",".join(wanted).encode()).hexdigest()[:8]
    try:
        cur.execute(f"ALTER TABLE {_q(table)} ADD UNIQUE KEY {_q(name)} "
                    f"({', '.join(_q(k) for k in key_cols)})")
    except pymysql.err.IntegrityError as exc:
        raise ValueError(
            f"A tabela '{table}' já tem linhas repetidas para a chave ({', '.join(key_cols)}). "
            "Rode uma vez no modo 'Substituir' (ou limpe a tabela) e volte para 'Atualizar por chave'."
        ) from exc
    except pymysql.MySQLError as exc:
        raise ValueError(f"Não consegui criar a chave única em ({', '.join(key_cols)}): {exc}") from exc


def write(df: pd.DataFrame, profile: MySqlProfile, password: str, table: str, mode: str,
          keys: str = "", add_ts: bool = True, missing: str = "keep",
          retention_months: int = 0, comment: str = "") -> dict:
    """Grava e devolve {'rows', 'inserted', 'changed', 'deleted', 'purged', 'verified'}.

    verified = linhas desta coleta que estão no banco DEPOIS do commit (conferência); None quando não
    dá para conferir (modo acumular sem a coluna coletado_em).
    comment  = comentário da tabela (identifica qual robô/agente grava nela)."""
    result: dict = {"rows": 0, "inserted": 0, "changed": 0, "deleted": 0, "purged": 0, "altered": [],
                    "verified": None}
    table = db_column_name(table)
    data = df.copy() if df is not None else pd.DataFrame()
    data.columns = db_columns([str(c) for c in data.columns])
    upsert = mode == "upsert"
    if upsert:
        add_ts = True   # coletado_em é usado para saber o que sumiu do SAP
    key_cols = [db_column_name(k) for k in keys.split(",") if k.strip()] if upsert else []
    if upsert and not key_cols:
        raise ValueError("Modo 'Atualizar por chave' precisa de pelo menos uma coluna-chave.")
    missing_keys = [k for k in key_cols if k not in data.columns]
    if missing_keys and not data.empty:
        raise ValueError(f"Colunas-chave não encontradas nos dados: {', '.join(missing_keys)}. "
                         f"Disponíveis: {', '.join(data.columns[:30])}")
    if upsert and not data.empty:
        dup = data.duplicated(subset=key_cols, keep=False)
        if dup.any():
            example = " / ".join(str(v) for v in data.loc[dup, key_cols].iloc[0].tolist())
            raise ValueError(
                f"{int(dup.sum())} linhas têm a mesma chave ({', '.join(key_cols)}), ex.: {example}. "
                "Inclua mais uma coluna na chave (ex.: lote, item, posição) para cada linha ser única.")
    if data.empty:
        return result   # nada coletado: não mexe na tabela (nunca apaga por engano)

    now = datetime.now().replace(microsecond=0)
    if add_ts:
        data[TS_COLUMN] = now
    if upsert:
        data[CREATED] = now
        data[UPDATED] = now
    ts_cols = {TS_COLUMN, CREATED, UPDATED}

    conn = connect(profile, password)
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW TABLES LIKE %s", (table,))
            if cur.fetchone() is None:
                cols_sql = ["`_id` BIGINT AUTO_INCREMENT PRIMARY KEY"]
                for c in data.columns:
                    t = "DATETIME" if c in ts_cols else _sql_type(data[c], c in key_cols)
                    cols_sql.append(f"{_q(c)} {t} NULL")
                if key_cols:
                    name = "uk_rpa_" + hashlib.md5(",".join(key_cols).encode()).hexdigest()[:8]
                    cols_sql.append(f"UNIQUE KEY {_q(name)} ({', '.join(_q(k) for k in key_cols)})")
                if add_ts:
                    cols_sql.append(f"KEY `ix_coletado_em` ({_q(TS_COLUMN)})")
                cur.execute(f"CREATE TABLE {_q(table)} ({', '.join(cols_sql)}) "
                            "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")
            else:
                cur.execute(f"SHOW COLUMNS FROM {_q(table)}")
                existing = {r[0].lower() for r in cur.fetchall()}
                for c in data.columns:
                    if c.lower() not in existing:
                        t = "DATETIME" if c in ts_cols else _sql_type(data[c], c in key_cols)
                        cur.execute(f"ALTER TABLE {_q(table)} ADD COLUMN {_q(c)} {t} NULL")
                result["altered"] = _widen_columns(cur, table, data, key_cols, ts_cols)
                if key_cols:
                    _ensure_unique(cur, table, key_cols)
            if comment:
                _set_comment(cur, table, comment)
            conn.commit()   # DDL faz commit implícito no MySQL

            if mode == "replace":
                cur.execute(f"DELETE FROM {_q(table)}")
            if not data.empty:
                cols = list(data.columns)
                sql = (f"INSERT INTO {_q(table)} ({', '.join(_q(c) for c in cols)}) "
                       f"VALUES ({', '.join(['%s'] * len(cols))})")
                if upsert:
                    upd = [c for c in cols if c not in key_cols and c not in ts_cols]
                    changed = " OR ".join(f"NOT ({_q(c)} <=> VALUES({_q(c)}))" for c in upd) or "FALSE"
                    # atualizado_em PRIMEIRO: compara com os valores antigos antes de sobrescrever
                    sets = [f"{_q(UPDATED)} = IF({changed}, VALUES({_q(UPDATED)}), {_q(UPDATED)})"]
                    sets += [f"{_q(c)} = VALUES({_q(c)})" for c in upd]
                    sets.append(f"{_q(TS_COLUMN)} = VALUES({_q(TS_COLUMN)})")
                    sql += " ON DUPLICATE KEY UPDATE " + ", ".join(sets)
                rows = [[_py(v) for v in r] for r in data.itertuples(index=False, name=None)]
                for i in range(0, len(rows), CHUNK):
                    cur.executemany(sql, rows[i:i + CHUNK])
                result["rows"] = len(rows)
                result["inserted"] = len(rows)

            if upsert:
                cur.execute(f"SELECT SUM({_q(CREATED)} = %s), "
                            f"SUM({_q(UPDATED)} = %s AND {_q(CREATED)} < %s) FROM {_q(table)}",
                            (now, now, now))
                ins, chg = cur.fetchone()
                result["inserted"], result["changed"] = int(ins or 0), int(chg or 0)
                if missing == "delete":
                    result["deleted"] = cur.execute(
                        f"DELETE FROM {_q(table)} WHERE {_q(TS_COLUMN)} < %s OR {_q(TS_COLUMN)} IS NULL",
                        (now,))
            if retention_months and mode == "append":
                result["purged"] = cur.execute(
                    f"DELETE FROM {_q(table)} WHERE {_q(TS_COLUMN)} < DATE_SUB(%s, INTERVAL %s MONTH)",
                    (now, int(retention_months)))
        conn.commit()
        result["verified"] = _verify(conn, table, mode, add_ts, now)
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _verify(conn, table: str, mode: str, add_ts: bool, now: datetime) -> int | None:
    """Conta, já gravado, o que esta coleta deixou no banco."""
    try:
        with conn.cursor() as cur:
            if add_ts:
                cur.execute(f"SELECT COUNT(*) FROM {_q(table)} WHERE {_q(TS_COLUMN)} = %s", (now,))
            elif mode == "replace":
                cur.execute(f"SELECT COUNT(*) FROM {_q(table)}")
            else:
                return None
            row = cur.fetchone()
        conn.commit()
        return int(row[0]) if row else 0
    except Exception:  # noqa: BLE001 - a conferência nunca derruba uma gravação que deu certo
        return None


def _set_comment(cur, table: str, comment: str) -> None:
    """Só altera quando muda (ALTER TABLE … COMMENT é rápido, mas não precisa rodar toda vez)."""
    comment = comment[:1000]
    try:
        cur.execute("SELECT TABLE_COMMENT FROM information_schema.TABLES "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s", (table,))
        row = cur.fetchone()
        if row is not None and (row[0] or "") != comment:
            cur.execute(f"ALTER TABLE {_q(table)} COMMENT = %s", (comment,))
    except Exception:  # noqa: BLE001 - sem permissão de ALTER: segue sem o comentário
        pass

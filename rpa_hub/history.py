"""Histórico de execuções (SQLite local). Uma conexão por chamada → seguro entre threads."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime

from .paths import data_dir

DB_PATH = data_dir() / "history.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    robot_id TEXT, robot_name TEXT, trigger TEXT,
    started_at TEXT, finished_at TEXT, status TEXT,
    rows INTEGER DEFAULT 0, duration REAL DEFAULT 0,
    message TEXT DEFAULT '', excel_path TEXT DEFAULT '', saved_minutes INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_runs_robot ON runs(robot_id, started_at);
"""

# colunas novas (rastro por etapa, destinos, monitoramento) — adicionadas em bancos antigos
_EXTRA_COLS = {
    "uid": "TEXT DEFAULT ''",            # ID global da execução (vai para a intranet)
    "robot_code": "TEXT DEFAULT ''",
    "steps": "TEXT DEFAULT ''",          # JSON: etapas com status/duração/mensagem
    "events": "TEXT DEFAULT ''",         # JSON: novas tentativas, troca de navegador…
    "outputs": "TEXT DEFAULT ''",        # JSON: resultado de cada destino (Excel, MySQL)
    "failed_step": "TEXT DEFAULT ''",
    "category": "TEXT DEFAULT ''",
    "hint": "TEXT DEFAULT ''",
    "screenshot": "TEXT DEFAULT ''",
    "browser": "TEXT DEFAULT ''",
    "published": "INTEGER DEFAULT 0",    # 1 = já enviada ao MySQL central
}
_JSON_COLS = ("steps", "events", "outputs")


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def init() -> None:
    with closing(_conn()) as c:
        c.executescript(_SCHEMA)
        have = {r["name"] for r in c.execute("PRAGMA table_info(runs)")}
        for col, typ in _EXTRA_COLS.items():
            if col not in have:
                c.execute(f"ALTER TABLE runs ADD COLUMN {col} {typ}")
        c.execute("CREATE INDEX IF NOT EXISTS ix_runs_published ON runs(published, status)")
        c.commit()


def _decode(row: sqlite3.Row | dict) -> dict:
    d = dict(row)
    for k in _JSON_COLS:
        v = d.get(k)
        try:
            d[k] = json.loads(v) if v else []
        except (TypeError, ValueError):
            d[k] = []
    return d


def start_run(robot_id: str, robot_name: str, trigger: str, uid: str = "", code: str = "") -> int:
    with closing(_conn()) as c:
        cur = c.execute(
            "INSERT INTO runs(robot_id, robot_name, trigger, started_at, status, uid, robot_code) "
            "VALUES (?,?,?,?,?,?,?)",
            (robot_id, robot_name, trigger, datetime.now().isoformat(timespec="seconds"), "running",
             uid, code))
        c.commit()
        return int(cur.lastrowid or 0)


def finish_run(run_id: int, status: str, rows: int, duration: float, message: str,
               excel_path: str = "", saved_minutes: int = 0, **extra) -> None:
    """extra: steps, events, outputs (listas → JSON), failed_step, category, hint, screenshot, browser."""
    cols = ["finished_at", "status", "rows", "duration", "message", "excel_path", "saved_minutes",
            "published"]
    vals: list = [datetime.now().isoformat(timespec="seconds"), status, rows, duration, message,
                  excel_path, saved_minutes, 0]
    for k, v in extra.items():
        if k not in _EXTRA_COLS or k in ("uid", "robot_code", "published"):
            continue
        cols.append(k)
        vals.append(json.dumps(v, ensure_ascii=False, default=str) if k in _JSON_COLS else (v or ""))
    with closing(_conn()) as c:
        c.execute(f"UPDATE runs SET {', '.join(f'{k}=?' for k in cols)} WHERE id=?", (*vals, run_id))
        c.commit()


def get_run(run_id: int) -> dict | None:
    with closing(_conn()) as c:
        row = c.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    return _decode(row) if row else None


def recover_stale() -> None:
    """Execuções que ficaram 'running' porque o app foi fechado no meio."""
    with closing(_conn()) as c:
        c.execute("UPDATE runs SET status='error', message='Interrompido (app fechado)', "
                  "finished_at=COALESCE(finished_at, started_at), category='interrompido', published=0 "
                  "WHERE status='running'")
        c.commit()


def list_runs(limit: int = 500, robot_id: str | None = None) -> list[dict]:
    sql = "SELECT * FROM runs"
    args: list = []
    if robot_id:
        sql += " WHERE robot_id=?"
        args.append(robot_id)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    with closing(_conn()) as c:
        return [_decode(r) for r in c.execute(sql, args)]


def last_runs_by_robot() -> dict[str, dict]:
    sql = ("SELECT r.* FROM runs r JOIN (SELECT robot_id, MAX(id) mid FROM runs "
           "WHERE status!='running' GROUP BY robot_id) x ON r.id = x.mid")
    with closing(_conn()) as c:
        return {r["robot_id"]: _decode(r) for r in c.execute(sql)}


def last_real_runs_by_robot() -> dict[str, dict]:
    """Última execução de verdade (sem os testes do editor) de cada robô — para o monitoramento."""
    sql = ("SELECT r.* FROM runs r JOIN (SELECT robot_id, MAX(id) mid FROM runs "
           "WHERE status!='running' AND trigger!='teste' GROUP BY robot_id) x ON r.id = x.mid")
    with closing(_conn()) as c:
        return {r["robot_id"]: _decode(r) for r in c.execute(sql)}


def robot_health() -> dict[str, dict]:
    """Por robô: último sucesso e quantas falhas seguidas desde então (sem contar testes)."""
    out: dict[str, dict] = {}
    with closing(_conn()) as c:
        for r in c.execute("SELECT robot_id, MAX(started_at) s FROM runs WHERE status='success' "
                           "AND trigger!='teste' GROUP BY robot_id"):
            out.setdefault(r["robot_id"], {})["last_success"] = r["s"]
        for r in c.execute(
                "SELECT r.robot_id, COUNT(*) n FROM runs r LEFT JOIN (SELECT robot_id, MAX(started_at) s "
                "FROM runs WHERE status='success' AND trigger!='teste' GROUP BY robot_id) ok "
                "ON ok.robot_id = r.robot_id WHERE r.status='error' AND r.trigger!='teste' "
                "AND (ok.s IS NULL OR r.started_at > ok.s) GROUP BY r.robot_id"):
            out.setdefault(r["robot_id"], {})["failures"] = int(r["n"] or 0)
    return out


def unpublished(limit: int = 200) -> list[dict]:
    """Execuções terminadas que ainda não foram para o MySQL central (fila de envio)."""
    with closing(_conn()) as c:
        rows = c.execute("SELECT * FROM runs WHERE published=0 AND status!='running' AND trigger!='teste' "
                         "ORDER BY id LIMIT ?", (limit,)).fetchall()
    return [_decode(r) for r in rows]


def mark_published(ids: list[int]) -> None:
    if not ids:
        return
    with closing(_conn()) as c:
        c.executemany("UPDATE runs SET published=1 WHERE id=?", [(i,) for i in ids])
        c.commit()


def reset_published() -> None:
    """Banco de monitoramento trocado: reenvia o histórico (o envio não duplica — usa o uid)."""
    with closing(_conn()) as c:
        c.execute("UPDATE runs SET published=0")
        c.commit()


def recent(limit: int = 20) -> list[dict]:
    with closing(_conn()) as c:
        rows = c.execute("SELECT * FROM runs WHERE trigger!='teste' AND status!='running' "
                         "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [_decode(r) for r in rows]


def last_start(robot_id: str) -> datetime | None:
    with closing(_conn()) as c:
        row = c.execute("SELECT MAX(started_at) s FROM runs WHERE robot_id=? AND trigger!='teste'",
                        (robot_id,)).fetchone()
    return datetime.fromisoformat(row["s"]) if row and row["s"] else None


def stats_today() -> dict:
    today = datetime.now().strftime("%Y-%m-%d")
    with closing(_conn()) as c:
        row = c.execute(
            "SELECT COUNT(*) n, SUM(CASE WHEN status='success' THEN rows ELSE 0 END) rows, "
            "SUM(CASE WHEN status='success' THEN saved_minutes ELSE 0 END) saved, "
            "SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) errors "
            "FROM runs WHERE started_at >= ? AND trigger!='teste'", (today,)).fetchone()
    return {"runs": row["n"] or 0, "rows": row["rows"] or 0,
            "saved": row["saved"] or 0, "errors": row["errors"] or 0}


def clear() -> None:
    with closing(_conn()) as c:
        c.execute("DELETE FROM runs")
        c.commit()

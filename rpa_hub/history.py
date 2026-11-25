"""Histórico de execuções (SQLite local). Uma conexão por chamada → seguro entre threads."""
from __future__ import annotations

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


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, timeout=10)
    c.row_factory = sqlite3.Row
    return c


def init() -> None:
    with closing(_conn()) as c:
        c.executescript(_SCHEMA)
        c.commit()


def start_run(robot_id: str, robot_name: str, trigger: str) -> int:
    with closing(_conn()) as c:
        cur = c.execute(
            "INSERT INTO runs(robot_id, robot_name, trigger, started_at, status) VALUES (?,?,?,?,?)",
            (robot_id, robot_name, trigger, datetime.now().isoformat(timespec="seconds"), "running"))
        c.commit()
        return int(cur.lastrowid or 0)


def finish_run(run_id: int, status: str, rows: int, duration: float, message: str,
               excel_path: str = "", saved_minutes: int = 0) -> None:
    with closing(_conn()) as c:
        c.execute(
            "UPDATE runs SET finished_at=?, status=?, rows=?, duration=?, message=?, excel_path=?, "
            "saved_minutes=? WHERE id=?",
            (datetime.now().isoformat(timespec="seconds"), status, rows, duration, message,
             excel_path, saved_minutes, run_id))
        c.commit()


def recover_stale() -> None:
    """Execuções que ficaram 'running' porque o app foi fechado no meio."""
    with closing(_conn()) as c:
        c.execute("UPDATE runs SET status='error', message='Interrompido (app fechado)' "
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
        return [dict(r) for r in c.execute(sql, args)]


def last_runs_by_robot() -> dict[str, dict]:
    sql = ("SELECT r.* FROM runs r JOIN (SELECT robot_id, MAX(id) mid FROM runs "
           "WHERE status!='running' GROUP BY robot_id) x ON r.id = x.mid")
    with closing(_conn()) as c:
        return {r["robot_id"]: dict(r) for r in c.execute(sql)}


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

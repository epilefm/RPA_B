"""Monitoramento para a intranet: estado do agente, de cada robô e de cada execução (com as etapas).

Dois canais, que podem ser usados juntos (Configurações → Monitoramento):

* JSON  — arquivo  status_<AGENTE>.json  reescrito a cada 30 s (10 s com robô rodando) e logo
          depois de cada execução. Pode ficar numa pasta de rede que a intranet lê.
* MySQL — tabelas  rpa_agentes, rpa_robos, rpa_execucoes  no banco escolhido (o mesmo da intranet).
          Vários PCs/servidores gravam no mesmo banco; cada um se identifica pelo agente_id.
          Execuções vão por uma fila local: se o banco cair, nada se perde — sobe quando voltar.

O formato está documentado em docs/MONITORAMENTO.md.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import re
import socket
import threading
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from . import APP_VERSION, history, vault
from .mes import web
from .models import Robot
from .paths import data_dir
from .trace import CATEGORIES

SCHEMA_VERSION = 1
IDLE_MS, BUSY_MS = 30_000, 10_000

STATUS_PT = {"success": "sucesso", "error": "erro", "warning": "sem_dados", "stopped": "interrompido",
             "cancelled": "cancelado", "running": "executando"}
STATE_TEXT = {
    "executando": "Executando", "na_fila": "Na fila / aguardando vaga", "pausado": "Pausado",
    "nunca_executou": "Nunca executou", "falhando": "Falhando", "atrasado": "Atrasado",
    "sem_dados": "Última coleta sem dados", "ok": "Funcionando", "interrompido": "Última execução interrompida",
}
LATE_AFTER_S = 15 * 60   # passou do horário previsto há mais que isso e não rodou → atrasado


# =========================================================================== snapshot

def _iso(v) -> str | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        v = datetime.fromtimestamp(v)
    if isinstance(v, datetime):
        return v.replace(microsecond=0).isoformat()
    return str(v)


def run_json(run: dict, agent_id: str) -> dict:
    cat = run.get("category") or ""
    return {
        "uid": run.get("uid") or f"{agent_id}-{run['id']}",
        "robo_id": run.get("robot_id"),
        "codigo": run.get("robot_code") or "",
        "robo_nome": run.get("robot_name"),
        "gatilho": run.get("trigger"),
        "inicio": run.get("started_at"),
        "fim": run.get("finished_at"),
        "duracao_s": run.get("duration") or 0,
        "status": STATUS_PT.get(str(run.get("status") or ""), str(run.get("status") or "")),
        "linhas": int(run.get("rows") or 0),
        "mensagem": run.get("message") or "",
        "etapa_falha": run.get("failed_step") or "",
        "categoria": cat,
        "categoria_texto": CATEGORIES.get(cat, "") if cat else "",
        "dica": run.get("hint") or "",
        "navegador": run.get("browser") or "",
        "captura": run.get("screenshot") or "",
        "passos": run.get("steps") or [],
        "destinos": run.get("outputs") or [],
        "eventos": run.get("events") or [],
    }


def robot_state(robot: Robot, phase: str | None, last: dict | None, failures: int,
                nxt: datetime | None, now: datetime) -> tuple[str, str]:
    if phase == "running":
        return "executando", STATE_TEXT["executando"]
    if phase in ("queued", "waiting"):
        return "na_fila", STATE_TEXT["na_fila"]
    if not robot.enabled:
        return "pausado", STATE_TEXT["pausado"]
    if last is not None and last.get("status") == "error":
        return "falhando", f"Falhando ({failures} seguida{'s' if failures != 1 else ''})" if failures \
            else "Falhou na última execução"
    if nxt is not None and (now - nxt).total_seconds() > LATE_AFTER_S:
        return "atrasado", f"Atrasado — devia ter rodado às {nxt:%H:%M}"
    if last is None:
        return "nunca_executou", STATE_TEXT["nunca_executou"]
    st = last.get("status")
    if st == "warning":
        return "sem_dados", STATE_TEXT["sem_dados"]
    if st in ("stopped", "cancelled"):
        return "interrompido", STATE_TEXT["interrompido"]
    return "ok", STATE_TEXT["ok"]


def _connections(store, last_runs: dict) -> list[dict]:
    def last_of(robots: list[Robot]) -> dict | None:
        runs = [last_runs[r.id] for r in robots if r.id in last_runs]
        return max(runs, key=lambda x: x.get("started_at") or "", default=None)

    def health(run: dict | None, cats: set[str]) -> tuple[str, str, str | None]:
        if run is None:
            return "sem_uso", "", None
        if run.get("status") == "error" and (run.get("category") or "") in cats:
            return "erro", (run.get("message") or "")[:300], run.get("started_at")
        return "ok", "", run.get("started_at")

    out = []
    for p in store.sap_profiles:
        st, msg, when = health(last_of([r for r in store.robots if r.system != "MES" and r.profile_id == p.id]),
                               {"senha", "sap_gui", "sistema_fora"})
        out.append({"tipo": "SAP", "id": p.id, "nome": p.name, "destino": f"{p.connection} / {p.client}",
                    "usuario": p.user, "status": st, "mensagem": msg, "ultimo_uso": when})
    for p in store.mes_profiles:
        st, msg, when = health(last_of([r for r in store.robots if r.system == "MES" and r.profile_id == p.id]),
                               {"senha", "sistema_fora", "navegador"})
        using, broke = web.browser_in_use(p)
        out.append({"tipo": "MES", "id": p.id, "nome": p.name, "destino": p.base_url, "usuario": p.user,
                    "status": st, "mensagem": msg, "ultimo_uso": when,
                    "navegador_preferido": p.browser, "navegador_em_uso": using,
                    "navegador_com_falha": broke, "navegador_reserva": bool(p.browser_fallback)})
    for p in store.mysql_profiles:
        st, msg, when = health(last_of([r for r in store.robots
                                        if r.output.mysql_enabled and r.output.mysql_profile == p.id]),
                               {"banco"})
        out.append({"tipo": "MySQL", "id": p.id, "nome": p.name, "destino": f"{p.host}:{p.port}/{p.database}",
                    "usuario": p.user, "status": st, "mensagem": msg, "ultimo_uso": when})
    return out


def build_snapshot(store, runner, scheduler, started_at: datetime, sap_gui: dict | None = None,
                   final: bool = False) -> dict:
    s = store.settings
    now = datetime.now()
    last_runs = history.last_real_runs_by_robot()
    health = history.robot_health()
    robots = []
    for r in list(store.robots):
        phase = None if runner.is_test(r.id) else runner.phase_of(r.id)
        last = last_runs.get(r.id)
        h = health.get(r.id, {})
        scheduled = r.enabled and r.schedule.mode != "manual" and s.scheduler_enabled
        nxt = scheduler.next_for(r) if scheduled else None
        estado, texto = robot_state(r, phase, last, int(h.get("failures", 0)), nxt, now)
        prof = store.mes_profile(r.profile_id) if r.system == "MES" else store.sap_profile(r.profile_id)
        out = r.output
        mysql = None
        if out.mysql_enabled:
            mp = store.mysql_profile(out.mysql_profile)
            mysql = {"perfil": mp.name if mp else "", "servidor": f"{mp.host}:{mp.port}" if mp else "",
                     "banco": mp.database if mp else "", "tabela": out.mysql_table or r.name,
                     "modo": out.mysql_mode}
        robots.append({
            "id": r.id, "codigo": r.code, "nome": r.name, "descricao": r.description,
            "sistema": r.system or "SAP", "conexao": prof.name if prof else "", "responsavel": r.owner,
            "ativo": r.enabled, "agendamento": r.schedule.describe() if r.schedule.mode != "manual" else "Manual",
            "estado": estado, "estado_texto": texto,
            "passo_atual": runner.current_step(r.id) if phase else "",
            "executando_desde": _iso(runner.started_at(r.id)) if phase else None,
            "proxima_execucao": _iso(nxt),
            "falhas_seguidas": int(h.get("failures", 0)),
            "ultimo_sucesso": h.get("last_success"),
            "destinos": {
                "excel": {"pasta": out.excel_folder or s.default_excel_folder or "(pasta padrão)",
                          "arquivo": out.excel_filename} if out.excel_enabled else None,
                "mysql": mysql,
            },
            "ultima_execucao": run_json(last, s.agent_id) if last else None,
        })
    running, waiting = runner.counts()
    today = history.stats_today()
    return {
        "schema": SCHEMA_VERSION,
        "gerado_em": _iso(now),
        "agente": {
            "id": s.agent_id, "nome": s.agent_name, "computador": socket.gethostname(),
            "usuario_windows": os.environ.get("USERNAME", ""), "versao": APP_VERSION,
            "status": "encerrado" if final else "online",
            "iniciado_em": _iso(started_at), "ultimo_sinal": _iso(now),
            "intervalo_sinal_s": (BUSY_MS if running + waiting else IDLE_MS) // 1000,
            "agendador_ligado": bool(s.scheduler_enabled), "inicia_com_windows": bool(s.autostart),
            "robos_total": len(store.robots), "robos_ativos": len([r for r in store.robots if r.enabled]),
            "executando": running, "na_fila": waiting,
            "sap_gui": sap_gui or {},
        },
        "hoje": {"execucoes": today["runs"], "erros": today["errors"], "linhas": today["rows"],
                 "minutos_economizados": today["saved"]},
        "conexoes": _connections(store, last_runs),
        "robos": robots,
        "execucoes_recentes": [run_json(x, s.agent_id) for x in history.recent(20)],
    }


# =========================================================================== destinos

def json_dir(settings) -> Path:
    p = Path(settings.monitor_json_dir) if settings.monitor_json_dir else data_dir() / "monitor"
    p.mkdir(parents=True, exist_ok=True)
    return p


def json_path(settings) -> Path:
    safe = re.sub(r"[^\w-]+", "_", settings.agent_name or settings.agent_id).strip("_") or "agente"
    return json_dir(settings) / f"status_{safe}.json"


def write_json(settings, snap: dict) -> Path:
    path = json_path(settings)
    tmp = path.with_name(f"{path.stem}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(snap, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    for attempt in range(20):   # a intranet pode estar lendo o arquivo nesse instante
        try:
            os.replace(tmp, path)
            return path
        except PermissionError:
            time.sleep(0.15 * (attempt + 1))
    tmp.unlink(missing_ok=True)
    raise PermissionError(f"Arquivo em uso: {path}")


# (nome, tipo) — a ordem é a das colunas na tabela; colunas que faltarem são adicionadas sozinhas
TABLES: dict[str, tuple[str, list[tuple[str, str]], list[str]]] = {
    "rpa_agentes": ("agente_id", [
        ("agente_id", "VARCHAR(32) NOT NULL"), ("nome", "VARCHAR(100)"), ("computador", "VARCHAR(100)"),
        ("usuario_windows", "VARCHAR(100)"), ("versao", "VARCHAR(20)"), ("status", "VARCHAR(20)"),
        ("iniciado_em", "DATETIME NULL"), ("ultimo_sinal", "DATETIME NULL"), ("intervalo_sinal_s", "INT"),
        ("agendador_ligado", "TINYINT(1)"), ("inicia_com_windows", "TINYINT(1)"),
        ("robos_total", "INT"), ("robos_ativos", "INT"), ("executando", "INT"), ("na_fila", "INT"),
        ("execucoes_hoje", "INT"), ("erros_hoje", "INT"), ("linhas_hoje", "BIGINT"),
        ("minutos_economizados_hoje", "INT"), ("sap_gui", "VARCHAR(300)"), ("conexoes", "LONGTEXT"),
    ], ["KEY ix_ultimo_sinal (ultimo_sinal)"]),
    "rpa_robos": ("robo_id", [
        ("robo_id", "VARCHAR(32) NOT NULL"), ("agente_id", "VARCHAR(32)"), ("codigo", "VARCHAR(30)"),
        ("nome", "VARCHAR(200)"), ("descricao", "VARCHAR(500)"), ("sistema", "VARCHAR(10)"),
        ("conexao", "VARCHAR(100)"), ("responsavel", "VARCHAR(100)"), ("ativo", "TINYINT(1)"),
        ("excluido", "TINYINT(1) DEFAULT 0"), ("agendamento", "VARCHAR(200)"), ("estado", "VARCHAR(20)"),
        ("estado_texto", "VARCHAR(300)"), ("passo_atual", "VARCHAR(300)"),
        ("executando_desde", "DATETIME NULL"), ("proxima_execucao", "DATETIME NULL"),
        ("falhas_seguidas", "INT"), ("ultimo_sucesso", "DATETIME NULL"),
        ("ultima_execucao_uid", "VARCHAR(40)"), ("ultimo_status", "VARCHAR(20)"),
        ("ultimo_inicio", "DATETIME NULL"), ("ultimo_fim", "DATETIME NULL"),
        ("ultima_mensagem", "VARCHAR(1000)"), ("ultima_etapa_falha", "VARCHAR(300)"),
        ("ultima_categoria", "VARCHAR(40)"), ("destino_excel", "VARCHAR(500)"),
        ("destino_mysql", "VARCHAR(300)"), ("destino_modo", "VARCHAR(20)"),
        ("atualizado_em", "DATETIME NULL"),
    ], ["KEY ix_agente (agente_id)", "KEY ix_estado (estado)", "KEY ix_codigo (codigo)"]),
    "rpa_execucoes": ("execucao_uid", [
        ("execucao_uid", "VARCHAR(40) NOT NULL"), ("agente_id", "VARCHAR(32)"), ("robo_id", "VARCHAR(32)"),
        ("codigo", "VARCHAR(30)"), ("robo_nome", "VARCHAR(200)"), ("gatilho", "VARCHAR(20)"),
        ("inicio", "DATETIME NULL"), ("fim", "DATETIME NULL"), ("duracao_s", "DECIMAL(10,1)"),
        ("status", "VARCHAR(20)"), ("linhas", "INT"), ("mensagem", "VARCHAR(1000)"),
        ("etapa_falha", "VARCHAR(300)"), ("categoria", "VARCHAR(40)"), ("dica", "VARCHAR(500)"),
        ("navegador", "VARCHAR(30)"), ("captura", "VARCHAR(500)"),
        ("passos", "LONGTEXT"), ("destinos", "LONGTEXT"), ("eventos", "LONGTEXT"),
    ], ["KEY ix_robo (robo_id, inicio)", "KEY ix_agente (agente_id, inicio)", "KEY ix_status (status, inicio)"]),
}


def _dt(v) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v)).replace(microsecond=0)
    except ValueError:
        return None


def _cut(v, n: int) -> str:
    return ("" if v is None else str(v))[:n]


def ensure_tables(cur) -> None:
    for table, (pk, cols, keys) in TABLES.items():
        body = [f"`{c}` {t}" for c, t in cols] + [f"PRIMARY KEY (`{pk}`)"] + keys
        cur.execute(f"CREATE TABLE IF NOT EXISTS `{table}` ({', '.join(body)}) "
                    "ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")
        cur.execute(f"SHOW COLUMNS FROM `{table}`")
        have = {r[0].lower() for r in cur.fetchall()}
        for c, t in cols:
            if c.lower() not in have:
                cur.execute(f"ALTER TABLE `{table}` ADD COLUMN `{c}` {t}")


def _upsert_sql(table: str, cols: list[str], now_cols: tuple[str, ...] = ()) -> str:
    pk = TABLES[table][0]
    all_cols = cols + list(now_cols)
    values = ["%s"] * len(cols) + ["NOW()"] * len(now_cols)
    upd = ", ".join(f"`{c}` = VALUES(`{c}`)" for c in all_cols if c != pk)
    return (f"INSERT INTO `{table}` ({', '.join(f'`{c}`' for c in all_cols)}) VALUES ({', '.join(values)}) "
            f"ON DUPLICATE KEY UPDATE {upd}")


def send_mysql(cur, snap: dict, runs: list[dict]) -> None:
    a = snap["agente"]
    today = snap["hoje"]
    sap_gui = a.get("sap_gui") or {}
    agent_cols = ["agente_id", "nome", "computador", "usuario_windows", "versao", "status", "iniciado_em",
                  "intervalo_sinal_s", "agendador_ligado", "inicia_com_windows", "robos_total", "robos_ativos",
                  "executando", "na_fila", "execucoes_hoje", "erros_hoje", "linhas_hoje",
                  "minutos_economizados_hoje", "sap_gui", "conexoes"]
    cur.execute(_upsert_sql("rpa_agentes", agent_cols, ("ultimo_sinal",)), (
        a["id"], _cut(a["nome"], 100), _cut(a["computador"], 100), _cut(a["usuario_windows"], 100),
        a["versao"], a["status"], _dt(a["iniciado_em"]), a["intervalo_sinal_s"], int(a["agendador_ligado"]),
        int(a["inicia_com_windows"]), a["robos_total"], a["robos_ativos"], a["executando"], a["na_fila"],
        today["execucoes"], today["erros"], today["linhas"], today["minutos_economizados"],
        _cut(sap_gui.get("texto", ""), 300), json.dumps(snap["conexoes"], ensure_ascii=False, default=str)))

    robot_cols = ["robo_id", "agente_id", "codigo", "nome", "descricao", "sistema", "conexao", "responsavel",
                  "ativo", "excluido", "agendamento", "estado", "estado_texto", "passo_atual", "executando_desde",
                  "proxima_execucao", "falhas_seguidas", "ultimo_sucesso", "ultima_execucao_uid", "ultimo_status",
                  "ultimo_inicio", "ultimo_fim", "ultima_mensagem", "ultima_etapa_falha", "ultima_categoria",
                  "destino_excel", "destino_mysql", "destino_modo"]
    rows = []
    for r in snap["robos"]:
        last = r["ultima_execucao"] or {}
        xl, my = r["destinos"]["excel"], r["destinos"]["mysql"]
        rows.append((
            r["id"], a["id"], _cut(r["codigo"], 30), _cut(r["nome"], 200), _cut(r["descricao"], 500),
            r["sistema"], _cut(r["conexao"], 100), _cut(r["responsavel"], 100), int(r["ativo"]), 0,
            _cut(r["agendamento"], 200), r["estado"], _cut(r["estado_texto"], 300), _cut(r["passo_atual"], 300),
            _dt(r["executando_desde"]), _dt(r["proxima_execucao"]), r["falhas_seguidas"],
            _dt(r["ultimo_sucesso"]), last.get("uid"), last.get("status"), _dt(last.get("inicio")),
            _dt(last.get("fim")), _cut(last.get("mensagem"), 1000), _cut(last.get("etapa_falha"), 300),
            last.get("categoria") or None,
            _cut(f"{xl['pasta']}\\{xl['arquivo']}", 500) if xl else None,
            _cut(f"{my['banco']}.{my['tabela']} ({my['servidor']})", 300) if my else None,
            my["modo"] if my else None))
    if rows:
        cur.executemany(_upsert_sql("rpa_robos", robot_cols, ("atualizado_em",)), rows)
    # robôs apagados neste agente continuam no banco, marcados (o histórico deles não some)
    ids = [r["id"] for r in snap["robos"]]
    sql = "UPDATE `rpa_robos` SET excluido=1, estado='excluido', atualizado_em=NOW() " \
          "WHERE agente_id=%s AND excluido=0"
    if ids:
        sql += f" AND robo_id NOT IN ({', '.join(['%s'] * len(ids))})"
    cur.execute(sql, (a["id"], *ids))

    run_cols = ["execucao_uid", "agente_id", "robo_id", "codigo", "robo_nome", "gatilho", "inicio", "fim",
                "duracao_s", "status", "linhas", "mensagem", "etapa_falha", "categoria", "dica", "navegador",
                "captura", "passos", "destinos", "eventos"]
    batch = []
    for run in runs:
        j = run_json(run, a["id"])
        batch.append((
            j["uid"], a["id"], j["robo_id"], _cut(j["codigo"], 30), _cut(j["robo_nome"], 200), j["gatilho"],
            _dt(j["inicio"]), _dt(j["fim"]), float(j["duracao_s"] or 0), j["status"], j["linhas"],
            _cut(j["mensagem"], 1000), _cut(j["etapa_falha"], 300), j["categoria"] or None, _cut(j["dica"], 500),
            j["navegador"] or None, _cut(j["captura"], 500),
            json.dumps(j["passos"], ensure_ascii=False, default=str),
            json.dumps(j["destinos"], ensure_ascii=False, default=str),
            json.dumps(j["eventos"], ensure_ascii=False, default=str)))
    if batch:
        cur.executemany(_upsert_sql("rpa_execucoes", run_cols), batch)


# =========================================================================== publicador

class MonitorPublisher(QObject):
    """Monta o snapshot na thread da interface (lê o estado dos robôs) e grava numa thread própria."""

    status_changed = Signal(str, bool)   # texto, ok

    def __init__(self, store, runner, scheduler, sap_state=None, parent=None):
        super().__init__(parent)
        self.store, self.runner, self.scheduler = store, runner, scheduler
        self.sap_state = sap_state or (lambda: {})
        self.started_at = datetime.now()
        self.last: tuple[str, bool] = ("Ainda não publicado", True)
        self._latest: dict | None = None
        self._lock = threading.Lock()
        self._q: queue.Queue = queue.Queue()
        self._tables_ready_for: tuple | None = None
        self._thread = threading.Thread(target=self._loop, name="rpa-monitor", daemon=True)
        self._thread.start()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.publish)
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(1500)
        self._soon.timeout.connect(self.publish)
        runner.busy_changed.connect(self.soon)
        runner.finished.connect(lambda *_: self.soon())

    def enabled(self) -> bool:
        s = self.store.settings
        return bool(s.monitor_json or (s.monitor_mysql and s.monitor_mysql_profile))

    def start(self) -> None:
        self.timer.start(IDLE_MS)
        QTimer.singleShot(2500, self.publish)

    def soon(self) -> None:
        if self.enabled():
            self._soon.start()

    def publish(self, final: bool = False) -> None:
        busy = self.runner.running_count() > 0
        self.timer.setInterval(BUSY_MS if busy else IDLE_MS)
        if not self.enabled():
            return
        try:
            snap = build_snapshot(self.store, self.runner, self.scheduler, self.started_at,
                                  self.sap_state(), final=final)
        except Exception as exc:  # noqa: BLE001
            logging.exception("monitor: snapshot")
            self._set_status(f"Erro ao montar o status: {exc}", False)
            return
        with self._lock:
            self._latest = snap
        self._q.put(1)

    def shutdown(self, timeout_s: float = 6.0) -> None:
        """Ao sair: avisa 'encerrado' (a intranet sabe que foi de propósito, não queda)."""
        self.timer.stop()
        self._soon.stop()
        self.publish(final=True)
        self._q.put(None)
        self._thread.join(timeout_s)

    def reset_tables_check(self) -> None:
        self._tables_ready_for = None

    # ------------------------------------------------------------------ thread de envio
    def _loop(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                return
            with self._lock:
                snap, self._latest = self._latest, None
            if snap is not None:
                self._deliver(snap)

    def _deliver(self, snap: dict) -> None:
        s = self.store.settings
        parts, ok = [], True
        if s.monitor_json:
            try:
                write_json(s, snap)
                parts.append("JSON ok")
            except Exception as exc:  # noqa: BLE001
                ok = False
                parts.append(f"JSON: {str(exc)[:120]}")
        if s.monitor_mysql and s.monitor_mysql_profile:
            try:
                n = self._send_mysql(snap)
                parts.append("MySQL ok" + (f" (+{n} execuções)" if n else ""))
            except Exception as exc:  # noqa: BLE001
                ok = False
                parts.append(f"MySQL: {str(exc)[:160]}")
        self._set_status(f"{datetime.now():%H:%M:%S} · " + " · ".join(parts), ok)

    def _send_mysql(self, snap: dict) -> int:
        from .outputs import mysql as mysql_out
        prof = self.store.mysql_profile(self.store.settings.monitor_mysql_profile)
        if prof is None:
            raise ValueError("perfil MySQL do monitoramento não existe mais (Configurações)")
        conn = mysql_out.connect(prof, vault.get("mysql", prof.id))
        sent = 0
        try:
            with conn.cursor() as cur:
                key = (prof.id, prof.host, prof.port, prof.database)
                if self._tables_ready_for != key:
                    ensure_tables(cur)
                    conn.commit()
                    self._tables_ready_for = key
                runs = history.unpublished(200)
                send_mysql(cur, snap, runs)
                conn.commit()
                history.mark_published([r["id"] for r in runs])
                sent = len(runs)
        finally:
            conn.close()
        return sent

    def _set_status(self, text: str, ok: bool) -> None:
        self.last = (text, ok)
        self.status_changed.emit(text, ok)


def test_mysql(store, profile_id: str) -> str:
    """Cria/confere as tabelas de monitoramento (botão em Configurações)."""
    from .outputs import mysql as mysql_out
    prof = store.mysql_profile(profile_id)
    if prof is None:
        raise ValueError("Escolha um perfil MySQL.")
    conn = mysql_out.connect(prof, vault.get("mysql", prof.id))
    try:
        with conn.cursor() as cur:
            ensure_tables(cur)
        conn.commit()
    finally:
        conn.close()
    return f"Tabelas rpa_agentes, rpa_robos e rpa_execucoes prontas em {prof.database} ({prof.host})."

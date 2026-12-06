"""Execução de robôs em paralelo (QThreadPool), sem um atrapalhar o outro.

Cada execução:  sessão SAP exclusiva → passos → extração → tratamento → Excel/MySQL → histórico

Cada etapa fica registrada no rastro (trace.py): o que rodou, quanto tempo levou, onde falhou e por
quê. Vai para o histórico, para a tela Execuções e para o monitoramento da intranet.

Proteções:
  * Fila geral ............ no máximo N robôs ao mesmo tempo (Configurações); os demais esperam.
  * Vagas por login SAP ... no máximo M janelas por conexão (limite de 6 do SAP).
  * Fila exclusiva ........ robôs com o mesmo nome de fila rodam um de cada vez.
  * Mesmo robô ............ nunca roda duas vezes ao mesmo tempo.
  * Vigia (tempo máximo) .. robô travado é interrompido, a janela SAP dele é fechada e a vaga
                            é liberada — um robô travado não segura a fila dos outros.
"""
from __future__ import annotations

import threading
import time
import traceback
import uuid
from datetime import datetime

import pandas as pd
from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal

from .. import history, treatment, vault
from ..trace import HINTS, Trace, classify, plan_for
from ..models import Robot
from ..outputs import excel as excel_out
from ..outputs import mysql as mysql_out
from ..paths import default_export_dir, logs_dir
from ..mes import web
from ..sap import gui as sap
from ..sap.executor import StopRequested, run_steps
from ..sap.extract import extract
from ..store import Store

STOP_GRACE_S = 30      # após o tempo máximo: espera o robô parar sozinho antes de fechar a janela
ABANDON_GRACE_S = 60   # depois de fechar a janela: espera mais isso antes de liberar a vaga à força
RETRY_WAIT_S = 20     # espera antes de tentar de novo (x nº da tentativa)

# ---------------------------------------------------------------- filas exclusivas
_GROUP_LOCK = threading.Lock()
_GROUP_HOLDERS: dict[str, tuple[str, str]] = {}   # fila → (robot_id, nome)


def _try_take_group(group: str, robot_id: str, name: str) -> str | None:
    """Ocupa a fila; devolve None se conseguiu ou o nome de quem está usando."""
    key = group.strip().lower()
    with _GROUP_LOCK:
        holder = _GROUP_HOLDERS.get(key)
        if holder is None or holder[0] == robot_id:
            _GROUP_HOLDERS[key] = (robot_id, name)
            return None
        return holder[1]


def _release_group(group: str, robot_id: str) -> None:
    key = group.strip().lower()
    with _GROUP_LOCK:
        if _GROUP_HOLDERS.get(key, ("",))[0] == robot_id:
            del _GROUP_HOLDERS[key]


class RunSignals(QObject):
    started = Signal(str)                 # robot_id
    phase = Signal(str, str, str)         # robot_id, fase (queued|waiting|running), texto
    log = Signal(str, str, str)           # robot_id, nível, mensagem
    finished = Signal(str, dict)          # robot_id, resultado
    data = Signal(str, object)            # robot_id, DataFrame (prévia)
    source = Signal(str, object)          # robot_id, {"df", "columns"} antes da escolha de colunas (teste)
    thread_released = Signal()            # thread de um robô abandonado finalmente terminou


class RobotJob(QRunnable):
    def __init__(self, store: Store, robot: Robot, trigger: str, test: bool,
                 signals: RunSignals, stop: threading.Event):
        super().__init__()
        self.setAutoDelete(True)   # o pool apaga ao terminar; o RunManager só lê atributos Python
        self.store, self.robot, self.trigger, self.test = store, robot, trigger, test
        self.signals, self.stop = signals, stop
        self.phase = "queued"
        self.run_id: int | None = None
        self.t0 = 0.0
        self.running_since: float | None = None
        self.first_running: float | None = None
        self.session_id = ""
        self.timed_out_at: float | None = None
        self.force_closed_at: float | None = None
        self.abandoned = False
        self._lock = threading.Lock()
        self._done = False
        self._sem: threading.BoundedSemaphore | None = None
        self._sem_held = False
        self._group_held = ""
        self.uid = uuid.uuid4().hex          # ID global da execução (monitoramento / intranet)
        self.trace = Trace()
        self.outputs: list[dict] = []        # resultado de cada destino (Excel, MySQL…)
        self.browser_used = ""
        self.screenshot = ""
        self._failure: tuple[str, str] = ("", "")   # (categoria, dica)

    # ---------------------------------------------------------------- utilidades
    def log(self, level: str, msg: str) -> None:
        self.signals.log.emit(self.robot.id, level, msg)
        try:
            with open(logs_dir() / f"{datetime.now():%Y-%m-%d}.log", "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%H:%M:%S} [{level.upper():7}] {self.robot.name}: {msg}\n")
        except OSError:
            pass

    def set_phase(self, phase: str, text: str) -> None:
        self.phase = phase
        self.signals.phase.emit(self.robot.id, phase, text)
        if phase == "running" and not self.first_running:
            self.first_running = time.time()
        if phase == "running":
            self.signals.started.emit(self.robot.id)

    def release_slots(self) -> None:
        """Devolve vaga SAP e fila exclusiva (seguro chamar mais de uma vez, de qualquer thread)."""
        with self._lock:
            if self._sem_held and self._sem is not None:
                self._sem.release()
                self._sem_held = False
            if self._group_held:
                _release_group(self._group_held, self.robot.id)
                self._group_held = ""

    def finish(self, result: dict) -> bool:
        """Registra o fim uma única vez (a thread e o vigia podem tentar)."""
        with self._lock:
            if self._done:
                return False
            self._done = True
        r = self.robot
        base = self.first_running or self.t0   # tempo de trabalho (sem a espera na fila)
        result["duration"] = round(time.time() - base, 1) if base else 0.0
        tr = self.trace
        st = result["status"]
        if st == "error":
            tr.fail(str(result.get("message", "")), self.screenshot)
        elif st in ("stopped", "cancelled"):
            tr.interrupt(str(result.get("message", "")))
        else:
            tr.finish()
        category, hint = self._failure if st == "error" else ("", "")
        if st in ("stopped", "cancelled"):
            category = "interrompido"
        failed = tr.failed
        result.update(uid=self.uid, category=category, hint=hint,
                      failed_step=failed["nome"] if failed else "", screenshot=self.screenshot)
        if self.run_id is not None:
            saved = r.manual_minutes if result["status"] == "success" and not self.test else 0
            history.finish_run(self.run_id, result["status"], int(result.get("rows", 0)),
                               result["duration"], str(result.get("message", ""))[:1000],
                               result.get("excel_path", ""), saved,
                               steps=tr.to_list(), events=tr.events, outputs=self.outputs,
                               failed_step=result["failed_step"], category=category, hint=hint,
                               screenshot=self.screenshot, browser=self.browser_used)
            self.log("success" if result["status"] == "success" else "info",
                     f"Concluído em {result['duration']} s — {result.get('message', '')}")
        self.signals.finished.emit(r.id, result)
        return True

    def _wait(self, try_take) -> None:
        """Espera um recurso livre sem travar e respondendo ao botão Parar."""
        announced = None
        while True:
            text = try_take()
            if text is None:
                return
            if text != announced:
                self.set_phase("waiting", text)
                self.log("info", text)
                announced = text
            if self.stop.is_set():
                raise StopRequested()
            time.sleep(0.5)

    # ---------------------------------------------------------------- execução
    def run(self) -> None:  # noqa: C901 - fluxo linear e explícito
        r = self.robot
        if self.stop.is_set():   # cancelado enquanto estava na fila
            self.finish({"status": "cancelled", "rows": 0, "message": "Cancelado antes de iniciar"})
            return
        self.t0 = time.time()
        self.run_id = history.start_run(r.id, r.name, "teste" if self.test else self.trigger,
                                        self.uid, r.code)
        result: dict = {"status": "error", "rows": 0, "message": "", "excel_path": ""}
        is_mes = (r.system or "SAP") == "MES"
        tr = self.trace
        tr.plan(plan_for(r, self.test))
        sap.com_init()
        try:
            if is_mes:
                profile = self.store.mes_profile(r.profile_id)
                if profile is None:
                    raise web.WebError("Robô sem conexão MES. Edite o robô e escolha a conexão.")
                sem = web.semaphore(profile)
                busy_text = (f"Aguardando vaga no {profile.name} (até {profile.max_parallel} "
                             "robôs ao mesmo tempo)")
            else:
                profile = self.store.sap_profile(r.profile_id)
                if profile is None:
                    raise sap.SapError("Robô sem perfil SAP. Edite o robô e escolha a conexão.")
                sem = sap.semaphore(profile)
                busy_text = (f"Aguardando vaga no SAP ({profile.name}: até {profile.max_sessions} "
                             "robôs ao mesmo tempo)")

            attempts = 1 if self.test else 1 + max(0, int(getattr(r, "retries", 0) or 0))
            df, note = pd.DataFrame(), ""
            for attempt in range(1, attempts + 1):
                try:
                    df, note = self._collect(profile, is_mes, sem, busy_text)
                    break
                except Exception as exc:  # noqa: BLE001
                    if attempt >= attempts or not self._retryable(exc):
                        raise
                    wait_s = RETRY_WAIT_S * attempt
                    where = tr.active_key()
                    tr.event("nova_tentativa", f"Tentativa {attempt} falhou"
                             + (f" em '{where}'" if where else "") + f": {str(exc)[:300]}")
                    tr.reset_from("fila")
                    self.screenshot = ""
                    self.log("warn", f"Falhou: {str(exc)[:180]} — tentando de novo em {wait_s} s "
                                     f"(tentativa {attempt + 1} de {attempts}).")
                    self.set_phase("waiting", f"Falhou — nova tentativa em {wait_s} s…")
                    self.running_since = None   # o vigia não conta a espera entre tentativas
                    end = time.time() + wait_s
                    while time.time() < end:
                        if self.stop.is_set():
                            raise StopRequested() from exc
                        time.sleep(0.5)

            if r.extract.method != "none":
                tr.start("tratamento")
            seen = treatment.unique_columns([str(c) for c in df.columns]) if df is not None else []
            df = treatment.clean(df, r.extract, profile.decimal_sep)
            full = df
            if self.test:
                self.signals.source.emit(r.id, {"df": full.head(2000) if full is not None else pd.DataFrame(),
                                                "columns": seen})
            if r.output.columns and df is not None and len(df.columns):
                df, notes = treatment.apply_columns(full, r.output.columns, r.output.columns_new,
                                                    profile.decimal_sep, seen)
                for lv, m in notes:
                    self.log(lv, m)
                if len(df.columns) and len(full):
                    self.log("info", f"Colunas escolhidas: {len(df.columns)} de {len(full.columns)}")
            rows = 0 if df is None else len(df)
            self.log("info", f"{rows} linhas × {0 if df is None else len(df.columns)} colunas extraídas")
            if r.extract.method != "none":
                tr.done("tratamento", f"{rows} linhas × {0 if df is None else len(df.columns)} colunas")
            if note:
                self.log("warn", note)
            self.signals.data.emit(r.id, df.head(2000) if df is not None else pd.DataFrame())

            messages = [note] if note and rows == 0 else []
            if not self.test and r.extract.method != "none":
                if rows == 0:
                    # coleta vazia (sistema fora, filtro sem resultado…) não pode apagar o Excel fixo
                    # do Power BI nem a tabela do banco
                    keep = "Nenhum dado — arquivos e tabelas existentes NÃO foram alterados"
                    self.log("warn", keep)
                    messages.append(keep)
                    tr.skip("excel", keep)
                    tr.skip("mysql", keep)
                else:
                    messages += self._outputs(df, full)
                    result["excel_path"] = getattr(self, "_excel_path", "")
            elif self.test:
                messages.append("Teste: nada foi gravado")
            result.update(status="success" if rows or r.extract.method == "none" else "warning",
                          rows=rows, message=" · ".join(m for m in messages if m) or "OK")
        except StopRequested as exc:
            if self.timed_out_at:
                result.update(status="error", message=self._timeout_message())
                self._set_failure(exc, result["message"])
                self.log("error", result["message"])
            else:
                result.update(status="stopped", message="Interrompido pelo usuário")
                self.log("warn", "Execução interrompida.")
        except (sap.SapPasswordExpired, web.WebPasswordExpired) as exc:
            result.update(status="error", message=str(exc), password_expired=True)
            self._set_failure(exc, str(exc))
            self.log("error", str(exc))
        except Exception as exc:  # noqa: BLE001
            msg = str(exc) or exc.__class__.__name__
            if self.timed_out_at:
                msg = f"{self._timeout_message()} ({msg})"
            result.update(status="error", message=msg)
            self._set_failure(exc, msg)
            self.log("error", msg)
            if self._failure[0] not in ("", "desconhecido"):
                self.log("info", f"Tipo de falha: {self._failure[0]} — {self._failure[1]}")
            self.log("debug", traceback.format_exc(limit=6))
        finally:
            sap.set_stop_event(None)
            self.release_slots()
            sap.com_uninit()
            self.finish(result)
            if self.abandoned:
                self.signals.thread_released.emit()

    def _set_failure(self, exc: BaseException | None, msg: str) -> None:
        cat = classify(exc, self.trace.active_key(), msg, timed_out=bool(self.timed_out_at),
                       system=self.robot.system or "SAP")
        self._failure = (cat, HINTS.get(cat, ""))

    def _set_screenshot(self, path: str) -> None:
        self.screenshot = path

    def _collect(self, profile, is_mes: bool, sem, busy_text: str) -> tuple[pd.DataFrame, str]:
        """Pega a vaga (fila exclusiva + limite do sistema), executa os passos e extrai os dados."""
        r = self.robot
        tr = self.trace
        tr.start("fila")
        group = r.exclusive_group.strip()
        if group:
            def take_group():
                holder = _try_take_group(group, r.id, r.name)
                if holder is None:
                    self._group_held = group
                    return None
                return f"Fila exclusiva '{group}': aguardando '{holder}' terminar"
            self._wait(take_group)

        self._sem = sem

        def take_slot():
            if sem.acquire(timeout=0.5):
                self._sem_held = True
                return None
            return busy_text
        self._wait(take_slot)

        tr.done("fila")

        if is_mes:
            try:
                return self._collect_web(profile)
            finally:
                self.release_slots()
        self.set_phase("waiting", "Abrindo sessão SAP…")
        tr.start("login")
        session = None
        try:
            session = sap.acquire_session(profile, visible=self.test,
                                          saplogon_path=self.store.settings.saplogon_path,
                                          log=self.log)
            try:
                self.session_id = str(session.Id)
            except Exception:  # noqa: BLE001
                self.session_id = ""
            tr.done("login")
            self.running_since = time.time()
            self.set_phase("running", "Executando…")
            sap.set_stop_event(self.stop)
            try:
                run_steps(session, r.steps, profile.date_format, self.log, self.stop, trace=tr)
                if r.extract.method != "none":
                    tr.start("extracao")
                df, note = extract(session, r.extract, self.log, self.stop)
                if r.extract.method != "none":
                    tr.done("extracao", note or f"{0 if df is None else len(df)} linhas lidas")
                return df, note
            except Exception as exc:
                if not isinstance(exc, StopRequested) or self.timed_out_at:
                    self.screenshot = sap.screenshot(session, r.name)
                    if self.screenshot:
                        self.log("warn", f"Captura da tela SAP no momento do erro: {self.screenshot}")
                raise
        finally:
            sap.set_stop_event(None)
            if session is not None:
                sap.release_session(session, self.log)
            self.release_slots()   # libera a vaga já — gravar Excel/MySQL não usa o sistema

    def _collect_web(self, profile) -> tuple[pd.DataFrame, str]:
        """MES: tenta o navegador preferido e, se ele não abrir/carregar o sistema, os reservas."""
        r, tr = self.robot, self.trace
        order = web.browser_order(profile)
        failures: list[tuple[str, Exception]] = []
        for k, name in enumerate(order):
            if self.stop.is_set():
                raise StopRequested()
            nome = web.BROWSERS.get(name, name)
            if k == 0 and name != profile.browser:
                _, broke = web.browser_in_use(profile)
                self.log("info", f"Usando o {nome}: o {web.BROWSERS.get(broke or profile.browser, '')} "
                                 "falhou há pouco (volta a tentar o preferido em algumas horas).")
            # se um navegador anterior chegou mais longe (ex.: abriu e esbarrou na rede no passo 1), o
            # rastro dele fica até ESTE abrir — um navegador que nem abre não apaga onde o outro parou
            deeper = tr.active_key() not in ("", "navegador")
            if not deeper:
                tr.start("navegador", f"Abrir navegador ({nome})")
            self.set_phase("waiting", f"Abrindo o {nome}…")
            try:
                with web.WebSession(profile, self.log, self.stop, visible=self.test, robot_name=r.name,
                                    browser=name, on_screenshot=self._set_screenshot) as ws:
                    self.browser_used = name
                    ws.trace = tr
                    if deeper:
                        tr.reset_from("navegador")
                        self.screenshot = ""
                    tr.start("navegador", f"Abrir navegador ({nome})")
                    tr.done("navegador")
                    self.running_since = time.time()
                    self.set_phase("running", "Executando…")
                    downloads, tables = web.run_web_steps(ws, r.steps, profile.date_format,
                                                          self.log, self.stop, trace=tr)
                    if r.extract.method != "none":
                        tr.start("extracao")
                    df, note = web.extract_web(ws, downloads, tables, r.extract, self.log)
                    if r.extract.method != "none":
                        tr.done("extracao", note or f"{0 if df is None else len(df)} linhas lidas")
                web.remember_browser(profile, name, failures[0][0] if failures else "")
                if failures:
                    tr.event("navegador", f"Executado no {nome} depois que "
                             + ", ".join(web.BROWSERS.get(b, b) for b, _ in failures) + " falhou")
                return df, note
            except web.BrowserFailure as exc:
                failures.append((name, exc))
                if k + 1 >= len(order):
                    err = web.all_failed(failures)
                    if err is exc:
                        raise
                    raise err from exc
                nxt = web.BROWSERS.get(order[k + 1], order[k + 1])
                self.log("warn", f"{exc} — tentando no {nxt}…")
                tr.event("navegador", f"{nome} falhou: {exc}")
                self.running_since = None
        raise web.WebError("Nenhum navegador disponível para este perfil MES.")

    def _retryable(self, exc: Exception) -> bool:
        """Falha passageira (rede, tela lenta, elemento demorou) → vale tentar de novo.
        Senha, login, configuração errada ou parada pelo usuário → não."""
        if self.timed_out_at or self.stop.is_set():
            return False
        if isinstance(exc, (StopRequested, web.WebLoginError, sap.SapPasswordExpired, sap.SapNotAvailable,
                            ValueError)):
            return False
        msg = str(exc).lower()
        blockers = ("senha", "login", "sem perfil", "sem conexão", "não cadastrad", "bloquead",
                    "não existe na lista", "formato aaaa", "variante", "scripting")
        return not any(b in msg for b in blockers)

    def _timeout_message(self) -> str:
        return (f"Tempo máximo de {self.robot.timeout_min} min excedido — robô interrompido "
                "para não segurar a fila dos outros")

    def _outputs(self, df: pd.DataFrame, full: pd.DataFrame | None = None) -> list[str]:
        r, out, msgs = self.robot, self.robot.output, []
        tr = self.trace
        if out.excel_enabled:
            tr.start("excel")
            folder = out.excel_folder or self.store.settings.default_excel_folder \
                or str(default_export_dir())
            xl_df = df if (out.columns_excel or full is None) else full
            try:
                path, warn = excel_out.write_excel(xl_df, folder, out.excel_filename, r.name,
                                                   out.excel_overwrite)
            except Exception as exc:
                self.outputs.append({"tipo": "excel", "status": "erro", "pasta": folder,
                                     "mensagem": str(exc)[:300]})
                raise
            self.log("success", f"Excel salvo: {path}")
            if warn:
                self.log("warn", warn)
                msgs.append(warn)
            msgs.append(f"Excel: {path.name}")
            self._excel_path = str(path)
            self.outputs.append({"tipo": "excel", "status": "ok", "arquivo": str(path),
                                 "linhas": len(xl_df), "mensagem": warn or ""})
            tr.done("excel", path.name)
        if out.mysql_enabled:
            tr.start("mysql")
            prof = self.store.mysql_profile(out.mysql_profile)
            if prof is None:
                raise ValueError("Destino MySQL marcado, mas sem perfil de banco selecionado.")
            table = out.mysql_table or r.name
            dest = {"tipo": "mysql", "status": "erro", "servidor": f"{prof.host}:{prof.port}",
                    "banco": prof.database, "tabela": table, "modo": out.mysql_mode}
            s = self.store.settings
            comment = (f"RPA Hub · {r.code} {r.name} · agente {s.agent_name} ({s.agent_id})"
                       + (f" · resp. {r.owner}" if r.owner else ""))
            pw = vault.get("mysql", prof.id)
            try:
                res = mysql_out.write(df, prof, pw, table, out.mysql_mode, out.mysql_keys,
                                      out.add_timestamp_column, out.mysql_missing,
                                      out.retention_months if out.mysql_mode == "append" else 0,
                                      comment=comment)
            except Exception as exc:
                dest["mensagem"] = str(exc)[:300]
                self.outputs.append(dest)
                raise
            if out.mysql_mode == "upsert":
                unchanged = res["rows"] - res["inserted"] - res["changed"]
                detail = (f"{res['inserted']} novas · {res['changed']} alteradas · "
                          f"{max(unchanged, 0)} sem mudança")
                if res["deleted"]:
                    detail += f" · {res['deleted']} removidas (sumiram do SAP)"
            else:
                detail = f"{res['rows']} linhas"
            if res["purged"]:
                detail += f" · {res['purged']} antigas apagadas (retenção)"
            if res.get("altered"):
                self.log("info", "Colunas ajustadas para caber os dados novos: " + ", ".join(res["altered"]))
            self.log("success", f"MySQL {prof.database}.{table}: {detail}")
            msgs.append(f"MySQL {table}: {detail}")
            verified = res.get("verified")
            dest.update(status="ok", linhas=res["rows"], novas=res["inserted"], alteradas=res["changed"],
                        removidas=res["deleted"], conferido=verified, mensagem=detail)
            if verified is not None and verified != res["rows"]:
                dest["status"] = "divergente"
                warn = (f"Conferência: {verified} linhas desta coleta no banco, mas {res['rows']} foram "
                        "enviadas — verifique a tabela.")
                self.log("warn", warn)
                msgs.append(warn)
                tr.event("conferencia", warn)
            elif verified is not None:
                self.log("info", f"Conferência no banco: {verified} linhas desta coleta gravadas ✓")
            self.outputs.append(dest)
            tr.done("mysql", detail + (f" · conferido: {verified}" if verified is not None else ""))
            if out.mysql_history and out.mysql_mode != "append":
                hist = f"{table}_historico"
                h = mysql_out.write(df, prof, pw, hist, "append", "", True, "keep",
                                    out.retention_months, comment=comment + " · histórico")
                self.outputs.append({"tipo": "mysql_historico", "status": "ok", "banco": prof.database,
                                     "tabela": hist, "linhas": h["rows"], "conferido": h.get("verified")})
                self.log("success", f"Histórico {hist}: +{h['rows']} linhas"
                         + (f" · {h['purged']} antigas apagadas" if h["purged"] else ""))
        return msgs


class RunManager(QObject):
    started = Signal(str)
    phase = Signal(str, str, str)
    log = Signal(str, str, str)
    finished = Signal(str, dict)
    data = Signal(str, object)
    source = Signal(str, object)
    busy_changed = Signal()

    def __init__(self, store: Store, parent=None):
        super().__init__(parent)
        self.store = store
        self.pool = QThreadPool(self)
        self._jobs: dict[str, RobotJob] = {}
        self._names: dict[str, str] = {}   # nome do robô (inclusive testes de robô ainda não salvo)
        self._abandoned_threads = 0
        self.last_data: dict[str, pd.DataFrame] = {}
        self.apply_settings()
        self.signals = RunSignals()
        self.signals.started.connect(self.started)
        self.signals.phase.connect(self._on_phase)
        self.signals.log.connect(self.log)
        self.signals.data.connect(self._on_data)
        self.signals.source.connect(self.source)
        self.signals.finished.connect(self._on_finished)
        self.signals.thread_released.connect(self._on_thread_released)
        self.watchdog = QTimer(self)
        self.watchdog.setInterval(5000)
        self.watchdog.timeout.connect(self._watch)
        self.watchdog.start()

    def apply_settings(self) -> None:
        base = max(1, int(self.store.settings.max_parallel or 3))
        # threads presas em robôs abandonados não contam contra o limite
        self.pool.setMaxThreadCount(base + self._abandoned_threads)

    # ---------------------------------------------------------------- consultas
    def is_running(self, robot_id: str) -> bool:
        return robot_id in self._jobs

    def name_of(self, robot_id: str) -> str:
        job = self._jobs.get(robot_id)
        if job is not None:
            return job.robot.name
        return self._names.get(robot_id, robot_id)

    def phase_of(self, robot_id: str) -> str | None:
        job = self._jobs.get(robot_id)
        return job.phase if job else None

    def running_count(self) -> int:
        return len(self._jobs)

    def current_step(self, robot_id: str) -> str:
        """Ex.: '4/9 · Passo 2: Carregar variante PCP' — para o monitoramento ao vivo."""
        job = self._jobs.get(robot_id)
        return job.trace.current_text() if job else ""

    def started_at(self, robot_id: str) -> float | None:
        job = self._jobs.get(robot_id)
        return (job.first_running or job.t0 or None) if job else None

    def is_test(self, robot_id: str) -> bool:
        job = self._jobs.get(robot_id)
        return bool(job and job.test)

    def counts(self) -> tuple[int, int]:
        """(executando, esperando)"""
        running = sum(1 for j in self._jobs.values() if j.phase == "running")
        return running, len(self._jobs) - running

    # ---------------------------------------------------------------- ações
    def run(self, robot: Robot, trigger: str = "manual", test: bool = False) -> bool:
        if robot.id in self._jobs:
            return False
        stop = threading.Event()
        job = RobotJob(self.store, Robot.from_dict(robot.to_dict()), trigger, test,
                       self.signals, stop)
        self._jobs[robot.id] = job
        self._names[robot.id] = robot.name
        running, waiting = self.counts()
        busy = running + waiting - 1 >= self.pool.maxThreadCount()
        text = (f"Na fila — {running + waiting - 1} robô(s) à frente, limite de "
                f"{self.store.settings.max_parallel} simultâneos" if busy else "Iniciando…")
        self.phase.emit(robot.id, "queued", text)
        self.pool.start(job)
        self.log.emit(robot.id, "info", f"▶ {robot.name} ({trigger}) — {text}")
        self.busy_changed.emit()
        return True

    def stop(self, robot_id: str) -> None:
        job = self._jobs.get(robot_id)
        if job is None:
            return
        job.stop.set()
        if job.phase == "queued":
            try:
                taken = self.pool.tryTake(job)
            except Exception:  # noqa: BLE001
                taken = False
            if taken:
                job.finish({"status": "cancelled", "rows": 0, "message": "Cancelado na fila"})

    def stop_all(self) -> None:
        for rid in list(self._jobs):
            self.stop(rid)

    def wait_all(self, ms: int = 15000) -> None:
        self.stop_all()
        self.pool.waitForDone(ms)

    # ---------------------------------------------------------------- vigia
    def _watch(self) -> None:
        now = time.time()
        for rid, job in list(self._jobs.items()):
            if job.phase != "running" or job.running_since is None or job.test:
                continue
            limit = float(job.robot.timeout_min or 20) * 60
            if job.timed_out_at is None and now - job.running_since > limit:
                job.timed_out_at = now
                job.stop.set()
                job.log("error", f"Tempo máximo de {job.robot.timeout_min} min excedido — interrompendo…")
            elif job.timed_out_at and job.force_closed_at is None \
                    and now - job.timed_out_at > STOP_GRACE_S:
                job.force_closed_at = now
                job.log("warn", "O robô não respondeu — fechando a janela SAP dele.")
                sid = job.session_id
                threading.Thread(target=sap.force_close_session, args=(sid,), daemon=True).start()
            elif job.force_closed_at and not job.abandoned \
                    and now - job.force_closed_at > ABANDON_GRACE_S:
                # a thread continua presa numa chamada do SAP: libera a vaga para os outros
                job.abandoned = True
                job.release_slots()
                self._abandoned_threads += 1
                self.apply_settings()
                job.log("error", "Vaga liberada à força; os outros robôs seguem normalmente.")
                job._failure = ("tempo", HINTS["tempo"])
                job.finish({"status": "error", "rows": 0, "message": job._timeout_message()})

    # ---------------------------------------------------------------- sinais
    def _on_phase(self, robot_id: str, phase: str, text: str) -> None:
        self.phase.emit(robot_id, phase, text)
        self.busy_changed.emit()

    def _on_data(self, robot_id: str, df) -> None:
        self.last_data[robot_id] = df
        self.data.emit(robot_id, df)

    def _on_finished(self, robot_id: str, result: dict) -> None:
        self._jobs.pop(robot_id, None)
        self.finished.emit(robot_id, result)
        self.busy_changed.emit()

    def _on_thread_released(self) -> None:
        self._abandoned_threads = max(0, self._abandoned_threads - 1)
        self.apply_settings()

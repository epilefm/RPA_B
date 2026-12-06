"""Rastro da execução: cada etapa do robô com status, horário, duração e mensagem.

Uma execução vira uma lista de etapas planejadas, por exemplo:
  fila → login → Passo 1 … Passo N → extração → tratamento → Excel → MySQL

Cada etapa termina como ok, erro, pulado, interrompido ou nao_executado. Quando algo falha, a
etapa que falhou recebe a mensagem (e a captura da tela, se houver) e as seguintes ficam como
"nao_executado". Assim dá para ver "fez login, abriu a MB52, falhou ao preencher o filtro".

O rastro vai para o histórico local (tela Execuções) e para o monitoramento (JSON / MySQL).
"""
from __future__ import annotations

import threading
import time
from datetime import datetime

from .models import STEP_TYPES, VKEYS, WEB_STEP_TYPES, Robot, Step

OK, ERROR, RUNNING, PENDING = "ok", "erro", "executando", "pendente"
SKIPPED, NOT_RUN, INTERRUPTED = "pulado", "nao_executado", "interrompido"


def _short_target(target: str) -> str:
    t = (target or "").strip()
    if "/" in t and t.startswith("wnd["):
        t = t.rsplit("/", 1)[-1]     # wnd[0]/usr/ctxtWERKS-LOW → ctxtWERKS-LOW
    return t[:70]


def step_title(step: Step, system: str) -> str:
    """Nome legível do passo. Nunca inclui o valor digitado em campos (pode ser dado sensível)."""
    t, v = step.type, (step.value or "").strip()
    kinds = WEB_STEP_TYPES if system == "MES" else STEP_TYPES
    kind = kinds.get(t, t)
    if step.note.strip():
        return f"{kind}: {step.note.strip()}"[:140]
    if system == "MES":
        if t == "goto":
            return f"Abrir página {v[:90]}"
        if t in ("wait", "press"):
            return f"{kind}: {v}" if v else kind
    else:
        if t == "transaction":
            tcode = v[2:] if v.lower().startswith("/n") else v
            return f"Abrir transação {tcode.upper()}"
        if t == "variant":
            return f"Carregar variante {v}"
        if t == "vkey":
            try:
                return f"Tecla {VKEYS.get(int(v or 0), v)}"
            except ValueError:
                return f"Tecla {v}"
        if t == "wait":
            return f"Aguardar {v or 1} s"
    target = _short_target(step.target)
    return f"{kind} · {target}"[:140] if target else kind


def plan_for(robot: Robot, test: bool) -> list[tuple[str, str, str]]:
    """Etapas previstas (chave, tipo, nome) — o que ainda não rodou aparece como 'pendente'."""
    is_mes = (robot.system or "SAP") == "MES"
    active = [s for s in robot.steps if s.enabled]
    items: list[tuple[str, str, str]] = [("fila", "fila", "Aguardar vaga para executar")]
    if is_mes:
        items.append(("navegador", "navegador", "Abrir navegador"))
        if not active or active[0].type != "goto":
            items.append(("login", "login", "Abrir o sistema e fazer login"))
    else:
        items.append(("login", "login", "Login e sessão SAP"))
    for n, s in enumerate(active, start=1):
        opt = " (opcional)" if s.optional else ""
        items.append((f"passo:{n}", "passo", f"Passo {n}: {step_title(s, robot.system)}{opt}"))
    if robot.extract.method != "none":
        items.append(("extracao", "extracao", "Extrair os dados"))
        items.append(("tratamento", "tratamento", "Tratar dados e escolher colunas"))
    if not test and robot.extract.method != "none":
        out = robot.output
        if out.excel_enabled:
            items.append(("excel", "destino", "Salvar Excel"))
        if out.mysql_enabled:
            items.append(("mysql", "destino", f"Gravar no MySQL ({out.mysql_table or robot.name})"))
    return items


class Trace:
    """Seguro entre threads (a thread do robô e o vigia podem escrever)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.items: list[dict] = []
        self.events: list[dict] = []
        self.failed: dict | None = None

    # ------------------------------------------------------------------ montagem
    def plan(self, entries: list[tuple[str, str, str]]) -> None:
        with self._lock:
            self.items = [self._new(k, e, n) for k, e, n in entries]

    @staticmethod
    def _new(key: str, etapa: str, nome: str) -> dict:
        return {"key": key, "etapa": etapa, "nome": nome, "status": PENDING, "inicio": None,
                "duracao_s": None, "mensagem": ""}

    def _get(self, key: str) -> dict | None:
        return next((it for it in self.items if it["key"] == key), None)

    def _running(self) -> dict | None:
        return next((it for it in self.items if it["status"] == RUNNING), None)

    @staticmethod
    def _close(it: dict, status: str, msg: str = "") -> None:
        t0 = it.pop("_t0", None)
        if t0 is not None:
            it["duracao_s"] = round(time.time() - t0, 1)
        it["status"] = status
        if msg:
            it["mensagem"] = str(msg)[:600]

    # ------------------------------------------------------------------ andamento
    def start(self, key: str, nome: str | None = None, etapa: str = "passo") -> None:
        """Começa uma etapa; a que estava em andamento termina como ok."""
        with self._lock:
            cur = self._running()
            if cur is not None and cur["key"] != key:
                self._close(cur, OK)
            it = self._get(key)
            if it is None:
                it = self._new(key, etapa, nome or key)
                self.items.append(it)
            if nome:
                it["nome"] = nome
            it.update(status=RUNNING, inicio=datetime.now().isoformat(timespec="seconds"),
                      duracao_s=None, mensagem="")
            it["_t0"] = time.time()

    def done(self, key: str | None = None, msg: str = "") -> None:
        with self._lock:
            it = self._get(key) if key else self._running()
            if it is not None and it["status"] in (RUNNING, PENDING):
                self._close(it, OK, msg)

    def skip(self, key: str, msg: str = "") -> None:
        with self._lock:
            cur = self._running()
            if cur is not None and cur["key"] != key:
                self._close(cur, OK)
            it = self._get(key)
            if it is not None and it["status"] in (PENDING, RUNNING):
                self._close(it, SKIPPED, msg)

    def note(self, msg: str, key: str | None = None) -> None:
        """Acrescenta um detalhe à etapa (ex.: '1.240 linhas')."""
        with self._lock:
            it = self._get(key) if key else self._running()
            if it is not None:
                it["mensagem"] = str(msg)[:600]

    def event(self, kind: str, msg: str) -> None:
        """Acontecimentos fora da sequência: nova tentativa, troca de navegador, avisos."""
        with self._lock:
            self.events.append({"hora": datetime.now().isoformat(timespec="seconds"), "tipo": kind,
                                "mensagem": str(msg)[:600]})

    def reset_from(self, key: str) -> None:
        """Outra tentativa (ou outro navegador): da etapa `key` em diante volta a 'pendente'."""
        with self._lock:
            hit = False
            for it in self.items:
                hit = hit or it["key"] == key
                if hit:
                    it.pop("_t0", None)
                    it.update(status=PENDING, inicio=None, duracao_s=None, mensagem="")
                    it.pop("captura", None)

    # ------------------------------------------------------------------ fim
    def active_key(self) -> str:
        with self._lock:
            it = self._running()
            return it["key"] if it else ""

    def fail(self, msg: str, screenshot: str = "") -> None:
        with self._lock:
            if self.failed is not None:
                return
            it = self._running()
            if it is None:   # falhou entre etapas (ex.: antes de começar) → etapa própria, no lugar certo
                pos = next((i for i, x in enumerate(self.items) if x["status"] == PENDING), len(self.items))
                it = self._new("preparacao", "preparacao",
                               "Preparar a execução" if pos == 0 else "Entre etapas")
                self.items.insert(pos, it)
            self._close(it, ERROR, msg)
            if screenshot:
                it["captura"] = screenshot
            self.failed = it
            for x in self.items:
                if x["status"] == PENDING:
                    x["status"] = NOT_RUN

    def interrupt(self, msg: str) -> None:
        with self._lock:
            it = self._running()
            if it is not None:
                self._close(it, INTERRUPTED, msg)
            for x in self.items:
                if x["status"] == PENDING:
                    x["status"] = NOT_RUN

    def finish(self) -> None:
        with self._lock:
            it = self._running()
            if it is not None:
                self._close(it, OK)
            for x in self.items:
                if x["status"] == PENDING:
                    x["status"] = SKIPPED

    # ------------------------------------------------------------------ leitura
    def current_text(self) -> str:
        with self._lock:
            it = self._running()
            if it is None:
                return ""
            n = self.items.index(it) + 1
            return f"{n}/{len(self.items)} · {it['nome']}"

    def to_list(self) -> list[dict]:
        with self._lock:
            out = []
            for i, it in enumerate(self.items, start=1):
                d = {k: v for k, v in it.items() if not k.startswith("_") and k != "key"}
                d["n"] = i
                d["chave"] = it["key"]
                if it["status"] == RUNNING and "_t0" in it:
                    d["duracao_s"] = round(time.time() - it["_t0"], 1)
                out.append(d)
            return out


# =========================================================================== classificação

CATEGORIES: dict[str, str] = {
    "senha": "Login / senha",
    "sistema_fora": "Sistema fora do ar ou sem rede",
    "navegador": "Navegador",
    "sap_gui": "SAP GUI / scripting",
    "automacao": "Passo da automação",
    "extracao": "Extração dos dados",
    "tratamento": "Tratamento / colunas",
    "banco": "Banco de dados (MySQL)",
    "arquivo": "Arquivo Excel",
    "tempo": "Tempo máximo excedido",
    "configuracao": "Configuração do robô",
    "interrompido": "Interrompido",
    "desconhecido": "Não identificado",
}

HINTS: dict[str, str] = {
    "senha": "Confira a senha em Conexões (Trocar senha) e se o usuário não está bloqueado no sistema.",
    "sistema_fora": "Abra o sistema manualmente neste PC. Se também não abrir, é rede, VPN ou o servidor "
                    "do sistema — não é o robô.",
    "navegador": "Nenhum navegador conseguiu abrir. Reinicie o PC ou instale o navegador reserva "
                 "(Conexões → MES).",
    "sap_gui": "Confira se o SAP Logon está instalado/aberto e se o scripting está ativo (Configurações → "
               "Checklist do SAP GUI).",
    "automacao": "A tela pode ter mudado ou o filtro ficou inválido. Abra o robô no passo indicado e use "
                 "'Testar' (janela visível) para ver onde trava.",
    "extracao": "Os passos rodaram, mas a tabela/relatório não foi lida. Confira o método de extração e se "
                "a consulta trouxe resultado.",
    "tratamento": "Revise Destino → Escolher colunas (coluna renomeada ou tipo forçado).",
    "banco": "Teste a conexão MySQL em Conexões. Veja também se a tabela e a chave estão corretas.",
    "arquivo": "O Excel de destino pode estar aberto por alguém ou a pasta sem permissão.",
    "tempo": "O robô passou do tempo máximo. Veja em qual passo ele parou — pode ser pop-up inesperado "
             "ou sistema lento.",
    "configuracao": "Edite o robô e revise a aba indicada na mensagem.",
    "interrompido": "",
    "desconhecido": "Veja a mensagem e o log do dia (Execuções → Logs).",
}


def classify(exc: BaseException | None, failed_key: str, message: str = "",
             timed_out: bool = False, system: str = "SAP") -> str:
    """Categoria da falha, para a gestão separar problema de sistema, de automação, de PC etc."""
    if timed_out:
        return "tempo"
    name = exc.__class__.__name__ if exc is not None else ""
    msg = (message or str(exc or "")).lower()
    if name in ("SapPasswordExpired", "WebPasswordExpired", "WebLoginError") or \
            any(w in msg for w in ("senha", "recusou o login", "login bloqueado")):
        return "senha"
    if getattr(exc, "category", ""):
        return exc.category  # type: ignore[union-attr]
    if name == "BrowserFailure":
        return "sistema_fora" if getattr(exc, "network", False) else "navegador"
    if any(w in msg for w in ("fora do ar", "sem rede", "sem vpn", "problema no servidor",
                              "err_name_not_resolved", "err_connection")):
        return "sistema_fora"
    if name in ("SapNotAvailable",) or any(w in msg for w in ("scripting", "sap logon", "saplogon",
                                                                 "sap gui")):
        return "sap_gui"
    module = type(exc).__module__ if exc is not None else ""
    if failed_key == "mysql" or module.startswith("pymysql"):
        return "banco"
    if failed_key == "excel" or isinstance(exc, PermissionError):
        return "arquivo"
    if failed_key.startswith("passo:"):
        return "automacao"
    if failed_key == "navegador":
        return "navegador"
    if failed_key == "login":
        return "sistema_fora" if system == "MES" else "sap_gui"
    if failed_key == "extracao":
        return "extracao"
    if failed_key == "tratamento":
        return "tratamento"
    if isinstance(exc, ValueError) or any(w in msg for w in ("sem perfil", "sem conexão", "escolha")):
        return "configuracao"
    return "desconhecido"

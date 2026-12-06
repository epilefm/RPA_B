"""Motor web (GMES / MES) com Playwright.

Como roda vários robôs ao mesmo tempo sem um atrapalhar o outro:
  * Cada execução abre o SEU navegador (invisível por padrão) com cookies isolados.
  * O login é feito uma vez e a sessão (cookies) fica salva em %APPDATA%/RPAHub/web_sessions;
    os próximos robôs já entram logados. Se a sessão expirar, um robô refaz o login (com trava,
    para não logarem todos juntos) e os demais reaproveitam.
  * Downloads (Excel/CSV) são capturados direto, sem janela "Salvar como".
  * Em erro, uma captura da tela é salva em logs/ para mostrar onde travou.
  * Avisos/comunicados que o sistema mostra sozinho (ex.: janela de "atualizações" logo após o
    login) são fechados automaticamente pelo X / Fechar / OK (ou Esc) — só os que aparecem ao entrar
    ou ao abrir uma página, ou que ficam NA FRENTE de um clique; janelas que o próprio robô abre num
    passo não são tocadas.
  * Navegador reserva: se o preferido (ex.: Edge) não abrir, travar ou não carregar o sistema, o
    robô tenta sozinho no próximo (Chrome → Chromium embutido → Firefox embutido) e lembra por
    algumas horas qual funcionou. Se NENHUM abrir o sistema, o problema é o sistema/rede, não o
    navegador — e a mensagem diz isso.
"""
from __future__ import annotations

import ast
import glob
import hashlib
import json
import os
import re
import subprocess
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.parse import urljoin

import pandas as pd

from .. import vault
from ..models import ExtractConfig, MesProfile, Step
from ..paths import data_dir, logs_dir, temp_dir
from ..sap.gui import StopRequested
from ..variables import render

Log = Callable[[str, str], None]


class WebError(Exception):
    pass


class WebLoginError(WebError):
    pass


class WebPasswordExpired(WebLoginError):
    pass


class BrowserFailure(WebError):
    """O navegador não abriu, travou ou não carregou a página → vale tentar em outro navegador.

    kind: launch  = o navegador nem abriu (não instalado, bloqueado, corrompido)
          network = abriu, mas a rede não chegou ao sistema (DNS, conexão recusada, sem VPN)
          load    = abriu, mas a página não carregou (tempo esgotado, erro de certificado…)
          crash   = fechou/travou no meio
    """

    def __init__(self, msg: str, kind: str = "load"):
        super().__init__(msg)
        self.kind = kind

    @property
    def network(self) -> bool:
        return self.kind == "network"


class AllBrowsersFailed(WebError):
    def __init__(self, msg: str, category: str):
        super().__init__(msg)
        self.category = category


_LOGIN_LOCKS: dict[str, threading.Lock] = {}
_SEMAPHORES: dict[str, threading.BoundedSemaphore] = {}
_BLOCKED: dict[str, str] = {}
_LOCK = threading.Lock()

CHANNELS = {"msedge": "msedge", "chrome": "chrome", "chromium": None}
BROWSERS: dict[str, str] = {"msedge": "Microsoft Edge", "chrome": "Google Chrome",
                            "chromium": "Chromium (embutido)", "firefox": "Firefox (embutido)"}
FALLBACK_ORDER = ("msedge", "chrome", "chromium", "firefox")
STICKY_S = 6 * 3600          # depois de um navegador falhar, usa o que funcionou por 6 h
_NETWORK_ERRORS = ("ERR_NAME_NOT_RESOLVED", "ERR_INTERNET_DISCONNECTED", "ERR_CONNECTION_REFUSED",
                   "ERR_ADDRESS_UNREACHABLE", "ERR_NETWORK_CHANGED", "ERR_CONNECTION_TIMED_OUT",
                   "ERR_TIMED_OUT", "ERR_CONNECTION_RESET", "ERR_NETWORK_ACCESS_DENIED",
                   "NS_ERROR_UNKNOWN_HOST", "NS_ERROR_CONNECTION_REFUSED", "NS_ERROR_NET_TIMEOUT",
                   "NS_ERROR_OFFLINE", "NS_ERROR_NET_RESET")
_PREFERRED: dict[str, tuple[str, float, str]] = {}   # perfil → (navegador que funcionou, quando, falhou)
LOGIN_ERROR_SELECTORS = "[role=alert], .error, .alert-danger, .alert-error, .invalid-feedback, .msg-erro"
AUTO_USER_SELECTOR = ("input:visible:not([type=password]):not([type=hidden]):not([type=checkbox])"
                      ":not([type=radio]):not([type=submit]):not([type=button]):not([type=search])")
INTERNAL_URLS = ("edge://", "chrome://", "about:", "devtools://", "chrome-extension://")
DOWNLOAD_TIMEOUT_S = 600   # relatórios grandes podem demorar a gerar
# palavras que indicam senha recusada (outras mensagens na tela de login não bloqueiam a senha)
_AUTH_FAIL = re.compile(r"inv[aá]lid|incorret|errad|n[aã]o confere|invalid|incorrect|wrong|falh|negad|"
                        r"denied|bloquead|locked|n[aã]o autorizad|unauthori", re.I)
# senha vencida (cuidado: "sessão expirada" é comum na tela de login e NÃO é senha vencida)
_PW_EXPIRED = re.compile(r"senha\s+(foi\s+)?(expirad|expirou|vencid)|(expirad|vencid)\w*\s+.{0,25}senha|"
                         r"password\s+(has\s+)?expired|expired\s+password", re.I)
# indicadores de carregamento dos frameworks web mais comuns
BUSY_SELECTORS = [
    "[aria-busy='true']", ".loading", ".loader", ".spinner", ".spinner-border", ".blockUI.blockOverlay",
    ".blockUI.blockMsg", ".k-loading-mask", ".el-loading-mask", ".ant-spin-spinning", ".v-overlay--active",
    ".MuiBackdrop-root .MuiCircularProgress-root", ".dx-loadpanel-content", ".ui-widget-overlay",
    "#loading", "#loader", ".overlay-loading", ".pace-active", ".x-mask-msg", ".z-loading",
]
_BUSY_JS = """(sels) => sels.some(s => {
  let els; try { els = document.querySelectorAll(s); } catch (e) { return false; }
  return [...els].some(e => { const st = getComputedStyle(e); const r = e.getBoundingClientRect();
    return st.display !== 'none' && st.visibility !== 'hidden' && parseFloat(st.opacity || '1') > 0.05
           && r.width > 4 && r.height > 4; });
})"""


# avisos/comunicados que o sistema abre sozinho (modais dos frameworks mais comuns)
POPUP_SELECTORS = ", ".join([
    "[role=dialog]", "[role=alertdialog]", "dialog[open]", ".modal.show", ".modal.in",
    ".modal[style*='display: block']", ".modal-dialog", ".ui-dialog", ".k-window", ".swal2-popup",
    ".el-message-box", ".el-dialog", ".ant-modal", ".MuiDialog-paper", ".v-dialog--active", ".x-window",
    ".z-window-modal", ".z-window-highlighted", ".bootbox", ".dx-popup-wrapper .dx-overlay-content",
    ".fancybox-container", ".featherlight", ".popup", ".modal", "#popup", "#modal", ".aviso", ".comunicado",
])
POPUP_CLOSE_SELECTORS = ", ".join([
    "[aria-label*='close' i]", "[aria-label*='fechar' i]", "[title*='fechar' i]", "[title*='close' i]",
    "[data-dismiss='modal']", "[data-bs-dismiss='modal']", ".close", ".btn-close", ".modal-close",
    ".k-window-action", ".k-window-titlebar-action", ".ui-dialog-titlebar-close", ".swal2-close",
    ".swal2-confirm", ".el-dialog__headerbtn", ".el-message-box__headerbtn", ".ant-modal-close",
    ".x-tool-close", ".z-window-close", ".fancybox-close-small", ".featherlight-close",
])
_CLOSE_TEXT = re.compile(r"^\s*(×|✕|✖|x|fechar|ok|entendi|ciente|estou ciente|close|continuar|"
                         r"li e concordo|confirmar leitura|não mostrar novamente|nao mostrar novamente)\s*$", re.I)
# passo gravado que fecha um aviso (ex.: clique no X) — se o aviso não vier desta vez, o passo é pulado
_CLOSE_STEP = re.compile(r"fechar|close|dismiss|×|✕|✖|ciente|entendi", re.I)
_POPUP_JS = r"""(sel) => {
  const out = [];
  document.querySelectorAll('[data-rpa-popup]').forEach(e => e.removeAttribute('data-rpa-popup'));
  let n = 0;
  for (const el of document.querySelectorAll(sel)) {
    if (el.hasAttribute('data-rpa-popup-skip')) continue;
    const r = el.getBoundingClientRect(); const st = getComputedStyle(el);
    if (r.width < 120 || r.height < 50 || st.visibility === 'hidden' || st.display === 'none'
        || parseFloat(st.opacity || '1') < 0.1) continue;
    // só conta se estiver NA FRENTE: o elemento no centro (topo) da caixa pertence a ela
    const x = Math.min(Math.max(r.left + r.width / 2, 1), innerWidth - 2);
    const y = Math.min(Math.max(r.top + Math.min(r.height / 2, 40), 1), innerHeight - 2);
    const top = document.elementFromPoint(x, y);
    if (!top || !(el === top || el.contains(top))) continue;
    if (out.some(o => o.el.contains(el))) continue;   // caixa dentro de outra já listada
    el.setAttribute('data-rpa-popup', String(n));
    out.push({el, n: n++, text: (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 160)});
  }
  return out.map(o => ({n: o.n, text: o.text}));
}"""


def _noop(_l: str, _m: str) -> None:
    pass


def semaphore(profile: MesProfile) -> threading.BoundedSemaphore:
    with _LOCK:
        size = max(1, int(profile.max_parallel or 3))
        sem = _SEMAPHORES.get(profile.id)
        if sem is None or getattr(sem, "_rpa_size", None) != size:
            sem = threading.BoundedSemaphore(size)
            sem._rpa_size = size  # type: ignore[attr-defined]
            _SEMAPHORES[profile.id] = sem
        return sem


def _login_lock(profile_id: str) -> threading.Lock:
    with _LOCK:
        return _LOGIN_LOCKS.setdefault(profile_id, threading.Lock())


def state_path(profile_id: str) -> Path:
    d = data_dir() / "web_sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{profile_id}.json"


def clear_session(profile_id: str) -> None:
    state_path(profile_id).unlink(missing_ok=True)


def unblock(profile_id: str) -> None:
    _BLOCKED.pop(profile_id, None)


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


# =========================================================================== navegadores

def _pw_browsers_dir() -> str:
    return os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or os.path.join(
        os.environ.get("LOCALAPPDATA", ""), "ms-playwright")


def _expected_dirs(name: str) -> list[str]:
    """Pastas que ESTA versão do Playwright usa (a revisão muda a cada versão — uma pasta antiga
    não serve)."""
    try:
        import playwright
        raw = (Path(playwright.__file__).parent / "driver" / "package" / "browsers.json").read_text(
            encoding="utf-8")
        rev = {b["name"]: b["revision"] for b in json.loads(raw)["browsers"]}
        if name == "chromium":   # o modo invisível usa o "headless shell", baixado junto
            return [f"chromium-{rev['chromium']}", f"chromium_headless_shell-{rev['chromium-headless-shell']}"]
        return [f"{name}-{rev[name]}"]
    except Exception:  # noqa: BLE001
        return []


def browser_installed(name: str) -> bool:
    """Edge/Chrome: são os do PC. Chromium/Firefox embutidos: baixados à parte, na revisão certa."""
    if name not in ("chromium", "firefox"):
        return True
    base = _pw_browsers_dir()
    dirs = _expected_dirs(name)
    if not dirs:
        return bool(glob.glob(os.path.join(base, f"{name}-*")))
    return all(os.path.exists(os.path.join(base, d, "INSTALLATION_COMPLETE")) for d in dirs)


def browser_order(profile: MesProfile) -> list[str]:
    """Ordem de tentativa: o que funcionou por último (se o preferido falhou há pouco), o preferido,
    e depois os reservas instalados."""
    first = profile.browser if profile.browser in BROWSERS else "msedge"
    order = [first]
    if getattr(profile, "browser_fallback", True):
        order += [b for b in FALLBACK_ORDER if b != first and browser_installed(b)]
    sticky = _PREFERRED.get(profile.id)
    if sticky and time.time() - sticky[1] < STICKY_S and sticky[0] in order:
        order.remove(sticky[0])
        order.insert(0, sticky[0])
    return order


def remember_browser(profile: MesProfile, name: str, failed: str = "") -> None:
    if name == profile.browser:
        _PREFERRED.pop(profile.id, None)
    elif failed or profile.id in _PREFERRED:
        prev = _PREFERRED.get(profile.id)
        _PREFERRED[profile.id] = (name, time.time(), failed or (prev[2] if prev else ""))


def browser_in_use(profile: MesProfile) -> tuple[str, str]:
    """(navegador em uso, navegador que falhou) — para o monitoramento."""
    sticky = _PREFERRED.get(profile.id)
    if sticky and time.time() - sticky[1] < STICKY_S:
        return sticky[0], sticky[2]
    return profile.browser, ""


def all_failed(failures: list[tuple[str, Exception]]) -> WebError:
    """Junta as falhas. Os que abriram e esbarraram na rede, sem nenhum que carregou mal → sistema
    fora do ar / sem rede. (Navegador que nem abriu não conta: ele não chegou a tentar o sistema.)"""
    if len(failures) == 1:
        exc = failures[0][1]
        return exc if isinstance(exc, WebError) else WebError(str(exc))
    names = ", ".join(BROWSERS.get(b, b) for b, _ in failures)
    detail = " | ".join(f"{BROWSERS.get(b, b)}: {str(e)[:140]}" for b, e in failures)
    kinds = {getattr(e, "kind", "load") for _, e in failures}
    if "network" in kinds and kinds <= {"network", "launch"}:
        return AllBrowsersFailed(
            f"O sistema não abriu em nenhum navegador ({names}): parece fora do ar, sem rede ou sem VPN — "
            f"não é problema do navegador nem do robô. Detalhes: {detail}", "sistema_fora")
    return AllBrowsersFailed(f"Nenhum navegador conseguiu executar ({names}). Detalhes: {detail}", "navegador")


def install_browser(name: str) -> str:
    """Baixa o Chromium/Firefox do Playwright (navegador reserva). Pode levar alguns minutos."""
    from playwright._impl._driver import compute_driver_executable, get_driver_env
    driver = compute_driver_executable()
    cmd = [*driver] if isinstance(driver, (tuple, list)) else [str(driver)]
    res = subprocess.run([*cmd, "install", name], env=get_driver_env(), capture_output=True, text=True,
                         errors="replace", timeout=1800,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if res.returncode != 0:
        raise WebError(f"Não consegui instalar o {BROWSERS.get(name, name)}: "
                       f"{(res.stderr or res.stdout).strip()[-300:]}")
    return f"{BROWSERS.get(name, name)} instalado."


# =========================================================================== seletores

_ALLOWED = {"locator", "get_by_role", "get_by_text", "get_by_label", "get_by_placeholder",
            "get_by_alt_text", "get_by_title", "get_by_test_id", "frame_locator", "filter", "nth",
            "first", "last", "content_frame", "and_", "or_"}


def _literal(page, node):
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
            and isinstance(node.func.value, ast.Name) and node.func.value.id == "re" \
            and node.func.attr == "compile":
        args = [ast.literal_eval(a) for a in node.args]
        return re.compile(*args)
    if isinstance(node, (ast.Call, ast.Attribute)):
        return _chain(page, node)   # ex.: filter(has=page.get_by_text("x"))
    return ast.literal_eval(node)


def _chain(page, node):
    calls = []
    while True:
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            calls.append((node.func.attr, node.args, node.keywords))
            node = node.func.value
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            calls.append((node.func.id, node.args, node.keywords))
            break
        elif isinstance(node, ast.Attribute):
            calls.append((node.attr, None, None))
            node = node.value
        elif isinstance(node, ast.Name) and node.id == "page":
            break
        else:
            raise WebError("Seletor não suportado")
    obj = page
    for name, args, kws in reversed(calls):
        if name not in _ALLOWED:
            raise WebError(f"Função de seletor não permitida: {name}")
        if args is None:
            obj = getattr(obj, name)
        else:
            obj = getattr(obj, name)(*[_literal(page, a) for a in args],
                                     **{k.arg: _literal(page, k.value) for k in kws if k.arg})
    return obj


def resolve(page, target: str):
    """Aceita CSS/XPath/text= (ex.: #linha, text=Exportar) ou expressão do gravador
    (ex.: get_by_role("button", name="Pesquisar"))."""
    t = target.strip()
    if t.startswith("page."):
        t = t[5:]
    if re.match(r"^(get_by_\w+|locator|frame_locator)\(", t):
        try:
            return _chain(page, ast.parse(t, mode="eval").body)
        except SyntaxError as exc:
            raise WebError(f"Seletor inválido: {target}") from exc
    return page.locator(t).first


# =========================================================================== leitura de arquivos
# (em files.py: Excel/CSV/HTML/XML com células mescladas, cabeçalho em vários níveis, totais…)
from .files import frame_from_rows, guess_delimiter, read_file, read_page_table, spreadsheetml_grid  # noqa: E402,F401

_guess_delimiter = guess_delimiter   # nomes antigos (compatibilidade)
__all__ = ["WebSession", "WebError", "WebLoginError", "WebPasswordExpired", "run_web_steps",
           "extract_web", "test_login", "read_file", "read_page_table", "frame_from_rows",
           "semaphore", "state_path", "clear_session", "unblock", "resolve"]


def _spreadsheetml_rows(raw: bytes) -> list[list]:
    return spreadsheetml_grid(raw)[0]


# =========================================================================== sessão

class WebSession:
    """Um navegador isolado para UM robô (use com `with`). Thread própria, Playwright próprio."""

    def __init__(self, profile: MesProfile, log: Log = _noop, stop: threading.Event | None = None,
                 visible: bool = False, robot_name: str = "robo", browser: str | None = None,
                 on_screenshot: Callable[[str], None] | None = None):
        self.profile, self.log, self.stop = profile, log, stop
        self.visible, self.robot_name = visible, robot_name
        self.browser_name = browser or profile.browser or "msedge"
        self.on_screenshot = on_screenshot
        self.pw = self.browser = self.context = self.page = None
        self._state_loaded_at = 0.0
        self.pages: list = []          # todas as abas abertas (a 1ª é a principal)
        self.downloads: list = []      # downloads recebidos de QUALQUER aba
        self.saved_files: list[Path] = []
        self._busy_disabled = False
        self.trace = None              # rastro da execução (o runner preenche) — avisos fechados viram evento
        self.popups_closed: list[str] = []

    # ---------------------------------------------------------------- ciclo de vida
    def __enter__(self) -> "WebSession":
        from playwright.sync_api import sync_playwright
        p = self.profile
        self.pw = sync_playwright().start()
        headless = p.headless and not self.visible
        name = self.browser_name
        light = getattr(p, "light_mode", True)
        try:
            if name == "firefox":
                prefs = {"permissions.default.image": 2} if light else {}
                self.browser = self.pw.firefox.launch(headless=headless, firefox_user_prefs=prefs)
            else:
                channel = CHANNELS.get(name, "msedge")
                args = ["--no-first-run", "--disable-extensions", "--disable-background-networking",
                        "--mute-audio", "--disable-features=Translate,msEdgeShopping,EdgeCollections"]
                if light:
                    args.append("--blink-settings=imagesEnabled=false")   # sem imagens: mais leve
                self.browser = self.pw.chromium.launch(headless=headless, args=args,
                                                       **({"channel": channel} if channel else {}))
        except Exception as exc:  # noqa: BLE001
            self.pw.stop()
            first = str(exc).strip().splitlines()[0] if str(exc).strip() else exc.__class__.__name__
            raise BrowserFailure(f"Não consegui abrir o {BROWSERS.get(name, name)} ({first[:180]})",
                                 "launch") from exc
        sp = state_path(p.id)
        kw = {"accept_downloads": True, "locale": "pt-BR", "viewport": {"width": 1440, "height": 900}}
        if sp.exists():
            kw["storage_state"] = str(sp)
            self._state_loaded_at = sp.stat().st_mtime
        try:
            self.context = self.browser.new_context(**kw)
        except Exception:  # noqa: BLE001 - sessão salva corrompida → começa sem ela
            kw.pop("storage_state", None)
            self._state_loaded_at = 0.0
            self.context = self.browser.new_context(**kw)
        self.context.set_default_timeout(max(5, int(p.timeout_s or 30)) * 1000)
        # página inteira pode demorar mais que um elemento: carregar o sistema tem prazo maior
        self.context.set_default_navigation_timeout(self.nav_timeout_s * 1000)
        self.context.on("page", self._on_page)     # também pega abas abertas pelo sistema
        self.page = self.context.new_page()
        self.log("info", f"Navegador {'visível' if not headless else 'em segundo plano'} aberto "
                         f"({BROWSERS.get(name, name)})")
        return self

    @property
    def nav_timeout_s(self) -> int:
        return max(60, int(self.profile.timeout_s or 30) * 2)

    def browser_alive(self) -> bool:
        try:
            return self.browser is not None and self.browser.is_connected()
        except Exception:  # noqa: BLE001
            return False

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None and exc_type is not StopRequested and self.page is not None:
            try:
                safe = re.sub(r"[^\w-]+", "_", self.robot_name)
                shot = logs_dir() / f"erro_{safe}_{datetime.now():%Y%m%d_%H%M%S}.png"
                self.page.screenshot(path=str(shot), full_page=True, timeout=10000)
                self.log("warn", f"Captura da tela no momento do erro: {shot}")
                if self.on_screenshot is not None:
                    self.on_screenshot(str(shot))
            except Exception:  # noqa: BLE001
                pass
        for closer in (lambda: self.context.close(), lambda: self.browser.close(),
                       lambda: self.pw.stop()):
            try:
                closer()
            except Exception:  # noqa: BLE001
                pass
        for f in self.saved_files:   # arquivos baixados nunca ficam para trás, mesmo com erro
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass

    # ---------------------------------------------------------------- eventos do navegador
    def _on_page(self, pg) -> None:
        pg.on("dialog", self._on_dialog)
        pg.on("download", self._on_download)   # (o Playwright exige função Python, não list.append)
        self.pages.append(pg)

    def _on_download(self, download) -> None:
        self.downloads.append(download)

    def _on_dialog(self, dialog) -> None:
        """alert/confirm/prompt do sistema (ex.: 'Deseja exportar?'). Por padrão o Playwright CANCELA
        — o que cancelaria a exportação. Aqui sempre confirma e registra no log."""
        msg = " ".join((dialog.message or "").split())
        self.log("warn", f"Mensagem do sistema ({dialog.type}): “{msg[:160]}” — confirmada automaticamente.")
        try:
            dialog.accept()
        except Exception:  # noqa: BLE001
            pass

    def pump(self, ms: int = 250) -> None:
        """Espera processando eventos (downloads, mensagens). time.sleep NÃO processa eventos."""
        for pg in [self.page, *reversed(self.pages)]:
            try:
                if pg is not None and not pg.is_closed():
                    pg.wait_for_timeout(ms)
                    return
            except Exception:  # noqa: BLE001
                continue
        time.sleep(ms / 1000)

    def ensure_page(self) -> None:
        """Se a aba atual foi fechada (ex.: aba do relatório), volta para a última aberta."""
        if self.page is not None and not self.page.is_closed():
            return
        open_pages = [pg for pg in self.pages if not pg.is_closed()]
        if open_pages:
            self.page = open_pages[-1]
            self.log("info", "A aba atual foi fechada — continuando na aba anterior.")
        else:
            self.page = self.context.new_page()

    def adopt_popup(self, since: int) -> None:
        """Se a ação abriu uma aba nova com conteúdo, o robô continua nela."""
        for pg in reversed(self.pages[since:]):
            try:
                if pg.is_closed():
                    continue
                pg.wait_for_load_state("domcontentloaded", timeout=10000)
                url = pg.url or ""
                if pg.is_closed() or url in ("", "about:blank") or url.lower().startswith(INTERNAL_URLS):
                    continue
            except Exception:  # noqa: BLE001
                continue
            if pg is not self.page:
                self.page = pg
                self.log("info", f"Nova aba aberta ({pg.title() or url}) — continuando nela.")
            return

    def wait_busy(self) -> None:
        """Espera sumir indicadores de carregamento (spinner, 'carregando…', tela bloqueada)."""
        if self._busy_disabled or self.page is None:
            return
        limit = min(90, max(10, int(self.profile.timeout_s or 30) * 2))
        start = time.time()
        warned = False
        tried_popup = False
        while time.time() - start < limit:
            try:
                busy = self.page.evaluate(_BUSY_JS, BUSY_SELECTORS)
            except Exception:  # noqa: BLE001 - página trocando no meio → espera carregar e tenta de novo
                try:
                    self.page.wait_for_load_state("domcontentloaded", timeout=5000)
                except Exception:  # noqa: BLE001
                    return
                continue
            if not busy:
                return
            # overlay de um aviso (ex.: .ui-widget-overlay) parece "carregando" — fecha o aviso e reavalia
            if not tried_popup and time.time() - start > 1:
                tried_popup = True
                if self.dismiss_popups():
                    continue
            if not warned and time.time() - start > 3:
                self.log("info", "Aguardando a tela terminar de carregar…")
                warned = True
            self._check_stop()
            self.pump(250)
        self._busy_disabled = True
        self.log("warn", "Um indicador de carregamento continuou visível — seguindo mesmo assim.")

    def save_state(self) -> None:
        """Salva cookies de forma atômica (outro robô pode estar lendo o arquivo ao mesmo tempo)."""
        sp = state_path(self.profile.id)
        tmp = sp.with_name(f"{sp.stem}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(self.context.storage_state()), encoding="utf-8")
        for _ in range(20):
            try:
                tmp.replace(sp)
                break
            except PermissionError:
                time.sleep(0.1)
        self._state_loaded_at = sp.stat().st_mtime if sp.exists() else time.time()

    # ---------------------------------------------------------------- login
    def _check_stop(self) -> None:
        if self.stop is not None and self.stop.is_set():
            raise StopRequested()

    def on_login_page(self) -> bool:
        sel = self.profile.password_selector or "input[type=password]"
        try:
            return resolve(self.page, sel).is_visible()
        except Exception:  # noqa: BLE001
            return False

    def _settle(self, ms: int = 3000) -> None:
        """Depois de cada ação: espera a página carregar, a rede acalmar e o 'carregando…' sumir."""
        try:
            self.page.wait_for_load_state("domcontentloaded", timeout=max(5000, ms))
        except Exception:  # noqa: BLE001
            pass
        try:
            self.page.wait_for_load_state("networkidle", timeout=ms)
        except Exception:  # noqa: BLE001
            pass
        self.wait_busy()

    def _open(self, full: str) -> None:
        from playwright.sync_api import Error as PwError
        from playwright.sync_api import TimeoutError as PwTimeout
        nome = BROWSERS.get(self.browser_name, self.browser_name)
        try:
            resp = self.page.goto(full, wait_until="domcontentloaded")
        except PwTimeout as exc:
            raise BrowserFailure(f"A página {full} não carregou em {self.nav_timeout_s} s no {nome}.") from exc
        except PwError as exc:
            first = str(exc).splitlines()[0]
            code = next((c for c in _NETWORK_ERRORS if c in first), "")
            if code:
                raise BrowserFailure(f"Não consegui abrir {full}: sistema fora do ar, sem rede ou sem VPN "
                                     f"({code}, no {nome}).", "network") from exc
            if "ERR_" in first or "NS_ERROR" in first or "SEC_ERROR" in first:
                raise BrowserFailure(f"O {nome} não conseguiu abrir {full} "
                                     f"({first.split(':')[-1].strip()[:120]}).") from exc
            if not self.browser_alive():
                raise BrowserFailure(f"O {nome} fechou ou travou ao abrir {full}.", "crash") from exc
            raise
        if resp is not None and resp.status >= 500:
            raise WebError(f"O sistema respondeu erro {resp.status} ao abrir {full} (problema no servidor).")
        self._settle()

    def goto(self, url: str) -> None:
        full = urljoin(self.profile.base_url.rstrip("/") + "/", url) if self.profile.base_url else url
        self._open(full)
        if self.on_login_page():
            self.ensure_login()
            self._open(full)
            if self.on_login_page():
                raise WebLoginError("Continua caindo na tela de login após entrar. Confira usuário/senha "
                                    "e o campo 'elemento que só existe logado' no perfil MES.")
        self.dismiss_popups()

    # ---------------------------------------------------------------- avisos do sistema
    def dismiss_popups(self, wait_s: float = 0.0) -> list[str]:
        """Fecha avisos/comunicados que estão NA FRENTE da tela. wait_s: espera um aviso aparecer
        (ex.: logo após o login). Devolve os textos dos avisos fechados."""
        p = self.profile
        if not getattr(p, "auto_close_popups", True) or self.page is None:
            return []
        closed: list[str] = []
        deadline = time.time() + wait_s
        for _ in range(5):   # às vezes vêm vários avisos, um depois do outro
            found = self._front_popups()
            if not found and not closed and time.time() < deadline:
                self.pump(400)
                continue
            if not found:
                break
            item = found[0]
            box = self.page.locator(f"[data-rpa-popup='{item['n']}']")
            if self._close_popup(box):
                text = item["text"] or "(sem texto)"
                closed.append(text)
                msg = f"Aviso do sistema fechado automaticamente: “{text[:140]}”"
                self.log("info", msg)
                if self.trace is not None:
                    self.trace.event("aviso", msg)
                self.pump(300)
            else:
                try:   # não fechou: não insiste nesse (evita laço) e avisa
                    box.evaluate("e => e.setAttribute('data-rpa-popup-skip', '1')")
                except Exception:  # noqa: BLE001
                    pass
                self.log("warn", f"Um aviso na tela não fechou sozinho: “{item['text'][:120]}”. Se ele "
                                 "atrapalhar, grave o clique no X como passo (marque 'Opcional') ou informe o "
                                 "botão em Conexões → MES → 'Botão que fecha o aviso'.")
        self.popups_closed += closed
        return closed

    def _front_popups(self) -> list[dict]:
        try:
            return self.page.evaluate(_POPUP_JS, POPUP_SELECTORS) or []
        except Exception:  # noqa: BLE001 - página trocando
            return []

    def _close_popup(self, box) -> bool:
        p = self.profile
        candidates = []
        if p.popup_close_selector.strip():
            try:
                candidates.append(resolve(self.page, p.popup_close_selector.strip()))
            except Exception:  # noqa: BLE001
                pass
        candidates += [box.locator(POPUP_CLOSE_SELECTORS),
                       box.get_by_role("button", name=_CLOSE_TEXT),
                       box.locator("a, span, i, div, button").filter(has_text=re.compile(r"^\s*[×✕✖]\s*$"))]
        for cand in candidates:
            try:
                n = min(cand.count(), 6)
            except Exception:  # noqa: BLE001
                continue
            for k in range(n):
                btn = cand.nth(k)
                try:
                    if not btn.is_visible():
                        continue
                    btn.click(timeout=3000)
                except Exception:  # noqa: BLE001
                    continue
                if self._gone(box):
                    return True
        try:   # último recurso: Esc (fecha a maioria dos modais)
            self.page.keyboard.press("Escape")
        except Exception:  # noqa: BLE001
            pass
        return self._gone(box)

    def _gone(self, box, timeout_ms: int = 2500) -> bool:
        try:
            box.wait_for(state="hidden", timeout=timeout_ms)
            return True
        except Exception:  # noqa: BLE001
            try:
                return box.count() == 0
            except Exception:  # noqa: BLE001
                return False

    def ensure_login(self) -> None:
        """Faz login (uma thread por vez). Se outro robô acabou de logar, só reaproveita os cookies."""
        p = self.profile
        with _login_lock(p.id):
            sp = state_path(p.id)
            if sp.exists() and sp.stat().st_mtime > self._state_loaded_at:
                try:
                    cookies = json.loads(sp.read_text(encoding="utf-8")).get("cookies", [])
                    self.context.add_cookies(cookies)
                    self._state_loaded_at = sp.stat().st_mtime
                    self.page.reload()
                    self._settle()
                    if not self.on_login_page():
                        self.log("info", "Sessão reaproveitada de outro robô.")
                        return
                except Exception:  # noqa: BLE001
                    pass
            self._login()
            self.save_state()

    def _login(self) -> None:
        p, page = self.profile, self.page
        pw = vault.get("mes", p.id)
        if not pw:
            raise WebLoginError(f"Senha do perfil '{p.name}' não cadastrada (Conexões → MES).")
        if _BLOCKED.get(p.id) == _hash(pw):
            raise WebLoginError("Login bloqueado pelo RPA Hub: o sistema recusou esta senha antes. "
                                "Atualize a senha em Conexões para evitar o bloqueio do seu usuário.")
        login_url = p.login_url or p.base_url
        if login_url and not self.on_login_page():
            self._open(login_url)
        if not self.on_login_page():
            return   # já logado (ex.: SSO)
        self.log("info", f"Fazendo login no {p.name} como {p.user}…")
        user_loc = resolve(page, p.user_selector) if p.user_selector else page.locator(AUTO_USER_SELECTOR).first
        pw_loc = resolve(page, p.password_selector or "input[type=password]")
        user_loc.fill(p.user)
        pw_loc.fill(pw)
        last_msg = ""
        if p.submit_selector:
            resolve(page, p.submit_selector).click()
        else:
            btn = page.locator("button[type=submit], input[type=submit]")
            if btn.count() == 0:
                btn = page.get_by_role("button", name=re.compile(r"entrar|login|acessar|logon|sign in", re.I))
            if btn.count():
                btn.first.click()
            else:
                pw_loc.press("Enter")
        deadline = time.time() + max(10, p.timeout_s)
        while time.time() < deadline:
            self._check_stop()
            self._settle(1500)
            page = self.page
            if not self.on_login_page():   # saiu da tela de login → sucesso (checado ANTES de "expirada")
                _BLOCKED.pop(p.id, None)
                # muitos sistemas mostram um aviso/comunicado logo depois de entrar
                self.dismiss_popups(wait_s=3)
                if p.logged_selector:
                    resolve(self.page, p.logged_selector).wait_for(state="visible")
                self.log("success", "Login concluído — sessão salva para os próximos robôs.")
                return
            body = ""
            try:
                body = page.locator("body").inner_text(timeout=2000)
            except Exception:  # noqa: BLE001
                pass
            pw_fields = 0
            try:
                pw_fields = page.locator("input[type=password]:visible").count()
            except Exception:  # noqa: BLE001
                pass
            if _PW_EXPIRED.search(body) or pw_fields >= 2:
                raise WebPasswordExpired(
                    f"A senha do {p.name} expirou. Troque a senha no próprio sistema e depois atualize em "
                    "Conexões → MES → Trocar senha.")
            err = page.locator(LOGIN_ERROR_SELECTORS)
            for k in range(min(err.count(), 5)):
                try:
                    if err.nth(k).is_visible():
                        txt = " ".join(err.nth(k).inner_text().split())
                        if txt:
                            last_msg = txt
                            break
                except Exception:  # noqa: BLE001
                    continue
            if last_msg and _AUTH_FAIL.search(last_msg):
                _BLOCKED[p.id] = _hash(pw)
                raise WebLoginError(f"O sistema recusou o login: {last_msg}")
            self.pump(400)
        extra = f" Mensagem na tela: “{last_msg}”." if last_msg else ""
        raise WebLoginError("O login não terminou a tempo (a tela de senha continua aparecendo)." + extra +
                            " Se houver captcha ou login com certificado, faça um login manual pelo 'Testar'.")


# =========================================================================== passos

class _Tolerant:
    """Envolve um Locator: se o seletor achar vários elementos (strict mode), usa o primeiro."""

    def __init__(self, loc, log: Log, label: str):
        self._loc, self._log, self._label = loc, log, label

    def __getattr__(self, name):
        attr = getattr(self._loc, name)
        if not callable(attr):
            return attr

        def call(*a, **k):
            try:
                return attr(*a, **k)
            except Exception as exc:  # noqa: BLE001
                if "strict mode violation" not in str(exc):
                    raise
                n = re.search(r"resolved to (\d+) elements", str(exc))
                self._log("warn", f"'{self._label}' encontrou {n.group(1) if n else 'vários'} elementos "
                                  "na página — usando o primeiro.")
                return getattr(self._loc.first, name)(*a, **k)
        return call


_LOGIN_FIELD_HINT = re.compile(r"senha|password|passwd|usu[aá]rio|username|\buser\b|login|logon|"
                               r"entrar|acessar|sign.?in", re.I)


def _is_leftover_login_step(ws: WebSession, step: Step) -> bool:
    """Passo de login que ficou na gravação: se já estamos logados e o campo não existe
    na tela, o passo é pulado (o login é feito pelo perfil)."""
    if step.type not in ("fill", "click", "press") or not step.target:
        return False
    p = ws.profile
    t = step.target.strip()
    known = {s for s in (p.user_selector, p.password_selector, p.submit_selector) if s}
    if t not in known and not _LOGIN_FIELD_HINT.search(t):
        return False
    if ws.on_login_page():
        return False
    try:
        resolve(ws.page, t).wait_for(state="attached", timeout=2000)
        return False   # o campo existe nesta tela (ex.: filtro "Usuário") → executa normalmente
    except Exception:  # noqa: BLE001
        return True


def _where(page) -> str:
    try:
        return f" (página atual: {page.title() or page.url})"
    except Exception:  # noqa: BLE001
        return ""


def _first_line(exc: Exception) -> str:
    text = str(exc).strip().splitlines()
    msg = text[0] if text else exc.__class__.__name__
    return msg.replace("Locator.", "").replace("Page.", "")[:220]


# ---------------------------------------------------------------- ações robustas

def _click(ws: WebSession, loc, double: bool = False) -> None:
    from playwright.sync_api import Error as PwError
    act = loc.dblclick if double else loc.click
    try:
        act()
    except PwError as exc:
        msg = str(exc)
        if "intercepts pointer events" in msg or "not stable" in msg:
            # algo cobria o botão: aviso do sistema (fecha) ou tela carregando (espera) → tenta 1x de novo
            if not ws.dismiss_popups():
                ws.wait_busy()
            act()
        else:
            raise


def _fill(ws: WebSession, loc, value: str, label: str) -> None:
    from playwright.sync_api import Error as PwError
    try:
        loc.fill(value)
    except PwError as exc:
        if "Malformed value" in str(exc):
            raise WebError(f"O campo '{label}' é de data e espera o formato AAAA-MM-DD, mas recebeu "
                           f"{value!r}. Ajuste 'Formato de data' em Conexões → MES.") from exc
        raise
    if not value:
        return
    try:
        current = loc.input_value(timeout=1500)
    except Exception:  # noqa: BLE001 - não é um <input> (ex.: editor rico)
        return
    if not current.strip():
        # campo com máscara/JavaScript que ignorou o preenchimento direto → digita como uma pessoa
        loc.click()
        loc.press_sequentially(value, delay=40)


def _select(ws: WebSession, loc, value: str, label: str) -> None:
    want = value.strip()
    deadline = time.time() + max(5, int(ws.profile.timeout_s or 30))
    options = None
    while True:
        options = loc.evaluate(
            "el => el.tagName === 'SELECT' ? [...el.options].map(o => [o.label.trim(), o.value]) : null")
        if options is None:
            break   # não é <select>: lista "bonita" de framework
        exact = [v for lab, v in options if lab == want or v == want]
        loose = exact or [v for lab, v in options if lab.lower() == want.lower() or v.lower() == want.lower()]
        partial = loose or [v for lab, v in options if want and want.lower() in lab.lower()]
        if loose or len(partial) == 1:
            loc.select_option(value=(loose or partial)[0])
            return
        if time.time() > deadline:   # opções podem carregar depois (lista dependente de outra)
            names = ", ".join(lab for lab, _ in options[:15]) or "(lista vazia)"
            raise WebError(f"A opção {value!r} não existe na lista '{label}'. Opções disponíveis: {names}")
        ws.pump(300)
    # lista de framework (Kendo, Select2, Element…): abre e clica na opção pelo texto
    loc.click()
    page = ws.page
    candidates = [page.get_by_role("option", name=want, exact=True),
                  page.get_by_role("menuitem", name=want, exact=True),
                  page.get_by_role("treeitem", name=want, exact=True),
                  page.get_by_text(want, exact=True)]
    for cand in candidates:
        try:
            cand.first.wait_for(state="visible", timeout=3000)
            cand.first.click()
            return
        except Exception:  # noqa: BLE001
            continue
    raise WebError(f"Abri a lista '{label}', mas não encontrei a opção {value!r}.")


_CLICK_LABEL_JS = """el => {
  const lab = el.closest('label') || (el.id && document.querySelector(`label[for="${el.id}"]`));
  if (lab) { lab.click(); return true; } return false; }"""
_SET_CHECKED_JS = """(el, v) => { el.checked = v;
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true})); }"""


def _check(loc, on: bool, label: str = "") -> None:
    loc.wait_for(state="attached")
    if loc.is_visible():
        (loc.check if on else loc.uncheck)()
        return
    # caixa "estilizada": o <input> real fica escondido atrás de um desenho → clica no rótulo,
    # como uma pessoa faria; em último caso marca via JavaScript disparando os eventos da tela
    if loc.is_checked() == on:
        return
    if not loc.evaluate(_CLICK_LABEL_JS) or loc.is_checked() != on:
        loc.evaluate(_SET_CHECKED_JS, on)
    if loc.is_checked() != on:
        raise WebError(f"Não consegui {'marcar' if on else 'desmarcar'} a caixa '{label}'.")


def _download(ws: WebSession, loc, label: str, stop: threading.Event | None, log: Log) -> Path:
    """Clica e espera o arquivo de QUALQUER aba (inclusive aba nova que só baixa e fecha)."""
    before = len(ws.downloads)
    _click(ws, loc)
    start = time.time()
    told = False
    while len(ws.downloads) <= before:
        if stop is not None and stop.is_set():
            raise StopRequested()
        waited = time.time() - start
        if waited > DOWNLOAD_TIMEOUT_S:
            raise WebError(f"O download não começou {DOWNLOAD_TIMEOUT_S // 60} min depois de clicar em "
                           f"'{label}'.{_where(ws.page)}")
        if not told and waited > 15:
            log("info", "O sistema ainda está gerando o arquivo…")
            told = True
        ws.pump(250)
    dl = ws.downloads[before]
    name = re.sub(r"[^\w.\-]+", "_", dl.suggested_filename or "download")
    path = temp_dir() / f"web_{uuid.uuid4().hex[:8]}_{name}"
    dl.save_as(str(path))   # espera o download terminar
    ws.saved_files.append(path)
    log("success", f"Arquivo recebido: {dl.suggested_filename} ({path.stat().st_size / 1024:.0f} KB)")
    return path


# ---------------------------------------------------------------- execução dos passos

def run_web_steps(ws: WebSession, steps: list[Step], date_format: str, log: Log,
                  stop: threading.Event | None = None, trace=None) -> tuple[list[Path], list[pd.DataFrame]]:
    from playwright.sync_api import Error as PwError
    from playwright.sync_api import TimeoutError as PwTimeout
    prof = ws.profile
    downloads: list[Path] = []
    tables: list[pd.DataFrame] = []
    active = [s for s in steps if s.enabled]
    if not active or active[0].type != "goto":
        if trace is not None:
            trace.start("login")
        ws.goto(prof.base_url or "/")
    i, last_goto, relogins, popup_retry = 0, -1, 0, -1
    while i < len(active):
        step = active[i]
        n = i + 1
        if stop is not None and stop.is_set():
            raise StopRequested()
        if trace is not None:
            trace.start(f"passo:{n}")
        ws.ensure_page()
        value = render(step.value, date_format)
        label = step.note or step.target or step.type
        t = step.type
        try:
            if t == "goto":
                if value.strip().lower().startswith(INTERNAL_URLS):
                    log("info", f"[{n}] Página interna do navegador ignorada: {value}")
                    if trace is not None:
                        trace.skip(f"passo:{n}", "Página interna do navegador — ignorada")
                else:
                    log("info", f"[{n}] Abrir {value}")
                    ws.goto(value)
                    last_goto = i
                i += 1
                continue
            if _is_leftover_login_step(ws, step):
                log("info", f"[{n}] Passo de login ignorado ({label}) — o login já foi feito pelo perfil.")
                if trace is not None:
                    trace.skip(f"passo:{n}", "Passo de login ignorado — o login é feito pelo perfil")
                i += 1
                continue
            if t == "wait":
                end = time.time() + float(value or 1)
                while time.time() < end:
                    if stop is not None and stop.is_set():
                        raise StopRequested()
                    ws.pump(100)
                i += 1
                continue
            if t == "type":
                log("info", f"[{n}] Digitar {value!r}")
                ws.page.keyboard.type(value, delay=30)
                ws._settle(1500)
                i += 1
                continue
            ws.wait_busy()   # nunca clica com a tela ainda "carregando…"
            loc = _Tolerant(resolve(ws.page, step.target), log, label) if step.target else None
            if loc is not None and (step.optional or (t == "click" and _CLOSE_STEP.search(
                    f"{step.target} {step.note}"))):
                # passo que só vale às vezes (ex.: X de um aviso): se o elemento não aparecer, pula
                try:
                    loc.first.wait_for(state="visible", timeout=3000)
                except PwError:
                    why = ("Aviso não apareceu desta vez (ou já foi fechado automaticamente) — passo pulado"
                           if not step.optional else "Elemento não apareceu — passo opcional pulado")
                    log("info", f"[{n}] {why}.")
                    if trace is not None:
                        trace.skip(f"passo:{n}", why)
                    i += 1
                    continue
            tabs_before = len(ws.pages)
            if t == "click":
                log("info", f"[{n}] Clicar {label}")
                _click(ws, loc, double=step.prop == "dblclick")
            elif t == "fill":
                log("info", f"[{n}] {label} = {value!r}")
                _fill(ws, loc, value, label)
            elif t == "select":
                log("info", f"[{n}] {label}: escolher {value!r}")
                _select(ws, loc, value, label)
            elif t in ("check", "uncheck"):
                log("info", f"[{n}] {'Marcar' if t == 'check' else 'Desmarcar'} {label}")
                _check(loc, t == "check", label)
            elif t == "press":
                key = value or "Enter"
                log("info", f"[{n}] Tecla {key}")
                (loc.press(key) if loc is not None else ws.page.keyboard.press(key))
            elif t == "wait_for":
                log("info", f"[{n}] Esperando {label}")
                loc.wait_for(state="visible")
            elif t == "download":
                log("info", f"[{n}] Baixando arquivo ({label})…")
                downloads.append(_download(ws, loc, label, stop, log))
            elif t == "table":
                log("info", f"[{n}] Lendo tabela {label}")
                tables.append(read_page_table(loc if loc is not None else ws.page.locator("table").first))
            else:
                log("warn", f"[{n}] Tipo de passo desconhecido: {t}")
                i += 1
                continue
            if t in ("click", "press", "download"):
                ws.adopt_popup(tabs_before)
            ws._settle(2500)
            i += 1
        except (StopRequested, WebError):
            raise
        except PwError as exc:
            # a sessão caiu no meio (voltou para a tela de login): entra de novo e repete da última tela
            if relogins == 0 and ws.on_login_page():
                relogins += 1
                log("warn", "A sessão expirou no meio da execução — entrando de novo e repetindo a "
                            "partir da última tela aberta.")
                ws.ensure_login()
                if last_goto >= 0:
                    i = last_goto
                else:
                    ws.goto(prof.base_url or "/")
                    i = 0
                continue
            if not ws.browser_alive():
                raise BrowserFailure(f"O navegador fechou ou travou no passo {n} ({label}).", "crash") from exc
            if "intercepts pointer events" in str(exc) and popup_retry != i:
                popup_retry = i   # um aviso apareceu no meio: fecha e repete o passo (1x)
                if ws.dismiss_popups():
                    continue
            detail = (f"não encontrei o elemento em {prof.timeout_s}s" if isinstance(exc, PwTimeout)
                      else _first_line(exc))
            if "intercepts pointer events" in str(exc):
                detail = ("uma janela/aviso do sistema está na frente do elemento e não fechou sozinho — "
                          "grave o clique no X como passo 'Opcional' ou informe o botão em Conexões → MES")
            raise WebError(f"Passo {n} ({label}): {detail} → {step.target or value}{_where(ws.page)}") from exc
    return downloads, tables


def extract_web(ws: WebSession, downloads: list[Path], tables: list[pd.DataFrame],
                cfg: ExtractConfig, log: Log) -> tuple[pd.DataFrame, str]:
    try:
        if cfg.method == "none":
            return pd.DataFrame(), "Sem extração configurada"
        if cfg.method == "web_table":
            loc = resolve(ws.page, cfg.target) if cfg.target else ws.page.locator("table").first
            return read_page_table(loc), ""
        if downloads:
            df = read_file(downloads[-1])
            log("info", f"Arquivo lido: {len(df)} linhas")
            return df, ""
        if tables:
            return tables[-1], ""
        if ws.page.locator("table").count():
            log("info", "Nenhum download — lendo a primeira tabela da página")
            return read_page_table(ws.page.locator("table").first), ""
        return pd.DataFrame(), "Nenhum arquivo baixado e nenhuma tabela na página"
    finally:
        for p in downloads:
            p.unlink(missing_ok=True)


def test_login(profile: MesProfile, log: Log = _noop) -> str:
    """Testa o login com o navegador preferido e, se falhar, com os reservas (diz qual funcionou)."""
    failures: list[tuple[str, Exception]] = []
    for name in browser_order(profile):
        try:
            with WebSession(profile, log, browser=name) as ws:
                ws.goto(profile.base_url or profile.login_url)
                if ws.on_login_page():
                    ws.ensure_login()
                title = ws.page.title() or ws.page.url
            remember_browser(profile, name, failures[0][0] if failures else "")
            extra = ""
            if failures:
                extra = " · " + "; ".join(f"{BROWSERS.get(b, b)} falhou: {str(e)[:90]}" for b, e in failures)
            return f"OK — logado no {BROWSERS.get(name, name)} ({title}){extra}"
        except BrowserFailure as exc:
            failures.append((name, exc))
            log("warn", f"{BROWSERS.get(name, name)}: {exc}")
    raise all_failed(failures)

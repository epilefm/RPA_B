"""SAP GUI Scripting — conexão, login automático e pool de sessões.

Como os robôs não atrapalham uns aos outros (nem o usuário):
  * Faz login UMA vez por perfil (ou reaproveita o SAP que já está logado).
  * Cada execução abre a SUA PRÓPRIA sessão (equivalente a /o), roda minimizada
    e é fechada no fim. A sessão do usuário nunca é tocada.
  * O SAP permite até 6 sessões por conexão → um semáforo por perfil limita
    quantos robôs rodam ao mesmo tempo nele.
  * Operações de conexão/login/criação de sessão são serializadas com um lock;
    a execução dos passos em si corre em paralelo.

Proteção contra bloqueio de usuário: se o SAP recusar a senha, novas tentativas
automáticas com a MESMA senha ficam bloqueadas até ela ser atualizada no app.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from .. import vault
from ..models import SapProfile

try:
    import pythoncom
    import pywintypes
    import win32com.client
    HAS_WIN32 = True
except ImportError:  # pragma: no cover - fora do Windows
    HAS_WIN32 = False

Log = Callable[[str, str], None]  # (nível, mensagem)


class SapError(Exception):
    pass


class SapPasswordExpired(SapError):
    pass


class SapNotAvailable(SapError):
    pass


class StopRequested(Exception):
    """Pedido de parada (usuário ou tempo máximo excedido)."""


# Cada thread de robô registra seu "botão de parar"; find()/wait_idle() o consultam
# a cada volta, então um robô esperando tela/SAP ocupado para em ~0,1 s.
_TLS = threading.local()


def set_stop_event(ev: threading.Event | None) -> None:
    _TLS.stop = ev


def _check_stop() -> None:
    ev = getattr(_TLS, "stop", None)
    if ev is not None and ev.is_set():
        raise StopRequested()


_LOCK = threading.RLock()
_ROBOT_SESSIONS: set[str] = set()
_OWN_CONNECTIONS: dict[str, str] = {}      # profile_id → connection.Id aberta pelo app
_BLOCKED_PASSWORDS: dict[str, str] = {}    # profile_id → hash da senha recusada
_SEMAPHORES: dict[str, threading.BoundedSemaphore] = {}
_SEM_LOCK = threading.Lock()

MAX_SAP_SESSIONS = 6
SAPLOGON_CANDIDATES = [
    r"C:\Program Files (x86)\SAP\FrontEnd\SAPgui\saplogon.exe",
    r"C:\Program Files\SAP\FrontEnd\SAPgui\saplogon.exe",
    r"C:\Program Files\SAP\FrontEnd\SapGui\saplogon.exe",
]


def _noop(_lvl: str, _msg: str) -> None:
    pass


def semaphore(profile: SapProfile) -> threading.BoundedSemaphore:
    with _SEM_LOCK:
        size = max(1, min(int(profile.max_sessions or 4), MAX_SAP_SESSIONS - 1))
        sem = _SEMAPHORES.get(profile.id)
        if sem is None or getattr(sem, "_rpa_size", None) != size:
            sem = threading.BoundedSemaphore(size)
            sem._rpa_size = size  # type: ignore[attr-defined]
            _SEMAPHORES[profile.id] = sem
        return sem


def _pw_hash(pw: str) -> str:
    return hashlib.sha256(pw.encode("utf-8")).hexdigest()


def unblock(profile_id: str) -> None:
    _BLOCKED_PASSWORDS.pop(profile_id, None)


# --------------------------------------------------------------------------- COM

def com_init() -> None:
    if HAS_WIN32:
        pythoncom.CoInitialize()


def com_uninit() -> None:
    if HAS_WIN32:
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def children(obj) -> list:
    try:
        col = obj.Children
        return [col.ElementAt(i) for i in range(col.Count)]
    except Exception:
        return []


def find(session, element_id: str, timeout: float = 0.0):
    """findById sem exceção; espera até `timeout` segundos o elemento aparecer."""
    deadline = time.time() + timeout
    while True:
        _check_stop()
        try:
            obj = session.findById(element_id, False)
            if obj is not None:
                return obj
        except Exception:
            pass
        if time.time() >= deadline:
            return None
        time.sleep(0.2)


def wait_idle(session, timeout: float = 900.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        _check_stop()
        try:
            if not session.Busy:
                return
        except Exception:
            return
        time.sleep(0.1)
    raise SapError("O SAP ficou ocupado tempo demais (timeout)")


def status_bar(session) -> tuple[str, str]:
    sbar = find(session, "wnd[0]/sbar")
    if sbar is None:
        return "", ""
    try:
        return str(sbar.MessageType or ""), str(sbar.Text or "")
    except Exception:
        return "", ""


# --------------------------------------------------------------------------- SAP Logon

def find_saplogon(custom: str = "") -> str | None:
    for p in [custom, *SAPLOGON_CANDIDATES]:
        if p and Path(p).exists():
            return p
    return None


def get_engine(saplogon_path: str = "", start_if_needed: bool = True, log: Log = _noop):
    if not HAS_WIN32:
        raise SapNotAvailable("pywin32 não instalado — o SAP GUI Scripting precisa do Windows.")
    try:
        sapgui = win32com.client.GetObject("SAPGUI")
    except pywintypes.com_error:
        if not start_if_needed:
            raise SapNotAvailable("SAP Logon não está aberto.")
        exe = find_saplogon(saplogon_path)
        if not exe:
            raise SapNotAvailable("saplogon.exe não encontrado. Informe o caminho em Configurações.")
        log("info", "Iniciando o SAP Logon…")
        subprocess.Popen([exe])
        sapgui = None
        for _ in range(60):
            time.sleep(1)
            try:
                sapgui = win32com.client.GetObject("SAPGUI")
                break
            except pywintypes.com_error:
                continue
        if sapgui is None:
            raise SapNotAvailable("O SAP Logon não respondeu após 60 s.")
    try:
        engine = sapgui.GetScriptingEngine
    except Exception as exc:
        raise SapNotAvailable(
            "SAP GUI Scripting está desativado. Ative em SAP GUI → Opções → Acessibilidade e "
            "Scripts → Scripts → 'Ativar scripts' (e peça à TI o parâmetro sapgui/user_scripting)."
        ) from exc
    if engine is None:
        raise SapNotAvailable("SAP GUI Scripting indisponível.")
    return engine


def list_logon_entries() -> list[str]:
    """Lê as entradas do SAP Logon (SAPUILandscape.xml / saplogon.ini) para o combo."""
    names: list[str] = []
    base = Path(os.environ.get("APPDATA", "")) / "SAP" / "Common"
    for xml in ("SAPUILandscape.xml", "SAPUILandscapeGlobal.xml"):
        f = base / xml
        if f.exists():
            try:
                txt = f.read_text(encoding="utf-8", errors="ignore")
                names += re.findall(r'<Service[^>]*\btype="SAPGUI"[^>]*\bname="([^"]+)"', txt)
                names += re.findall(r'<Service[^>]*\bname="([^"]+)"[^>]*\btype="SAPGUI"', txt)
            except OSError:
                pass
    ini = base / "saplogon.ini"
    if ini.exists():
        try:
            txt = ini.read_text(encoding="latin-1", errors="ignore")
            sec = re.search(r"\[Description\](.*?)(\n\[|\Z)", txt, re.S)
            if sec:
                names += [v.strip() for v in re.findall(r"Item\d+=(.*)", sec.group(1)) if v.strip()]
        except OSError:
            pass
    seen: set[str] = set()
    return [n for n in names if not (n in seen or seen.add(n))]


def probe() -> dict:
    """Status rápido para a barra lateral (não inicia o SAP)."""
    com_init()
    try:
        engine = get_engine(start_if_needed=False)
        conns = children(engine)
        sessions = sum(len(children(c)) for c in conns)
        return {"ok": True, "connections": len(conns), "sessions": sessions}
    except SapError as e:
        return {"ok": False, "message": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": str(e)}
    finally:
        com_uninit()


# --------------------------------------------------------------------------- login

def _on_login_screen(session) -> bool:
    return find(session, "wnd[0]/usr/pwdRSYST-BCODE") is not None


def _is_logged(session) -> bool:
    try:
        return bool(session.Info.User) and not _on_login_screen(session)
    except Exception:
        return False


def _popup_text(session) -> str:
    wnd = find(session, "wnd[1]")
    if wnd is None:
        return ""
    parts = []
    try:
        parts.append(str(wnd.Text))
    except Exception:
        pass
    usr = find(session, "wnd[1]/usr")
    for c in children(usr) if usr is not None else []:
        try:
            if c.Type in ("GuiLabel", "GuiTextField") and str(c.Text).strip():
                parts.append(str(c.Text).strip())
        except Exception:
            continue
    return " ".join(parts)[:400]


def login(session, profile: SapProfile, log: Log = _noop) -> None:
    pw = vault.get("sap", profile.id)
    if not pw:
        raise SapError(f"Senha do perfil '{profile.name}' não cadastrada (Conexões → editar).")
    if _BLOCKED_PASSWORDS.get(profile.id) == _pw_hash(pw):
        raise SapError("Login bloqueado pelo RPA Hub: o SAP recusou esta senha antes. "
                       "Atualize a senha em Conexões para evitar o bloqueio do seu usuário.")
    if find(session, "wnd[0]/usr/txtRSYST-BNAME", 20) is None:
        raise SapError("Tela de login do SAP não encontrada.")

    log("info", f"Fazendo login como {profile.user} (mandante {profile.client})…")
    if profile.client and find(session, "wnd[0]/usr/txtRSYST-MANDT"):
        session.findById("wnd[0]/usr/txtRSYST-MANDT").text = profile.client
    session.findById("wnd[0]/usr/txtRSYST-BNAME").text = profile.user
    session.findById("wnd[0]/usr/pwdRSYST-BCODE").text = pw
    if profile.language and find(session, "wnd[0]/usr/txtRSYST-LANGU"):
        session.findById("wnd[0]/usr/txtRSYST-LANGU").text = profile.language
    session.findById("wnd[0]").sendVKey(0)

    for _ in range(10):
        wait_idle(session, 120)
        if find(session, "wnd[1]") is None:
            if not _on_login_screen(session):
                break
            mtype, text = status_bar(session)
            if mtype in ("E", "A"):
                _BLOCKED_PASSWORDS[profile.id] = _pw_hash(pw)
                raise SapError(f"SAP recusou o login: {text}")
            time.sleep(0.5)
            continue
        # ---- pop-ups do login
        if find(session, "wnd[1]/usr/radMULTI_LOGON_OPT2"):
            log("warn", "Já existe um logon com este usuário — continuando sem encerrar o outro.")
            session.findById("wnd[1]/usr/radMULTI_LOGON_OPT2").select()
            session.findById("wnd[1]/tbar[0]/btn[0]").press()
        elif find(session, "wnd[1]/usr/pwdRSYST-NCODE"):
            new_pw = vault.get("sap-new", profile.id)
            if not new_pw:
                btn = find(session, "wnd[1]/tbar[0]/btn[12]")
                if btn is not None:
                    btn.press()
                raise SapPasswordExpired(
                    f"A senha do SAP expirou ({profile.name}). Em Conexões → 'Trocar senha', "
                    "informe a nova senha e marque 'Aplicar no SAP quando expirar'.")
            log("info", "Senha expirada — aplicando a nova senha cadastrada…")
            session.findById("wnd[1]/usr/pwdRSYST-NCODE").text = new_pw
            session.findById("wnd[1]/usr/pwdRSYST-NCOD2").text = new_pw
            session.findById("wnd[1]").sendVKey(0)
            wait_idle(session, 60)
            if find(session, "wnd[1]/usr/pwdRSYST-NCODE"):
                _, text = status_bar(session)
                raise SapError(f"O SAP recusou a nova senha: {text or _popup_text(session)}")
            vault.set("sap", profile.id, new_pw)
            vault.delete("sap-new", profile.id)
            log("success", "Senha do SAP trocada e salva no cofre.")
        else:
            log("info", f"Pop-up no login: {_popup_text(session)[:120]}")
            session.findById("wnd[1]").sendVKey(0)
    if _on_login_screen(session):
        raise SapError("Não foi possível concluir o login no SAP.")
    _BLOCKED_PASSWORDS.pop(profile.id, None)
    log("success", "Login no SAP concluído.")


# --------------------------------------------------------------------------- sessões

def _locate(engine, profile: SapProfile):
    """Retorna (conexão, sessão_base_livre | None, sessão_em_tela_de_login | None)."""
    own_id = _OWN_CONNECTIONS.get(profile.id)
    for conn in children(engine):
        try:
            cid, desc = conn.Id, str(conn.Description)
        except Exception:
            continue
        is_own = cid == own_id
        if not profile.reuse_open and not is_own:
            continue
        sessions = children(conn)
        logged = []
        at_login = None
        for s in sessions:
            try:
                if s.Id in _ROBOT_SESSIONS:
                    continue
                info = s.Info
                if _is_logged(s):
                    same_user = str(info.User).upper() == profile.user.upper()
                    same_client = not profile.client or str(info.Client) == profile.client
                    if same_user and same_client:
                        logged.append(s)
                elif desc == profile.connection or is_own:
                    at_login = s
            except Exception:
                continue
        if logged:
            idle = [s for s in logged if not s.Busy]
            return conn, (idle or logged)[0], None
        if at_login is not None:
            return conn, None, at_login
    return None, None, None


def _create_session(conn, base, log: Log):
    before = {s.Id for s in children(conn)}
    if len(before) >= MAX_SAP_SESSIONS:
        raise SapError("Limite de 6 sessões do SAP atingido nesta conexão. "
                       "Feche janelas do SAP ou reduza 'sessões simultâneas' no perfil.")
    wait_idle(base, 120)
    base.CreateSession()
    deadline = time.time() + 40
    while time.time() < deadline:
        for s in children(conn):
            if s.Id not in before:
                wait_idle(s, 60)
                return s
        time.sleep(0.3)
    raise SapError("O SAP não abriu uma nova sessão a tempo.")


def acquire_session(profile: SapProfile, visible: bool = False, saplogon_path: str = "",
                    log: Log = _noop):
    """Abre uma sessão exclusiva para o robô (faz login se necessário)."""
    with _LOCK:
        engine = get_engine(saplogon_path, True, log)
        conn, base, at_login = _locate(engine, profile)
        if conn is None:
            if not profile.connection:
                raise SapError(f"Perfil '{profile.name}' sem entrada do SAP Logon definida.")
            log("info", f"Abrindo conexão '{profile.connection}'…")
            try:
                conn = engine.OpenConnection(profile.connection, True)
            except Exception as exc:
                raise SapError(f"Não consegui abrir '{profile.connection}' no SAP Logon. "
                               "Confira o nome exato da entrada.") from exc
            _OWN_CONNECTIONS[profile.id] = conn.Id
            deadline = time.time() + 30
            while not children(conn) and time.time() < deadline:
                time.sleep(0.3)
            at_login = children(conn)[0]
        if base is None:
            if at_login is None:
                raise SapError("Nenhuma sessão SAP disponível para login.")
            login(at_login, profile, log)
            base = at_login
            if profile.minimize:
                try:
                    base.findById("wnd[0]").iconify()
                except Exception:
                    pass
        session = _create_session(conn, base, log)
        _ROBOT_SESSIONS.add(session.Id)
        try:
            wnd = session.findById("wnd[0]")
            if profile.minimize and not visible:
                wnd.iconify()
            elif visible:
                wnd.maximize()
        except Exception:
            pass
        try:
            log("info", f"Sessão exclusiva aberta ({session.Info.SystemName}/"
                        f"{session.Info.Client}) — {session.Id}")
        except Exception:
            pass
        return session


def screenshot(session, robot_name: str) -> str:
    """Captura da janela SAP do robô no momento do erro (pop-up na frente, se houver). '' se falhar."""
    from datetime import datetime
    from ..paths import logs_dir
    try:
        safe = re.sub(r"[^\w-]+", "_", robot_name)[:40]
        path = logs_dir() / f"erro_{safe}_{datetime.now():%Y%m%d_%H%M%S}.png"
        wnd = find(session, "wnd[1]") or find(session, "wnd[0]")
        if wnd is None:
            return ""
        saved = wnd.HardCopy(str(path), 2)   # 2 = PNG
        saved = str(saved or path)
        return saved if os.path.exists(saved) else ""
    except Exception:  # noqa: BLE001 - captura é só um extra; nunca derruba o robô
        return ""


def release_session(session, log: Log = _noop) -> None:
    try:
        sid = session.Id
    except Exception:
        return
    with _LOCK:
        # pop-ups abertos (erro, confirmação) impedem fechar a janela → fecha antes
        for wnd_id in ("wnd[3]", "wnd[2]", "wnd[1]"):
            try:
                w = session.findById(wnd_id, False)
                if w is not None:
                    w.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            conn = session.Parent
            if len(children(conn)) > 1:
                conn.CloseSession(sid)
            else:  # nunca deveria acontecer: não deixa a conexão sem sessão base
                session.findById("wnd[0]/tbar[0]/okcd").text = "/n"
                session.findById("wnd[0]").sendVKey(0)
        except Exception as exc:  # noqa: BLE001
            log("warn", f"Não consegui fechar a sessão {sid}: {exc}")
        finally:
            _ROBOT_SESSIONS.discard(sid)


def force_close_session(session_id: str) -> bool:
    """Usado pelo vigia: fecha a janela SAP de um robô travado (chamado de outra thread)."""
    if not session_id:
        return False
    com_init()
    try:
        engine = get_engine(start_if_needed=False)
        for conn in children(engine):
            for s in children(conn):
                try:
                    if s.Id == session_id:
                        conn.CloseSession(session_id)
                        return True
                except Exception:
                    continue
        return False
    except Exception:
        return False
    finally:
        _ROBOT_SESSIONS.discard(session_id)
        com_uninit()


def test_login(profile: SapProfile, saplogon_path: str = "", log: Log = _noop) -> str:
    com_init()
    try:
        session = acquire_session(profile, False, saplogon_path, log)
        try:
            info = session.Info
            return f"OK — sistema {info.SystemName}, mandante {info.Client}, usuário {info.User}"
        finally:
            release_session(session, log)
    finally:
        com_uninit()

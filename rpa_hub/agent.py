"""Modo agente: o RPA Hub fica sempre rodando (bandeja do Windows) e inicia junto com o Windows.

* Iniciar com o Windows: tarefa no Agendador de Tarefas do Windows, disparada no logon do usuário
  (abre maximizado). Se o Agendador estiver bloqueado por política da empresa, usa a chave "Run"
  do registro (sem vigia).
* Vigia (opcional): outra tarefa que roda a cada 5 min. Se o RPA Hub não estiver aberto, abre (na
  bandeja). Se o usuário escolheu "Sair" na bandeja, o vigia respeita e não reabre até o próximo
  logon ou até alguém abrir o RPA Hub de novo.
* Enquanto houver robô executando, o Windows não entra em suspensão.

O SAP GUI precisa de um usuário logado no Windows, por isso o agente roda na sessão do usuário
(não como Serviço do Windows).
"""
from __future__ import annotations

import ctypes
import getpass
import os
import subprocess
import sys
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from .paths import data_dir

TASK_FOLDER = "RPA Hub"
TASK_START = rf"{TASK_FOLDER}\Iniciar com o Windows"
TASK_WATCH = rf"{TASK_FOLDER}\Vigia"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "RPA Hub"
WATCH_EVERY_MIN = 5
MUTEX_NAME = f"Local\\RPAHub-{getpass.getuser()}"
_QUIT_FLAG = "encerrado_pelo_usuario.flag"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class AgentError(Exception):
    pass


# =========================================================================== instância única

_mutex_handle = None


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = wintypes.HANDLE
    k.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    k.OpenMutexW.restype = wintypes.HANDLE
    k.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    return k


def is_running() -> bool:
    """Outro RPA Hub deste usuário já está aberto? (rápido: não precisa carregar o Qt)."""
    try:
        k = _kernel32()
        h = k.OpenMutexW(0x00100000, False, MUTEX_NAME)   # SYNCHRONIZE
        if h:
            k.CloseHandle(h)
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def hold_mutex() -> None:
    """Marca 'estou aberto' enquanto o processo viver (o Windows libera sozinho ao fechar/travar)."""
    global _mutex_handle
    try:
        _mutex_handle = _kernel32().CreateMutexW(None, False, MUTEX_NAME)
    except Exception:  # noqa: BLE001
        _mutex_handle = None


# =========================================================================== "Sair" pela bandeja

def _flag() -> Path:
    return data_dir() / _QUIT_FLAG


def mark_user_quit() -> None:
    try:
        _flag().write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
    except OSError:
        pass


def clear_user_quit() -> None:
    _flag().unlink(missing_ok=True)


def user_quit() -> bool:
    return _flag().exists()


# =========================================================================== energia

def keep_awake(on: bool) -> None:
    """Impede a suspensão do Windows enquanto houver robô executando (a tela pode apagar)."""
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(  # type: ignore[attr-defined]
            ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except Exception:  # noqa: BLE001
        pass


# =========================================================================== iniciar com o Windows

def launch_command(arg: str) -> tuple[str, str, str]:
    """(programa, argumentos, pasta) para abrir o RPA Hub sem janela de console."""
    if getattr(sys, "frozen", False):   # .exe do PyInstaller
        exe = Path(sys.executable)
        return str(exe), arg, str(exe.parent)
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    main = Path(__file__).resolve().parent.parent / "main.py"
    return str(pyw if pyw.exists() else exe), f'"{main}" {arg}', str(main.parent)


def _user_id() -> str:
    dom = os.environ.get("USERDOMAIN", "")
    user = os.environ.get("USERNAME") or getpass.getuser()
    return f"{dom}\\{user}" if dom else user


def task_xml(trigger: str, arg: str, description: str, enabled: bool = True) -> str:
    exe, args, wd = launch_command(arg)
    user = escape(_user_id())
    if trigger == "logon":
        trig = (f"<LogonTrigger><Enabled>true</Enabled><UserId>{user}</UserId>"
                "<Delay>PT20S</Delay></LogonTrigger>")
    else:   # vigia: repete a cada N minutos, para sempre
        start = datetime.now().replace(second=0, microsecond=0).isoformat()
        trig = (f"<TimeTrigger><Enabled>true</Enabled><StartBoundary>{start}</StartBoundary>"
                f"<Repetition><Interval>PT{WATCH_EVERY_MIN}M</Interval>"
                "<StopAtDurationEnd>false</StopAtDurationEnd></Repetition></TimeTrigger>")
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>{escape(description)}</Description></RegistrationInfo>
  <Triggers>{trig}</Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{user}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>{'true' if enabled else 'false'}</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>5</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(exe)}</Command>
      <Arguments>{escape(args)}</Arguments>
      <WorkingDirectory>{escape(wd)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["schtasks", *args], capture_output=True, text=True, errors="replace",
                          creationflags=_NO_WINDOW, timeout=30)


def _register(name: str, xml: str) -> None:
    tmp = data_dir() / "tmp_tarefa.xml"
    tmp.write_bytes(xml.encode("utf-16"))   # o schtasks exige UTF-16
    try:
        res = _schtasks("/create", "/tn", name, "/xml", str(tmp), "/f")
    finally:
        tmp.unlink(missing_ok=True)
    if res.returncode != 0:
        raise AgentError((res.stderr or res.stdout).strip() or f"schtasks saiu com código {res.returncode}")


def _task_exists(name: str) -> bool:
    return _schtasks("/query", "/tn", name).returncode == 0


def _delete_task(name: str) -> None:
    if _task_exists(name):
        _schtasks("/delete", "/tn", name, "/f")


def _run_key(value: str | None) -> None:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if value is None:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, value)


def _run_key_value() -> str:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return str(winreg.QueryValueEx(k, RUN_NAME)[0])
    except OSError:
        return ""


def autostart_status() -> dict:
    return {"task": _task_exists(TASK_START), "watch": _task_exists(TASK_WATCH),
            "run_key": bool(_run_key_value())}


def describe_status(st: dict) -> str:
    if st["task"]:
        return ("Ativo pelo Agendador de Tarefas do Windows"
                + (f" · vigia a cada {WATCH_EVERY_MIN} min" if st["watch"] else " · sem vigia"))
    if st["run_key"]:
        return "Ativo pela inicialização do Windows (sem vigia)"
    return "Desligado — o RPA Hub só abre quando alguém abrir"


def set_autostart(enabled: bool, watchdog: bool) -> str:
    """Liga/desliga. Devolve a descrição do que ficou ativo. Lança AgentError se nada funcionar."""
    _delete_task(TASK_START)
    _delete_task(TASK_WATCH)
    try:
        _run_key(None)
    except OSError:
        pass
    if not enabled:
        return describe_status(autostart_status())
    try:
        _register(TASK_START, task_xml("logon", "--startup", "RPA Hub — abre o agente de robôs no logon"))
        if watchdog:
            _register(TASK_WATCH, task_xml("watch", "--watchdog",
                                           "RPA Hub — reabre o agente se ele fechar sem ser pelo Sair"))
    except AgentError as exc:
        _delete_task(TASK_START)
        _delete_task(TASK_WATCH)
        exe, args, _ = launch_command("--startup")
        try:
            _run_key(f'"{exe}" {args}')
        except OSError as exc2:
            raise AgentError(f"O Agendador de Tarefas recusou ({exc}) e o registro também ({exc2}).") from exc2
        return describe_status(autostart_status()) + f" — o Agendador de Tarefas recusou: {str(exc)[:160]}"
    return describe_status(autostart_status())

"""Executa os passos de um robô numa sessão SAP."""
from __future__ import annotations

import json
import threading
import time

from ..models import Step
from ..variables import render
from .gui import Log, SapError, StopRequested, children, find, status_bar, wait_idle

__all__ = ["run_steps", "load_variant", "StopRequested"]

BOOL_PROPS = {"selected", "checked"}
INT_PROPS = {"caretposition", "position", "firstvisiblerow", "currentcellrow", "selectedrows_int",
             "key_int", "currentrow", "topnode_int"}


def _convert(prop: str, value: str):
    p = prop.lower().split(".")[-1]
    if p in BOOL_PROPS:
        return str(value).strip().lower() in ("true", "1", "sim", "x", "yes", "verdadeiro")
    if p in INT_PROPS:
        try:
            return int(value)
        except ValueError:
            return value
    return value


def _element(session, target: str, step_no: int):
    obj = find(session, target, timeout=15)
    if obj is None:
        hint = ""
        if not target.startswith("wnd[1]") and find(session, "wnd[1]") is not None:
            from .gui import _popup_text
            hint = f" — um pop-up do SAP está aberto na frente: “{_popup_text(session)[:160]}”"
        else:
            try:
                info = session.Info
                hint = f" (tela atual: transação {info.Transaction}, programa {info.Program} {info.ScreenNumber})"
            except Exception:  # noqa: BLE001
                pass
        raise SapError(f"Passo {step_no}: elemento não encontrado na tela → {target}{hint}")
    return obj


def com_message(exc: Exception) -> str:
    """Erros do SAP GUI chegam como (-2147352567, 'Exception occurred.', (0, 'saplogon', 'texto'…))."""
    args = getattr(exc, "args", ())
    if len(args) >= 3 and isinstance(args[2], tuple) and len(args[2]) >= 3 and args[2][2]:
        return str(args[2][2]).strip()
    return str(exc)


def _set_property(obj, prop: str, value) -> None:
    parts = prop.split(".")
    for p in parts[:-1]:
        obj = getattr(obj, p)
    setattr(obj, parts[-1], value)


def load_variant(session, variant: str, creator: str = "") -> None:
    session.findById("wnd[0]").sendVKey(17)   # Shift+F5 — Obter variante
    wait_idle(session)
    if find(session, "wnd[1]/usr/txtV-LOW", 5):
        session.findById("wnd[1]/usr/txtV-LOW").text = variant
        if find(session, "wnd[1]/usr/txtENAME-LOW"):
            session.findById("wnd[1]/usr/txtENAME-LOW").text = creator
        if find(session, "wnd[1]/usr/txtAENAME-LOW"):
            session.findById("wnd[1]/usr/txtAENAME-LOW").text = ""
        session.findById("wnd[1]/tbar[0]/btn[8]").press()
        wait_idle(session)
    # alguns sistemas mostram direto uma lista de variantes (ALV num pop-up)
    if find(session, "wnd[1]"):
        grid = _find_popup_grid(session)
        if grid is not None:
            for r in range(grid.RowCount):
                try:
                    if str(grid.GetCellValue(r, "VARIANT")).strip().upper() == variant.upper():
                        grid.currentCellRow = r
                        grid.doubleClickCurrentCell()
                        wait_idle(session)
                        break
                except Exception:
                    break
    if find(session, "wnd[1]"):
        _, text = status_bar(session)
        try:
            session.findById("wnd[1]").close()
        except Exception:
            pass
        raise SapError(f"Variante '{variant}' não encontrada. {text}")
    mtype, text = status_bar(session)
    if mtype in ("E", "A"):
        raise SapError(f"Erro ao carregar variante '{variant}': {text}")


def _find_popup_grid(session):
    stack = [find(session, "wnd[1]")]
    while stack:
        obj = stack.pop()
        if obj is None:
            continue
        try:
            if obj.Type == "GuiShell" and obj.SubType == "GridView":
                return obj
        except Exception:
            continue
        stack.extend(children(obj))
    return None


def _sleep(seconds: float, stop: threading.Event | None) -> None:
    end = time.time() + seconds
    while time.time() < end:
        if stop is not None and stop.is_set():
            raise StopRequested()
        time.sleep(0.1)


def _run_one(session, step: Step, n: int, value: str, label: str, date_format: str, log: Log) -> None:
    t = step.type
    if t == "transaction":
        tcode = value.strip()
        if tcode.lower().startswith("/n"):
            tcode = tcode[2:]
        log("info", f"[{n}] Transação {tcode.upper()}")
        session.findById("wnd[0]/tbar[0]/okcd").text = f"/n{tcode}"
        session.findById("wnd[0]").sendVKey(0)
    elif t == "variant":
        log("info", f"[{n}] Variante {value}")
        load_variant(session, value, render(step.target, date_format) if step.target else "")
    elif t == "set":
        log("info", f"[{n}] {label}: {step.prop} = {value!r}")
        _set_property(_element(session, step.target, n), step.prop or "text",
                      _convert(step.prop or "text", value))
    elif t == "press":
        log("info", f"[{n}] Clicar {label}")
        _element(session, step.target, n).press()
    elif t == "vkey":
        key = int(value or 0)
        log("info", f"[{n}] Tecla {key}")
        _element(session, step.target or "wnd[0]", n).sendVKey(key)
    elif t == "select":
        log("info", f"[{n}] Selecionar {label}")
        _element(session, step.target, n).select()
    elif t == "call":
        obj = _element(session, step.target, n)
        try:
            args = json.loads(step.value) if step.value.strip() else []
        except json.JSONDecodeError:
            args = [step.value]
        args = [render(a, date_format) if isinstance(a, str) else a for a in args]
        log("info", f"[{n}] {step.prop}({', '.join(map(repr, args))})")
        getattr(obj, step.prop)(*args)


def run_steps(session, steps: list[Step], date_format: str, log: Log,
              stop: threading.Event | None = None, trace=None) -> None:
    active = [s for s in steps if s.enabled]
    for n, step in enumerate(active, start=1):
        if stop is not None and stop.is_set():
            raise StopRequested()
        if trace is not None:
            trace.start(f"passo:{n}")
        value = render(step.value, date_format)
        label = step.note or step.type
        t = step.type
        if t == "wait":
            _sleep(float(value or 1), stop)
            continue
        if step.optional and step.target and t in ("set", "press", "select", "call", "vkey")                 and find(session, step.target, timeout=3) is None:
            # ex.: pop-up (wnd[1]) que o SAP mostra só às vezes — não veio, então não há o que fazer
            log("info", f"[{n}] Elemento não apareceu — passo opcional pulado ({step.target}).")
            if trace is not None:
                trace.skip(f"passo:{n}", "Elemento não apareceu — passo opcional pulado")
            continue
        if t not in ("transaction", "variant", "set", "press", "vkey", "select", "call"):
            log("warn", f"[{n}] Tipo de passo desconhecido: {t}")
            if trace is not None:
                trace.skip(f"passo:{n}", f"Tipo de passo desconhecido: {t}")
            continue
        try:
            _run_one(session, step, n, value, label, date_format, log)
        except (SapError, StopRequested):
            raise
        except Exception as exc:  # noqa: BLE001 - erro do SAP GUI (COM) → mensagem legível
            raise SapError(f"Passo {n} ({label}): {com_message(exc)}") from exc
        wait_idle(session)
        mtype, text = status_bar(session)
        if mtype in ("E", "A"):
            raise SapError(f"Passo {n} ({label}): SAP retornou erro → {text}")
        if mtype == "W" and text:
            log("warn", f"SAP: {text}")
            if trace is not None:
                trace.note(f"Aviso do SAP: {text}")

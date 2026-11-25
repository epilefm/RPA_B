"""Execução de tarefas curtas em segundo plano (testes de conexão, sondagem do SAP)."""
from __future__ import annotations

import traceback
from dataclasses import dataclass
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

_KEEP: set = set()


class _Carrier(QObject):
    done = Signal(object, str)   # resultado, erro


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], Any], carrier: _Carrier):
        super().__init__()
        self.fn, self.carrier = fn, carrier

    def run(self) -> None:
        try:
            res = self.fn()
            self.carrier.done.emit(res, "")
        except Exception as exc:  # noqa: BLE001
            self.carrier.done.emit(None, str(exc) or traceback.format_exc(limit=2))


def run_bg(fn: Callable[[], Any], on_done: Callable[[Any, str], None]) -> None:
    carrier = _Carrier()
    _KEEP.add(carrier)

    def finish(res, err):
        _KEEP.discard(carrier)
        on_done(res, err)

    carrier.done.connect(finish)
    QThreadPool.globalInstance().start(_Task(fn, carrier))


@dataclass
class AppContext:
    store: Any
    runner: Any
    scheduler: Any
    toast: Callable[[str, str], None]
    window: Any = None

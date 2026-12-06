"""RPA Hub — ponto de entrada.   python main.py

Argumentos (usados pelas tarefas do Agendador do Windows — ver rpa_hub/agent.py):
  --startup    login no Windows: abre maximizado (se já estiver aberto, não faz nada)
  --watchdog   vigia: se o RPA Hub não estiver aberto (e o usuário não tiver escolhido Sair), abre na
               bandeja; se estiver aberto, sai na hora
  --minimized  abre escondido na bandeja
"""
from __future__ import annotations

import ctypes
import getpass
import logging
import sys
import traceback

from PySide6.QtCore import QLockFile
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from rpa_hub import APP_NAME, agent
from rpa_hub.paths import data_dir, logs_dir


def _excepthook(exc_type, exc, tb) -> None:
    text = "".join(traceback.format_exception(exc_type, exc, tb))
    logging.error(text)
    try:
        QMessageBox.critical(None, APP_NAME, f"Erro inesperado:\n\n{exc}\n\nDetalhes em {logs_dir()}")
    except Exception:  # noqa: BLE001
        pass


def _apply_ui_scale() -> None:
    """Tamanho da interface (Configurações). Precisa ser definido ANTES de criar o QApplication."""
    import json
    import os
    try:
        raw = json.loads((data_dir() / "data.json").read_text(encoding="utf-8"))
        scale = int(raw.get("settings", {}).get("ui_scale", 100) or 100)
    except Exception:  # noqa: BLE001
        return
    if scale != 100 and "QT_SCALE_FACTOR" not in os.environ:
        os.environ["QT_SCALE_FACTOR"] = f"{max(75, min(scale, 200)) / 100:.2f}"


def main() -> int:
    watchdog = "--watchdog" in sys.argv
    startup = "--startup" in sys.argv
    if watchdog and (agent.is_running() or agent.user_quit()):
        return 0   # já está aberto, ou alguém escolheu "Sair" — o vigia não insiste
    if (startup or watchdog) and agent.is_running():
        return 0
    if not watchdog:
        agent.clear_user_quit()   # abriu de novo (ou logon): o vigia volta a valer
    logging.basicConfig(filename=logs_dir() / "app.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    sys.excepthook = _excepthook
    try:  # ícone próprio na barra de tarefas do Windows
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("rpahub.central")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    _apply_ui_scale()

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)

    # Já está aberto (talvez escondido na bandeja)? Pede para ele mostrar a janela e sai.
    if _signal_running_instance():
        return 0
    agent.hold_mutex()
    lock = QLockFile(str(data_dir() / "rpahub.lock"))
    if not lock.tryLock(100):
        QMessageBox.information(
            None, APP_NAME,
            "O RPA Hub já está aberto em segundo plano.\n\n"
            "Procure o ícone dele na bandeja do Windows (setinha ^ perto do relógio) "
            "ou finalize o processo 'pythonw' no Gerenciador de Tarefas.")
        return 0

    from rpa_hub.store import Store
    from rpa_hub.ui import theme
    from rpa_hub.ui.main_window import MainWindow

    theme.apply(app)
    win = MainWindow(Store())

    server = QLocalServer()
    QLocalServer.removeServer(SERVER_NAME)
    server.listen(SERVER_NAME)

    def _on_connection() -> None:
        sock = server.nextPendingConnection()
        if sock is not None:
            sock.waitForReadyRead(300)
            sock.readAll()
            sock.disconnectFromServer()
        win.bring_to_front()

    server.newConnection.connect(_on_connection)

    if watchdog:
        logging.warning("Reaberto pelo vigia (o RPA Hub tinha fechado sem ser pelo Sair).")
        win.hide()
        win.notify_restarted()
    elif "--minimized" in sys.argv:
        win.hide()
    else:
        win.showMaximized()
    code = app.exec()
    server.close()
    lock.unlock()
    return code


SERVER_NAME = f"RPAHub-{getpass.getuser()}"


def _signal_running_instance() -> bool:
    sock = QLocalSocket()
    sock.connectToServer(SERVER_NAME)
    if not sock.waitForConnected(400):
        return False
    sock.write(b"show")
    sock.flush()
    sock.waitForBytesWritten(400)
    sock.disconnectFromServer()
    return True


if __name__ == "__main__":
    sys.exit(main())

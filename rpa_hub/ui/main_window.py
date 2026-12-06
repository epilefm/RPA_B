"""Janela principal: sidebar + páginas + bandeja do sistema (modo agente)."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFrame, QHBoxLayout, QLabel,
                               QMainWindow, QMenu, QMessageBox, QPushButton, QStackedWidget,
                               QSystemTrayIcon, QVBoxLayout, QWidget)

from .. import APP_NAME, agent, history
from ..engine.runner import RunManager
from ..engine.scheduler import Scheduler
from ..monitor import MonitorPublisher
from ..sap import gui as sap
from ..store import Store
from . import icons
from .bg import AppContext, run_bg
from .components import ToastHost, label
from .pages.connections import ConnectionsPage
from .pages.dashboard import DashboardPage
from .pages.history_page import HistoryPage
from .pages.settings_page import SettingsPage
from .theme import T

NAV = [("dashboard", "Robôs", "grid"), ("history", "Execuções", "history"),
       ("connections", "Conexões", "plug"), ("settings", "Configurações", "settings")]


class StatusLed(QLabel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(10, 10)
        self.set_color(T.MUTED)

    def set_color(self, color: str) -> None:
        self.setStyleSheet(f"background:{color}; border-radius:5px;")


class MainWindow(QMainWindow):
    def __init__(self, store: Store):
        super().__init__()
        self.store = store
        self._quitting = False
        self._tray_hint_shown = False
        history.init()
        history.recover_stale()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(icons.app_icon())
        self.resize(1360, 860)
        self.setMinimumSize(1080, 680)

        self.sap_state: dict = {"ok": None, "texto": "verificando…"}
        self.runner = RunManager(store, self)
        self.scheduler = Scheduler(store, self.runner, self)
        self.monitor = MonitorPublisher(store, self.runner, self.scheduler, lambda: dict(self.sap_state), self)
        self.toasts = ToastHost(self)
        self.ctx = AppContext(store, self.runner, self.scheduler, self.toast, self)

        root = QWidget()
        root.setObjectName("Root")
        root.setFocusPolicy(Qt.FocusPolicy.ClickFocus)   # ao abrir, nenhum botão aparece "focado"
        self.setCentralWidget(root)
        QTimer.singleShot(0, root.setFocus)
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        h.addWidget(self._build_sidebar())

        self.stack = QStackedWidget()
        self.pages = {
            "dashboard": DashboardPage(self.ctx),
            "history": HistoryPage(self.ctx),
            "connections": ConnectionsPage(self.ctx),
            "settings": SettingsPage(self.ctx),
        }
        for p in self.pages.values():
            self.stack.addWidget(p)
        h.addWidget(self.stack, 1)

        self._build_tray()
        self._build_shortcuts()
        self._cleanup_temp()
        self.runner.busy_changed.connect(self._on_busy)
        self.scheduler.tick.connect(self._update_sched_label)
        self.scheduler.start()
        self.monitor.start()
        self.probe_timer = QTimer(self)
        self.probe_timer.timeout.connect(self._probe)
        self.probe_timer.start(30_000)
        QTimer.singleShot(800, self._probe)
        self.go("dashboard")

    # ------------------------------------------------------------------ teclado e limpeza
    def _build_shortcuts(self) -> None:
        """Ctrl+N novo robô · Ctrl+F buscar · Ctrl+1..4 telas · F5 atualizar."""
        def bind(seq: str, fn) -> None:
            sc = QShortcut(QKeySequence(seq), self)
            sc.activated.connect(fn)

        dash = self.pages["dashboard"]
        bind("Ctrl+N", lambda: (self.go("dashboard"), dash.new_robot()))  # type: ignore[attr-defined]
        bind("Ctrl+F", lambda: (self.go("dashboard"), dash.search.setFocus()))  # type: ignore[attr-defined]
        for i, (key, _, _) in enumerate(NAV, start=1):
            bind(f"Ctrl+{i}", lambda k=key: self.go(k))
        bind("F5", lambda: (self.refresh_all(), self.toast("Atualizado.", "info")))

    @staticmethod
    def _cleanup_temp() -> None:
        """Arquivos temporários de exportação que sobraram (ex.: PC desligado no meio de um robô)."""
        import time as _time
        from ..paths import temp_dir
        limit = _time.time() - 6 * 3600
        for f in temp_dir().glob("*"):
            try:
                if f.is_file() and f.stat().st_mtime < limit and not f.name.startswith("gravacao_"):
                    f.unlink()
            except OSError:
                pass

    # ------------------------------------------------------------------ sidebar
    def _build_sidebar(self) -> QFrame:
        side = QFrame()
        side.setObjectName("Sidebar")
        side.setFixedWidth(232)
        lay = QVBoxLayout(side)
        lay.setContentsMargins(16, 20, 16, 16)
        lay.setSpacing(6)
        brand = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(icons.app_icon().pixmap(36, 36))
        brand.addWidget(logo)
        bx = QVBoxLayout()
        bx.setSpacing(0)
        bx.addWidget(label("RPA Hub", "Brand"))
        bx.addWidget(label("Central de robôs SAP · MES", "BrandSub"))
        brand.addLayout(bx, 1)
        lay.addLayout(brand)
        lay.addSpacing(22)
        lay.addWidget(label("MENU", "Small"))
        self.nav_group = QButtonGroup(self)
        self.nav_buttons: dict[str, QPushButton] = {}
        for key, text, ic in NAV:
            b = QPushButton(f"   {text}")
            b.setObjectName("NavButton")
            b.setCheckable(True)
            b.setIcon(icons.icon(ic, T.TEXT_2))
            b.setIconSize(icons.ICON_SIZE)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            b.setAccessibleName(text)
            b.setToolTip(f"{text}  (Ctrl+{len(self.nav_buttons) + 1})")
            b.clicked.connect(lambda _=False, k=key: self.go(k))
            self.nav_group.addButton(b)
            self.nav_buttons[key] = b
            lay.addWidget(b)
        lay.addStretch()

        st = QFrame()
        st.setObjectName("SideStatus")
        sl = QVBoxLayout(st)
        sl.setContentsMargins(12, 10, 12, 10)
        sl.setSpacing(6)
        r1 = QHBoxLayout()
        self.sap_led = StatusLed()
        r1.addWidget(self.sap_led)
        r1.addWidget(label("SAP GUI", "H3"))
        r1.addStretch()
        sl.addLayout(r1)
        self.sap_text = label("verificando…", "SideStatusText", wrap=True)
        sl.addWidget(self.sap_text)
        r2 = QHBoxLayout()
        self.sched_led = StatusLed()
        r2.addWidget(self.sched_led)
        self.sched_text = label("", "SideStatusText")
        r2.addWidget(self.sched_text, 1)
        sl.addLayout(r2)
        lay.addWidget(st)
        self._update_sched_label()
        return side

    # ------------------------------------------------------------------ navegação
    def go(self, key: str, robot_id: str | None = None) -> None:
        page = self.pages[key]
        # o contorno de foco (teclado) acompanha a tela atual — nunca fica "preso" em outra
        if any(b.hasFocus() for b in self.nav_buttons.values()):
            self.nav_buttons[key].setFocus(Qt.FocusReason.OtherFocusReason)
        self.nav_buttons[key].setChecked(True)
        for k, b in self.nav_buttons.items():
            ic = next(i for kk, _, i in NAV if kk == k)
            b.setIcon(icons.icon(ic, T.TEXT if k == key else T.TEXT_2))
        if key == "history":
            page.refresh_robots(robot_id)  # type: ignore[attr-defined]
        elif key == "dashboard":
            page.reload()  # type: ignore[attr-defined]
        elif key == "connections":
            page.reload()  # type: ignore[attr-defined]
        self.stack.setCurrentWidget(page)

    def refresh_all(self) -> None:
        self.pages["dashboard"].reload()  # type: ignore[attr-defined]
        self.pages["history"].refresh_robots()  # type: ignore[attr-defined]

    def toast(self, text: str, kind: str = "info") -> None:
        self.toasts.show(text, kind)

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self.toasts.reposition()

    # ------------------------------------------------------------------ status
    def _probe(self) -> None:
        def done(res, err):
            res = res or {"ok": False, "message": err}
            if res.get("ok"):
                self.sap_led.set_color(T.SUCCESS)
                n, s = res["connections"], res["sessions"]
                self.sap_text.setText(f"Conectado · {n} conexão(ões), {s} sessão(ões)" if n
                                      else "SAP Logon aberto · sem login")
            else:
                self.sap_led.set_color(T.MUTED)
                msg = res.get("message", "")
                self.sap_text.setText("Fechado — o robô abre quando precisar" if "não está aberto" in msg
                                      else msg[:90])
            self.sap_state = {"ok": bool(res.get("ok")), "texto": self.sap_text.text()}
        run_bg(sap.probe, done)

    def _update_sched_label(self) -> None:
        on = self.store.settings.scheduler_enabled
        n = len([r for r in self.store.robots if r.enabled and r.schedule.mode != "manual"])
        self.sched_led.set_color(T.SUCCESS if on and n else T.MUTED)
        self.sched_text.setText(f"Agendador: {n} robô(s)" if on else "Agendador desligado")
        if hasattr(self, "a_sched"):
            self._update_tray_tooltip()

    # ------------------------------------------------------------------ bandeja (agente)
    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(icons.app_icon(), self)
        menu = QMenu()
        self.a_status = QAction("", self)
        self.a_status.setEnabled(False)
        menu.addAction(self.a_status)
        menu.addSeparator()
        a_open = QAction("Abrir RPA Hub", self)
        a_open.triggered.connect(self._show)
        menu.addAction(a_open)
        self.a_sched = QAction("", self)
        self.a_sched.triggered.connect(self._toggle_scheduler)
        menu.addAction(self.a_sched)
        menu.addSeparator()
        a_quit = QAction("Sair (encerrar o agente)", self)
        a_quit.triggered.connect(self.quit)
        menu.addAction(a_quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self._show() if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
        self._update_tray_tooltip()

    def _on_busy(self) -> None:
        self._update_tray_tooltip()
        agent.keep_awake(self.runner.running_count() > 0)   # PC não dorme com robô rodando

    def _update_tray_tooltip(self) -> None:
        running, waiting = self.runner.counts()
        on = self.store.settings.scheduler_enabled
        parts = [f"{running} executando" if running else "nenhum robô executando"]
        if waiting:
            parts.append(f"{waiting} na fila")
        status = " · ".join(parts) + ("" if on else " · agendador PAUSADO")
        self.tray.setToolTip(f"{APP_NAME} — {status}")
        self.a_status.setText(status[:1].upper() + status[1:])
        self.a_sched.setText("Pausar agendador" if on else "Retomar agendador")

    def _toggle_scheduler(self) -> None:
        s = self.store.settings
        s.scheduler_enabled = not s.scheduler_enabled
        self.store.save()
        self._update_sched_label()
        self.monitor.soon()
        msg = "Agendador retomado — os robôs voltam a rodar nos horários." if s.scheduler_enabled \
            else "Agendador pausado — nenhum robô roda sozinho até retomar."
        self.tray.showMessage(APP_NAME, msg, QSystemTrayIcon.MessageIcon.Information, 4000)

    def notify_tray(self, title: str, msg: str) -> None:
        if self.tray.isVisible() and not self.isVisible():
            self.tray.showMessage(title, msg, QSystemTrayIcon.MessageIcon.Warning, 6000)

    def notify_restarted(self) -> None:
        """Aberto pelo vigia (o RPA Hub tinha fechado sem ser pelo Sair)."""
        if self.tray.isVisible():
            self.tray.showMessage(APP_NAME, "O RPA Hub foi reaberto automaticamente pelo vigia e já está "
                                            "rodando os agendamentos.", QSystemTrayIcon.MessageIcon.Information,
                                  6000)

    def _show(self) -> None:
        # devolve a janela do jeito que estava (maximizada continua maximizada)
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def bring_to_front(self) -> None:
        """Chamado quando o usuário abre o RPA Hub de novo com ele já rodando."""
        self._show()

    def quit(self) -> None:
        """Encerrar de verdade: só pelo menu da bandeja (ou Gerenciador de Tarefas)."""
        running, waiting = self.runner.counts()
        box = QMessageBox(self if self.isVisible() else None)
        box.setWindowTitle(APP_NAME)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText("Encerrar o RPA Hub?")
        info = "Os robôs agendados param de rodar até alguém abrir o RPA Hub de novo"
        if self.store.settings.autostart:
            info += " (ou até o próximo login no Windows)"
        info += "."
        if running or waiting:
            info += f"\n\n{running + waiting} robô(s) em execução/na fila serão interrompidos."
        box.setInformativeText(info)
        yes = box.addButton("Encerrar", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not yes:
            return
        agent.mark_user_quit()   # o vigia não reabre: foi de propósito
        self._quitting = True
        self.close()

    def closeEvent(self, e) -> None:  # noqa: N802
        if not self._quitting and self.tray.isVisible():
            # agente: o X só esconde a janela — robôs e agendamentos continuam
            e.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self.tray.showMessage(APP_NAME, "O RPA Hub continua rodando em segundo plano. Clique no ícone "
                                                "para abrir; para encerrar, clique com o botão direito → Sair.",
                                      QSystemTrayIcon.MessageIcon.Information, 5000)
                self._tray_hint_shown = True
            return
        self.scheduler.stop()
        if self.runner.running_count():
            self.toast("Aguardando robôs finalizarem…", "info")
            QApplication.processEvents()
        self.runner.wait_all(20_000)
        agent.keep_awake(False)
        self.monitor.shutdown()
        self.tray.hide()
        e.accept()
        QApplication.quit()

"""Componentes visuais reutilizáveis."""
from __future__ import annotations

import pandas as pd
from PySide6.QtCore import (QAbstractTableModel, QModelIndex, QPropertyAnimation, QSortFilterProxyModel,
                            Qt, QTimer, Signal)
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog, QFrame, QGraphicsDropShadowEffect, QGraphicsOpacityEffect,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
                               QProgressBar, QPushButton, QSizePolicy, QTableView, QToolButton,
                               QVBoxLayout, QWidget)

from . import icons
from .theme import STATE_COLORS, T


def label(text: str = "", obj: str = "", wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if obj:
        lb.setObjectName(obj)
    lb.setWordWrap(wrap)
    return lb


def button(text: str = "", icon_name: str = "", obj: str = "", tooltip: str = "",
           icon_color: str | None = None) -> QPushButton:
    b = QPushButton(text)
    if obj:
        b.setObjectName(obj)
    if icon_name:
        color = icon_color or ("#ffffff" if obj == "Primary" else T.TEXT_2)
        b.setIcon(icons.icon(icon_name, color))
        b.setIconSize(icons.ICON_SIZE)
    if tooltip:
        b.setToolTip(tooltip)
        b.setAccessibleDescription(tooltip)
    b.setAccessibleName(text or tooltip or icon_name)   # leitores de tela (botões só com ícone)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    # foco só pelo Tab: clicar com o mouse não deixa o contorno de foco "preso" no botão
    b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    return b


def repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)
    w.update()


def shadow(w: QWidget, blur: int = 24, alpha: int = 90) -> None:
    eff = QGraphicsDropShadowEffect(w)
    eff.setBlurRadius(blur)
    eff.setOffset(0, 6)
    eff.setColor(QColor(0, 0, 0, alpha))
    w.setGraphicsEffect(eff)


class Card(QFrame):
    def __init__(self, obj: str = "Card", parent=None):
        super().__init__(parent)
        self.setObjectName(obj)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(16, 14, 16, 14)
        self.lay.setSpacing(10)


class Badge(QLabel):
    TEXTS = {"idle": "Pronto", "running": "Executando", "success": "Sucesso", "warning": "Sem dados",
             "error": "Erro", "stopped": "Interrompido", "disabled": "Pausado",
             "queued": "Na fila", "waiting": "Aguardando", "cancelled": "Cancelado"}

    def __init__(self, state: str = "idle", text: str | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("Badge")
        self.set_state(state, text)

    def set_state(self, state: str, text: str | None = None) -> None:
        fg, bg = STATE_COLORS.get(state, STATE_COLORS["idle"])
        self.setText(f"●  {text or self.TEXTS.get(state, state)}")
        self.setStyleSheet(f"color:{fg}; background:{bg};")


class KpiCard(Card):
    def __init__(self, title: str, icon_name: str, color: str, parent=None):
        super().__init__("KpiCard", parent)
        top = QHBoxLayout()
        ic = QLabel()
        ic.setPixmap(icons.pixmap(icon_name, color, 18))
        ic.setFixedSize(34, 34)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setStyleSheet(f"background:{QColor(color).darker(330).name()}; border-radius:9px;")
        top.addWidget(label(title, "KpiLabel"))
        top.addStretch()
        top.addWidget(ic)
        self.lay.addLayout(top)
        self.value = label("—", "KpiValue")
        self.sub = label("", "Small")
        self.lay.addWidget(self.value)
        self.lay.addWidget(self.sub)

    def set(self, value: str, sub: str = "") -> None:
        self.value.setText(value)
        self.sub.setText(sub)


class SearchBox(QLineEdit):
    def __init__(self, placeholder: str = "Buscar…", parent=None):
        super().__init__(parent)
        self.setObjectName("Search")
        self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(True)
        ic = QLabel(self)
        ic.setPixmap(icons.pixmap("search", T.MUTED, 15))
        ic.move(10, 9)
        ic.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)


# --------------------------------------------------------------------------- RobotCard

class RobotCard(QFrame):
    run_clicked = Signal(str)
    stop_clicked = Signal(str)
    edit_clicked = Signal(str)
    action = Signal(str, str)   # robot_id, ação

    def __init__(self, robot, parent=None):
        super().__init__(parent)
        self.robot_id = robot.id
        self.setObjectName("RobotCard")
        self.setMinimumWidth(300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(10)
        self.avatar = QLabel()
        self.avatar.setFixedSize(38, 38)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.avatar.setPixmap(icons.pixmap("bot", "#9cc0ff", 20))
        self.avatar.setStyleSheet(f"background:{T.ACCENT_SOFT}; border-radius:10px;")
        head.addWidget(self.avatar)
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        self.title = label("", "H3")
        self.subtitle = label("", "Small")
        title_box.addWidget(self.title)
        title_box.addWidget(self.subtitle)
        head.addLayout(title_box, 1)
        self.badge = Badge()
        head.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(head)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        lay.addWidget(self.progress)

        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.chip_sys = label("SAP", "ChipAccent")
        self.chip_out = label("", "Chip")
        self.chip_sched = label("", "Chip")
        self.chip_group = label("", "Chip")
        self.chip_group.setToolTip("Fila exclusiva: robôs da mesma fila rodam um de cada vez")
        for c in (self.chip_sys, self.chip_out, self.chip_sched, self.chip_group):
            chips.addWidget(c)
        chips.addStretch()
        lay.addLayout(chips)

        self.last = label("", "Small", wrap=True)
        self.last.setMinimumHeight(30)
        lay.addWidget(self.last)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{T.BORDER};")
        lay.addWidget(line)

        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.btn_run = button("Executar", "play", "Primary")
        self.btn_run.clicked.connect(self._toggle_run)
        foot.addWidget(self.btn_run)
        self.btn_data = button("", "table", "Ghost", "Ver últimos dados coletados")
        self.btn_data.clicked.connect(lambda: self.action.emit(self.robot_id, "data"))
        foot.addWidget(self.btn_data)
        foot.addStretch()
        self.btn_edit = button("", "edit", "Ghost", "Editar robô")
        self.btn_edit.clicked.connect(lambda: self.edit_clicked.emit(self.robot_id))
        foot.addWidget(self.btn_edit)
        more = QToolButton()
        more.setObjectName("Ghost")
        more.setIcon(icons.icon("more", T.TEXT_2))
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        more.setCursor(Qt.CursorShape.PointingHandCursor)
        more.setToolTip("Mais ações")
        more.setAccessibleName(f"Mais ações do robô {robot.name}")
        more.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        menu = QMenu(more)
        for key, text, ic in (("test", "Testar com janela visível", "eye"),
                              ("folder", "Abrir pasta do Excel", "folder"),
                              ("history", "Ver histórico", "history"),
                              ("duplicate", "Duplicar", "copy"),
                              ("toggle", "Pausar / ativar agendamento", "clock"),
                              (None, None, None),
                              ("delete", "Excluir", "trash")):
            if key is None:
                menu.addSeparator()
                continue
            act = menu.addAction(icons.icon(ic, T.DANGER if key == "delete" else T.TEXT_2), text)
            act.triggered.connect(lambda _=False, k=key: self.action.emit(self.robot_id, k))
        more.setMenu(menu)
        foot.addWidget(more)
        lay.addLayout(foot)
        self._running = False
        self.update_robot(robot)

    def update_robot(self, robot) -> None:
        self.title.setText(robot.name)
        self.subtitle.setText(robot.description or f"{len([s for s in robot.steps if s.enabled])} passos")
        outs = []
        tips = []
        if robot.output.excel_enabled:
            outs.append("Excel")
            tips.append(f"Excel: {robot.output.excel_folder or 'pasta padrão'}")
        if robot.output.mysql_enabled:
            outs.append("MySQL")
            tips.append(f"MySQL: tabela {robot.output.mysql_table or '—'}")
        self.chip_out.setText(" + ".join(outs) or "Sem destino")
        self.chip_out.setToolTip("\n".join(tips))
        s = robot.schedule
        self.chip_sched.setText(s.short() if robot.enabled else "Pausado")
        tip = s.describe()
        if robot.exclusive_group.strip():
            tip += f"\nFila exclusiva: {robot.exclusive_group} (não roda junto com robôs da mesma fila)"
        tip += f"\nTempo máximo: {robot.timeout_min} min"
        self.chip_sched.setToolTip(tip)
        group = robot.exclusive_group.strip()
        self.chip_group.setText(f"Fila: {group}"[:22])
        self.chip_group.setVisible(bool(group))
        self.chip_sys.setText(robot.code or robot.system)
        self.chip_sys.setToolTip(f"{robot.system} · código {robot.code}"
                                 + (f" · responsável: {robot.owner}" if robot.owner else ""))
        is_mes = robot.system == "MES"
        self.avatar.setPixmap(icons.pixmap("factory" if is_mes else "bot",
                                           "#86efac" if is_mes else "#9cc0ff", 20))
        self.avatar.setStyleSheet(f"background:{'#10291c' if is_mes else T.ACCENT_SOFT}; border-radius:10px;")

    def set_last(self, run: dict | None, next_text: str = "") -> None:
        if self._running:
            return
        if not run:
            self.badge.set_state("idle", "Nunca executado")
            self.last.setText(next_text or "Clique em Executar para a primeira coleta.")
            return
        status = run.get("status", "idle")
        self.badge.set_state(status)
        when = (run.get("finished_at") or run.get("started_at") or "")[:16].replace("T", " ")
        rows = f"{int(run.get('rows') or 0):,}".replace(",", ".")
        msg = f"Última: {when} · {rows} linhas · {run.get('duration', 0)} s"
        if status == "error":
            msg += f"\n{(run.get('message') or '')[:120]}"
        elif next_text:
            msg += f"\n{next_text}"
        self.last.setText(msg)
        self.setProperty("state", status)
        repolish(self)

    def set_running(self, running: bool, text: str = "") -> None:
        if running:
            self.set_phase("running", text or "Iniciando…")
            return
        self._running = False
        self._phase = ""
        self.progress.setVisible(False)
        self.btn_run.setText("Executar")
        self.btn_run.setIcon(icons.icon("play", "#ffffff"))
        self.btn_run.setObjectName("Primary")
        repolish(self.btn_run)

    def set_phase(self, phase: str, text: str = "") -> None:
        """queued = na fila geral · waiting = esperando vaga/fila exclusiva · running = executando"""
        self._running = True
        self._phase = phase
        self.progress.setVisible(phase == "running")
        label_btn = "Parar" if phase == "running" else "Cancelar"
        self.btn_run.setText(label_btn)
        self.btn_run.setIcon(icons.icon("stop" if phase == "running" else "x", "#fca5a5"))
        self.btn_run.setObjectName("Danger")
        repolish(self.btn_run)
        self.badge.set_state(phase)
        if text:
            self.last.setText(text[:160])
        self.setProperty("state", phase)
        repolish(self)

    def set_live(self, text: str) -> None:
        if self._running and getattr(self, "_phase", "") == "running":
            self.last.setText(text[:160])

    def _toggle_run(self) -> None:
        (self.stop_clicked if self._running else self.run_clicked).emit(self.robot_id)


class ResponsiveGrid(QWidget):
    """Grade de cards que ajusta o número de colunas à largura."""

    def __init__(self, min_card_width: int = 330, parent=None):
        super().__init__(parent)
        self.min_w = min_card_width
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(14)
        self.items: list[QWidget] = []
        self._cols = 0

    def set_widgets(self, widgets: list[QWidget]) -> None:
        for w in self.items:
            self.grid.removeWidget(w)
            w.setParent(None)
        self.items = list(widgets)
        self._cols = 0
        self._relayout()

    def _relayout(self) -> None:
        cols = max(1, (self.width() + 14) // (self.min_w + 14))
        if cols == self._cols:
            return
        self._cols = cols
        for w in self.items:
            self.grid.removeWidget(w)
        for i, w in enumerate(self.items):
            self.grid.addWidget(w, i // cols, i % cols)
        for c in range(6):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._relayout()


# --------------------------------------------------------------------------- dados

class DataFrameModel(QAbstractTableModel):
    def __init__(self, df: pd.DataFrame | None = None, parent=None):
        super().__init__(parent)
        self.df = df if df is not None else pd.DataFrame()

    def set_df(self, df: pd.DataFrame) -> None:
        self.beginResetModel()
        self.df = df
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.df)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.df.columns)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        v = self.df.iat[index.row(), index.column()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            if v is None or (isinstance(v, float) and pd.isna(v)):
                return ""
            if hasattr(v, "strftime"):
                return v.strftime("%d/%m/%Y")
            if isinstance(v, float):
                return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
            return str(v)
        if role == Qt.ItemDataRole.TextAlignmentRole and isinstance(v, (int, float)) \
                and not isinstance(v, bool):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.UserRole:
            return v
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return str(self.df.columns[section]) if section < len(self.df.columns) else None
        return str(section + 1)


class DataPreviewDialog(QDialog):
    def __init__(self, title: str, df: pd.DataFrame, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Dados — {title}")
        self.resize(1100, 640)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        head = QHBoxLayout()
        box = QVBoxLayout()
        box.addWidget(label(title, "H2"))
        box.addWidget(label(f"{len(df)} linhas × {len(df.columns)} colunas (prévia da última coleta, "
                            "já tratada)", "Muted"))
        head.addLayout(box, 1)
        search = SearchBox("Filtrar em todas as colunas…")
        search.setFixedWidth(300)
        head.addWidget(search)
        lay.addLayout(head)
        model = DataFrameModel(df, self)
        proxy = QSortFilterProxyModel(self)
        proxy.setSourceModel(model)
        proxy.setFilterKeyColumn(-1)
        proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        search.textChanged.connect(proxy.setFilterFixedString)
        view = QTableView()
        view.setModel(proxy)
        view.setSortingEnabled(True)
        view.setAlternatingRowColors(True)
        view.verticalHeader().setDefaultSectionSize(26)
        view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        view.horizontalHeader().setDefaultSectionSize(130)
        lay.addWidget(view, 1)
        close = button("Fechar")
        close.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(close)
        lay.addLayout(row)


# --------------------------------------------------------------------------- toast

class Toast(QFrame):
    def __init__(self, parent: QWidget, text: str, kind: str = "info", ms: int | None = None):
        super().__init__(parent)
        # erros ficam mais tempo na tela (dá tempo de ler); clique fecha na hora
        ms = ms or {"error": 10000, "warn": 7000}.get(kind, 4500)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Clique para fechar")
        self.setAccessibleName(text)
        color = {"success": T.SUCCESS, "error": T.DANGER, "warn": T.WARNING}.get(kind, T.ACCENT)
        ic = {"success": "check", "error": "alert", "warn": "alert"}.get(kind, "zap")
        self.setStyleSheet(f"QFrame {{ background:{T.RAISED}; border:1px solid {T.BORDER_STRONG};"
                           f" border-left: 3px solid {color}; border-radius:10px; }}"
                           "QLabel { border:none; background:transparent; }")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 16, 10)
        i = QLabel()
        i.setPixmap(icons.pixmap(ic, color, 16))
        lay.addWidget(i)
        t = label(text, wrap=True)
        t.setMaximumWidth(380)
        lay.addWidget(t)
        self.adjustSize()
        eff = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(eff)
        self.anim = QPropertyAnimation(eff, b"opacity", self)
        self.anim.setDuration(220)
        self.anim.setStartValue(0.0)
        self.anim.setEndValue(1.0)
        self.anim.start()
        QTimer.singleShot(ms, self._fade)

    def _fade(self) -> None:
        if getattr(self, "_closing", False):
            return
        self._closing = True
        self.anim.stop()
        self.anim.setDirection(QPropertyAnimation.Direction.Backward)
        self.anim.finished.connect(self.deleteLater)
        self.anim.start()

    def mousePressEvent(self, e) -> None:  # noqa: N802
        self._fade()
        super().mousePressEvent(e)


class ToastHost:
    def __init__(self, host: QWidget):
        self.host = host
        self.toasts: list[Toast] = []

    def show(self, text: str, kind: str = "info") -> None:
        t = Toast(self.host, text, kind)
        t.destroyed.connect(lambda *_: self._remove(t))
        self.toasts.append(t)
        t.show()
        t.raise_()
        self.reposition()

    def _remove(self, t: Toast) -> None:
        if t in self.toasts:
            self.toasts.remove(t)
        self.reposition()

    def reposition(self) -> None:
        try:
            y = self.host.height() - 20
        except RuntimeError:  # janela já destruída (encerramento)
            return
        for t in reversed(self.toasts):
            try:
                y -= t.height()
                t.move(self.host.width() - t.width() - 24, y)
                y -= 10
            except RuntimeError:
                continue


class EmptyState(QWidget):
    def __init__(self, icon_name: str, title: str, text: str, action: QPushButton | None = None,
                 parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(10)
        ic = QLabel()
        ic.setPixmap(icons.pixmap(icon_name, T.ACCENT, 34))
        ic.setFixedSize(76, 76)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setStyleSheet(f"background:{T.ACCENT_SOFT}; border-radius:22px;")
        lay.addWidget(ic, 0, Qt.AlignmentFlag.AlignHCenter)
        t = label(title, "H2")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(t)
        d = label(text, "Muted", wrap=True)
        d.setAlignment(Qt.AlignmentFlag.AlignCenter)
        d.setMaximumWidth(460)
        lay.addWidget(d, 0, Qt.AlignmentFlag.AlignHCenter)
        if action:
            lay.addSpacing(6)
            lay.addWidget(action, 0, Qt.AlignmentFlag.AlignHCenter)


def page_header(title: str, subtitle: str) -> tuple[QHBoxLayout, QHBoxLayout]:
    """Retorna (layout do cabeçalho, layout de ações à direita)."""
    head = QHBoxLayout()
    box = QVBoxLayout()
    box.setSpacing(2)
    box.addWidget(label(title, "H1"))
    box.addWidget(label(subtitle, "Muted"))
    head.addLayout(box, 1)
    actions = QHBoxLayout()
    actions.setSpacing(8)
    head.addLayout(actions)
    return head, actions


def info_box(text: str, obj: str = "InfoBox", icon_name: str = "zap") -> QFrame:
    f = QFrame()
    f.setObjectName(obj)
    lay = QHBoxLayout(f)
    lay.setContentsMargins(12, 10, 12, 10)
    ic = QLabel()
    color = "#b8e4fb" if obj == "InfoBox" else "#fcd38a"
    ic.setPixmap(icons.pixmap(icon_name, color, 16))
    lay.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
    t = label(text, wrap=True)
    t.setTextFormat(Qt.TextFormat.RichText)
    lay.addWidget(t, 1)
    return f

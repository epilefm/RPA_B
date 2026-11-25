"""Histórico de execuções."""
from __future__ import annotations

import os

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QComboBox, QHeaderView, QMessageBox, QTableView, QVBoxLayout, QWidget

from ... import history
from ...paths import logs_dir
from ..bg import AppContext
from ..components import button, page_header
from ..theme import STATE_COLORS

COLS = [("started_at", "Início"), ("robot_name", "Robô"), ("trigger", "Origem"), ("status", "Status"),
        ("rows", "Linhas"), ("duration", "Duração"), ("message", "Resultado")]
STATUS_PT = {"success": "Sucesso", "error": "Erro", "warning": "Sem dados", "running": "Executando",
             "stopped": "Interrompido"}


class RunsModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[dict] = []

    def set_rows(self, rows: list[dict]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return len(COLS)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        key = COLS[index.column()][0]
        v = row.get(key)
        if role == Qt.ItemDataRole.DisplayRole:
            if key == "started_at":
                return (v or "").replace("T", " ")[:19]
            if key == "status":
                return f"●  {STATUS_PT.get(v, v)}"
            if key == "duration":
                return f"{v or 0:.1f} s"
            if key == "rows":
                return f"{v or 0:,}".replace(",", ".")
            return "" if v is None else str(v)
        if role == Qt.ItemDataRole.ForegroundRole and key == "status":
            return QColor(STATE_COLORS.get(v, STATE_COLORS["idle"])[0])
        if role == Qt.ItemDataRole.ToolTipRole and key in ("message",):
            return v
        if role == Qt.ItemDataRole.TextAlignmentRole and key in ("rows", "duration"):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return COLS[section][1]
        return None


class HistoryPage(QWidget):
    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 20)
        lay.setSpacing(14)
        head, actions = page_header("Execuções", "Tudo que os robôs fizeram — com duração, linhas e erros.")
        self.robot = QComboBox()
        self.robot.setMinimumWidth(220)
        self.robot.currentIndexChanged.connect(self.reload)
        self.status = QComboBox()
        self.status.addItem("Todos os status", "")
        for k, v in STATUS_PT.items():
            self.status.addItem(v, k)
        self.status.currentIndexChanged.connect(self._apply_filter)
        actions.addWidget(self.robot)
        actions.addWidget(self.status)
        self.btn_open = button("Abrir Excel", "sheet")
        self.btn_open.clicked.connect(self._open_excel)
        actions.addWidget(self.btn_open)
        logs = button("Logs", "terminal")
        logs.clicked.connect(lambda: os.startfile(logs_dir()))  # type: ignore[attr-defined]
        actions.addWidget(logs)
        refresh = button("", "refresh", "Ghost", "Atualizar")
        refresh.clicked.connect(self.reload)
        actions.addWidget(refresh)
        clear = button("", "trash", "Ghost", "Limpar histórico")
        clear.clicked.connect(self._clear)
        actions.addWidget(clear)
        lay.addLayout(head)

        self.model = RunsModel(self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.view = QTableView()
        self.view.setModel(self.proxy)
        self.view.setSortingEnabled(False)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.view.verticalHeader().setVisible(False)
        self.view.verticalHeader().setDefaultSectionSize(32)
        self.view.setShowGrid(False)
        hh = self.view.horizontalHeader()
        for i, w in enumerate((150, 220, 90, 120, 90, 90)):
            self.view.setColumnWidth(i, w)
        hh.setStretchLastSection(True)
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.view.doubleClicked.connect(self._details)
        lay.addWidget(self.view, 1)
        ctx.runner.finished.connect(lambda *_: self.reload())
        self.refresh_robots()

    def refresh_robots(self, select: str | None = None) -> None:
        cur = select if select is not None else self.robot.currentData()
        self.robot.blockSignals(True)
        self.robot.clear()
        self.robot.addItem("Todos os robôs", "")
        for r in self.ctx.store.robots:
            self.robot.addItem(r.name, r.id)
        idx = self.robot.findData(cur)
        self.robot.setCurrentIndex(max(idx, 0))
        self.robot.blockSignals(False)
        self.reload()

    def reload(self) -> None:
        rid = self.robot.currentData() or None
        self.all_rows = history.list_runs(1000, rid)
        self._apply_filter()

    def _apply_filter(self) -> None:
        st = self.status.currentData()
        rows = [r for r in getattr(self, "all_rows", []) if not st or r["status"] == st]
        self.model.set_rows(rows)

    def _selected(self) -> dict | None:
        idx = self.view.currentIndex()
        if not idx.isValid():
            return None
        return self.model.rows[self.proxy.mapToSource(idx).row()]

    def _open_excel(self) -> None:
        r = self._selected()
        path = r.get("excel_path") if r else ""
        if path and os.path.exists(path):
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            self.ctx.toast("Selecione uma execução que gerou Excel.", "info")

    def _details(self, _idx) -> None:
        r = self._selected()
        if r:
            QMessageBox.information(self, r["robot_name"],
                                    f"Início: {r['started_at']}\nFim: {r.get('finished_at') or '—'}\n"
                                    f"Status: {STATUS_PT.get(r['status'], r['status'])}\n"
                                    f"Linhas: {r['rows']}\nDuração: {r['duration']} s\n\n{r['message']}\n\n"
                                    f"{r.get('excel_path') or ''}")

    def _clear(self) -> None:
        if QMessageBox.question(self, "Limpar histórico", "Apagar todo o histórico de execuções?") \
                == QMessageBox.StandardButton.Yes:
            history.clear()
            self.reload()
            self.ctx.window.refresh_all()

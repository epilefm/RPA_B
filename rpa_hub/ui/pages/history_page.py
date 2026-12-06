"""Histórico de execuções — com o rastro de cada etapa (onde parou e por quê)."""
from __future__ import annotations

import json
import os

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QHeaderView, QMessageBox, QTableView,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ... import history
from ...paths import logs_dir
from ...trace import CATEGORIES
from ..bg import AppContext
from ..components import button, label, page_header
from ..theme import STATE_COLORS, T

COLS = [("started_at", "Início"), ("robot_code", "Código"), ("robot_name", "Robô"), ("trigger", "Origem"),
        ("status", "Status"), ("rows", "Linhas"), ("duration", "Duração"), ("failed_step", "Parou em"),
        ("message", "Resultado")]
STATUS_PT = {"success": "Sucesso", "error": "Erro", "warning": "Sem dados", "running": "Executando",
             "stopped": "Interrompido"}
STEP_PT = {"ok": ("✔", "OK", T.SUCCESS), "erro": ("✖", "Erro", T.DANGER), "executando": ("●", "Executando", T.INFO),
           "pendente": ("○", "Pendente", T.MUTED), "pulado": ("–", "Pulado", T.MUTED),
           "nao_executado": ("○", "Não executado", T.MUTED), "interrompido": ("■", "Interrompido", T.WARNING)}
OUT_PT = {"excel": "Excel", "mysql": "MySQL", "mysql_historico": "MySQL (histórico)"}


class RunDetailsDialog(QDialog):
    """Uma execução por dentro: etapas, falha (tipo + o que fazer), destinos e acontecimentos."""

    def __init__(self, run: dict, parent=None):
        super().__init__(parent)
        self.run = run
        self.setWindowTitle(f"Execução — {run.get('robot_name', '')}")
        self.resize(920, 640)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)
        st = run.get("status", "")
        color = STATE_COLORS.get(st, STATE_COLORS["idle"])[0]
        code = f"{run.get('robot_code')} · " if run.get("robot_code") else ""
        title = label(f"{code}{run.get('robot_name', '')}", "H2")
        lay.addWidget(title)
        when = (run.get("started_at") or "").replace("T", " ")
        head = label(f"<span style='color:{color}'>●  {STATUS_PT.get(st, st)}</span> · início {when} · "
                     f"{run.get('duration') or 0:.1f} s · {int(run.get('rows') or 0):,} linhas · origem: "
                     f"{run.get('trigger', '')}".replace(",", ".")
                     + (f" · navegador: {run['browser']}" if run.get("browser") else ""), "Small", wrap=True)
        lay.addWidget(head)
        if st == "error":
            cat = run.get("category") or ""
            box = [f"<b>Parou em:</b> {run.get('failed_step') or '—'}"]
            if cat:
                box.append(f"<b>Tipo de falha:</b> {CATEGORIES.get(cat, cat)}")
            box.append(f"<b>Mensagem:</b> {run.get('message', '')}")
            if run.get("hint"):
                box.append(f"<b>O que fazer:</b> {run['hint']}")
            err = label("<br>".join(box), "", wrap=True)
            err.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            err.setStyleSheet(f"background:{T.DANGER_SOFT}; border-radius:8px; padding:10px;")
            lay.addWidget(err)
        elif run.get("message"):
            m = label(run["message"], "Small", wrap=True)
            m.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lay.addWidget(m)

        steps = run.get("steps") or []
        lay.addWidget(label("Etapas", "H3"))
        if steps:
            tbl = QTableWidget(len(steps), 4)
            tbl.setHorizontalHeaderLabels(["Status", "Etapa", "Duração", "Detalhe"])
            tbl.verticalHeader().setVisible(False)
            tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
            tbl.setShowGrid(False)
            for i, it in enumerate(steps):
                sym, txt, col = STEP_PT.get(it.get("status", ""), ("?", it.get("status", ""), T.MUTED))
                a = QTableWidgetItem(f"{sym}  {txt}")
                a.setForeground(QColor(col))
                tbl.setItem(i, 0, a)
                tbl.setItem(i, 1, QTableWidgetItem(it.get("nome", "")))
                d = it.get("duracao_s")
                tbl.setItem(i, 2, QTableWidgetItem("" if d is None else f"{d:.1f} s"))
                det = QTableWidgetItem(it.get("mensagem", "") + (f"  [captura: {it['captura']}]"
                                                                  if it.get("captura") else ""))
                det.setToolTip(det.text())
                tbl.setItem(i, 3, det)
            tbl.setColumnWidth(0, 130)
            tbl.setColumnWidth(1, 330)
            tbl.setColumnWidth(2, 70)
            tbl.horizontalHeader().setStretchLastSection(True)
            lay.addWidget(tbl, 1)
        else:
            lay.addWidget(label("Execução anterior à versão com rastro por etapa — só há o resumo.", "Small"))

        outs = run.get("outputs") or []
        if outs:
            lines = []
            for o in outs:
                where = o.get("arquivo") or (f"{o.get('banco')}.{o.get('tabela')}" if o.get("tabela") else "")
                extra = ""
                if o.get("conferido") is not None:
                    extra = f" · conferido no banco: {o['conferido']}"
                lines.append(f"<b>{OUT_PT.get(o.get('tipo'), o.get('tipo'))}</b> — {o.get('status')} · "
                             f"{where} · {o.get('mensagem') or (str(o.get('linhas', '')) + ' linhas')}{extra}")
            lay.addWidget(label("Destinos", "H3"))
            lay.addWidget(label("<br>".join(lines), "Small", wrap=True))
        events = run.get("events") or []
        if events:
            lay.addWidget(label("Acontecimentos", "H3"))
            lay.addWidget(label("<br>".join(f"{e.get('hora', '')[11:19]} · {e.get('mensagem', '')}"
                                            for e in events), "Small", wrap=True))

        foot = QHBoxLayout()
        shot = run.get("screenshot") or ""
        if shot:
            b = button("Ver captura da tela", "eye")
            b.clicked.connect(lambda: os.startfile(shot) if os.path.exists(shot) else None)  # type: ignore[attr-defined]
            b.setEnabled(os.path.exists(shot))
            foot.addWidget(b)
        if run.get("excel_path") and os.path.exists(run["excel_path"]):
            bx = button("Abrir Excel", "sheet")
            bx.clicked.connect(lambda: os.startfile(run["excel_path"]))  # type: ignore[attr-defined]
            foot.addWidget(bx)
        cp = button("Copiar detalhes", "copy", "", "Copia tudo (JSON) para mandar a quem for analisar")
        cp.clicked.connect(self._copy)
        foot.addWidget(cp)
        foot.addStretch()
        close = button("Fechar", "", "Primary")
        close.clicked.connect(self.accept)
        foot.addWidget(close)
        lay.addLayout(foot)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(json.dumps(self.run, ensure_ascii=False, indent=2, default=str))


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
        if role == Qt.ItemDataRole.ToolTipRole and key in ("message", "failed_step"):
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
        for i, w in enumerate((140, 70, 200, 80, 110, 70, 70, 220)):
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
            RunDetailsDialog(r, self).exec()

    def _clear(self) -> None:
        if QMessageBox.question(self, "Limpar histórico", "Apagar todo o histórico de execuções?") \
                == QMessageBox.StandardButton.Yes:
            history.clear()
            self.reload()
            self.ctx.window.refresh_all()

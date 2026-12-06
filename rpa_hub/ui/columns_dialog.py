"""Escolher colunas (estilo Power Query): quais colunas vão para o Excel/banco, ordem, nome e tipo.

À esquerda a lista de colunas que o sistema devolveu; à direita a prévia de como a tabela vai ficar,
atualizada a cada mudança.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime

import pandas as pd
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView,
                               QMessageBox, QSplitter, QTableView, QTableWidget, QTableWidgetItem,
                               QVBoxLayout, QWidget)

from ..models import COLUMN_TYPES, COLUMNS_NEW, ColumnRule
from ..treatment import (RESERVED_COLUMNS, apply_columns, db_column_name, duplicate_db_names,
                         _blank)
from .components import DataFrameModel, SearchBox, button, label
from .theme import T

C_SRC, C_NAME, C_TYPE, C_DB, C_SAMPLE = range(5)
PREVIEW_ROWS = 200


def _detected_type(s: pd.Series | None) -> str:
    """Tipo que o tratamento automático já encontrou — mostrado em 'Automático (…)'."""
    if s is None:
        return ""
    if pd.api.types.is_bool_dtype(s):
        return "sim/não"
    if pd.api.types.is_integer_dtype(s):
        return "inteiro"
    if pd.api.types.is_float_dtype(s):
        return "decimal"
    if pd.api.types.is_datetime64_any_dtype(s):
        return "data e hora"
    vals = [v for v in s.head(50).tolist() if not _blank(v)]
    if vals and all(isinstance(v, datetime) for v in vals):
        return "data e hora"
    if vals and all(isinstance(v, date) for v in vals):
        return "data"
    return "texto" if vals else ""


def _norm(text: str) -> str:
    """Busca sem diferenciar acento, maiúscula e pontuação ('Qtd. Planejada' acha 'qtd planejada')."""
    s = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^0-9a-z]+", " ", s).split())


def _fmt(v) -> str:
    if hasattr(v, "strftime"):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, float):
        return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return str(v)


class ColumnsDialog(QDialog):
    def __init__(self, title: str, system_label: str, rules: list[ColumnRule], new_policy: str,
                 df: pd.DataFrame | None, all_columns: list[str], decimal_sep: str = ",", parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Escolher colunas — {title}")
        self.resize(1240, 740)
        self.setMinimumSize(980, 560)
        self.sample = df.head(PREVIEW_ROWS) if df is not None else None
        self.all_columns = list(all_columns or (list(df.columns) if df is not None else []))
        self.decimal_sep = decimal_sep
        self.system_label = system_label
        self.entries = self._merge(rules, new_policy)
        self.result_rules: list[ColumnRule] = []
        self.result_policy = new_policy
        self._building = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._refresh_preview)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)

        head = QHBoxLayout()
        box = QVBoxLayout()
        box.setSpacing(2)
        box.addWidget(label("Quais colunas você quer salvar?", "H2"))
        box.addWidget(label(f"Marque as colunas, troque o nome e o tipo. O nome escolhido vira a coluna da "
                            f"tabela no banco e o cabeçalho no Excel. A ordem da lista é a ordem final.",
                            "Muted", wrap=True))
        head.addLayout(box, 1)
        self.search = SearchBox("Buscar coluna…")
        self.search.setFixedWidth(260)
        self.search.textChanged.connect(self._apply_filter)
        head.addWidget(self.search, 0, Qt.AlignmentFlag.AlignBottom)
        lay.addLayout(head)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)

        # ---- lista de colunas
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 6, 0)
        ll.setSpacing(8)
        self.count_lbl = label("", "Small")
        ll.addWidget(self.count_lbl)
        self.tbl = QTableWidget(0, 5)
        self.tbl.setHorizontalHeaderLabels([f"Coluna do {system_label}", "Nome no destino", "Tipo",
                                            "No banco", "Exemplo"])
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.verticalHeader().setDefaultSectionSize(38)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                 | QAbstractItemView.EditTrigger.SelectedClicked
                                 | QAbstractItemView.EditTrigger.EditKeyPressed
                                 | QAbstractItemView.EditTrigger.AnyKeyPressed)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hh.setStretchLastSection(True)
        for col, w in ((C_SRC, 190), (C_NAME, 160), (C_TYPE, 190), (C_DB, 130)):
            self.tbl.setColumnWidth(col, w)
        self.tbl.setAccessibleName("Lista de colunas")
        self.tbl.itemChanged.connect(self._on_item_changed)
        self.tbl.currentCellChanged.connect(lambda r, *_: self._focus_preview(r))
        ll.addWidget(self.tbl, 1)

        tools = QHBoxLayout()
        tools.setSpacing(6)
        b_all = button("Marcar todas", "check", "", "Marca as colunas que aparecem na lista (respeita a busca)")
        b_all.clicked.connect(lambda: self._set_all(True))
        b_none = button("Desmarcar todas", "x", "", "Desmarca as colunas que aparecem na lista (respeita a busca)")
        b_none.clicked.connect(lambda: self._set_all(False))
        b_empty = button("Desmarcar vazias", "", "", "Desmarca as colunas que vieram sem nenhum valor no teste")
        b_empty.clicked.connect(self._uncheck_empty)
        b_empty.setEnabled(self.sample is not None)
        b_up = button("", "up", "", "Subir coluna (Ctrl+↑)")
        b_up.clicked.connect(lambda: self._move(-1))
        b_down = button("", "down", "", "Descer coluna (Ctrl+↓)")
        b_down.clicked.connect(lambda: self._move(1))
        for b in (b_all, b_none, b_empty):
            tools.addWidget(b)
        tools.addStretch()
        tools.addWidget(label("Ordem", "Small"))
        tools.addWidget(b_up)
        tools.addWidget(b_down)
        ll.addLayout(tools)
        for keys, delta in (("Ctrl+Up", -1), ("Ctrl+Down", 1)):
            sc = QShortcut(QKeySequence(keys), self)
            sc.activated.connect(lambda d=delta: self._move(d))
        split.addWidget(left)

        # ---- prévia do resultado
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(6, 0, 0, 0)
        rl.setSpacing(8)
        self.preview_lbl = label("", "Small")
        rl.addWidget(self.preview_lbl)
        self.model = DataFrameModel(pd.DataFrame(), self)
        self.view = QTableView()
        self.view.setModel(self.model)
        self.view.setAlternatingRowColors(True)
        self.view.verticalHeader().setDefaultSectionSize(26)
        self.view.horizontalHeader().setDefaultSectionSize(120)
        self.view.horizontalHeader().setSectionsClickable(True)
        self.view.horizontalHeader().sectionClicked.connect(self._select_from_preview)
        self.view.setAccessibleName("Prévia do resultado")
        rl.addWidget(self.view, 1)
        self.notes_lbl = label("", "Small", wrap=True)
        rl.addWidget(self.notes_lbl)
        split.addWidget(right)
        split.setSizes([780, 440])
        lay.addWidget(split, 1)

        # ---- rodapé
        foot = QHBoxLayout()
        foot.addWidget(label("Colunas novas que aparecerem no futuro:", "Small"))
        self.new_combo = QComboBox()
        for k, v in COLUMNS_NEW.items():
            self.new_combo.addItem(v, k)
        self.new_combo.setCurrentIndex(max(self.new_combo.findData(new_policy), 0))
        self.new_combo.currentIndexChanged.connect(lambda _: self._timer.start())
        foot.addWidget(self.new_combo)
        foot.addStretch()
        cancel = button("Cancelar")
        cancel.clicked.connect(self.reject)
        ok = button("Aplicar", "check", "Primary")
        ok.clicked.connect(self._accept)
        foot.addWidget(cancel)
        foot.addWidget(ok)
        lay.addLayout(foot)

        self._rebuild()
        self._refresh_preview()

    # ------------------------------------------------------------------ dados
    def _merge(self, rules: list[ColumnRule], new_policy: str) -> list[dict]:
        """Junta a escolha salva com as colunas do último teste (marca 'nova' e 'não veio')."""
        have_test = bool(self.all_columns)
        test_norm = {db_column_name(c): c for c in self.all_columns}
        entries: list[dict] = []
        matched: set[str] = set()
        for r in rules:
            src = r.source if r.source in self.all_columns else test_norm.get(db_column_name(r.source))
            if src:
                matched.add(src)
            entries.append({"source": src or r.source, "name": r.final_name, "keep": r.keep,
                            "type": r.type if r.type in COLUMN_TYPES else "auto",
                            "status": "" if src or not have_test else "missing"})
        for c in self.all_columns:
            if c in matched:
                continue
            keep = True if not rules else new_policy == "include"
            entries.append({"source": c, "name": c, "keep": keep, "type": "auto",
                            "status": "new" if rules else ""})
        for e in entries:
            s = self._series(e["source"])
            e["empty"] = s is None or all(_blank(v) for v in s.tolist())
            e["detected"] = _detected_type(s)
            if s is None:
                e["sample"] = "(vazia no teste)" if e["source"] in self.all_columns else ""
            else:
                vals = [_fmt(v) for v in s.tolist() if not _blank(v)][:3]
                e["sample"] = ", ".join(vals)[:60] if vals else "(vazia no teste)"
        return entries

    def _series(self, col: str) -> pd.Series | None:
        if self.sample is None or col not in self.sample.columns:
            return None
        return self.sample[col]

    def _rules(self) -> list[ColumnRule]:
        return [ColumnRule(source=e["source"],
                           name="" if e["name"].strip() in ("", e["source"]) else e["name"].strip(),
                           keep=e["keep"], type=e["type"]) for e in self.entries]

    # ------------------------------------------------------------------ tabela
    def _rebuild(self, select: int | None = None) -> None:
        self._building = True
        self.tbl.setRowCount(len(self.entries))
        for i, e in enumerate(self.entries):
            src = QTableWidgetItem(e["source"])
            src.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
            src.setCheckState(Qt.CheckState.Checked if e["keep"] else Qt.CheckState.Unchecked)
            tip = "Marcada: vai para o destino" if e["keep"] else "Desmarcada: não será salva"
            if e["status"] == "new":
                src.setText(f"{e['source']}  · nova")
                src.setForeground(QColor(T.INFO))
                tip += "\nColuna nova: apareceu no último teste e ainda não estava na sua escolha."
            elif e["status"] == "missing":
                src.setText(f"{e['source']}  · não veio")
                src.setForeground(QColor(T.WARNING))
                tip += "\nNão veio no último teste: se continuar marcada, fica vazia."
            src.setToolTip(tip)
            self.tbl.setItem(i, C_SRC, src)
            name = QTableWidgetItem(e["name"])
            name.setToolTip("Duplo clique para renomear")
            self.tbl.setItem(i, C_NAME, name)
            combo = QComboBox()
            for k, v in COLUMN_TYPES.items():
                text = f"{v} ({e['detected']})" if k == "auto" and e.get("detected") else v
                combo.addItem(text, k)
            combo.setCurrentIndex(max(combo.findData(e["type"]), 0))
            combo.setAccessibleName(f"Tipo da coluna {e['source']}")
            combo.currentIndexChanged.connect(lambda _, c=combo: self._on_type(c))
            self.tbl.setCellWidget(i, C_TYPE, combo)
            for col in (C_DB, C_SAMPLE):
                it = QTableWidgetItem("")
                it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.tbl.setItem(i, col, it)
            self.tbl.item(i, C_SAMPLE).setText(e["sample"])
            self.tbl.item(i, C_SAMPLE).setToolTip(e["sample"])
            self._paint_row(i)
        self._building = False
        self._apply_filter(self.search.text())
        if select is not None and 0 <= select < len(self.entries):
            self.tbl.setCurrentCell(select, C_SRC)
        self._update_count()

    def _paint_row(self, i: int) -> None:
        e = self.entries[i]
        dim = QColor(T.MUTED)
        db = db_column_name(e["name"] or e["source"])
        self.tbl.item(i, C_DB).setText(db)
        self.tbl.item(i, C_DB).setToolTip(f"Nome da coluna na tabela do banco: {db}")
        for col in (C_NAME, C_DB, C_SAMPLE):
            it = self.tbl.item(i, col)
            it.setForeground(QColor(T.TEXT) if e["keep"] and col == C_NAME else dim)
        combo = self.tbl.cellWidget(i, C_TYPE)
        if combo is not None:
            combo.setEnabled(e["keep"])

    def _row_of(self, combo: QWidget) -> int:
        for i in range(self.tbl.rowCount()):
            if self.tbl.cellWidget(i, C_TYPE) is combo:
                return i
        return -1

    def _on_type(self, combo: QComboBox) -> None:
        i = self._row_of(combo)
        if i >= 0:
            self.entries[i]["type"] = combo.currentData()
            self._timer.start()

    def _on_item_changed(self, it: QTableWidgetItem) -> None:
        if self._building:
            return
        i, e = it.row(), self.entries[it.row()]
        if it.column() == C_SRC:
            e["keep"] = it.checkState() == Qt.CheckState.Checked
        elif it.column() == C_NAME:
            e["name"] = it.text().strip() or e["source"]
            if not it.text().strip():
                self._building = True
                it.setText(e["source"])
                self._building = False
        else:
            return
        self._building = True
        self._paint_row(i)
        self._building = False
        self._update_count()
        self._timer.start()

    def _apply_filter(self, text: str) -> None:
        q = _norm(text)
        for i, e in enumerate(self.entries):
            hay = _norm(e["source"]) + " | " + _norm(e["name"])
            self.tbl.setRowHidden(i, bool(q) and q not in hay)

    def _set_all(self, on: bool) -> None:
        for i, e in enumerate(self.entries):
            if not self.tbl.isRowHidden(i):
                e["keep"] = on
        self._rebuild(self.tbl.currentRow())
        self._timer.start()

    def _uncheck_empty(self) -> None:
        n = 0
        for e in self.entries:
            if e["keep"] and e["empty"]:
                e["keep"] = False
                n += 1
        self._rebuild(self.tbl.currentRow())
        self._timer.start()
        self.notes_lbl.setText(f"{n} coluna(s) vazia(s) desmarcada(s)." if n else "Nenhuma coluna vazia marcada.")

    def _move(self, delta: int) -> None:
        i = self.tbl.currentRow()
        j = i + delta
        if i < 0 or not 0 <= j < len(self.entries):
            return
        self.entries[i], self.entries[j] = self.entries[j], self.entries[i]
        self._rebuild(j)
        self._timer.start()

    def _update_count(self) -> None:
        kept = sum(1 for e in self.entries if e["keep"])
        new = sum(1 for e in self.entries if e["status"] == "new")
        txt = f"<b>{kept}</b> de {len(self.entries)} colunas marcadas"
        if new:
            txt += f" · <span style='color:{T.INFO}'>{new} nova(s)</span>"
        self.count_lbl.setText(txt)

    # ------------------------------------------------------------------ prévia
    def _refresh_preview(self) -> None:
        if self.sample is None:
            self.model.set_df(pd.DataFrame({e["name"]: [] for e in self.entries if e["keep"]}))
            self.preview_lbl.setText("Prévia: sem dados de teste. Clique em <b>Testar</b> no editor para "
                                     "ver os dados aqui.")
            return
        df, notes = apply_columns(self.sample, self._rules(), self.new_combo.currentData(),
                                  self.decimal_sep, self.all_columns)
        self.model.set_df(df)
        self.preview_lbl.setText(f"<b>Prévia do resultado</b> · {len(df.columns)} colunas · primeiras "
                                 f"{len(df)} linhas do teste. Clique num cabeçalho para achar a coluna na lista.")
        warn = [m for lv, m in notes if lv == "warn" and "Nenhuma coluna" in m]
        if not self.notes_lbl.text() or warn:
            self.notes_lbl.setText(warn[0] if warn else "")

    def _kept_order(self) -> list[int]:
        return [i for i, e in enumerate(self.entries) if e["keep"]]

    def _focus_preview(self, row: int) -> None:
        kept = self._kept_order()
        if row in kept and self.model.columnCount():
            col = kept.index(row)
            if col < self.model.columnCount():
                self.view.scrollTo(self.model.index(0, col))
                self.view.selectColumn(col)

    def _select_from_preview(self, section: int) -> None:
        kept = self._kept_order()
        if section < len(kept):
            row = kept[section]
            if self.tbl.isRowHidden(row):
                self.search.clear()
            self.tbl.setCurrentCell(row, C_NAME)
            self.tbl.scrollToItem(self.tbl.item(row, C_NAME))

    # ------------------------------------------------------------------ confirmar
    def _accept(self) -> None:
        kept = [e for e in self.entries if e["keep"]]
        if not kept:
            QMessageBox.warning(self, "Escolher colunas", "Marque pelo menos uma coluna para salvar.")
            return
        names = [e["name"] or e["source"] for e in kept]
        reserved = [n for n in names if db_column_name(n) in RESERVED_COLUMNS]
        if reserved:
            QMessageBox.warning(self, "Escolher colunas",
                                f"O nome '{reserved[0]}' é usado pelo próprio robô (coletado_em, criado_em, "
                                "atualizado_em). Escolha outro nome para essa coluna.")
            return
        dups = duplicate_db_names(names)
        if dups:
            lines = "\n".join(f"• {', '.join(v)}  →  {k}" for k, v in list(dups.items())[:6])
            QMessageBox.warning(self, "Escolher colunas",
                                "Estas colunas ficariam com o mesmo nome no banco:\n\n"
                                f"{lines}\n\nRenomeie uma delas ou desmarque a que não precisa.")
            return
        self.result_rules = self._rules()
        self.result_policy = self.new_combo.currentData()
        self.accept()

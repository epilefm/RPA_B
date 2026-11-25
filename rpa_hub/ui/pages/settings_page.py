"""Configurações gerais + checklist do SAP GUI."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLineEdit,
                               QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from ... import APP_VERSION
from ...paths import data_dir, default_export_dir
from ...sap import gui as sap
from ..bg import AppContext
from ..components import Card, button, info_box, label, page_header


class SettingsPage(QWidget):
    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(14)
        head, actions = page_header("Configurações", f"RPA Hub {APP_VERSION}")
        save = button("Salvar", "check", "Primary")
        save.clicked.connect(self._save)
        actions.addWidget(save)
        lay.addLayout(head)

        s = ctx.store.settings
        card = Card()
        card.lay.addWidget(label("Geral", "H3"))
        f = QFormLayout()
        f.setSpacing(12)
        f.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        row = QHBoxLayout()
        self.folder = QLineEdit(s.default_excel_folder)
        self.folder.setPlaceholderText(str(default_export_dir()))
        b = button("", "folder", "", "Escolher")
        b.clicked.connect(lambda: self._pick(self.folder, folder=True))
        row.addWidget(self.folder, 1)
        row.addWidget(b)
        f.addRow("Pasta padrão do Excel", row)
        self.parallel = QSpinBox()
        self.parallel.setRange(1, 10)
        self.parallel.setValue(s.max_parallel)
        f.addRow("Robôs em paralelo (total)", self.parallel)
        self.sched = QCheckBox("Executar agendamentos automaticamente")
        self.sched.setChecked(s.scheduler_enabled)
        f.addRow("", self.sched)
        self.tray = QCheckBox("Ao fechar a janela, continuar rodando na bandeja (perto do relógio)")
        self.tray.setChecked(s.close_to_tray)
        f.addRow("", self.tray)
        row2 = QHBoxLayout()
        self.saplogon = QLineEdit(s.saplogon_path)
        self.saplogon.setPlaceholderText(sap.find_saplogon() or "caminho do saplogon.exe")
        b2 = button("", "folder", "", "Escolher")
        b2.clicked.connect(lambda: self._pick(self.saplogon, folder=False))
        row2.addWidget(self.saplogon, 1)
        row2.addWidget(b2)
        f.addRow("SAP Logon (saplogon.exe)", row2)
        self.scale = QComboBox()
        for pct in (100, 110, 125, 150, 175):
            self.scale.addItem(f"{pct}%", pct)
        self.scale.setCurrentIndex(max(self.scale.findData(int(getattr(s, "ui_scale", 100) or 100)), 0))
        self.scale.setAccessibleName("Tamanho da interface")
        f.addRow("Tamanho da interface", self.scale)
        f.addRow("", label("Aumenta textos e botões (monitores grandes, leitura confortável). "
                           "Vale ao reabrir o RPA Hub.", "Small", wrap=True))
        card.lay.addLayout(f)
        lay.addWidget(card)

        chk = Card()
        chk.lay.addWidget(label("Checklist do SAP GUI (uma vez por computador)", "H3"))
        chk.lay.addWidget(info_box(
            "<b>1.</b> SAP GUI → Opções → Acessibilidade e Scripts → Scripts: marque "
            "<b>Ativar scripts</b> e <b>desmarque</b> as duas opções de “Notificar quando um script…”.<br>"
            "<b>2.</b> O servidor precisa permitir scripting (parâmetro <i>sapgui/user_scripting = TRUE</i>, "
            "a TI/Basis ativa pela RZ11).<br>"
            "<b>3.</b> SAP GUI → Opções → Segurança → Configurações de segurança: deixe o módulo em "
            "<b>Personalizado</b> e permita acesso à pasta do RPA Hub (ou ‘Permitir’), para a exportação "
            f"não abrir pop-up.<br><b>Pasta de trabalho:</b> {data_dir()}"))
        r = QHBoxLayout()
        open_data = button("Abrir pasta de dados", "folder")
        open_data.clicked.connect(lambda: os.startfile(data_dir()))  # type: ignore[attr-defined]
        r.addWidget(open_data)
        r.addStretch()
        chk.lay.addLayout(r)
        lay.addWidget(chk)
        lay.addStretch()

    def _pick(self, edit: QLineEdit, folder: bool) -> None:
        if folder:
            d = QFileDialog.getExistingDirectory(self, "Pasta", edit.text() or str(Path.home()))
        else:
            d, _ = QFileDialog.getOpenFileName(self, "saplogon.exe", r"C:\Program Files (x86)\SAP",
                                               "saplogon.exe (saplogon.exe);;Executável (*.exe)")
        if d:
            edit.setText(d)

    def _save(self) -> None:
        s = self.ctx.store.settings
        s.default_excel_folder = self.folder.text().strip()
        s.max_parallel = self.parallel.value()
        s.scheduler_enabled = self.sched.isChecked()
        s.close_to_tray = self.tray.isChecked()
        s.close_asked = True   # escolha explícita: não pergunta mais ao fechar
        s.saplogon_path = self.saplogon.text().strip()
        old_scale = int(getattr(s, "ui_scale", 100) or 100)
        s.ui_scale = int(self.scale.currentData() or 100)
        self.ctx.store.save()
        if s.ui_scale != old_scale:
            self.ctx.toast("Tamanho da interface salvo — feche (Sair) e abra o RPA Hub para aplicar.", "info")
        self.ctx.runner.apply_settings()
        self.ctx.toast("Configurações salvas.", "success")

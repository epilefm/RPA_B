"""Configurações gerais, agente (segundo plano), monitoramento para a intranet e checklist do SAP GUI."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout, QLineEdit,
                               QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from ... import APP_VERSION, agent, history
from ... import monitor as mon
from ...paths import data_dir, default_export_dir
from ...sap import gui as sap
from ..bg import AppContext, run_bg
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

        # ---------------------------------------------------------------- agente
        ag = Card()
        ag.lay.addWidget(label("Agente — rodar sempre em segundo plano", "H3"))
        ag.lay.addWidget(label(
            "O X da janela só esconde o RPA Hub: ele continua na bandeja (perto do relógio) rodando os "
            "agendamentos. Para encerrar de verdade: botão direito no ícone da bandeja → Sair.",
            "Small", wrap=True))
        self.autostart = QCheckBox("Iniciar junto com o Windows (abre maximizado ao entrar no Windows)")
        self.autostart.setChecked(s.autostart)
        ag.lay.addWidget(self.autostart)
        self.auto_restart = QCheckBox(f"Vigia: reabrir sozinho se o RPA Hub fechar sem ser pelo Sair "
                                      f"(confere a cada {agent.WATCH_EVERY_MIN} min — para servidor 24 h)")
        self.auto_restart.setChecked(s.auto_restart)
        self.auto_restart.setEnabled(s.autostart)
        self.autostart.toggled.connect(self.auto_restart.setEnabled)
        ag.lay.addWidget(self.auto_restart)
        self.autostart_status = label("verificando…", "Small", wrap=True)
        ag.lay.addWidget(self.autostart_status)
        ag.lay.addWidget(label(
            "O SAP GUI precisa de um usuário logado no Windows, então o agente roda na sessão do usuário "
            "(não como serviço). No servidor, deixe o usuário logado (tela bloqueada geralmente funciona — "
            "teste uma vez). Enquanto houver robô rodando, o Windows não entra em suspensão.",
            "Small", wrap=True))
        lay.addWidget(ag)
        run_bg(agent.autostart_status,
               lambda res, err: self.autostart_status.setText(
                   "Situação: " + (agent.describe_status(res) if res else f"não consegui verificar ({err})")))

        # ---------------------------------------------------------------- monitoramento
        mo = Card()
        mo.lay.addWidget(label("Identificação e monitoramento (intranet)", "H3"))
        mo.lay.addWidget(label(
            "Cada RPA Hub (PC ou servidor) é um <b>agente</b> com ID próprio, e cada robô tem um <b>código</b> "
            "(SAP-001, MES-002…). O status de tudo — robôs ativos, executando, falhando, cada etapa de cada "
            "execução e o que foi gravado no banco — é publicado a cada 30 s para a intranet acompanhar. "
            "Formato em docs/MONITORAMENTO.md.", "Small", wrap=True))
        fm = QFormLayout()
        fm.setSpacing(12)
        fm.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.agent_name = QLineEdit(s.agent_name)
        self.agent_name.setMaxLength(60)
        self.agent_name.setPlaceholderText("ex.: SERVIDOR-RPA, PC-PCP-01")
        fm.addRow("Nome deste agente", self.agent_name)
        fm.addRow("ID do agente", label(s.agent_id, "Small"))
        self.mon_json = QCheckBox("Gerar arquivo JSON de status")
        self.mon_json.setChecked(s.monitor_json)
        fm.addRow("", self.mon_json)
        rowj = QHBoxLayout()
        self.mon_dir = QLineEdit(s.monitor_json_dir)
        self.mon_dir.setPlaceholderText(str(data_dir() / "monitor") + "   (pode ser pasta de rede)")
        bj = button("", "folder", "", "Escolher pasta")
        bj.clicked.connect(lambda: self._pick(self.mon_dir, folder=True))
        oj = button("Abrir", "folder", "Ghost", "Abrir a pasta do JSON")
        oj.clicked.connect(self._open_json_dir)
        rowj.addWidget(self.mon_dir, 1)
        rowj.addWidget(bj)
        rowj.addWidget(oj)
        fm.addRow("Pasta do JSON", rowj)
        self.mon_mysql = QCheckBox("Enviar para o MySQL (tabelas rpa_agentes, rpa_robos, rpa_execucoes)")
        self.mon_mysql.setChecked(s.monitor_mysql)
        fm.addRow("", self.mon_mysql)
        rowm = QHBoxLayout()
        self.mon_profile = QComboBox()
        self.mon_profile.addItem("— escolha o banco da intranet —", "")
        for p in ctx.store.mysql_profiles:
            self.mon_profile.addItem(f"{p.name}  ({p.host}/{p.database})", p.id)
        self.mon_profile.setCurrentIndex(max(self.mon_profile.findData(s.monitor_mysql_profile), 0))
        bt = button("Criar / testar tabelas", "check")
        bt.clicked.connect(self._test_monitor_db)
        rowm.addWidget(self.mon_profile, 1)
        rowm.addWidget(bt)
        fm.addRow("Banco", rowm)
        mo.lay.addLayout(fm)
        self.mon_status = label("", "Small", wrap=True)
        mo.lay.addWidget(self.mon_status)
        mon_pub = ctx.window.monitor if ctx.window is not None else None
        if mon_pub is not None:
            mon_pub.status_changed.connect(self._on_monitor_status)
            self._on_monitor_status(*mon_pub.last)
        lay.addWidget(mo)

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

    def showEvent(self, e) -> None:  # noqa: N802
        """Perfis MySQL cadastrados depois em Conexões aparecem na lista."""
        super().showEvent(e)
        cur = self.mon_profile.currentData() or self.ctx.store.settings.monitor_mysql_profile
        self.mon_profile.blockSignals(True)
        self.mon_profile.clear()
        self.mon_profile.addItem("— escolha o banco da intranet —", "")
        for p in self.ctx.store.mysql_profiles:
            self.mon_profile.addItem(f"{p.name}  ({p.host}/{p.database})", p.id)
        self.mon_profile.setCurrentIndex(max(self.mon_profile.findData(cur), 0))
        self.mon_profile.blockSignals(False)

    def _open_json_dir(self) -> None:
        try:
            os.startfile(mon.json_dir(self.ctx.store.settings))  # type: ignore[attr-defined]
        except OSError as exc:
            self.ctx.toast(f"Não consegui abrir a pasta: {exc}", "error")

    def _on_monitor_status(self, text: str, ok: bool) -> None:
        s = self.ctx.store.settings
        if not (s.monitor_json or s.monitor_mysql):
            self.mon_status.setText("Monitoramento desligado.")
            return
        self.mon_status.setText(("Último envio: " if ok else "⚠ Último envio com problema: ") + text)

    def _test_monitor_db(self) -> None:
        pid = self.mon_profile.currentData()
        if not pid:
            self.ctx.toast("Escolha o perfil MySQL (cadastre em Conexões → MySQL).", "info")
            return
        self.mon_status.setText("Conectando ao banco…")

        def done(res, err):
            self.mon_status.setText(res or f"⚠ {err}")
            self.ctx.toast(res or f"Falhou: {err[:160]}", "success" if res else "error")
        run_bg(lambda: mon.test_mysql(self.ctx.store, pid), done)

    def _save(self) -> None:
        s = self.ctx.store.settings
        s.default_excel_folder = self.folder.text().strip()
        s.max_parallel = self.parallel.value()
        s.scheduler_enabled = self.sched.isChecked()
        s.close_to_tray = True
        s.close_asked = True
        s.saplogon_path = self.saplogon.text().strip()
        # monitoramento
        new_name = self.agent_name.text().strip() or s.agent_name
        old_profile, old_mysql = s.monitor_mysql_profile, s.monitor_mysql
        s.agent_name = new_name
        s.monitor_json = self.mon_json.isChecked()
        s.monitor_json_dir = self.mon_dir.text().strip()
        s.monitor_mysql = self.mon_mysql.isChecked()
        s.monitor_mysql_profile = self.mon_profile.currentData() or ""
        if s.monitor_mysql and not s.monitor_mysql_profile:
            self.ctx.toast("Para enviar ao MySQL, escolha o banco da intranet.", "error")
            s.monitor_mysql = False
            self.mon_mysql.setChecked(False)
        if s.monitor_mysql and (s.monitor_mysql_profile != old_profile or not old_mysql):
            history.reset_published()   # banco novo: manda o histórico que já existe
            if self.ctx.window is not None:
                self.ctx.window.monitor.reset_tables_check()
        # agente
        want_auto, want_watch = self.autostart.isChecked(), self.auto_restart.isChecked()
        changed_agent = (want_auto, want_watch) != (s.autostart, s.auto_restart)
        s.autostart, s.auto_restart = want_auto, want_watch
        if changed_agent:
            self.autostart_status.setText("Aplicando no Windows…")

            def applied(res, err):
                self.autostart_status.setText("Situação: " + (res or f"⚠ {err}"))
                if err:
                    self.ctx.toast(f"Iniciar com o Windows: {err[:160]}", "error")
            run_bg(lambda: agent.set_autostart(want_auto, want_watch), applied)
        if self.ctx.window is not None:
            self.ctx.window.monitor.publish()
        old_scale = int(getattr(s, "ui_scale", 100) or 100)
        s.ui_scale = int(self.scale.currentData() or 100)
        self.ctx.store.save()
        if s.ui_scale != old_scale:
            self.ctx.toast("Tamanho da interface salvo — feche (Sair) e abra o RPA Hub para aplicar.", "info")
        self.ctx.runner.apply_settings()
        self.ctx.toast("Configurações salvas.", "success")

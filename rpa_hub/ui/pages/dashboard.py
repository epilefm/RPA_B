"""Painel principal: KPIs, cards dos robôs e atividade em tempo real."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QTextCharFormat, QColor, QTextCursor
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QSplitter, QVBoxLayout, QWidget)

from ... import history
from ...paths import default_export_dir
from ..bg import AppContext
from ..components import (DataPreviewDialog, EmptyState, KpiCard, ResponsiveGrid, RobotCard,
                          SearchBox, button, info_box, label, page_header)
from ..theme import LOG_COLORS, T


class DashboardPage(QWidget):
    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.cards: dict[str, RobotCard] = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 18)
        root.setSpacing(16)

        head, actions = page_header("Central de Robôs",
                                    "Coletas automáticas — sem baixar, copiar, colar e tratar planilhas.")
        seg = QHBoxLayout()
        seg.setSpacing(0)
        self.sys_group = QButtonGroup(self)
        self.sys_filter = ""
        for i, (key, name) in enumerate((("", "Todos"), ("SAP", "SAP"), ("MES", "MES"))):
            b = QPushButton(name)
            b.setObjectName("Segment")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            if i == 0:
                b.setStyleSheet("border-top-left-radius:8px; border-bottom-left-radius:8px;")
            elif i == 2:
                b.setStyleSheet("border-top-right-radius:8px; border-bottom-right-radius:8px; border-left:none;")
            else:
                b.setStyleSheet("border-left:none;")
            b.clicked.connect(lambda _=False, k=key: self._set_sys_filter(k))
            self.sys_group.addButton(b)
            seg.addWidget(b)
        actions.addLayout(seg)
        self.search = SearchBox("Buscar robô…")
        self.search.setFixedWidth(220)
        self.search.textChanged.connect(self._filter)
        actions.addWidget(self.search)
        self.btn_run_all = button("Executar todos", "zap")
        self.btn_run_all.clicked.connect(self._run_all)
        actions.addWidget(self.btn_run_all)
        new = button("Novo robô", "plus", "Primary")
        new.clicked.connect(self.new_robot)
        actions.addWidget(new)
        root.addLayout(head)

        kpis = QHBoxLayout()
        kpis.setSpacing(14)
        self.k_robots = KpiCard("Robôs ativos", "bot", T.ACCENT)
        self.k_runs = KpiCard("Execuções hoje", "zap", T.INFO)
        self.k_rows = KpiCard("Linhas coletadas hoje", "table", T.SUCCESS)
        self.k_saved = KpiCard("Tempo economizado hoje", "timer", T.VIOLET)
        for k in (self.k_robots, self.k_runs, self.k_rows, self.k_saved):
            kpis.addWidget(k)
        root.addLayout(kpis)

        self.banner = info_box(
            "<b>Comece cadastrando sua conexão SAP</b> — usuário, mandante e senha ficam salvos "
            "no cofre do Windows e o robô faz o login sozinho.", "Banner", "alert")
        go = button("Configurar conexão", "plug")
        go.clicked.connect(lambda: ctx.window.go("connections"))
        self.banner.layout().addWidget(go)
        root.addWidget(self.banner)

        split = QSplitter(Qt.Orientation.Vertical)
        split.setHandleWidth(10)
        split.setStyleSheet("QSplitter::handle { background: transparent; }")
        # ---- cards
        self.cards_scroll = QScrollArea()
        self.cards_scroll.setWidgetResizable(True)
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(0, 0, 6, 0)
        self.grid = ResponsiveGrid(330)
        hl.addWidget(self.grid)
        self.empty = EmptyState(
            "bot", "Nenhum robô ainda",
            "Crie seu primeiro robô: escolha a transação e a variante do SAP (ou importe uma "
            "gravação) e defina se os dados vão para Excel, MySQL ou ambos.",
            self._new_button())
        hl.addWidget(self.empty)
        hl.addStretch()
        self.cards_scroll.setWidget(holder)
        split.addWidget(self.cards_scroll)
        # ---- log
        log_card = QFrame()
        log_card.setObjectName("Card")
        ll = QVBoxLayout(log_card)
        ll.setContentsMargins(14, 10, 14, 10)
        lh = QHBoxLayout()
        lh.addWidget(label("Atividade em tempo real", "H3"))
        self.running_lbl = label("", "Small")
        lh.addWidget(self.running_lbl)
        lh.addStretch()
        clear = button("Limpar", "", "Ghost")
        clear.clicked.connect(lambda: self.log_view.clear())
        lh.addWidget(clear)
        ll.addLayout(lh)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(3000)
        self.log_view.setObjectName("Mono")
        self.log_view.setStyleSheet(f"font-family: {T.MONO}; font-size: 9pt; background:{T.BG};"
                                    "border:none;")
        ll.addWidget(self.log_view)
        split.addWidget(log_card)
        split.setSizes([620, 190])
        split.setCollapsible(0, False)
        root.addWidget(split, 1)

        r = ctx.runner
        r.phase.connect(self._on_phase)
        r.log.connect(self._on_log)
        r.finished.connect(self._on_finished)
        r.busy_changed.connect(self._update_running_label)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_status)
        self.timer.start(30_000)
        self.reload()

    def _new_button(self):
        b = button("Criar primeiro robô", "plus", "Primary")
        b.clicked.connect(self.new_robot)
        return b

    # ------------------------------------------------------------------ dados
    def reload(self) -> None:
        robots = self.ctx.store.robots
        existing = set(self.cards)
        wanted = [r.id for r in robots]
        for rid in existing - set(wanted):
            self.cards.pop(rid).deleteLater()
        for r in robots:
            card = self.cards.get(r.id)
            if card is None:
                card = RobotCard(r)
                card.run_clicked.connect(self.run_robot)
                card.stop_clicked.connect(self.ctx.runner.stop)
                card.edit_clicked.connect(self.edit_robot)
                card.action.connect(self._card_action)
                self.cards[r.id] = card
                phase = self.ctx.runner.phase_of(r.id)
                if phase:
                    card.set_phase(phase)
            else:
                card.update_robot(r)
        self.grid.set_widgets([self.cards[rid] for rid in wanted])
        self.empty.setVisible(not robots)
        self.btn_run_all.setEnabled(bool(robots))
        self.banner.setVisible(not self.ctx.store.sap_profiles and not self.ctx.store.mes_profiles)
        self._filter(self.search.text())
        self.refresh_status()

    def refresh_status(self) -> None:
        last = history.last_runs_by_robot()
        for r in self.ctx.store.robots:
            card = self.cards.get(r.id)
            if card is None:
                continue
            nxt = self.ctx.scheduler.next_for(r) if r.schedule.mode != "manual" else None
            nt = ""
            if nxt:
                nt = f"Próxima: {nxt:%d/%m %H:%M}" if nxt.date() != datetime.now().date() \
                    else f"Próxima: hoje às {nxt:%H:%M}"
            card.set_last(last.get(r.id), nt)
        st = history.stats_today()
        active = len([r for r in self.ctx.store.robots if r.enabled])
        self.k_robots.set(str(active), f"{len(self.ctx.store.robots)} cadastrados")
        self.k_runs.set(str(st["runs"]), f"{st['errors']} com erro" if st["errors"] else "nenhum erro")
        self.k_rows.set(f"{st['rows']:,}".replace(",", "."), "linhas gravadas automaticamente")
        h, m = divmod(int(st["saved"]), 60)
        self.k_saved.set(f"{h}h {m:02d}min" if h else f"{m} min", "estimado vs. processo manual")

    def _set_sys_filter(self, system: str) -> None:
        self.sys_filter = system
        self._filter(self.search.text())

    def _filter(self, text: str) -> None:
        t = text.strip().lower()
        for r in self.ctx.store.robots:
            card = self.cards.get(r.id)
            if card:
                match_text = not t or t in r.name.lower() or t in r.description.lower()                     or t in (r.code or "").lower()
                match_sys = not self.sys_filter or (r.system or "SAP") == self.sys_filter
                card.setVisible(match_text and match_sys)

    # ------------------------------------------------------------------ ações
    def new_robot(self) -> None:
        from ..editor import NewRobotDialog, RobotEditor
        if not self.ctx.store.sap_profiles and not self.ctx.store.mes_profiles:
            self.ctx.toast("Cadastre uma conexão SAP ou MES antes (Conexões).", "warn")
        dlg = NewRobotDialog(self.ctx, self, system=self.sys_filter or "SAP")
        if dlg.exec() and dlg.result_robot is not None:
            ed = RobotEditor(self.ctx, dlg.result_robot, is_new=True, parent=self,
                             start_tab=dlg.start_tab, notes=dlg.notes)
            if ed.exec():
                self.reload()

    def edit_robot(self, rid: str) -> None:
        from ..editor import RobotEditor
        robot = self.ctx.store.robot(rid)
        if robot and RobotEditor(self.ctx, robot, parent=self).exec():
            self.reload()

    def run_robot(self, rid: str, test: bool = False) -> None:
        robot = self.ctx.store.robot(rid)
        if robot is None:
            return
        if not robot.profile_id:
            self.ctx.toast(f"'{robot.name}' não tem conexão {robot.system} definida.", "warn")
            return
        self.ctx.runner.run(robot, "manual", test)

    def _run_all(self) -> None:
        n = 0
        for r in self.ctx.store.robots:
            if r.enabled and r.profile_id and self.ctx.runner.run(r, "manual"):
                n += 1
        self.ctx.toast(f"{n} robôs enviados para execução.", "info")

    def _card_action(self, rid: str, act: str) -> None:
        robot = self.ctx.store.robot(rid)
        if robot is None:
            return
        if act == "data":
            df = self.ctx.runner.last_data.get(rid)
            if df is None:
                self.ctx.toast("Execute o robô para ver os dados (a prévia fica em memória).", "info")
                return
            DataPreviewDialog(robot.name, df, self).exec()
        elif act == "test":
            self.run_robot(rid, test=True)
        elif act == "folder":
            folder = robot.output.excel_folder or self.ctx.store.settings.default_excel_folder \
                or str(default_export_dir())
            Path(folder).mkdir(parents=True, exist_ok=True)
            os.startfile(folder)  # type: ignore[attr-defined]
        elif act == "history":
            self.ctx.window.go("history", robot_id=rid)
        elif act == "duplicate":
            c = robot.clone()
            # cada robô na sua tabela: a cópia nunca grava por cima dos dados do original
            if c.output.mysql_table:
                c.output.mysql_table = self.ctx.store.unique_table(c.output.mysql_table, c.id)
            if c.output.excel_overwrite and "{robo}" not in c.output.excel_filename:
                c.output.excel_filename += "_copia"
            self.ctx.store.upsert_robot(c)
            self.reload()
            self.ctx.toast(f"Cópia criada: '{c.name}'"
                           + (f" — grava na tabela {c.output.mysql_table}" if c.output.mysql_enabled else ""),
                           "success")
        elif act == "toggle":
            robot.enabled = not robot.enabled
            self.ctx.store.upsert_robot(robot)
            self.ctx.toast(f"'{robot.name}' {'ativado' if robot.enabled else 'pausado'}.", "info")
            self.reload()
        elif act == "delete":
            if QMessageBox.question(self, "Excluir robô",
                                    f"Excluir o robô '{robot.name}'? O histórico é mantido.") \
                    == QMessageBox.StandardButton.Yes:
                self.ctx.store.delete_robot(rid)
                self.reload()

    # ------------------------------------------------------------------ sinais do motor
    def _on_phase(self, rid: str, phase: str, text: str) -> None:
        card = self.cards.get(rid)
        if card:
            card.set_phase(phase, text)

    def _on_log(self, rid: str, level: str, msg: str) -> None:
        if level == "debug":
            return   # detalhes técnicos (traceback) ficam só no arquivo de log
        card = self.cards.get(rid)
        if card:
            card.set_live(msg)
        robot = self.ctx.store.robot(rid)
        name = robot.name if robot else self.ctx.runner.name_of(rid)
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(LOG_COLORS.get(level, T.TEXT_2)))
        cur = self.log_view.textCursor()
        cur.movePosition(QTextCursor.MoveOperation.End)
        prefix = QTextCharFormat()
        prefix.setForeground(QColor(T.MUTED))
        cur.insertText(f"{datetime.now():%H:%M:%S}  {name[:22]:<22}  ", prefix)
        cur.insertText(msg.replace("\n", " ⏎ ")[:600] + "\n", fmt)
        self.log_view.setTextCursor(cur)
        self.log_view.ensureCursorVisible()

    def _on_finished(self, rid: str, result: dict) -> None:
        card = self.cards.get(rid)
        if card:
            card.set_running(False)
        robot = self.ctx.store.robot(rid)
        name = robot.name if robot else "Robô"
        st = result.get("status")
        if st == "success":
            self.ctx.toast(f"{name}: {result.get('rows', 0)} linhas em {result.get('duration')} s", "success")
        elif st == "error":
            extra = " — atualize a senha em Conexões." if result.get("password_expired") else ""
            where = f" [parou em: {result['failed_step'][:60]}]" if result.get("failed_step") else ""
            self.ctx.toast(f"{name}: {result.get('message', '')[:160]}{extra}{where}", "error")
            stop_at = f"Parou em: {result['failed_step']}. " if result.get("failed_step") else ""
            self.ctx.window.notify_tray(f"Falha: {name}", stop_at + result.get("message", "")[:200])
        elif st == "warning":
            self.ctx.toast(f"{name}: nenhum dado retornado. {result.get('message', '')[:120]}", "warn")
        self.refresh_status()

    def _update_running_label(self) -> None:
        running, waiting = self.ctx.runner.counts()
        parts = []
        if running:
            parts.append(f"{running} executando")
        if waiting:
            parts.append(f"{waiting} na fila")
        self.running_lbl.setText("· " + " · ".join(parts) if parts else "")

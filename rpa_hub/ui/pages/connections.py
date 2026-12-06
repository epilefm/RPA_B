"""Conexões: perfis SAP (login automático + troca de senha), MES (em breve) e MySQL."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QFrame, QGridLayout,
                               QHBoxLayout, QLineEdit, QMessageBox, QRadioButton, QScrollArea,
                               QSpinBox, QVBoxLayout, QWidget)

from ... import vault
from ...mes import web as mes_web
from ...models import MesProfile, MySqlProfile, SapProfile
from ...outputs import mysql as mysql_out
from ...sap import gui as sap
from .. import icons
from ..bg import AppContext, run_bg
from ..components import Card, button, info_box, label
from ..theme import T


def password_field(placeholder: str = "") -> QLineEdit:
    e = QLineEdit()
    e.setEchoMode(QLineEdit.EchoMode.Password)
    e.setPlaceholderText(placeholder)
    act = e.addAction(icons.icon("eye", T.MUTED), QLineEdit.ActionPosition.TrailingPosition)
    act.setToolTip("Mostrar/ocultar")
    act.triggered.connect(lambda: e.setEchoMode(
        QLineEdit.EchoMode.Normal if e.echoMode() == QLineEdit.EchoMode.Password
        else QLineEdit.EchoMode.Password))
    return e


def _dialog_frame(dlg: QDialog, title: str, subtitle: str) -> QVBoxLayout:
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(24, 20, 24, 18)
    lay.setSpacing(12)
    lay.addWidget(label(title, "H2"))
    lay.addWidget(label(subtitle, "Muted", wrap=True))
    return lay


def _footer(dlg: QDialog, lay: QVBoxLayout, ok_text: str = "Salvar", extra=None):
    row = QHBoxLayout()
    if extra is not None:
        row.addWidget(extra)
    row.addStretch()
    c = button("Cancelar")
    c.clicked.connect(dlg.reject)
    ok = button(ok_text, "check", "Primary")
    row.addWidget(c)
    row.addWidget(ok)
    lay.addLayout(row)
    return ok


# =========================================================================== diálogos SAP

class SapProfileDialog(QDialog):
    def __init__(self, profile: SapProfile | None, parent=None):
        super().__init__(parent)
        self.is_new = profile is None
        self.profile = profile or SapProfile()
        self.setWindowTitle("Conexão SAP")
        self.resize(560, 640)
        lay = _dialog_frame(self, "Conexão SAP",
                            "O robô faz o login sozinho com estes dados. A senha fica no Gerenciador "
                            "de Credenciais do Windows — nunca em arquivo.")
        card = Card()
        f = QFormLayout()
        f.setSpacing(10)
        f.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.name = QLineEdit(self.profile.name)
        self.conn = QComboBox()
        self.conn.setEditable(True)
        entries = sap.list_logon_entries()
        self.conn.addItems(entries)
        self.conn.setCurrentText(self.profile.connection)
        self.conn.lineEdit().setPlaceholderText("nome exato da entrada no SAP Logon")
        self.client = QLineEdit(self.profile.client)
        self.client.setPlaceholderText("ex.: 300")
        self.client.setMaxLength(3)
        self.user = QLineEdit(self.profile.user)
        self.pw = password_field("•••••••• (deixe vazio para manter a atual)" if not self.is_new else "")
        self.lang = QLineEdit(self.profile.language)
        self.lang.setMaxLength(2)
        f.addRow("Nome do perfil", self.name)
        f.addRow("Entrada SAP Logon", self.conn)
        if not entries:
            f.addRow("", label("Não encontrei o SAP Logon instalado neste usuário — digite o nome.",
                               "Small", wrap=True))
        f.addRow("Mandante", self.client)
        f.addRow("Usuário", self.user)
        f.addRow("Senha", self.pw)
        f.addRow("Idioma", self.lang)
        card.lay.addLayout(f)
        lay.addWidget(card)

        adv = Card()
        adv.lay.addWidget(label("Comportamento", "H3"))
        f2 = QFormLayout()
        f2.setSpacing(10)
        self.date_fmt = QComboBox()
        self.date_fmt.addItems(["DD.MM.YYYY", "DD/MM/YYYY", "MM/DD/YYYY", "YYYY.MM.DD", "YYYY-MM-DD"])
        self.date_fmt.setCurrentText(self.profile.date_format)
        self.dec = QComboBox()
        self.dec.addItem("1.234,56  (vírgula decimal)", ",")
        self.dec.addItem("1,234.56  (ponto decimal)", ".")
        self.dec.setCurrentIndex(0 if self.profile.decimal_sep == "," else 1)
        self.sessions = QSpinBox()
        self.sessions.setRange(1, 5)
        self.sessions.setValue(self.profile.max_sessions)
        f2.addRow("Formato de data", self.date_fmt)
        f2.addRow("Números", self.dec)
        f2.addRow("Robôs simultâneos", self.sessions)
        adv.lay.addLayout(f2)
        adv.lay.addWidget(label("O SAP permite 6 janelas por login. Cada robô usa uma janela própria "
                                "e fecha ao terminar.", "Small", wrap=True))
        self.reuse = QCheckBox("Aproveitar o SAP que já estiver logado (não faz login de novo)")
        self.reuse.setChecked(self.profile.reuse_open)
        self.minimize = QCheckBox("Rodar com as janelas do SAP minimizadas")
        self.minimize.setChecked(self.profile.minimize)
        adv.lay.addWidget(self.reuse)
        adv.lay.addWidget(self.minimize)
        lay.addWidget(adv)
        lay.addStretch()
        _footer(self, lay).clicked.connect(self._save)

    def _save(self) -> None:
        if not self.conn.currentText().strip() or not self.user.text().strip():
            QMessageBox.warning(self, "Conexão SAP", "Informe a entrada do SAP Logon e o usuário.")
            return
        if self.is_new and not self.pw.text():
            QMessageBox.warning(self, "Conexão SAP", "Informe a senha.")
            return
        p = self.profile
        p.name = self.name.text().strip() or self.conn.currentText().strip()
        p.connection = self.conn.currentText().strip()
        p.client = self.client.text().strip()
        p.user = self.user.text().strip().upper()
        p.language = self.lang.text().strip().upper()
        p.date_format = self.date_fmt.currentText()
        p.decimal_sep = self.dec.currentData()
        p.max_sessions = self.sessions.value()
        p.reuse_open = self.reuse.isChecked()
        p.minimize = self.minimize.isChecked()
        if self.pw.text():
            vault.set("sap", p.id, self.pw.text())
            sap.unblock(p.id)
        self.accept()


class PasswordDialog(QDialog):
    def __init__(self, profile: SapProfile, parent=None):
        super().__init__(parent)
        self.profile = profile
        self.setWindowTitle("Trocar senha")
        self.resize(520, 430)
        lay = _dialog_frame(self, f"Senha — {profile.name}", f"Usuário {profile.user} · mandante {profile.client}")
        card = Card()
        self.opt_now = QRadioButton("Já troquei a senha no SAP — atualizar a senha salva aqui")
        self.opt_expire = QRadioButton("Minha senha vai expirar — quando o SAP pedir a troca, o robô "
                                       "aplica esta nova senha sozinho e passa a usá-la")
        self.opt_expire.setStyleSheet("QRadioButton { padding-right: 10px; }")
        self.opt_now.setChecked(True)
        card.lay.addWidget(self.opt_now)
        card.lay.addWidget(self.opt_expire)
        f = QFormLayout()
        f.setSpacing(10)
        self.pw1 = password_field()
        self.pw2 = password_field()
        f.addRow("Nova senha", self.pw1)
        f.addRow("Confirmar", self.pw2)
        card.lay.addLayout(f)
        lay.addWidget(card)
        pending = vault.get("sap-new", profile.id)
        if pending:
            lay.addWidget(info_box("Já existe uma nova senha agendada para quando o SAP pedir a troca."))
        lay.addWidget(info_box("Depois que o SAP recusar uma senha, o RPA Hub <b>para de tentar</b> com "
                               "ela — assim seu usuário não é bloqueado por tentativas repetidas.",
                               "InfoBox", "key"))
        lay.addStretch()
        _footer(self, lay).clicked.connect(self._save)

    def _save(self) -> None:
        if not self.pw1.text() or self.pw1.text() != self.pw2.text():
            QMessageBox.warning(self, "Senha", "As senhas estão vazias ou não conferem.")
            return
        if self.opt_now.isChecked():
            vault.set("sap", self.profile.id, self.pw1.text())
            vault.delete("sap-new", self.profile.id)
        else:
            vault.set("sap-new", self.profile.id, self.pw1.text())
        sap.unblock(self.profile.id)
        self.accept()


# =========================================================================== diálogo MES

class MesProfileDialog(QDialog):
    def __init__(self, profile: MesProfile | None, parent=None):
        super().__init__(parent)
        self.is_new = profile is None
        self.profile = profile or MesProfile()
        p = self.profile
        self.setWindowTitle("Conexão MES (web)")
        self.resize(620, 720)
        lay = _dialog_frame(self, "Conexão MES / GMES (web)",
                            "O robô abre o navegador, faz login com estes dados e salva a sessão para os "
                            "próximos robôs. A senha fica no cofre do Windows.")
        card = Card()
        f = QFormLayout()
        f.setSpacing(10)
        f.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.name = QLineEdit(p.name)
        self.url = QLineEdit(p.base_url)
        self.url.setPlaceholderText("ex.: https://gmes.suaempresa.com   (simulador: http://localhost:8765)")
        self.login_url = QLineEdit(p.login_url)
        self.login_url.setPlaceholderText("opcional — se a tela de login tiver endereço próprio")
        self.user = QLineEdit(p.user)
        self.pw = password_field("•••••••• (deixe vazio para manter a atual)" if not self.is_new else "")
        for lbl, w in (("Nome", self.name), ("Endereço (URL)", self.url), ("URL do login", self.login_url),
                       ("Usuário", self.user), ("Senha", self.pw)):
            f.addRow(lbl, w)
        card.lay.addLayout(f)
        lay.addWidget(card)

        beh = Card()
        beh.lay.addWidget(label("Navegador", "H3"))
        f2 = QFormLayout()
        f2.setSpacing(10)
        self.browser = QComboBox()
        self.browser.addItem("Microsoft Edge (já vem no Windows)", "msedge")
        self.browser.addItem("Google Chrome", "chrome")
        self.browser.addItem("Chromium embutido (do robô, independente do Edge/Chrome do PC)", "chromium")
        self.browser.addItem("Firefox embutido (motor diferente — bom quando o site falha nos outros)", "firefox")
        self.browser.setCurrentIndex(max(self.browser.findData(p.browser), 0))
        self.fallback = QCheckBox("Se este navegador não abrir, travar ou não carregar o sistema, tentar "
                                  "sozinho nos outros (e lembrar por 6 h qual funcionou)")
        self.fallback.setChecked(getattr(p, "browser_fallback", True))
        self.install_lbl = label("", "Small", wrap=True)
        self.install_btn = button("Instalar navegadores reserva", "down",
                                  "", "Baixa o Chromium e o Firefox do robô (uma vez por PC, ~300 MB)")
        self.install_btn.clicked.connect(self._install_browsers)
        self._refresh_install_label()
        self.parallel = QSpinBox()
        self.parallel.setRange(1, 10)
        self.parallel.setValue(p.max_parallel)
        self.timeout = QSpinBox()
        self.timeout.setRange(5, 300)
        self.timeout.setSuffix(" s")
        self.timeout.setValue(p.timeout_s)
        self.date_fmt = QComboBox()
        self.date_fmt.addItems(["YYYY-MM-DD", "DD/MM/YYYY", "DD.MM.YYYY", "MM/DD/YYYY"])
        self.date_fmt.setCurrentText(p.date_format)
        self.dec = QComboBox()
        self.dec.addItem("1.234,56  (vírgula decimal)", ",")
        self.dec.addItem("1,234.56  (ponto decimal)", ".")
        self.dec.setCurrentIndex(0 if p.decimal_sep == "," else 1)
        f2.addRow("Navegador", self.browser)
        f2.addRow("", self.fallback)
        inst = QHBoxLayout()
        inst.addWidget(self.install_lbl, 1)
        inst.addWidget(self.install_btn)
        f2.addRow("Reservas", inst)
        f2.addRow("Robôs simultâneos", self.parallel)
        f2.addRow("Espera máxima", self.timeout)
        f2.addRow("Formato de data", self.date_fmt)
        f2.addRow("Números", self.dec)
        beh.lay.addLayout(f2)
        beh.lay.addWidget(label("Campos de data do tipo calendário (<input type=date>) usam AAAA-MM-DD.",
                                "Small", wrap=True))
        self.headless = QCheckBox("Rodar em segundo plano (navegador invisível) — o Testar sempre mostra")
        self.headless.setChecked(p.headless)
        beh.lay.addWidget(self.headless)
        self.light = QCheckBox("Modo leve — não carrega imagens (mais rápido e usa menos memória). "
                               "Desmarque se algum botão for só uma imagem e o robô não achar.")
        self.light.setChecked(getattr(p, "light_mode", True))
        beh.lay.addWidget(self.light)
        self.popups = QCheckBox("Fechar sozinho avisos/comunicados que o sistema mostra (ex.: janela de "
                                "atualizações depois do login) — pelo X, Fechar ou OK")
        self.popups.setChecked(getattr(p, "auto_close_popups", True))
        beh.lay.addWidget(self.popups)
        fp = QFormLayout()
        self.popup_sel = QLineEdit(getattr(p, "popup_close_selector", ""))
        self.popup_sel.setPlaceholderText("opcional — só se a detecção automática não achar o X "
                                          "(ex.: #modalAviso .close  ou  text=Fechar)")
        fp.addRow("Botão que fecha o aviso", self.popup_sel)
        beh.lay.addLayout(fp)
        lay.addWidget(beh)

        adv = Card()
        adv.lay.addWidget(label("Tela de login (avançado — deixe vazio para detectar sozinho)", "H3"))
        f3 = QFormLayout()
        f3.setSpacing(8)
        self.sel_user = QLineEdit(p.user_selector)
        self.sel_pw = QLineEdit(p.password_selector)
        self.sel_submit = QLineEdit(p.submit_selector)
        self.sel_logged = QLineEdit(p.logged_selector)
        for w, ph in ((self.sel_user, "#usuario  ou  get_by_label(\"Usuário\")"),
                      (self.sel_pw, "input[type=password]"),
                      (self.sel_submit, "text=Entrar"),
                      (self.sel_logged, "opcional — ex.: text=Sair")):
            w.setPlaceholderText(ph)
        f3.addRow("Campo usuário", self.sel_user)
        f3.addRow("Campo senha", self.sel_pw)
        f3.addRow("Botão entrar", self.sel_submit)
        f3.addRow("Só aparece logado", self.sel_logged)
        adv.lay.addLayout(f3)
        self.result_lbl = label("", "Small", wrap=True)
        adv.lay.addWidget(self.result_lbl)
        lay.addWidget(adv)
        lay.addStretch()
        test = button("Testar login", "zap")
        test.clicked.connect(self._test)
        _footer(self, lay, extra=test).clicked.connect(self._save)

    def _refresh_install_label(self) -> None:
        have = [n for n in ("chromium", "firefox") if mes_web.browser_installed(n)]
        missing = [n for n in ("chromium", "firefox") if n not in have]
        if not missing:
            self.install_lbl.setText("Chromium e Firefox do robô instalados — Edge → Chrome → Chromium → Firefox.")
            self.install_btn.setVisible(False)
        else:
            self.install_lbl.setText("Instalados: Edge e Chrome do PC"
                                     + (", " + ", ".join(mes_web.BROWSERS[n] for n in have) if have else "")
                                     + ". Faltam: " + ", ".join(mes_web.BROWSERS[n] for n in missing) + ".")

    def _install_browsers(self) -> None:
        self.install_btn.setEnabled(False)
        self.install_lbl.setText("Baixando navegadores reserva… pode levar alguns minutos.")
        missing = [n for n in ("chromium", "firefox") if not mes_web.browser_installed(n)]

        def work() -> str:
            return " ".join(mes_web.install_browser(n) for n in missing)

        def done(res, err):
            self.install_btn.setEnabled(True)
            self._refresh_install_label()
            if err:
                self.install_lbl.setText(f"⚠ {err[:300]}  (a rede da empresa pode bloquear o download)")

        run_bg(work, done)

    def _apply(self) -> MesProfile:
        p = MesProfile.from_dict(self.profile.__dict__.copy())
        p.name = self.name.text().strip() or "GMES"
        p.base_url = self.url.text().strip().rstrip("/")
        p.login_url = self.login_url.text().strip()
        p.user = self.user.text().strip()
        p.browser = self.browser.currentData()
        p.browser_fallback = self.fallback.isChecked()
        p.auto_close_popups = self.popups.isChecked()
        p.popup_close_selector = self.popup_sel.text().strip()
        p.max_parallel = self.parallel.value()
        p.timeout_s = self.timeout.value()
        p.date_format = self.date_fmt.currentText()
        p.decimal_sep = self.dec.currentData()
        p.headless = self.headless.isChecked()
        p.light_mode = self.light.isChecked()
        p.user_selector = self.sel_user.text().strip()
        p.password_selector = self.sel_pw.text().strip()
        p.submit_selector = self.sel_submit.text().strip()
        p.logged_selector = self.sel_logged.text().strip()
        return p

    def _test(self) -> None:
        p = self._apply()
        if self.pw.text():
            vault.set("mes", p.id, self.pw.text())
            mes_web.unblock(p.id)
        self.result_lbl.setText("Abrindo navegador e fazendo login…")
        self.result_lbl.setStyleSheet(f"color:{T.TEXT_2};")
        mes_web.clear_session(p.id)

        def done(res, err):
            self.result_lbl.setText(err or res)
            self.result_lbl.setStyleSheet(f"color:{T.DANGER if err else T.SUCCESS};")
        run_bg(lambda: mes_web.test_login(p), done)

    def _save(self) -> None:
        if not self.url.text().strip() or not self.user.text().strip():
            QMessageBox.warning(self, "MES", "Informe o endereço (URL) e o usuário.")
            return
        if self.is_new and not self.pw.text() and not vault.get("mes", self.profile.id):
            QMessageBox.warning(self, "MES", "Informe a senha.")
            return
        p = self._apply()
        self.profile.__dict__.update(p.__dict__)
        if self.pw.text():
            vault.set("mes", p.id, self.pw.text())
            mes_web.unblock(p.id)
            mes_web.clear_session(p.id)
        self.accept()


# =========================================================================== diálogo MySQL

class MySqlDialog(QDialog):
    def __init__(self, profile: MySqlProfile | None, parent=None):
        super().__init__(parent)
        self.is_new = profile is None
        self.profile = profile or MySqlProfile()
        self.setWindowTitle("Banco MySQL")
        self.resize(520, 470)
        lay = _dialog_frame(self, "Banco MySQL", "Para onde os robôs gravam as tabelas. "
                                                 "O usuário precisa de permissão de CREATE/ALTER/INSERT/DELETE.")
        card = Card()
        f = QFormLayout()
        f.setSpacing(10)
        f.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        p = self.profile
        self.name = QLineEdit(p.name)
        self.host = QLineEdit(p.host)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(int(p.port))
        self.db = QLineEdit(p.database)
        self.db.setPlaceholderText("ex.: rpa_sap")
        self.user = QLineEdit(p.user)
        self.pw = password_field("•••••••• (vazio = manter)" if not self.is_new else "")
        for lbl, w in (("Nome", self.name), ("Servidor", self.host), ("Porta", self.port),
                       ("Banco (schema)", self.db), ("Usuário", self.user), ("Senha", self.pw)):
            f.addRow(lbl, w)
        card.lay.addLayout(f)
        self.result_lbl = label("", "Small", wrap=True)
        card.lay.addWidget(self.result_lbl)
        lay.addWidget(card)
        lay.addStretch()
        test = button("Testar conexão", "zap")
        test.clicked.connect(self._test)
        _footer(self, lay, extra=test).clicked.connect(self._save)

    def _apply(self) -> MySqlProfile:
        p = MySqlProfile.from_dict(self.profile.__dict__.copy())
        p.name = self.name.text().strip() or "MySQL"
        p.host = self.host.text().strip()
        p.port = self.port.value()
        p.database = self.db.text().strip()
        p.user = self.user.text().strip()
        return p

    def _test(self) -> None:
        p = self._apply()
        pw = self.pw.text() or vault.get("mysql", p.id)
        self.result_lbl.setText("Testando…")
        self.result_lbl.setStyleSheet(f"color:{T.TEXT_2};")

        def done(res, err):
            self.result_lbl.setText(err or res)
            self.result_lbl.setStyleSheet(f"color:{T.DANGER if err else T.SUCCESS};")
        run_bg(lambda: mysql_out.test_connection(p, pw), done)

    def _save(self) -> None:
        if not self.host.text().strip() or not self.db.text().strip():
            QMessageBox.warning(self, "MySQL", "Informe servidor e banco.")
            return
        p = self._apply()
        self.profile.__dict__.update(p.__dict__)
        if self.pw.text():
            vault.set("mysql", self.profile.id, self.pw.text())
        self.accept()


# =========================================================================== página

class ProfileCard(QFrame):
    def __init__(self, icon_name: str, color: str, title: str, lines: list[str], parent=None):
        super().__init__(parent)
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(8)
        head = QHBoxLayout()
        ic = label()
        ic.setPixmap(icons.pixmap(icon_name, color, 20))
        ic.setFixedSize(38, 38)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setStyleSheet(f"background:{T.RAISED}; border-radius:10px;")
        head.addWidget(ic)
        box = QVBoxLayout()
        box.setSpacing(1)
        box.addWidget(label(title, "H3"))
        for ln in lines:
            box.addWidget(label(ln, "Small", wrap=True))
        head.addLayout(box, 1)
        lay.addLayout(head)
        self.result = label("", "Small", wrap=True)
        self.result.setVisible(False)
        lay.addWidget(self.result)
        self.action_row = QHBoxLayout()
        self.action_row.setSpacing(6)
        lay.addLayout(self.action_row)

    def set_result(self, text: str, ok: bool | None) -> None:
        self.result.setVisible(True)
        color = T.TEXT_2 if ok is None else (T.SUCCESS if ok else T.DANGER)
        self.result.setStyleSheet(f"color:{color};")
        self.result.setText(text)


class ConnectionsPage(QWidget):
    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        outer.addWidget(self.scroll_area)
        self.reload()

    def _clear(self) -> None:
        """Recria o conteúdo do zero (o widget antigo é destruído pelo QScrollArea)."""
        body = QWidget()
        self.lay = QVBoxLayout(body)
        self.lay.setContentsMargins(28, 24, 28, 24)
        self.lay.setSpacing(14)
        self._body = body

    def _section(self, title: str, subtitle: str, btn_text: str | None, on_add) -> QGridLayout:
        row = QHBoxLayout()
        box = QVBoxLayout()
        box.setSpacing(2)
        box.addWidget(label(title, "H2"))
        box.addWidget(label(subtitle, "Muted", wrap=True))
        row.addLayout(box, 1)
        if btn_text:
            b = button(btn_text, "plus", "Primary")
            b.clicked.connect(on_add)
            row.addWidget(b, 0, Qt.AlignmentFlag.AlignBottom)
        self.lay.addLayout(row)
        grid = QGridLayout()
        grid.setSpacing(14)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self.lay.addLayout(grid)
        self.lay.addSpacing(8)
        return grid

    def reload(self) -> None:
        self._clear()
        head = QVBoxLayout()
        head.setSpacing(2)
        head.addWidget(label("Conexões", "H1"))
        head.addWidget(label("Logins dos sistemas e bancos de destino. Senhas ficam no cofre do Windows.",
                             "Muted"))
        self.lay.addLayout(head)
        self.lay.addSpacing(6)

        # ---- SAP
        g = self._section("SAP", "Uma conexão por sistema/mandante/usuário. Cada uma tem sua própria senha.",
                          "Nova conexão SAP", lambda: self._edit_sap(None))
        profiles = self.ctx.store.sap_profiles
        if not profiles:
            g.addWidget(info_box("Nenhuma conexão SAP. Clique em <b>Nova conexão SAP</b> — você vai "
                                 "precisar do nome da entrada no SAP Logon, mandante, usuário e senha."), 0, 0, 1, 2)
        for i, p in enumerate(profiles):
            has_pw = bool(vault.get("sap", p.id))
            pending = bool(vault.get("sap-new", p.id))
            lines = [f"{p.connection}  ·  mandante {p.client or '—'}  ·  {p.user}",
                     ("🔒 Senha salva no cofre" if has_pw else "⚠ Senha não cadastrada")
                     + ("  ·  nova senha agendada p/ expiração" if pending else "")]
            card = ProfileCard("layers", "#9cc0ff", p.name, lines)
            t = button("Testar login", "zap")
            t.clicked.connect(lambda _=False, p=p, c=card: self._test_sap(p, c))
            k = button("Trocar senha", "key")
            k.clicked.connect(lambda _=False, p=p: self._password(p))
            e = button("", "edit", "Ghost", "Editar")
            e.clicked.connect(lambda _=False, p=p: self._edit_sap(p))
            d = button("", "trash", "Ghost", "Excluir")
            d.clicked.connect(lambda _=False, p=p: self._delete(p))
            for w in (t, k):
                card.action_row.addWidget(w)
            card.action_row.addStretch()
            card.action_row.addWidget(e)
            card.action_row.addWidget(d)
            g.addWidget(card, i // 2, i % 2)

        # ---- MES (web)
        g = self._section("MES / GMES (web)",
                          "Sistemas web: o robô abre o navegador (invisível), faz login e reaproveita a "
                          "sessão entre os robôs.", "Nova conexão MES", lambda: self._edit_mes(None))
        mes_list = self.ctx.store.mes_profiles
        if not mes_list:
            g.addWidget(info_box(
                "Nenhuma conexão MES. Para treinar sem o sistema real, rode o simulador: "
                "<span style='font-family:Consolas'>python tools/mock_gmes.py</span> e cadastre "
                "<b>http://localhost:8765</b> com usuário <b>demo</b> / senha <b>demo123</b>."), 0, 0, 1, 2)
        for i, p in enumerate(mes_list):
            has_pw = bool(vault.get("mes", p.id))
            session = mes_web.state_path(p.id).exists()
            lines = [f"{p.base_url or '—'}  ·  {p.user}",
                     ("🔒 Senha salva no cofre" if has_pw else "⚠ Senha não cadastrada")
                     + ("  ·  sessão ativa salva" if session else "")
                     + f"  ·  {'invisível' if p.headless else 'visível'} · até {p.max_parallel} robôs"]
            using, broke = mes_web.browser_in_use(p)
            nav = mes_web.BROWSERS.get(p.browser, p.browser) + (" + reservas" if p.browser_fallback else "")
            if using != p.browser:
                nav += (f"  ·  ⚠ usando {mes_web.BROWSERS.get(using, using)} — o "
                        f"{mes_web.BROWSERS.get(broke or p.browser, '')} falhou há pouco")
            lines.append("Navegador: " + nav)
            card = ProfileCard("factory", T.SUCCESS, p.name, lines)
            t = button("Testar login", "zap")
            t.clicked.connect(lambda _=False, p=p, c=card: self._test_mes(p, c))
            k = button("Trocar senha", "key")
            k.clicked.connect(lambda _=False, p=p: self._mes_password(p))
            e = button("", "edit", "Ghost", "Editar")
            e.clicked.connect(lambda _=False, p=p: self._edit_mes(p))
            x = button("", "refresh", "Ghost", "Esquecer sessão salva (força novo login)")
            x.clicked.connect(lambda _=False, p=p: self._forget_session(p))
            d = button("", "trash", "Ghost", "Excluir")
            d.clicked.connect(lambda _=False, p=p: self._delete(p))
            for w in (t, k):
                card.action_row.addWidget(w)
            card.action_row.addStretch()
            for w in (x, e, d):
                card.action_row.addWidget(w)
            g.addWidget(card, i // 2, i % 2)

        # ---- MySQL
        g = self._section("Bancos MySQL", "Destino das coletas. Cada robô grava na própria tabela.",
                          "Novo banco", lambda: self._edit_mysql(None))
        dbs = self.ctx.store.mysql_profiles
        if not dbs:
            g.addWidget(info_box("Nenhum banco cadastrado. Opcional — os robôs também podem salvar só em Excel."),
                        0, 0, 1, 2)
        for i, p in enumerate(dbs):
            card = ProfileCard("database", T.INFO, p.name, [f"{p.user}@{p.host}:{p.port}  ·  banco {p.database}"])
            t = button("Testar", "zap")
            t.clicked.connect(lambda _=False, p=p, c=card: self._test_mysql(p, c))
            e = button("", "edit", "Ghost", "Editar")
            e.clicked.connect(lambda _=False, p=p: self._edit_mysql(p))
            d = button("", "trash", "Ghost", "Excluir")
            d.clicked.connect(lambda _=False, p=p: self._delete(p))
            card.action_row.addWidget(t)
            card.action_row.addStretch()
            card.action_row.addWidget(e)
            card.action_row.addWidget(d)
            g.addWidget(card, i // 2, i % 2)
        self.lay.addStretch()
        self.scroll_area.setWidget(self._body)

    # ------------------------------------------------------------------ ações
    def _edit_sap(self, p: SapProfile | None) -> None:
        dlg = SapProfileDialog(SapProfile.from_dict(p.__dict__.copy()) if p else None, self)
        if dlg.exec():
            self.ctx.store.upsert_profile(dlg.profile)
            self.ctx.toast("Conexão SAP salva.", "success")
            self.reload()
            self.ctx.window.refresh_all()

    def _edit_mysql(self, p: MySqlProfile | None) -> None:
        dlg = MySqlDialog(MySqlProfile.from_dict(p.__dict__.copy()) if p else None, self)
        if dlg.exec():
            self.ctx.store.upsert_profile(dlg.profile)
            self.ctx.toast("Banco salvo.", "success")
            self.reload()

    def _edit_mes(self, p: MesProfile | None) -> None:
        dlg = MesProfileDialog(MesProfile.from_dict(p.__dict__.copy()) if p else None, self)
        if dlg.exec():
            self.ctx.store.upsert_profile(dlg.profile)
            self.ctx.toast("Conexão MES salva.", "success")
            self.reload()
            self.ctx.window.refresh_all()

    def _mes_password(self, p: MesProfile) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Trocar senha")
        dlg.resize(460, 300)
        lay = _dialog_frame(dlg, f"Senha — {p.name}",
                            "Troque a senha no próprio sistema (quando ele pedir) e atualize aqui. "
                            "Os robôs passam a usar a nova senha no próximo login.")
        card = Card()
        f = QFormLayout()
        pw1, pw2 = password_field(), password_field()
        f.addRow("Nova senha", pw1)
        f.addRow("Confirmar", pw2)
        card.lay.addLayout(f)
        lay.addWidget(card)
        lay.addStretch()
        ok = _footer(dlg, lay)

        def save():
            if not pw1.text() or pw1.text() != pw2.text():
                QMessageBox.warning(dlg, "Senha", "As senhas estão vazias ou não conferem.")
                return
            vault.set("mes", p.id, pw1.text())
            mes_web.unblock(p.id)
            mes_web.clear_session(p.id)
            dlg.accept()
        ok.clicked.connect(save)
        if dlg.exec():
            self.ctx.toast("Senha do MES atualizada.", "success")
            self.reload()

    def _forget_session(self, p: MesProfile) -> None:
        mes_web.clear_session(p.id)
        self.ctx.toast("Sessão esquecida — o próximo robô fará login de novo.", "info")
        self.reload()

    def _test_mes(self, p: MesProfile, card: ProfileCard) -> None:
        card.set_result("Abrindo navegador e fazendo login…", None)

        def done(res, err):
            try:
                card.set_result(err or res, not err)
                if not err:
                    self.reload()
            except RuntimeError:
                pass
        run_bg(lambda: mes_web.test_login(p), done)

    def _password(self, p: SapProfile) -> None:
        if PasswordDialog(p, self).exec():
            self.ctx.toast("Senha atualizada no cofre.", "success")
            self.reload()

    def _delete(self, p) -> None:
        used = [r.name for r in self.ctx.store.robots
                if r.profile_id == p.id or r.output.mysql_profile == p.id]
        msg = f"Excluir '{p.name}'?"
        if used:
            msg += f"\n\nUsado por: {', '.join(used[:6])}"
        if QMessageBox.question(self, "Excluir", msg) == QMessageBox.StandardButton.Yes:
            self.ctx.store.delete_profile(p)
            vault.delete_profile(p.id)
            self.reload()
            self.ctx.window.refresh_all()

    def _test_sap(self, p: SapProfile, card: ProfileCard) -> None:
        card.set_result("Conectando ao SAP… (pode levar alguns segundos)", None)
        path = self.ctx.store.settings.saplogon_path

        def done(res, err):
            try:
                card.set_result(err or res, not err)
            except RuntimeError:
                pass
        run_bg(lambda: sap.test_login(p, path), done)

    def _test_mysql(self, p: MySqlProfile, card: ProfileCard) -> None:
        card.set_result("Testando…", None)
        pw = vault.get("mysql", p.id)

        def done(res, err):
            try:
                card.set_result(err or res, not err)
            except RuntimeError:
                pass
        run_bg(lambda: mysql_out.test_connection(p, pw), done)

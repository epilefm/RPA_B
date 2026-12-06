"""Builder de robôs: assistente de criação + editor em seções (Geral, Passos, Extração, Destino, Agenda)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QDate, QSize, Qt, QTime
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QDialog,
                               QFileDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QPlainTextEdit, QPushButton, QRadioButton,
                               QScrollArea, QSizePolicy, QSpinBox, QStackedWidget, QTableWidget,
                               QTableWidgetItem, QTimeEdit, QToolButton, QVBoxLayout, QWidget)

from ..models import (EXTRACT_METHODS, MYSQL_MODES, SCHEDULE_MODES, STEP_TYPES, VKEYS,
                      WEB_EXTRACT_METHODS, WEB_STEP_TYPES, WEEKDAY_NAMES, ColumnRule, MesProfile, Robot,
                      Step)
from ..paths import default_export_dir
from ..sap import templates
from ..sap.vbs_import import parse_vbs
from ..treatment import db_column_name
from ..variables import VARIABLE_HELP, render_filename
from . import icons
from .bg import AppContext
from .components import Card, DataPreviewDialog, button, info_box, label, repolish
from .theme import LOG_COLORS, T

# colunas usadas por tipo de passo: (elemento, propriedade, valor)
TYPE_COLUMNS = {
    "transaction": (False, False, True),
    "variant": (True, False, True),
    "set": (True, True, True),
    "press": (True, False, False),
    "vkey": (True, False, True),
    "select": (True, False, False),
    "call": (True, True, True),
    "wait": (False, False, True),
}
TYPE_HINTS = {
    "transaction": "Valor = código da transação (ex.: MB52)",
    "variant": "Valor = nome da variante · Elemento = criador da variante (opcional)",
    "set": "Elemento = ID do campo · Propriedade = text/key/selected · Valor = conteúdo (aceita {hoje}…)",
    "press": "Elemento = ID do botão",
    "vkey": "Elemento = janela (wnd[0]) · Valor = tecla: 0 Enter, 8 F8, 3 Voltar, 17 Variante",
    "select": "Elemento = ID da aba, menu ou opção",
    "call": "Elemento = ID · Propriedade = método · Valor = argumentos em JSON, ex.: [\"&MB_FILTER\"]",
    "wait": "Valor = segundos",
}

# ---- passos web (MES / GMES)
WEB_TYPE_COLUMNS = {
    "goto": (False, False, True),
    "click": (True, False, False),
    "fill": (True, False, True),
    "select": (True, False, True),
    "check": (True, False, False),
    "uncheck": (True, False, False),
    "press": (True, False, True),
    "type": (False, False, True),
    "wait_for": (True, False, False),
    "wait": (False, False, True),
    "download": (True, False, False),
    "table": (True, False, False),
}
WEB_REQUIRES_TARGET = {"click", "fill", "select", "check", "uncheck", "wait_for", "download"}
SELECTOR_TIP = ("Elemento aceita CSS (#linha, .botao), texto (text=Exportar) ou o que o gravador gera "
                "(get_by_role(\"button\", name=\"Pesquisar\")).")
WEB_TYPE_HINTS = {
    "goto": "Valor = endereço da tela, completo ou só o caminho (ex.: /producao)",
    "click": "Elemento = botão, link ou aba a clicar. " + SELECTOR_TIP,
    "fill": "Elemento = campo · Valor = texto (aceita {hoje}, {hoje-7}…). " + SELECTOR_TIP,
    "select": "Elemento = lista suspensa · Valor = opção como aparece na tela (ex.: L2)",
    "check": "Elemento = caixa de seleção a marcar",
    "uncheck": "Elemento = caixa de seleção a desmarcar",
    "press": "Valor = tecla (Enter, Tab, Escape…) · Elemento opcional (campo onde apertar)",
    "type": "Valor = texto digitado no campo que está selecionado (use quando 'Preencher campo' não funcionar)",
    "wait_for": "Elemento = algo que precisa aparecer antes de continuar (ex.: a tabela de resultado)",
    "wait": "Valor = segundos",
    "download": "Elemento = botão de exportar (Excel/CSV). O arquivo é capturado e vira os dados do robô.",
    "table": "Elemento = tabela da página (vazio = primeira tabela). Use quando não houver botão de exportar.",
}


def _with_hint(widget: QWidget, hint: str) -> QVBoxLayout:
    """Campo + texto de ajuda no mesmo bloco (evita o espaço extra do QFormLayout com quebra de linha)."""
    box = QVBoxLayout()
    box.setSpacing(4)
    box.addWidget(widget)
    box.addWidget(label(hint, "Small", wrap=True))
    return box


def _section_title(title: str, subtitle: str) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 6)
    lay.setSpacing(2)
    lay.addWidget(label(title, "H2"))
    lay.addWidget(label(subtitle, "Muted", wrap=True))
    return w


class OptionCard(QFrame):
    """Card clicável com ícone, título e descrição (usado como 'radio' visual)."""

    def __init__(self, icon_name: str, title: str, text: str, tag: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("OptionCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(12)
        ic = label()
        ic.setPixmap(icons.pixmap(icon_name, "#9cc0ff", 20))
        ic.setFixedSize(40, 40)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setStyleSheet(f"background:{T.ACCENT_SOFT}; border-radius:10px;")
        lay.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
        box = QVBoxLayout()
        box.setSpacing(3)
        top = QHBoxLayout()
        top.addWidget(label(title, "H3"))
        if tag:
            top.addWidget(label(tag, "ChipAccent"))
        top.addStretch()
        box.addLayout(top)
        box.addWidget(label(text, "Muted", wrap=True))
        lay.addLayout(box, 1)
        self.callback = None

    def set_selected(self, on: bool) -> None:
        self.setProperty("selected", "true" if on else "false")
        repolish(self)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if self.callback:
            self.callback()
        super().mousePressEvent(e)


# =========================================================================== novo robô

class NewRobotDialog(QDialog):
    def __init__(self, ctx: AppContext, parent=None, system: str = "SAP"):
        super().__init__(parent)
        self.ctx = ctx
        self.result_robot: Robot | None = None
        self.start_tab = 0
        self.notes: list[str] = []
        self.system = system
        self.setWindowTitle("Novo robô")
        self.resize(740, 660)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 20)
        lay.setSpacing(12)
        lay.addWidget(_section_title("Como você quer criar o robô?",
                                     "Escolha o sistema e o caminho mais simples para a sua consulta. "
                                     "Tudo pode ser ajustado depois."))
        seg = QHBoxLayout()
        seg.setSpacing(0)
        self.sys_buttons: dict[str, QPushButton] = {}
        for i, (key, text) in enumerate((("SAP", "SAP (SAP GUI)"), ("MES", "MES / GMES (web)"))):
            b = QPushButton(text)
            b.setObjectName("Segment")
            b.setCheckable(True)
            b.setStyleSheet("border-top-left-radius:8px; border-bottom-left-radius:8px;" if i == 0 else
                            "border-top-right-radius:8px; border-bottom-right-radius:8px; border-left:none;")
            b.clicked.connect(lambda _=False, k=key: self._set_system(k))
            self.sys_buttons[key] = b
            seg.addWidget(b)
        seg.addStretch()
        lay.addLayout(seg)

        self.sap_options = [
            OptionCard("zap", "Transação + variante", "Salve uma variante no SAP com os filtros que você usa "
                       "todo dia. O robô abre a transação, carrega a variante, executa e extrai.", "Mais rápido"),
            OptionCard("upload", "Importar gravação do SAP (.vbs)", "No SAP: Alt+F12 → Gravação e reprodução "
                       "de scripts → grave a consulta uma vez. O robô converte em passos editáveis."),
            OptionCard("edit", "Começar do zero", "Monte os passos manualmente."),
        ]
        self.mes_options = [
            OptionCard("eye", "Gravar no navegador", "Abre o navegador já logado: você navega até a tela, "
                       "aplica os filtros e clica em exportar Excel. Os cliques viram os passos do robô.",
                       "Mais rápido"),
            OptionCard("upload", "Importar gravação (.py)", "Arquivo gerado pelo gravador do Playwright "
                       "(playwright codegen)."),
            OptionCard("edit", "Começar do zero", "Monte os passos manualmente (abrir página, preencher, "
                       "clicar, baixar)."),
        ]
        for i, o in enumerate(self.sap_options + self.mes_options):
            o.callback = lambda i=i % 3: self._select(i)
            lay.addWidget(o)

        self.variant_box = Card()
        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.tcode = QLineEdit()
        self.tcode.setPlaceholderText("ex.: MB52")
        self.variant = QLineEdit()
        self.variant.setPlaceholderText("ex.: /ESTOQUE_DIA  (opcional)")
        self.name = QLineEdit()
        self.name.setPlaceholderText("ex.: Estoque por depósito")
        form.addRow("Transação", self.tcode)
        form.addRow("Variante", self.variant)
        form.addRow("Nome do robô", self.name)
        self.variant_box.lay.addLayout(form)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        chips.addWidget(label("Sugestões:", "Small"))
        for code, desc in templates.COMMON_TCODES[:8]:
            b = QPushButton(code)
            b.setToolTip(desc)
            b.setStyleSheet("padding:3px 9px; font-size:8.5pt; border-radius:9px;")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, c=code, d=desc: self._fill_tcode(c, d))
            chips.addWidget(b)
        chips.addStretch()
        self.variant_box.lay.addLayout(chips)
        lay.addWidget(self.variant_box)
        self.mes_hint = info_box("")
        lay.addWidget(self.mes_hint)
        lay.addStretch()

        foot = QHBoxLayout()
        foot.addStretch()
        cancel = button("Cancelar")
        cancel.clicked.connect(self.reject)
        self.ok = button("Continuar", "", "Primary")
        self.ok.clicked.connect(self._accept)
        foot.addWidget(cancel)
        foot.addWidget(self.ok)
        lay.addLayout(foot)
        self._set_system(system if system in ("SAP", "MES") else "SAP")

    def _fill_tcode(self, code: str, desc: str) -> None:
        self.tcode.setText(code)
        if not self.name.text().strip():
            self.name.setText(desc)

    def _set_system(self, system: str) -> None:
        self.system = system
        for k, b in self.sys_buttons.items():
            b.setChecked(k == system)
        for o in self.sap_options:
            o.setVisible(system == "SAP")
        for o in self.mes_options:
            o.setVisible(system == "MES")
        profiles = self.ctx.store.profiles_for(system)
        hint = self.mes_hint.findChildren(QLabel)[-1]
        if system == "MES":
            hint.setText("Cadastre antes a conexão MES (Conexões). Para treinar sem o GMES real, rode "
                         "<span style='font-family:Consolas'>python tools/mock_gmes.py</span> e use "
                         "http://localhost:8765 (demo / demo123)." if not profiles else
                         f"Conexão usada: <b>{profiles[0].name}</b> ({profiles[0].base_url}). "
                         "Dá para trocar depois na aba Geral.")
        self.mes_hint.setVisible(system == "MES")
        self._select(0)

    def _select(self, i: int) -> None:
        self.choice = i
        opts = self.sap_options if self.system == "SAP" else self.mes_options
        for j, o in enumerate(opts):
            o.set_selected(i == j)
        self.variant_box.setVisible(self.system == "SAP" and i == 0)
        if self.system == "SAP":
            self.ok.setText(["Continuar", "Escolher arquivo .vbs…", "Continuar"][i])
        else:
            self.ok.setText(["Abrir navegador e gravar…", "Escolher arquivo .py…", "Continuar"][i])

    def _default_profile(self) -> str:
        p = self.ctx.store.profiles_for(self.system)
        return p[0].id if p else ""

    def _accept(self) -> None:
        pid = self._default_profile()
        if self.system == "MES":
            self._accept_mes(pid)
            return
        if self.choice == 0:
            if not self.tcode.text().strip():
                self.tcode.setFocus()
                return
            self.result_robot = templates.report_with_variant(
                self.name.text().strip(), self.tcode.text(), self.variant.text(), pid)
            self.start_tab = 0
        elif self.choice == 1:
            path, _ = QFileDialog.getOpenFileName(self, "Gravação do SAP", str(Path.home()),
                                                  "Script SAP (*.vbs *.txt);;Todos (*.*)")
            if not path:
                return
            text = Path(path).read_text(encoding="utf-8", errors="ignore")
            res = parse_vbs(text)
            if not res.steps:
                QMessageBox.warning(self, "Importar", "Nenhum passo encontrado nesse arquivo.")
                return
            r = templates.blank(pid)
            r.name = Path(path).stem.replace("_", " ").title()
            r.steps = res.steps
            r.extract.method = res.extract_method or "auto"
            r.extract.target = res.grid_id
            tcodes = [s.value for s in res.steps if s.type == "transaction"]
            r.description = f"Importado · {tcodes[0].upper()}" if tcodes else "Importado de gravação"
            self.result_robot = r
            self.notes = res.warnings
            self.start_tab = 1
        else:
            self.result_robot = templates.blank(pid)
            self.start_tab = 0
        self.accept()

    def _accept_mes(self, pid: str) -> None:
        from ..mes.recorder import parse_codegen
        prof = self.ctx.store.mes_profile(pid)
        r = templates.blank(pid, "MES")
        if self.choice == 2:
            self.result_robot = r
            self.start_tab = 0
            self.accept()
            return
        if prof is None:
            QMessageBox.warning(self, "MES", "Cadastre primeiro a conexão MES em Conexões.")
            return
        if self.choice == 0:
            dlg = RecorderDialog(prof, self)
            if not dlg.exec() or dlg.result_record is None:
                return
            res = dlg.result_record
            r.description = "Gravado no navegador"
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Gravação do navegador", str(Path.home()),
                                                  "Script Playwright (*.py);;Todos (*.*)")
            if not path:
                return
            res = parse_codegen(Path(path).read_text(encoding="utf-8", errors="ignore"), prof)
            r.description = f"Importado · {Path(path).name}"
        if not res.steps:
            QMessageBox.warning(self, "Gravação", " ".join(res.warnings) or "Nenhuma ação gravada.")
            return
        r.steps = [Step("goto", "", "/", "", "Abrir página inicial")] + res.steps \
            if res.steps[0].type != "goto" else res.steps
        r.name = "Robô MES"
        if res.login_hints and not (prof.user_selector or prof.password_selector):
            prof.user_selector = res.login_hints.get("user_selector", "")
            prof.password_selector = res.login_hints.get("password_selector", "")
            prof.submit_selector = res.login_hints.get("submit_selector", "")
            self.ctx.store.upsert_profile(prof)
            res.warnings.append("Os campos da tela de login foram salvos no perfil MES.")
        self.result_robot = r
        self.notes = res.warnings
        self.start_tab = 1
        self.accept()


class RecorderDialog(QDialog):
    """Abre o gravador do navegador e espera você terminar (fechar o navegador)."""

    def __init__(self, profile: MesProfile, parent=None):
        super().__init__(parent)
        from PySide6.QtCore import QTimer
        from ..mes.recorder import start_recorder
        self.profile = profile
        self.result_record = None
        self.setWindowTitle("Gravando no navegador")
        self.resize(560, 360)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 18)
        lay.setSpacing(12)
        lay.addWidget(_section_title("Gravando… faça a consulta no navegador que abriu",
                                     f"{profile.name} · {profile.base_url}"))
        lay.addWidget(info_box(
            "<b>1.</b> Navegue até a tela (menu, abas).<br>"
            "<b>2.</b> Preencha os filtros que você sempre usa.<br>"
            "<b>3.</b> Clique em <b>Exportar Excel</b> (ou no botão de download).<br>"
            "<b>4.</b> <b>Feche o navegador</b> — os passos aparecem aqui automaticamente.<br><br>"
            "Dica: se a tela pedir login, pode fazer — o RPA Hub remove esses passos e não guarda a senha."))
        self.status = label("Abrindo o navegador…", "Secondary")
        lay.addWidget(self.status)
        lay.addStretch()
        row = QHBoxLayout()
        row.addStretch()
        cancel = button("Cancelar gravação")
        cancel.clicked.connect(self._cancel)
        row.addWidget(cancel)
        lay.addLayout(row)
        try:
            self.proc, self.out = start_recorder(profile)
        except Exception as exc:  # noqa: BLE001
            self.proc, self.out = None, None
            self.status.setText(f"Não consegui abrir o gravador: {exc}")
            return
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(500)
        self._ticks = 0

    def _poll(self) -> None:
        self._ticks += 1
        if self.proc is None:
            return
        if self.proc.poll() is None:
            if self._ticks == 6:
                self.status.setText("Gravando… feche o navegador quando terminar.")
            return
        self.timer.stop()
        from ..mes.recorder import parse_codegen
        code = self.out.read_text(encoding="utf-8", errors="ignore") if self.out and self.out.exists() else ""
        if not code.strip():
            self.status.setText("Nada foi gravado (o navegador fechou sem ações ou o gravador falhou). "
                                "Confira se o navegador escolhido no perfil está instalado.")
            return
        self.result_record = parse_codegen(code, self.profile)
        self.accept()

    def _cancel(self) -> None:
        if getattr(self, "proc", None) is not None and self.proc.poll() is None:
            self.proc.kill()
        self.reject()


# =========================================================================== editor

class PasteVbsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Colar gravação do SAP")
        self.resize(760, 520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.addWidget(_section_title("Cole o conteúdo do script gravado",
                                     "Abra o .vbs no Bloco de Notas, copie tudo e cole aqui. "
                                     "Os passos serão adicionados ao final da lista."))
        self.text = QPlainTextEdit()
        self.text.setStyleSheet(f"font-family:{T.MONO}; font-size:9pt;")
        self.text.setPlaceholderText('session.findById("wnd[0]/tbar[0]/okcd").text = "/nMB52"\n'
                                     'session.findById("wnd[0]").sendVKey 0\n…')
        lay.addWidget(self.text, 1)
        row = QHBoxLayout()
        row.addStretch()
        c = button("Cancelar")
        c.clicked.connect(self.reject)
        ok = button("Importar passos", "upload", "Primary")
        ok.clicked.connect(self.accept)
        row.addWidget(c)
        row.addWidget(ok)
        lay.addLayout(row)


class RobotEditor(QDialog):
    SECTIONS = [("Geral", "bot"), ("Passos", "layers"), ("Extração e tratamento", "table"),
                ("Destino dos dados", "database"), ("Agendamento", "calendar")]

    def __init__(self, ctx: AppContext, robot: Robot, is_new: bool = False, parent=None,
                 start_tab: int = 0, notes: list[str] | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self.robot = Robot.from_dict(robot.to_dict())
        self.is_new = is_new
        self.test_df = None
        self.raw_df = None            # último teste ANTES da escolha de colunas (todas as colunas)
        self.raw_cols: list[str] = []
        self.col_rules: list[ColumnRule] = []
        self.col_new = "ignore"
        self.setWindowTitle(("Novo robô" if is_new else "Editar robô") + f" — {robot.name}")
        self.resize(1180, 780)
        self.setMinimumSize(980, 640)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- navegação lateral
        nav_frame = QFrame()
        nav_frame.setObjectName("Sidebar")
        nav_frame.setFixedWidth(230)
        nl = QVBoxLayout(nav_frame)
        nl.setContentsMargins(14, 20, 14, 16)
        nl.addWidget(label("Construtor de robô", "H3"))
        self.nav_name = label(robot.name, "Small", wrap=True)
        nl.addWidget(self.nav_name)
        nl.addSpacing(12)
        self.nav = QListWidget()
        self.nav.setStyleSheet("QListWidget { background: transparent; border: none; }"
                               f"QListWidget::item {{ padding: 10px; color: {T.TEXT_2}; }}"
                               f"QListWidget::item:selected {{ background:{T.ACCENT_SOFT}; color:{T.TEXT}; }}")
        self.nav.setIconSize(QSize(18, 18))
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for i, (name, ic) in enumerate(self.SECTIONS):
            it = QListWidgetItem(icons.icon(ic, T.TEXT_2), f"  {i + 1}.  {name}")
            self.nav.addItem(it)
        nl.addWidget(self.nav, 1)
        nl.addWidget(info_box("Use <b>Testar</b> para rodar com a janela do SAP visível, ver o "
                              "passo a passo e conferir os dados — sem gravar nada."))
        root.addWidget(nav_frame)

        # ---- conteúdo
        right = QVBoxLayout()
        right.setContentsMargins(26, 22, 26, 16)
        right.setSpacing(12)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._scroll(self._build_general()))
        self.stack.addWidget(self._build_steps())
        self.stack.addWidget(self._scroll(self._build_extract()))
        self.stack.addWidget(self._scroll(self._build_output()))
        self.stack.addWidget(self._scroll(self._build_schedule()))
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        right.addWidget(self.stack, 1)

        # ---- log do teste
        self.test_panel = QFrame()
        self.test_panel.setObjectName("Card")
        tl = QVBoxLayout(self.test_panel)
        tl.setContentsMargins(12, 8, 12, 8)
        th = QHBoxLayout()
        th.addWidget(label("Execução de teste", "H3"))
        self.test_status = label("", "Small")
        th.addWidget(self.test_status)
        th.addStretch()
        self.btn_test_data = button("Ver dados", "table")
        self.btn_test_data.setVisible(False)
        self.btn_test_data.clicked.connect(self._show_test_data)
        th.addWidget(self.btn_test_data)
        tl.addLayout(th)
        self.test_log = QPlainTextEdit()
        self.test_log.setReadOnly(True)
        self.test_log.setFixedHeight(120)
        self.test_log.setStyleSheet(f"font-family:{T.MONO}; font-size:9pt; background:{T.BG}; border:none;")
        tl.addWidget(self.test_log)
        self.test_panel.setVisible(False)
        right.addWidget(self.test_panel)

        foot = QHBoxLayout()
        self.btn_test = button("Testar", "eye")
        self.btn_test.setToolTip("Executa com a janela do SAP visível e mostra os dados — não grava nada")
        self.btn_test.clicked.connect(self._test)
        foot.addWidget(self.btn_test)
        foot.addStretch()
        cancel = button("Cancelar")
        cancel.clicked.connect(self.reject)
        save = button("Salvar robô", "check", "Primary")
        save.clicked.connect(self._save)
        foot.addWidget(cancel)
        foot.addWidget(save)
        right.addLayout(foot)
        root.addLayout(right, 1)

        self._load()
        self.nav.setCurrentRow(start_tab)
        if notes:
            self.steps_note.setText(" ".join(notes))
            self.steps_note.parentWidget().setVisible(True)

        ctx.runner.log.connect(self._on_log)
        ctx.runner.finished.connect(self._on_finished)
        ctx.runner.data.connect(self._on_data)
        ctx.runner.source.connect(self._on_source)

    def done(self, r: int) -> None:  # desconecta sinais ao fechar
        for sig, slot in ((self.ctx.runner.log, self._on_log),
                          (self.ctx.runner.finished, self._on_finished),
                          (self.ctx.runner.data, self._on_data),
                          (self.ctx.runner.source, self._on_source)):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        super().done(r)

    @staticmethod
    def _scroll(w: QWidget) -> QScrollArea:
        s = QScrollArea()
        s.setWidgetResizable(True)
        s.setWidget(w)
        return s

    # ------------------------------------------------------------------ seções
    def _build_general(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 10, 0)
        lay.addWidget(_section_title("Informações gerais", "Identificação do robô e em qual sistema ele roda."))
        card = Card()
        form = QFormLayout()
        form.setSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.f_name = QLineEdit()
        self.f_name.textChanged.connect(lambda t: self.nav_name.setText(t))
        self.f_desc = QLineEdit()
        self.f_desc.setPlaceholderText("ex.: Estoque MB52 da planta 1000 para o painel de PCP")
        self.f_system = QComboBox()
        self.f_system.addItem("SAP (SAP GUI)", "SAP")
        self.f_system.addItem("MES / GMES (web)", "MES")
        self.f_profile = QComboBox()
        self._current_system = "SAP"
        self.f_minutes = QSpinBox()
        self.f_minutes.setRange(0, 600)
        self.f_minutes.setSuffix(" min")
        self.f_enabled = QCheckBox("Robô ativo (agendamento liga/desliga por aqui)")
        self.f_code = QLineEdit()
        self.f_code.setMaxLength(30)
        self.f_code.setPlaceholderText("automático (ex.: SAP-001)")
        self.f_owner = QLineEdit()
        self.f_owner.setMaxLength(100)
        self.f_owner.setPlaceholderText("quem cuida deste robô (aparece no monitoramento)")
        form.addRow("Nome", self.f_name)
        form.addRow("Código", _with_hint(
            self.f_code, "Identifica o robô na intranet e nos logs (ex.: SAP-001). Único neste agente — "
                         "deixe vazio para gerar sozinho."))
        form.addRow("Responsável", self.f_owner)
        form.addRow("Descrição", self.f_desc)
        form.addRow("Sistema", self.f_system)
        self.f_profile_label = label("Conexão SAP")
        form.addRow(self.f_profile_label, self.f_profile)
        form.addRow("Tempo manual", _with_hint(
            self.f_minutes, "Quanto tempo uma pessoa levaria para fazer essa coleta à mão "
                            "(abrir, filtrar, exportar, tratar). Usado no indicador de tempo economizado."))
        form.addRow("", self.f_enabled)
        card.lay.addLayout(form)
        lay.addWidget(card)

        conc = Card()
        conc.lay.addWidget(label("Execução junto com outros robôs", "H3"))
        conc.lay.addWidget(label(
            "Por padrão os robôs rodam em paralelo sem se atrapalhar: cada um usa a própria janela do "
            "SAP e grava na própria tabela. Se passar do limite, o excedente espera na fila sozinho.",
            "Small", wrap=True))
        f3 = QFormLayout()
        f3.setSpacing(12)
        f3.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.f_group = QComboBox()
        self.f_group.setEditable(True)
        self.f_group.addItem("")
        groups = sorted({r.exclusive_group.strip() for r in self.ctx.store.robots
                         if r.exclusive_group.strip()})
        self.f_group.addItems(groups)
        self.f_group.lineEdit().setPlaceholderText("opcional — ex.: estoque, transacao_pesada")
        f3.addRow("Fila exclusiva", _with_hint(
            self.f_group,
            "Robôs com o <b>mesmo nome de fila</b> nunca rodam ao mesmo tempo: um espera o outro terminar. "
            "Use para robôs que dependem um do outro, que usam uma transação pesada ou gravam na mesma tabela."))
        self.f_timeout = QSpinBox()
        self.f_timeout.setRange(1, 600)
        self.f_timeout.setSuffix(" min")
        f3.addRow("Tempo máximo", _with_hint(
            self.f_timeout,
            "Se o robô travar (pop-up inesperado, SAP sem responder) e passar desse tempo, ele é interrompido, "
            "a janela SAP dele é fechada e a vaga é liberada — os outros robôs não ficam presos esperando."))
        self.f_retries = QSpinBox()
        self.f_retries.setRange(0, 3)
        self.f_retries.setSuffix(" vez(es)")
        self.f_retries.setSpecialValueText("não tentar de novo")
        f3.addRow("Se falhar", _with_hint(
            self.f_retries,
            "Falha passageira (rede, sistema lento, tela que demorou) → tenta de novo após 20 s. "
            "Senha errada ou configuração errada não são repetidas."))
        conc.lay.addLayout(f3)
        lay.addWidget(conc)
        lay.addStretch()
        return w

    def _build_steps(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        title = _section_title("Passos no SAP",
                               "O que o robô faz na tela, em ordem. Depois do último passo "
                               "ele extrai os dados automaticamente.")
        self.steps_title = title.findChildren(QLabel)[0]
        lay.addWidget(title)
        note = info_box("", "Banner", "alert")
        self.steps_note = note.findChildren(QLabel)[-1]
        note.setVisible(False)
        lay.addWidget(note)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        add = QToolButton()
        add.setText("  Adicionar passo")
        add.setIcon(icons.icon("plus", "#ffffff"))
        add.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        add.setStyleSheet(f"QToolButton {{ background:{T.ACCENT}; color:white; border-radius:8px; "
                          "padding:7px 12px; font-weight:600; } QToolButton::menu-indicator { image:none; }")
        self.add_menu = QMenu(add)
        add.setMenu(self.add_menu)
        bar.addWidget(add)
        self.btn_vbs = button("Importar .vbs", "upload")
        self.btn_vbs.clicked.connect(self._import_vbs)
        self.btn_paste = button("Colar gravação", "copy")
        self.btn_paste.clicked.connect(self._paste_vbs)
        self.btn_record = button("Gravar no navegador", "eye", "", "Abre o navegador: você clica no sistema "
                                 "e os cliques viram passos")
        self.btn_record.clicked.connect(self._record_web)
        self.btn_import_py = button("Importar gravação", "upload", "", "Arquivo .py gerado pelo gravador do "
                                    "Playwright (playwright codegen)")
        self.btn_import_py.clicked.connect(self._import_py)
        for b in (self.btn_vbs, self.btn_paste, self.btn_record, self.btn_import_py):
            bar.addWidget(b)
        var_btn = QToolButton()
        var_btn.setText("  Inserir variável de data")
        var_btn.setIcon(icons.icon("calendar", T.TEXT_2))
        var_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        var_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        var_btn.setToolTip("Insere no Valor do passo selecionado. Formato da data conforme o perfil SAP.")
        var_btn.setStyleSheet(f"QToolButton {{ background:{T.RAISED}; border:1px solid {T.BORDER_STRONG}; "
                              "border-radius:8px; padding:7px 12px; } QToolButton::menu-indicator { image:none; }")
        vmenu = QMenu(var_btn)
        for var, desc in VARIABLE_HELP:
            act = vmenu.addAction(f"{var}   —   {desc}")
            act.triggered.connect(lambda _=False, v=var: self._insert_var(v))
        var_btn.setMenu(vmenu)
        bar.addWidget(var_btn)
        bar.addStretch()
        for ic, tip, fn in (("up", "Subir", lambda: self._move(-1)), ("down", "Descer", lambda: self._move(1)),
                            ("copy", "Duplicar", self._dup_step), ("trash", "Remover", self._del_step)):
            b = button("", ic, "Ghost", tip)
            b.clicked.connect(fn)
            bar.addWidget(b)
        lay.addLayout(bar)

        body = QHBoxLayout()
        body.setSpacing(12)
        self.tbl = QTableWidget(0, 7)
        self.tbl.setHorizontalHeaderLabels(["", "Tipo", "Elemento (ID no SAP)", "Propriedade", "Valor",
                                            "Descrição", "Opcional"])
        opt_head = self.tbl.horizontalHeaderItem(6)
        if opt_head is not None:
            opt_head.setToolTip("Passo opcional: se o elemento não aparecer em 3 s, o robô pula o passo em vez "
                                "de falhar. Use para avisos/pop-ups que aparecem só às vezes.")
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hh.setStretchLastSection(False)
        for col, width in ((0, 34), (1, 178), (3, 100), (4, 170), (5, 170), (6, 72)):
            self.tbl.setColumnWidth(col, width)
        hh.moveSection(4, 2)   # visual: Tipo | Valor | Elemento | Propriedade | Descrição
        self.tbl.verticalHeader().setDefaultSectionSize(34)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl.currentCellChanged.connect(lambda r, *_: self._show_hint(r))
        body.addWidget(self.tbl, 1)
        lay.addLayout(body, 1)
        self.hint = label("", "Small", wrap=True)
        lay.addWidget(self.hint)
        return w

    def _build_extract(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 10, 0)
        lay.addWidget(_section_title("Extração e tratamento",
                                     "Como o robô lê o resultado da tela e o que ele já arruma antes de salvar."))
        card = Card()
        card.lay.addWidget(label("Método de leitura", "H3"))
        self.ex_group = QButtonGroup(self)
        descs = {
            "auto": "Detecta grade ALV, table control ou lista e escolhe o melhor caminho.",
            "grid_export": "Exporta a grade para arquivo temporário e lê. Ideal para muitas linhas.",
            "grid_direct": "Lê célula a célula, sem arquivo. Bom para resultados pequenos.",
            "list_pc": "Para relatórios em lista (tela branca com texto) — usa o %pc do SAP.",
            "table": "Tabelas de tela com rolagem (ex.: itens de um documento).",
            "none": "Só executa ações no SAP, sem coletar dados.",
        }
        web_descs = {
            "auto": "Usa o Excel/CSV baixado no passo 'Clicar e baixar arquivo'. Sem download, lê a "
                    "tabela da página.",
            "web_table": "Lê uma tabela HTML da tela (informe o seletor abaixo ou deixe vazio para a primeira).",
            "none": "Só executa ações no sistema, sem coletar dados.",
        }
        self.ex_boxes: dict[str, QWidget] = {}
        n = 0
        for system, methods, texts in (("SAP", EXTRACT_METHODS, descs),
                                       ("MES", WEB_EXTRACT_METHODS, web_descs)):
            box = QWidget()
            grid = QGridLayout(box)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(18)
            grid.setVerticalSpacing(4)
            for i, (key, name) in enumerate(methods.items()):
                rb = QRadioButton(name)
                rb.setProperty("key", key)
                rb.setProperty("system", system)
                self.ex_group.addButton(rb, n)
                n += 1
                grid.addWidget(rb, (i // 2) * 2, i % 2)
                d = label(texts[key], "Small", wrap=True)
                d.setContentsMargins(26, 0, 0, 8)
                grid.addWidget(d, (i // 2) * 2 + 1, i % 2)
            self.ex_boxes[system] = box
            card.lay.addWidget(box)
        form = QFormLayout()
        form.setSpacing(10)
        self.ex_target = QLineEdit()
        self.ex_target.setPlaceholderText("vazio = detectar automaticamente  (ex.: wnd[0]/usr/cntlGRID1/shellcont/shell)")
        self.ex_max = QSpinBox()
        self.ex_max.setRange(0, 5_000_000)
        self.ex_max.setSingleStep(1000)
        self.ex_max.setSpecialValueText("sem limite")
        self.ex_target_label = label("ID da grade/tabela")
        form.addRow(self.ex_target_label, self.ex_target)
        form.addRow("Máximo de linhas", self.ex_max)
        card.lay.addLayout(form)
        lay.addWidget(card)

        card2 = Card()
        card2.lay.addWidget(label("Tratamento automático", "H3"))
        card2.lay.addWidget(label("O que hoje é feito à mão no Excel depois de exportar.", "Small"))
        self.ex_numbers = QCheckBox("Converter números do SAP (1.234,56 · 150- negativo) — mantém códigos com zero à esquerda como texto")
        self.ex_dates = QCheckBox("Converter datas (23.11.2026 → data de verdade)")
        self.ex_strip = QCheckBox("Remover espaços extras")
        self.ex_empty = QCheckBox("Remover colunas totalmente vazias")
        for c in (self.ex_numbers, self.ex_dates, self.ex_strip, self.ex_empty):
            card2.lay.addWidget(c)
        lay.addWidget(card2)
        lay.addStretch()
        return w

    def _build_output(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 10, 0)
        lay.addWidget(_section_title("Destino dos dados",
                                     "Escolha Excel, MySQL ou os dois. Cada robô grava na sua própria tabela."))
        # ---- Colunas (estilo Power Query)
        cc = Card()
        h = QHBoxLayout()
        ic = label()
        ic.setPixmap(icons.pixmap("table", T.ACCENT, 20))
        h.addWidget(ic)
        t = label("Colunas que serão salvas")
        t.setStyleSheet("font-weight:600;")
        h.addWidget(t)
        h.addStretch()
        self.o_cols_reset = button("Usar todas", "refresh", "",
                                   "Volta ao padrão: salva todas as colunas, com o nome original")
        self.o_cols_reset.clicked.connect(self._reset_columns)
        self.o_cols_btn = button("Escolher colunas…", "table", "Primary",
                                 "Escolha quais colunas salvar, o nome de cada uma e o tipo")
        self.o_cols_btn.clicked.connect(self._edit_columns)
        h.addWidget(self.o_cols_reset)
        h.addWidget(self.o_cols_btn)
        cc.lay.addLayout(h)
        self.o_cols_summary = label("", "Small", wrap=True)
        self.o_cols_summary.setTextFormat(Qt.TextFormat.RichText)
        cc.lay.addWidget(self.o_cols_summary)
        self.o_cols_excel = QCheckBox("Aplicar também no Excel")
        self.o_cols_excel.setToolTip("Desmarcado: o Excel recebe todas as colunas e só o banco fica com as escolhidas")
        cc.lay.addWidget(self.o_cols_excel)
        lay.addWidget(cc)
        # ---- Excel
        xl = Card()
        h = QHBoxLayout()
        ic = label()
        ic.setPixmap(icons.pixmap("sheet", T.SUCCESS, 20))
        h.addWidget(ic)
        self.o_excel = QCheckBox("Salvar em Excel (.xlsx)")
        self.o_excel.setStyleSheet("font-weight:600;")
        h.addWidget(self.o_excel)
        h.addStretch()
        xl.lay.addLayout(h)
        self.xl_body = QWidget()
        f = QFormLayout(self.xl_body)
        f.setContentsMargins(28, 4, 0, 0)
        f.setSpacing(10)
        row = QHBoxLayout()
        self.o_folder = QLineEdit()
        self.o_folder.setPlaceholderText(f"padrão: {self.ctx.store.settings.default_excel_folder or default_export_dir()}")
        browse = button("", "folder", "", "Escolher pasta")
        browse.clicked.connect(self._pick_folder)
        row.addWidget(self.o_folder, 1)
        row.addWidget(browse)
        f.addRow("Pasta", row)
        self.o_file = QLineEdit()
        self.o_file.setToolTip("Variáveis: {robo} {data} {hora} {hoje} …")
        f.addRow("Nome do arquivo", self.o_file)
        self.o_overwrite = QCheckBox("Arquivo fixo — sobrescreve a cada coleta (ideal para Power BI / "
                                     "planilhas vinculadas). Use um nome sem {hora}.")
        f.addRow("", self.o_overwrite)
        self.o_preview = label("", "Mono")
        # caminho longo (pasta de rede) não pode alargar a tela e esconder os botões: corta e mostra na dica
        self.o_preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.o_preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        f.addRow("Exemplo", self.o_preview)
        xl.lay.addWidget(self.xl_body)
        lay.addWidget(xl)
        # ---- MySQL
        db = Card()
        h = QHBoxLayout()
        ic = label()
        ic.setPixmap(icons.pixmap("database", T.INFO, 20))
        h.addWidget(ic)
        self.o_mysql = QCheckBox("Gravar direto no MySQL")
        self.o_mysql.setStyleSheet("font-weight:600;")
        h.addWidget(self.o_mysql)
        h.addStretch()
        db.lay.addLayout(h)
        self.db_body = QWidget()
        f2 = QFormLayout(self.db_body)
        f2.setContentsMargins(28, 4, 0, 0)
        f2.setSpacing(10)
        self.o_db = QComboBox()
        for p in self.ctx.store.mysql_profiles:
            self.o_db.addItem(f"{p.name}  ·  {p.user}@{p.host}/{p.database}", p.id)
        if not self.ctx.store.mysql_profiles:
            self.o_db.addItem("— cadastre um banco em Conexões —", "")
        f2.addRow("Banco", self.o_db)
        self.o_table = QLineEdit()
        self.o_table.setPlaceholderText("ex.: sap_estoque_mb52")
        f2.addRow("Tabela", self.o_table)
        self.o_table_hint = label("", "Small")
        f2.addRow("", self.o_table_hint)
        self.o_mode = QComboBox()
        for k, v in MYSQL_MODES.items():
            self.o_mode.addItem(v, k)
        mode_box = QVBoxLayout()
        mode_box.setSpacing(4)
        mode_box.addWidget(self.o_mode)
        self.o_mode_hint = label("", "Small", wrap=True)
        mode_box.addWidget(self.o_mode_hint)
        f2.addRow("Modo", mode_box)
        krow = QHBoxLayout()
        self.o_keys = QLineEdit()
        self.o_keys.setPlaceholderText("colunas que identificam a linha, ex.: material, centro, deposito")
        self.o_keys_pick = button("Escolher…", "table", "", "Lista as colunas da última execução de teste")
        self.o_keys_pick.clicked.connect(self._pick_keys)
        krow.addWidget(self.o_keys, 1)
        krow.addWidget(self.o_keys_pick)
        f2.addRow("Chaves", krow)
        self.o_missing = QComboBox()
        self.o_missing.addItem("Manter na tabela (ficam com a data da última coleta em coletado_em)", "keep")
        self.o_missing.addItem("Apagar da tabela (a tabela espelha exatamente o SAP)", "delete")
        f2.addRow("Linhas que sumiram", self.o_missing)
        self.o_ts = QCheckBox("Adicionar coluna coletado_em (data/hora da coleta)")
        f2.addRow("", self.o_ts)
        self.o_history = QCheckBox("Também guardar histórico — cada coleta é acumulada em <tabela>_historico")
        f2.addRow("", self.o_history)
        self.o_retention = QComboBox()
        for months, text in ((0, "Para sempre (nunca apagar)"), (6, "6 meses"), (12, "1 ano"),
                             (24, "2 anos"), (36, "3 anos")):
            self.o_retention.addItem(text, months)
        f2.addRow("Guardar histórico por", self.o_retention)
        db.lay.addWidget(self.db_body)
        db.lay.addWidget(info_box(
            "A tabela é <b>criada automaticamente</b> na primeira execução, com tipos corretos "
            "(número, data, texto) e as colunas escolhidas acima. Nomes de coluna viram "
            "<span style='font-family:Consolas'>snake_case</span> sem acento. Se você mudar as colunas "
            "de uma tabela que já existe, as novas são adicionadas e as antigas ficam no banco (vazias "
            "daqui para frente)."))
        lay.addWidget(db)
        lay.addStretch()

        self.o_excel.toggled.connect(self.xl_body.setEnabled)
        self.o_mysql.toggled.connect(self.db_body.setEnabled)
        self.o_mysql.toggled.connect(self._suggest_table)
        self.o_db.currentIndexChanged.connect(self._update_preview)
        self.o_file.textChanged.connect(self._update_preview)
        self.o_folder.textChanged.connect(self._update_preview)
        self.o_table.textChanged.connect(self._update_preview)
        self.o_mode.currentIndexChanged.connect(self._update_keys)
        self.o_history.toggled.connect(self._update_keys)
        return w

    def _build_schedule(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 10, 0)
        lay.addWidget(_section_title("Agendamento",
                                     "Deixe o robô atualizar os dados sozinho durante o dia. "
                                     "O RPA Hub precisa estar aberto (pode ficar minimizado na bandeja)."))
        # ---- atalhos
        quick = Card()
        quick.lay.addWidget(label("Exemplos rápidos", "H3"))
        qrow = QHBoxLayout()
        qrow.setSpacing(6)
        presets = [
            ("A cada 20 min", dict(mode="interval", interval_min=20, weekdays=list(range(5)))),
            ("A cada 4 horas", dict(mode="interval", interval_min=240, weekdays=list(range(7)))),
            ("1× por dia às 07:00", dict(mode="times", times="07:00", weekdays=list(range(5)))),
            ("Seg, Qua e Sex 07:00", dict(mode="times", times="07:00", weekdays=[0, 2, 4])),
            ("Toda segunda 07:00", dict(mode="times", times="07:00", weekdays=[0])),
            ("A cada 3 dias", dict(mode="days", every_days=3, times="07:00")),
            ("Todo dia 1º do mês", dict(mode="monthly", month_days="1", times="07:00")),
        ]
        for text, cfg in presets:
            b = QPushButton(text)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet("padding:4px 10px; font-size:8.5pt; border-radius:10px;")
            b.clicked.connect(lambda _=False, c=cfg: self._apply_preset(c))
            qrow.addWidget(b)
        qrow.addStretch()
        quick.lay.addLayout(qrow)
        lay.addWidget(quick)

        # ---- modo
        card = Card()
        card.lay.addWidget(label("Quando executar", "H3"))
        self.s_group = QButtonGroup(self)
        self.s_modes = list(SCHEDULE_MODES)
        mode_texts = {
            "manual": "Manual — só quando eu clicar em Executar",
            "interval": "Repetir a cada X minutos ou horas (dentro de um horário)",
            "times": "Em horários fixos, nos dias da semana que eu escolher",
            "days": "A cada N dias (ex.: a cada 2, 3, 15 dias)",
            "monthly": "Mensal — em dias específicos do mês (ex.: 1, 15, último)",
        }
        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        for i, key in enumerate(self.s_modes):
            rb = QRadioButton(mode_texts[key])
            self.s_group.addButton(rb, i)
            grid.addWidget(rb, i % 3, i // 3)
        card.lay.addLayout(grid)
        lay.addWidget(card)

        # ---- detalhes
        det = Card()
        det.lay.addWidget(label("Detalhes", "H3"))
        form = QFormLayout()
        form.setSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.w_interval = QWidget()
        iv = QHBoxLayout(self.w_interval)
        iv.setContentsMargins(0, 0, 0, 0)
        self.s_every = QSpinBox()
        self.s_every.setRange(5, 1440)
        self.s_unit = QComboBox()
        self.s_unit.addItem("minutos", 1)
        self.s_unit.addItem("horas", 60)
        self.s_unit.currentIndexChanged.connect(self._unit_changed)
        self.s_start = QTimeEdit()
        self.s_end = QTimeEdit()
        for te in (self.s_start, self.s_end):
            te.setDisplayFormat("HH:mm")
        for wdg in (label("a cada"), self.s_every, self.s_unit, label("   entre"), self.s_start,
                    label("e"), self.s_end):
            iv.addWidget(wdg)
        iv.addStretch()
        form.addRow("Intervalo", self.w_interval)

        self.w_daysn = QWidget()
        dv = QHBoxLayout(self.w_daysn)
        dv.setContentsMargins(0, 0, 0, 0)
        self.s_ndays = QSpinBox()
        self.s_ndays.setRange(1, 365)
        self.s_ndays.setSuffix(" dias")
        self.s_anchor = QDateEdit()
        self.s_anchor.setCalendarPopup(True)
        self.s_anchor.setDisplayFormat("dd/MM/yyyy")
        for wdg in (label("a cada"), self.s_ndays, label("   começando em"), self.s_anchor):
            dv.addWidget(wdg)
        dv.addStretch()
        form.addRow("Frequência", self.w_daysn)

        self.s_mdays = QLineEdit()
        self.s_mdays.setPlaceholderText("ex.: 1, 15, U   (U = último dia do mês)")
        form.addRow("Dias do mês", self.s_mdays)

        self.s_list = QLineEdit()
        self.s_list.setPlaceholderText("ex.: 07:00   ou vários: 07:00, 10:00, 13:30, 16:00")
        form.addRow("Horário(s)", self.s_list)

        self.w_week = QWidget()
        wv = QHBoxLayout(self.w_week)
        wv.setContentsMargins(0, 0, 0, 0)
        wv.setSpacing(4)
        self.s_wd_buttons: list[QPushButton] = []
        for i, name in enumerate(WEEKDAY_NAMES):
            b = QPushButton(name)
            b.setCheckable(True)
            b.setFixedWidth(52)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(f"QPushButton {{ padding:5px 0; border-radius:8px; }}"
                            f"QPushButton:checked {{ background:{T.ACCENT}; border-color:{T.ACCENT}; "
                            "color:white; font-weight:600; }")
            b.toggled.connect(self._update_next)
            self.s_wd_buttons.append(b)
            wv.addWidget(b)
        wv.addSpacing(10)
        for text, days in (("Dias úteis", range(5)), ("Todos", range(7))):
            lb = button(text, "", "Ghost")
            lb.clicked.connect(lambda _=False, d=list(days): self._set_weekdays(d))
            wv.addWidget(lb)
        wv.addStretch()
        form.addRow("Dias da semana", self.w_week)
        det.lay.addLayout(form)
        self.s_form = form
        self.s_catch = QCheckBox("Se o computador/app estiver desligado no horário, executar assim que "
                                 "abrir (no mesmo dia)")
        det.lay.addWidget(self.s_catch)
        self.det_card = det
        lay.addWidget(det)

        # ---- próximas
        nxt = Card()
        nxt.lay.addWidget(label("Próximas execuções", "H3"))
        self.s_next = label("", "Secondary", wrap=True)
        self.s_next.setStyleSheet(f"font-family:{T.MONO}; font-size:9.5pt;")
        nxt.lay.addWidget(self.s_next)
        lay.addWidget(nxt)
        lay.addStretch()

        self.s_group.idToggled.connect(lambda *_: self._update_next())
        for sig in (self.s_every.valueChanged, self.s_list.textChanged, self.s_start.timeChanged,
                    self.s_end.timeChanged, self.s_ndays.valueChanged, self.s_anchor.dateChanged,
                    self.s_mdays.textChanged, self.s_catch.toggled, self.s_unit.currentIndexChanged):
            sig.connect(lambda *_: self._update_next())
        return w

    def _unit_changed(self) -> None:
        if self.s_unit.currentData() == 60:
            self.s_every.setRange(1, 168)
            self.s_every.setSingleStep(1)
        else:
            self.s_every.setRange(5, 1440)
            self.s_every.setSingleStep(5)

    def _set_weekdays(self, days: list[int]) -> None:
        for i, b in enumerate(self.s_wd_buttons):
            b.blockSignals(True)
            b.setChecked(i in days)
            b.blockSignals(False)
        self._update_next()

    def _set_interval(self, minutes: int) -> None:
        if minutes >= 60 and minutes % 60 == 0:
            self.s_unit.setCurrentIndex(1)
            self.s_every.setValue(minutes // 60)
        else:
            self.s_unit.setCurrentIndex(0)
            self.s_every.setValue(minutes)

    def _apply_preset(self, cfg: dict) -> None:
        mode = cfg["mode"]
        self.s_group.button(self.s_modes.index(mode)).setChecked(True)
        if "interval_min" in cfg:
            self._set_interval(cfg["interval_min"])
        if "times" in cfg:
            self.s_list.setText(cfg["times"])
        if "weekdays" in cfg:
            self._set_weekdays(cfg["weekdays"])
        if "every_days" in cfg:
            self.s_ndays.setValue(cfg["every_days"])
        if "month_days" in cfg:
            self.s_mdays.setText(cfg["month_days"])
        if mode != "manual" and not self.f_enabled.isChecked():
            self.f_enabled.setChecked(True)
        self._update_next()

    # ------------------------------------------------------------------ load / collect
    # ------------------------------------------------------------------ sistema (SAP / MES)
    def _system(self) -> str:
        return getattr(self, "_current_system", "SAP")

    def _types(self) -> dict[str, str]:
        return WEB_STEP_TYPES if self._system() == "MES" else STEP_TYPES

    def _cols(self, t: str) -> tuple[bool, bool, bool]:
        table = WEB_TYPE_COLUMNS if self._system() == "MES" else TYPE_COLUMNS
        return table.get(t, (True, True, True))

    def _hint_for(self, t: str) -> str:
        return (WEB_TYPE_HINTS if self._system() == "MES" else TYPE_HINTS).get(t, "")

    def _on_system_combo(self) -> None:
        new = self.f_system.currentData() or "SAP"
        if new == self._system():
            return
        if self.tbl.rowCount() and QMessageBox.question(
                self, "Trocar sistema",
                "Os passos do SAP e do MES são diferentes. Trocar o sistema apaga os passos atuais. Continuar?") \
                != QMessageBox.StandardButton.Yes:
            self.f_system.blockSignals(True)
            self.f_system.setCurrentIndex(self.f_system.findData(self._system()))
            self.f_system.blockSignals(False)
            return
        self.tbl.setRowCount(0)
        self._apply_system(new)
        if new == "MES":
            self._add_step(Step("goto", "", "/", "", "Abrir página inicial"), select=False)
        for b in self.ex_group.buttons():
            if b.property("system") == new and b.property("key") == "auto":
                b.setChecked(True)

    def _apply_system(self, system: str, profile_id: str = "") -> None:
        self._current_system = system
        is_mes = system == "MES"
        # conexões
        self.f_profile.clear()
        profiles = self.ctx.store.profiles_for(system)
        for p in profiles:
            if is_mes:
                self.f_profile.addItem(f"{p.name}  ·  {p.base_url}  ·  {p.user}", p.id)
            else:
                self.f_profile.addItem(f"{p.name}  ·  {p.connection}  ·  {p.client}/{p.user}", p.id)
        if not profiles:
            self.f_profile.addItem(f"— cadastre uma conexão {system} em Conexões —", "")
        if profile_id:
            self.f_profile.setCurrentIndex(max(self.f_profile.findData(profile_id), 0))
        self.f_profile_label.setText("Conexão MES" if is_mes else "Conexão SAP")
        # passos
        self.steps_title.setText("Passos no MES (navegador)" if is_mes else "Passos no SAP")
        self.add_menu.clear()
        for key, name in self._types().items():
            act = self.add_menu.addAction(name)
            if is_mes:
                act.triggered.connect(lambda _=False, k=key: self._add_step(
                    Step(k, "", "Enter" if k == "press" else "", "")))
            else:
                act.triggered.connect(lambda _=False, k=key: self._add_step(
                    Step(k, "wnd[0]" if k == "vkey" else "", "8" if k == "vkey" else "",
                         "text" if k == "set" else "")))
        self.btn_vbs.setVisible(not is_mes)
        self.btn_paste.setVisible(not is_mes)
        self.btn_record.setVisible(is_mes)
        self.btn_import_py.setVisible(is_mes)
        self.tbl.setHorizontalHeaderItem(2, QTableWidgetItem("Elemento (seletor)" if is_mes
                                                             else "Elemento (ID no SAP)"))
        self.tbl.setColumnHidden(3, is_mes)   # "Propriedade" não existe na web
        # extração
        for s, box in self.ex_boxes.items():
            box.setVisible(s == system)
        self.ex_target_label.setText("Seletor da tabela" if is_mes else "ID da grade/tabela")
        self.ex_target.setPlaceholderText("vazio = primeira tabela da página  (ex.: #resultado)" if is_mes else
                                          "vazio = detectar automaticamente  (ex.: wnd[0]/usr/cntlGRID1/shellcont/shell)")

    def _load(self) -> None:
        r = self.robot
        self.f_name.setText(r.name)
        self.f_code.setText(r.code)
        self.f_owner.setText(r.owner)
        self.f_desc.setText(r.description)
        system = r.system if r.system in ("SAP", "MES") else "SAP"
        self.f_system.blockSignals(True)
        self.f_system.setCurrentIndex(self.f_system.findData(system))
        self.f_system.blockSignals(False)
        self._apply_system(system, r.profile_id)
        self.f_system.currentIndexChanged.connect(self._on_system_combo)
        self.f_minutes.setValue(r.manual_minutes)
        self.f_enabled.setChecked(r.enabled)
        self.f_group.setCurrentText(r.exclusive_group)
        self.f_timeout.setValue(r.timeout_min or 20)
        self.f_retries.setValue(int(getattr(r, "retries", 1) or 0))
        for s in r.steps:
            self._add_step(s, select=False)
        e = r.extract
        for b in self.ex_group.buttons():
            b.setChecked(b.property("key") == e.method and b.property("system") == system)
        if self.ex_group.checkedButton() is None:
            for b in self.ex_group.buttons():
                if b.property("key") == "auto" and b.property("system") == system:
                    b.setChecked(True)
        self.ex_target.setText(e.target)
        self.ex_max.setValue(e.max_rows)
        self.ex_numbers.setChecked(e.convert_numbers)
        self.ex_dates.setChecked(e.convert_dates)
        self.ex_strip.setChecked(e.strip_text)
        self.ex_empty.setChecked(e.drop_empty_columns)
        o = r.output
        self.o_excel.setChecked(o.excel_enabled)
        self.xl_body.setEnabled(o.excel_enabled)
        self.o_folder.setText(o.excel_folder)
        self.o_file.setText(o.excel_filename)
        self.o_overwrite.setChecked(o.excel_overwrite)
        self.o_mysql.setChecked(o.mysql_enabled)
        self.db_body.setEnabled(o.mysql_enabled)
        self.o_db.setCurrentIndex(max(self.o_db.findData(o.mysql_profile), 0))
        self.o_table.setText(o.mysql_table)
        self.o_mode.setCurrentIndex(max(self.o_mode.findData(o.mysql_mode), 0))
        self.o_keys.setText(o.mysql_keys)
        self.o_ts.setChecked(o.add_timestamp_column)
        self.o_missing.setCurrentIndex(max(self.o_missing.findData(o.mysql_missing), 0))
        self.o_history.setChecked(o.mysql_history)
        self.o_retention.setCurrentIndex(max(self.o_retention.findData(o.retention_months), 0))
        self.col_rules = [ColumnRule(c.source, c.name, c.keep, c.type) for c in o.columns]
        self.col_new = o.columns_new
        self.o_cols_excel.setChecked(o.columns_excel)
        self._update_cols_summary()
        s = r.schedule
        mode = s.mode if s.mode in self.s_modes else "manual"
        self.s_group.button(self.s_modes.index(mode)).setChecked(True)
        self._set_interval(s.interval_min)
        self.s_start.setTime(QTime.fromString(s.window_start, "HH:mm"))
        self.s_end.setTime(QTime.fromString(s.window_end, "HH:mm"))
        self.s_list.setText(s.times)
        self._set_weekdays(s.weekdays)
        self.s_ndays.setValue(s.every_days)
        anchor = QDate.fromString(s.start_date, "yyyy-MM-dd") if s.start_date else QDate.currentDate()
        self.s_anchor.setDate(anchor if anchor.isValid() else QDate.currentDate())
        self.s_mdays.setText(s.month_days)
        self.s_catch.setChecked(s.catch_up)
        self._update_preview()
        self._update_keys()
        self._update_next()

    def _collect(self) -> Robot:
        r = Robot.from_dict(self.robot.to_dict())
        r.name = self.f_name.text().strip() or "Robô sem nome"
        r.code = self.f_code.text().strip().upper()
        r.owner = self.f_owner.text().strip()
        r.description = self.f_desc.text().strip()
        r.system = self.f_system.currentData() or "SAP"
        r.profile_id = self.f_profile.currentData() or ""
        r.manual_minutes = self.f_minutes.value()
        r.enabled = self.f_enabled.isChecked()
        r.exclusive_group = self.f_group.currentText().strip()
        r.timeout_min = self.f_timeout.value()
        r.retries = self.f_retries.value()
        r.steps = [self._row_step(i) for i in range(self.tbl.rowCount())]
        checked = self.ex_group.checkedButton()
        r.extract.method = checked.property("key") if checked else "auto"
        r.extract.target = self.ex_target.text().strip()
        r.extract.max_rows = self.ex_max.value()
        r.extract.convert_numbers = self.ex_numbers.isChecked()
        r.extract.convert_dates = self.ex_dates.isChecked()
        r.extract.strip_text = self.ex_strip.isChecked()
        r.extract.drop_empty_columns = self.ex_empty.isChecked()
        o = r.output
        o.excel_enabled = self.o_excel.isChecked()
        o.excel_folder = self.o_folder.text().strip()
        o.excel_filename = self.o_file.text().strip() or "{robo}_{data}_{hora}"
        o.excel_overwrite = self.o_overwrite.isChecked()
        o.mysql_enabled = self.o_mysql.isChecked()
        o.mysql_profile = self.o_db.currentData() or ""
        o.mysql_table = db_column_name(self.o_table.text().strip()) if self.o_table.text().strip() else ""
        o.mysql_mode = self.o_mode.currentData()
        o.mysql_keys = self.o_keys.text().strip()
        o.add_timestamp_column = self.o_ts.isChecked()
        o.mysql_missing = self.o_missing.currentData()
        o.mysql_history = self.o_history.isChecked()
        o.retention_months = int(self.o_retention.currentData() or 0)
        o.columns = [ColumnRule(c.source, c.name, c.keep, c.type) for c in self.col_rules]
        o.columns_new = self.col_new
        o.columns_excel = self.o_cols_excel.isChecked()
        s = r.schedule
        s.mode = self.s_modes[max(self.s_group.checkedId(), 0)]
        s.interval_min = self.s_every.value() * int(self.s_unit.currentData() or 1)
        s.window_start = self.s_start.time().toString("HH:mm")
        s.window_end = self.s_end.time().toString("HH:mm")
        s.times = self.s_list.text().strip() or "07:00"
        s.weekdays = [i for i, b in enumerate(self.s_wd_buttons) if b.isChecked()]
        s.weekdays_only = s.weekdays == [0, 1, 2, 3, 4]
        s.every_days = self.s_ndays.value()
        s.start_date = self.s_anchor.date().toString("yyyy-MM-dd")
        s.month_days = self.s_mdays.text().strip() or "1"
        s.catch_up = self.s_catch.isChecked()
        return r

    # ------------------------------------------------------------------ tabela de passos
    def _add_step(self, step: Step, select: bool = True, row: int | None = None) -> None:
        row = self.tbl.rowCount() if row is None else row
        self.tbl.insertRow(row)
        chk = QTableWidgetItem()
        chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        chk.setCheckState(Qt.CheckState.Checked if step.enabled else Qt.CheckState.Unchecked)
        chk.setToolTip("Ativo")
        self.tbl.setItem(row, 0, chk)
        combo = QComboBox()
        combo.setStyleSheet("QComboBox { border:none; background:transparent; padding:2px 6px; }")
        for k, v in self._types().items():
            combo.addItem(v, k)
        combo.setCurrentIndex(max(combo.findData(step.type), 0))
        combo.currentIndexChanged.connect(lambda _=0, c=combo: self._type_changed(c))
        self.tbl.setCellWidget(row, 1, combo)
        for col, val in ((2, step.target), (3, step.prop), (4, step.value), (5, step.note)):
            it = QTableWidgetItem(val)
            if col == 2:
                it.setToolTip(val)
            self.tbl.setItem(row, col, it)
        opt = QTableWidgetItem()
        opt.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        opt.setCheckState(Qt.CheckState.Checked if step.optional else Qt.CheckState.Unchecked)
        opt.setToolTip("Se o elemento não aparecer em 3 s, pula este passo (ex.: aviso que vem só às vezes)")
        self.tbl.setItem(row, 6, opt)
        if self._system() == "SAP" and step.type == "vkey" and step.value.isdigit() and not step.note:
            self.tbl.item(row, 5).setText(VKEYS.get(int(step.value), ""))
        self._apply_type_flags(row)
        if select:
            self.tbl.selectRow(row)

    def _row_of_widget(self, w: QWidget) -> int:
        for r in range(self.tbl.rowCount()):
            if self.tbl.cellWidget(r, 1) is w:
                return r
        return -1

    def _type_changed(self, combo: QComboBox) -> None:
        r = self._row_of_widget(combo)
        if r < 0:
            return
        t = combo.currentData()
        if self._system() == "SAP" and t == "set" and not self.tbl.item(r, 3).text():
            self.tbl.item(r, 3).setText("text")
        if self._system() == "SAP" and t == "vkey" and not self.tbl.item(r, 2).text():
            self.tbl.item(r, 2).setText("wnd[0]")
        self._apply_type_flags(r)
        self._show_hint(r)

    def _apply_type_flags(self, row: int) -> None:
        combo = self.tbl.cellWidget(row, 1)
        t = combo.currentData() if isinstance(combo, QComboBox) else "set"
        uses = self._cols(t)
        for col, used in zip((2, 3, 4), uses):
            it = self.tbl.item(row, col)
            if it is None:
                continue
            flags = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
            if used:
                flags |= Qt.ItemFlag.ItemIsEditable
                it.setForeground(QColor(T.TEXT))
                it.setBackground(QColor(0, 0, 0, 0))
            else:
                it.setForeground(QColor(T.MUTED))
                it.setBackground(QColor("#0d121c"))
            it.setFlags(flags)
            if col == 2:
                it.setFont(self._mono_font())

    _mono = None

    def _mono_font(self):
        if RobotEditor._mono is None:
            from PySide6.QtGui import QFont
            f = QFont("Cascadia Mono")
            if not f.exactMatch():
                f = QFont("Consolas")
            f.setPointSizeF(9)
            RobotEditor._mono = f
        return RobotEditor._mono

    def _row_step(self, r: int) -> Step:
        combo = self.tbl.cellWidget(r, 1)
        t = combo.currentData() if isinstance(combo, QComboBox) else "set"
        txt = lambda c: (self.tbl.item(r, c).text() if self.tbl.item(r, c) else "").strip()  # noqa: E731
        return Step(type=t, target=txt(2), prop=txt(3), value=self.tbl.item(r, 4).text() if self.tbl.item(r, 4) else "",
                    note=txt(5), enabled=self.tbl.item(r, 0).checkState() == Qt.CheckState.Checked,
                    optional=self.tbl.item(r, 6) is not None and self.tbl.item(r, 6).checkState() == Qt.CheckState.Checked)

    def _show_hint(self, r: int) -> None:
        if r < 0 or r >= self.tbl.rowCount():
            self.hint.setText("")
            return
        combo = self.tbl.cellWidget(r, 1)
        t = combo.currentData() if isinstance(combo, QComboBox) else ""
        self.hint.setText(f"💡 {self._hint_for(t)}")

    def _move(self, d: int) -> None:
        r = self.tbl.currentRow()
        if r < 0 or not (0 <= r + d < self.tbl.rowCount()):
            return
        step = self._row_step(r)
        self.tbl.removeRow(r)
        self._add_step(step, row=r + d)

    def _dup_step(self) -> None:
        r = self.tbl.currentRow()
        if r >= 0:
            self._add_step(self._row_step(r), row=r + 1)

    def _del_step(self) -> None:
        r = self.tbl.currentRow()
        if r >= 0:
            self.tbl.removeRow(r)

    def _insert_var(self, var: str) -> None:
        r = self.tbl.currentRow()
        it = self.tbl.item(r, 4) if r >= 0 else None
        if it is None:
            self.ctx.toast("Selecione um passo para inserir a variável.", "info")
            return
        it.setText((it.text() + var).strip())

    def _apply_import(self, text: str) -> None:
        res = parse_vbs(text)
        if not res.steps:
            QMessageBox.warning(self, "Importar", "Nenhum comando do SAP encontrado.")
            return
        if self.tbl.rowCount() and QMessageBox.question(
                self, "Importar", "Substituir os passos atuais pelos importados?\n"
                                  "(Não = adicionar ao final)") == QMessageBox.StandardButton.Yes:
            self.tbl.setRowCount(0)
        for s in res.steps:
            self._add_step(s, select=False)
        if res.extract_method:
            for b in self.ex_group.buttons():
                b.setChecked(b.property("key") == res.extract_method and b.property("system") == "SAP")
        if res.grid_id:
            self.ex_target.setText(res.grid_id)
        msg = f"{len(res.steps)} passos importados. " + " ".join(res.warnings)
        self.steps_note.setText(msg)
        self.steps_note.parentWidget().setVisible(True)

    # ------------------------------------------------------------------ gravação web (MES)
    def _mes_profile(self) -> MesProfile | None:
        p = self.ctx.store.mes_profile(self.f_profile.currentData() or "")
        if p is None:
            QMessageBox.warning(self, "Gravar", "Escolha (ou cadastre em Conexões) a conexão MES na aba Geral.")
        return p

    def _apply_web_record(self, res) -> None:
        if not res.steps:
            QMessageBox.warning(self, "Gravação", " ".join(res.warnings) or "Nenhuma ação gravada.")
            return
        replace = True
        if self.tbl.rowCount() > 1 and QMessageBox.question(
                self, "Gravação", "Substituir os passos atuais pelos gravados?\n(Não = adicionar ao final)") \
                != QMessageBox.StandardButton.Yes:
            replace = False
        steps = list(res.steps)
        if replace:
            self.tbl.setRowCount(0)
            if steps and steps[0].type != "goto":
                steps.insert(0, Step("goto", "", "/", "", "Abrir página inicial"))
        for s in steps:
            self._add_step(s, select=False)
        for b in self.ex_group.buttons():
            if b.property("system") == "MES" and b.property("key") == "auto":
                b.setChecked(True)
        prof = self.ctx.store.mes_profile(self.f_profile.currentData() or "")
        if prof and res.login_hints and not (prof.user_selector or prof.password_selector):
            prof.user_selector = res.login_hints.get("user_selector", "")
            prof.password_selector = res.login_hints.get("password_selector", "")
            prof.submit_selector = res.login_hints.get("submit_selector", "")
            self.ctx.store.upsert_profile(prof)
            res.warnings.append("Os campos da tela de login foram salvos no perfil MES.")
        self.steps_note.setText(f"{len(res.steps)} passos gravados. " + " ".join(res.warnings))
        self.steps_note.parentWidget().setVisible(True)

    def _record_web(self) -> None:
        prof = self._mes_profile()
        if prof is None:
            return
        dlg = RecorderDialog(prof, self)
        if dlg.exec() and dlg.result_record is not None:
            self._apply_web_record(dlg.result_record)

    def _import_py(self) -> None:
        from ..mes.recorder import parse_codegen
        path, _ = QFileDialog.getOpenFileName(self, "Gravação do navegador", str(Path.home()),
                                              "Script Playwright (*.py);;Todos (*.*)")
        if path:
            prof = self.ctx.store.mes_profile(self.f_profile.currentData() or "")
            self._apply_web_record(parse_codegen(Path(path).read_text(encoding="utf-8", errors="ignore"),
                                                 prof))

    def _import_vbs(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Gravação do SAP", str(Path.home()),
                                              "Script SAP (*.vbs *.txt);;Todos (*.*)")
        if path:
            self._apply_import(Path(path).read_text(encoding="utf-8", errors="ignore"))

    def _paste_vbs(self) -> None:
        dlg = PasteVbsDialog(self)
        if dlg.exec():
            self._apply_import(dlg.text.toPlainText())

    # ------------------------------------------------------------------ destino helpers
    def _pick_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Pasta do Excel", self.o_folder.text() or str(Path.home()))
        if d:
            self.o_folder.setText(d)

    def _update_preview(self) -> None:
        folder = self.o_folder.text().strip() or self.ctx.store.settings.default_excel_folder \
            or str(default_export_dir())
        name = render_filename(self.o_file.text().strip() or "{robo}_{data}_{hora}",
                               self.f_name.text().strip() or "robo")
        self.o_preview.setText(str(Path(folder) / f"{name}.xlsx"))
        self.o_preview.setToolTip(self.o_preview.text())
        t = self.o_table.text().strip()
        owners = self.ctx.store.table_owners(db_column_name(t), self.robot.id) if t else []
        owners = [o for o in owners if o.output.mysql_profile == (self.o_db.currentData() or "")]
        if owners:
            self.o_table_hint.setText(
                f"<span style='color:{T.WARNING}'>⚠ O robô '{owners[0].name}' já grava em "
                f"{db_column_name(t)}. Use outro nome para cada robô ter a sua tabela.</span>")
            return
        self.o_table_hint.setText(f"Nome final no banco: {db_column_name(t)}" if t else
                                  "Dica: um nome por consulta, ex.: sap_coois_ordens")

    MODE_HINTS = {
        "replace": "A cada coleta a tabela é trocada inteira (numa transação só — nunca fica vazia "
                   "para quem consulta). Ideal para painéis com a situação atual.",
        "append": "Cada coleta adiciona suas linhas com a data em coletado_em. Ideal para histórico "
                  "e tendências. Filtre pela coleta mais recente quando quiser só a foto atual.",
        "upsert": "Ideal para telas atualizadas com frequência: linhas novas são inseridas e as "
                  "existentes só têm os valores atualizados. Colunas extras: criado_em (quando apareceu), "
                  "atualizado_em (quando algum valor mudou de fato) e coletado_em (última coleta).",
    }

    def _update_keys(self) -> None:
        mode = self.o_mode.currentData()
        up = mode == "upsert"
        self.o_mode_hint.setText(self.MODE_HINTS.get(mode, ""))
        self.o_keys.setEnabled(up)
        self.o_keys_pick.setEnabled(up)
        self.o_missing.setEnabled(up)
        self.o_keys.setPlaceholderText("colunas que identificam a linha, ex.: material, centro, deposito"
                                       if up else "usado apenas no modo 'Atualizar por chave'")
        self.o_ts.setEnabled(not up)
        if up:
            self.o_ts.setChecked(True)
        self.o_history.setEnabled(mode != "append")
        self.o_retention.setEnabled(mode == "append" or self.o_history.isChecked())

    def _pick_keys(self) -> None:
        from ..treatment import db_columns
        final = self._final_df()
        if final is not None and len(final.columns):
            names, sample = [str(c) for c in final.columns], final.head(3)
        elif self.col_rules:
            names, sample = [c.final_name for c in self.col_rules if c.keep], None
        else:
            self.ctx.toast("Clique em Testar primeiro — assim eu listo as colunas que o sistema devolveu.", "info")
            return
        cols = db_columns(names)
        current = {c.strip() for c in self.o_keys.text().split(",") if c.strip()}
        dlg = QDialog(self)
        dlg.setWindowTitle("Colunas-chave")
        dlg.resize(420, 520)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.addWidget(label("Quais colunas identificam cada linha?", "H3"))
        lay.addWidget(label("Juntas elas não podem se repetir. Ex.: material + centro + depósito (+ lote).",
                            "Small", wrap=True))
        lst = QListWidget()
        for col, orig in zip(cols, names):
            ex = ("" if sample is None else
                  ", ".join(str(v) for v in sample[orig].tolist() if v is not None and str(v) != "nan")[:40])
            it = QListWidgetItem(f"{col}    ·  ex.: {ex}" if ex else col)
            it.setData(Qt.ItemDataRole.UserRole, col)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if col in current else Qt.CheckState.Unchecked)
            lst.addItem(it)
        lay.addWidget(lst, 1)
        row = QHBoxLayout()
        row.addStretch()
        c = button("Cancelar")
        c.clicked.connect(dlg.reject)
        ok = button("Usar selecionadas", "check", "Primary")
        ok.clicked.connect(dlg.accept)
        row.addWidget(c)
        row.addWidget(ok)
        lay.addLayout(row)
        if dlg.exec():
            chosen = [lst.item(i).data(Qt.ItemDataRole.UserRole) for i in range(lst.count())
                      if lst.item(i).checkState() == Qt.CheckState.Checked]
            self.o_keys.setText(", ".join(chosen))

    def _update_next(self) -> None:
        if not hasattr(self, "s_catch"):
            return   # ainda montando a tela
        mode = self.s_modes[max(self.s_group.checkedId(), 0)]
        form = self.s_form
        visible = {
            self.w_interval: mode == "interval",
            self.w_daysn: mode == "days",
            self.s_mdays: mode == "monthly",
            self.s_list: mode in ("times", "days", "monthly"),
            self.w_week: mode in ("interval", "times"),
        }
        for wdg, on in visible.items():
            form.setRowVisible(wdg, on)
        self.s_catch.setVisible(mode in ("times", "days", "monthly"))
        self.det_card.setVisible(mode != "manual")
        try:
            from ..engine.scheduler import upcoming
            r = self._collect()
            r.enabled = True
            if self.is_new:
                r.created_at = datetime.now().isoformat(timespec="seconds")
            if mode == "manual":
                self.s_next.setText("Sem execução automática — só quando você clicar em Executar.")
                return
            if mode in ("interval", "times") and not r.schedule.weekdays:
                self.s_next.setText("⚠ Escolha pelo menos um dia da semana.")
                return
            nxt = upcoming(r, 5)
            week = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
            self.s_next.setText("\n".join(f"• {week[d.weekday()]} {d:%d/%m/%Y  %H:%M}" for d in nxt)
                                if nxt else "⚠ Nenhuma execução encontrada — confira horários e dias.")
            if not self.f_enabled.isChecked():
                self.s_next.setText(self.s_next.text() + "\n(robô pausado — ative na aba Geral)")
        except Exception as exc:  # noqa: BLE001
            self.s_next.setText(f"Configuração inválida: {exc}")

    # ------------------------------------------------------------------ validar / salvar
    def _validate(self, r: Robot, for_test: bool = False) -> str:
        if not r.profile_id:
            return (f"Escolha a conexão {r.system} (aba Geral). Cadastre uma em Conexões se ainda não tiver.")
        if not [s for s in r.steps if s.enabled]:
            return "Adicione pelo menos um passo (aba Passos)."
        for i, s in enumerate(r.steps, 1):
            if not s.enabled:
                continue
            if r.system == "MES":
                if s.type in WEB_REQUIRES_TARGET and not s.target:
                    return f"Passo {i}: informe o elemento (seletor) — ex.: #botao ou text=Exportar."
                if s.type == "goto" and not s.value.strip():
                    return f"Passo {i}: informe o endereço da página."
                continue
            if TYPE_COLUMNS.get(s.type, (False,))[0] and not s.target and s.type not in ("variant",):
                return f"Passo {i}: informe o elemento (ID do SAP)."
            if s.type in ("transaction", "variant") and not s.value.strip():
                return f"Passo {i}: informe o valor ({'transação' if s.type == 'transaction' else 'variante'})."
        if for_test:
            return ""
        if r.output.mysql_enabled:
            if not r.output.mysql_profile:
                return "Escolha o banco MySQL (aba Destino) ou desmarque a opção."
            if not r.output.mysql_table:
                return "Informe o nome da tabela MySQL (aba Destino)."
            if r.output.mysql_mode == "upsert" and not r.output.mysql_keys:
                return "No modo 'Atualizar por chave' informe as colunas-chave."
            if r.output.mysql_mode == "upsert" and r.output.columns and r.output.columns_new == "ignore":
                from ..treatment import db_columns
                final = set(db_columns([c.final_name for c in r.output.columns if c.keep]))
                lost = [k.strip() for k in r.output.mysql_keys.split(",")
                        if k.strip() and db_column_name(k.strip()) not in final]
                if lost:
                    return (f"A coluna-chave '{lost[0]}' não está entre as colunas escolhidas. Marque-a em "
                            "Destino → Escolher colunas ou escolha outra chave.")
        if r.output.columns and not any(c.keep for c in r.output.columns):
            return "Nenhuma coluna marcada para salvar (Destino → Escolher colunas)."
        if r.extract.method != "none" and not (r.output.excel_enabled or r.output.mysql_enabled):
            return "Escolha pelo menos um destino: Excel e/ou MySQL (aba Destino)."
        return ""

    def _conflicts(self, r: Robot) -> list[tuple[Robot, str]]:
        """Outros robôs que gravam no MESMO lugar (tabela MySQL / Excel de nome fixo)."""
        out: list[tuple[Robot, str]] = []
        default_folder = self.ctx.store.settings.default_excel_folder or str(default_export_dir())
        my_xl = None
        if r.output.excel_enabled and r.output.excel_overwrite:
            my_xl = (str(Path(r.output.excel_folder or default_folder)).lower(),
                     render_filename(r.output.excel_filename, r.name).lower())
        for o in self.ctx.store.robots:
            if o.id == r.id:
                continue
            if (r.output.mysql_enabled and o.output.mysql_enabled and r.output.mysql_table
                    and o.output.mysql_profile == r.output.mysql_profile
                    and o.output.mysql_table == r.output.mysql_table):
                out.append((o, f"tabela MySQL '{r.output.mysql_table}' (modo {o.output.mysql_mode})"))
            if my_xl and o.output.excel_enabled and o.output.excel_overwrite:
                theirs = (str(Path(o.output.excel_folder or default_folder)).lower(),
                          render_filename(o.output.excel_filename, o.name).lower())
                if theirs == my_xl:
                    out.append((o, "o mesmo arquivo Excel fixo"))
        return out

    def _save(self) -> None:
        r = self._collect()
        err = self._validate(r)
        if err:
            QMessageBox.warning(self, "Revise o robô", err)
            return
        other = self.ctx.store.code_owner(r.code, r.id) if r.code else None
        if other is not None:
            QMessageBox.warning(self, "Revise o robô", f"O código {r.code} já é do robô '{other.name}'. "
                                "Use outro ou deixe vazio para gerar sozinho.")
            return
        conflicts = self._conflicts(r)
        if conflicts:
            replace = any(o.output.mysql_mode == "replace" or r.output.mysql_mode == "replace"
                          for o, what in conflicts if what.startswith("tabela"))
            lines = "\n".join(f"• {o.name} — {what}" for o, what in conflicts)
            msg = (f"Outros robôs gravam no mesmo lugar:\n\n{lines}\n\n"
                   + ("⚠ No modo 'Substituir', cada robô APAGA os dados do outro. Use tabelas diferentes "
                      "(ou o modo 'Atualizar por chave').\n\n" if replace else "")
                   + "Para não rodarem ao mesmo tempo, coloque todos na mesma fila exclusiva.")
            box = QMessageBox(self)
            box.setWindowTitle("Possível conflito")
            box.setIcon(QMessageBox.Icon.Warning)
            box.setText(msg)
            same = box.addButton("Usar a mesma fila exclusiva", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Salvar assim mesmo", QMessageBox.ButtonRole.DestructiveRole)
            cancel = box.addButton("Voltar e ajustar", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is cancel:
                return
            if box.clickedButton() is same:
                group = r.exclusive_group or next((o.exclusive_group for o, _ in conflicts if o.exclusive_group),
                                                  "") or f"destino_{r.output.mysql_table or 'excel'}"
                r.exclusive_group = group
                self.f_group.setCurrentText(group)
                for o, _ in conflicts:
                    if o.exclusive_group != group:
                        o.exclusive_group = group
                        self.ctx.store.upsert_robot(o)
        self.ctx.store.upsert_robot(r)
        self.ctx.toast(f"Robô '{r.name}' salvo.", "success")
        self.accept()

    # ------------------------------------------------------------------ teste
    def _test(self) -> None:
        r = self._collect()
        err = self._validate(r, for_test=True)
        if err:
            QMessageBox.warning(self, "Teste", err)
            return
        if self.ctx.runner.is_running(r.id):
            self.ctx.runner.stop(r.id)
            return
        self.test_panel.setVisible(True)
        self.test_log.clear()
        self.btn_test_data.setVisible(False)
        self.test_status.setText("· executando…")
        self.btn_test.setText("Parar teste")
        self.ctx.runner.run(r, "teste", test=True)

    def _on_log(self, rid: str, level: str, msg: str) -> None:
        if rid != self.robot.id or not self.test_panel.isVisible():
            return
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(LOG_COLORS.get(level, T.TEXT_2)))
        cur = self.test_log.textCursor()
        cur.movePosition(QTextCursor.MoveOperation.End)
        cur.insertText(f"{datetime.now():%H:%M:%S}  {msg}\n", fmt)
        self.test_log.setTextCursor(cur)
        self.test_log.ensureCursorVisible()

    def _on_data(self, rid: str, df) -> None:
        if rid == self.robot.id:
            self.test_df = df
            self.btn_test_data.setText(f"Ver dados ({len(df)} linhas)")
            self.btn_test_data.setVisible(True)

    def _on_finished(self, rid: str, result: dict) -> None:
        if rid != self.robot.id:
            return
        self.btn_test.setText("Testar")
        st = result.get("status")
        self.test_status.setText({"success": "· ✓ sucesso", "warning": "· sem dados",
                                  "error": "· ✗ erro", "stopped": "· interrompido"}.get(st, ""))
        if self.test_df is not None and len(self.test_df):
            self._show_test_data()

    def _show_test_data(self) -> None:
        df = self._final_df()
        if df is not None:
            DataPreviewDialog(self.f_name.text() or "Teste", df, self).exec()

    # ------------------------------------------------------------------ colunas (estilo Power Query)
    def _on_source(self, rid: str, payload) -> None:
        if rid == self.robot.id and isinstance(payload, dict):
            self.raw_df = payload.get("df")
            self.raw_cols = list(payload.get("columns") or [])
            self._update_cols_summary()

    def _decimal_sep(self) -> str:
        system = self.f_system.currentData() or "SAP"
        pid = self.f_profile.currentData() or ""
        prof = next((p for p in self.ctx.store.profiles_for(system) if p.id == pid), None)
        return getattr(prof, "decimal_sep", ",") or ","

    def _final_df(self):
        """Dados do último teste como vão ficar no destino, com a escolha de colunas atual."""
        from ..treatment import apply_columns
        if self.raw_df is None:
            return self.test_df
        if not self.col_rules:
            return self.raw_df
        return apply_columns(self.raw_df, self.col_rules, self.col_new, self._decimal_sep(), self.raw_cols)[0]

    def _system_label(self) -> str:
        return "GMES" if (self.f_system.currentData() or "SAP") == "MES" else "SAP"

    def _update_cols_summary(self) -> None:
        rules, sysl = self.col_rules, self._system_label()
        self.o_cols_reset.setVisible(bool(rules))
        self.o_cols_excel.setEnabled(bool(rules))
        if not rules:
            txt = (f"<b>Todas as colunas</b> que o {sysl} devolver, com o nome original. Use <b>Escolher "
                   "colunas</b> para salvar só as que interessam, dar o nome que a tabela vai ter e definir "
                   "o tipo — como no Power Query.")
            if self.raw_cols:
                txt += f" O último teste trouxe {len(self.raw_cols)} colunas."
            self.o_cols_summary.setText(txt)
            return
        kept = [c for c in rules if c.keep]
        renamed = sum(1 for c in kept if c.name and c.name != c.source)
        typed = sum(1 for c in kept if c.type != "auto")
        parts = [f"<b>{len(kept)} de {len(rules)}</b> colunas"]
        if renamed:
            parts.append(f"{renamed} renomeada(s)")
        if typed:
            parts.append(f"{typed} com tipo definido")
        parts.append("colunas novas: " + ("incluídas" if self.col_new == "include" else "ignoradas"))
        txt = " · ".join(parts)
        names = ", ".join(c.final_name for c in kept[:8]) + ("…" if len(kept) > 8 else "")
        txt += f"<br><span style='color:{T.MUTED}'>{names}</span>"
        if self.raw_cols:
            known = {db_column_name(c.source) for c in rules}
            new = [c for c in self.raw_cols if db_column_name(c) not in known]
            if new:
                txt += (f"<br><span style='color:{T.INFO}'>O último teste trouxe {len(new)} coluna(s) nova(s) "
                        "— abra Escolher colunas para decidir.</span>")
        self.o_cols_summary.setText(txt)

    def _edit_columns(self) -> None:
        from .columns_dialog import ColumnsDialog
        if not self.col_rules and self.raw_df is None:
            self.ctx.toast(f"Clique em Testar primeiro — assim eu leio as colunas que o {self._system_label()} "
                           "devolve.", "info")
            return
        dlg = ColumnsDialog(self.f_name.text().strip() or "robô", self._system_label(), self.col_rules,
                            self.col_new, self.raw_df, self.raw_cols, self._decimal_sep(), self)
        if dlg.exec():
            self.col_rules = dlg.result_rules
            self.col_new = dlg.result_policy
            self._update_cols_summary()
            kept = sum(1 for c in self.col_rules if c.keep)
            self.ctx.toast(f"{kept} coluna(s) escolhida(s). Clique em Salvar robô para guardar.", "success")

    def _reset_columns(self) -> None:
        answer = QMessageBox.question(
            self, "Usar todas as colunas",
            "Voltar a salvar todas as colunas, com o nome original?\n\n"
            "A escolha atual (colunas marcadas, nomes e tipos) será descartada.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.col_rules = []
        self._update_cols_summary()

    def _suggest_table(self, on: bool) -> None:
        """Ao ligar o MySQL, sugere uma tabela só deste robô (nunca a de outro robô)."""
        if on and not self.o_table.text().strip():
            base = db_column_name(f"{self._system_label().lower()}_{self.f_name.text().strip() or 'robo'}")
            self.o_table.setText(self.ctx.store.unique_table(base, self.robot.id))

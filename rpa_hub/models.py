"""Modelos de dados: robôs, passos, perfis de conexão e configurações."""
from __future__ import annotations

import getpass
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from typing import Any


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def _windows_user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001
        return ""


def _from_dict(cls, data: dict | None):
    """Cria dataclass ignorando chaves desconhecidas (compatível com versões antigas)."""
    data = data or {}
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in names})


# --------------------------------------------------------------------------- passos

STEP_TYPES: dict[str, str] = {
    "transaction": "Abrir transação",
    "variant": "Carregar variante",
    "set": "Preencher campo",
    "press": "Clicar botão",
    "vkey": "Tecla (Enter / F8 ...)",
    "select": "Selecionar (aba / menu / opção)",
    "call": "Comando avançado",
    "wait": "Aguardar (segundos)",
}

WEB_STEP_TYPES: dict[str, str] = {
    "goto": "Abrir página (URL)",
    "click": "Clicar",
    "fill": "Preencher campo",
    "select": "Escolher opção (lista)",
    "check": "Marcar caixa",
    "uncheck": "Desmarcar caixa",
    "press": "Tecla (Enter, Tab…)",
    "type": "Digitar texto (teclado)",
    "wait_for": "Esperar elemento aparecer",
    "wait": "Aguardar (segundos)",
    "download": "Clicar e baixar arquivo (Excel/CSV)",
    "table": "Ler tabela da página",
}

VKEYS: dict[int, str] = {
    0: "Enter", 2: "F2", 3: "F3 Voltar", 5: "F5", 8: "F8 Executar", 11: "Ctrl+S Gravar",
    12: "F12 Cancelar", 17: "Shift+F5 Variante", 82: "Ctrl+PgUp", 83: "Ctrl+PgDn",
}


@dataclass
class Step:
    type: str = "set"
    target: str = ""      # ID do elemento no SAP GUI (ex.: wnd[0]/usr/ctxtWERKS-LOW)
    value: str = ""       # valor / transação / tecla / variante / args JSON
    prop: str = "text"    # propriedade (set) ou método (call)
    note: str = ""
    enabled: bool = True
    optional: bool = False  # elemento não apareceu em poucos segundos → pula o passo (aviso que vem às vezes)

    @staticmethod
    def from_dict(d: dict) -> "Step":
        return _from_dict(Step, d)


# --------------------------------------------------------------------------- robô

EXTRACT_METHODS: dict[str, str] = {
    "auto": "Automático (recomendado)",
    "grid_export": "Grade ALV — exportação rápida",
    "grid_direct": "Grade ALV — leitura direta (sem arquivo)",
    "list_pc": "Lista / relatório clássico (%pc)",
    "table": "Table control (tabela de tela)",
    "none": "Sem extração (só executa ações)",
}

WEB_EXTRACT_METHODS: dict[str, str] = {
    "auto": "Automático — usa o arquivo baixado; sem download, lê a tabela da página",
    "web_table": "Tabela da página (seletor abaixo)",
    "none": "Sem extração (só executa ações)",
}

MYSQL_MODES: dict[str, str] = {
    "replace": "Substituir — tabela sempre com a foto atual",
    "append": "Acumular — histórico, cada coleta adiciona linhas",
    "upsert": "Atualizar por chave — insere novos e atualiza existentes",
}


@dataclass
class ExtractConfig:
    method: str = "auto"
    target: str = ""              # ID da grade/tabela (vazio = detectar)
    convert_numbers: bool = True  # 1.234,56 / 10- → número
    convert_dates: bool = True    # 23.11.2026 → data
    strip_text: bool = True
    drop_empty_columns: bool = True
    max_rows: int = 0             # 0 = sem limite

    @staticmethod
    def from_dict(d: dict | None) -> "ExtractConfig":
        return _from_dict(ExtractConfig, d)


COLUMN_TYPES: dict[str, str] = {
    "auto": "Automático",
    "text": "Texto",
    "int": "Número inteiro",
    "number": "Número decimal",
    "date": "Data",
    "datetime": "Data e hora",
}

COLUMNS_NEW: dict[str, str] = {
    "ignore": "Ignorar — a tabela fica só com as colunas escolhidas",
    "include": "Incluir automaticamente no final",
}


@dataclass
class ColumnRule:
    """Uma coluna do resultado (estilo Power Query): fica ou sai, nome no destino e tipo."""
    source: str                   # nome como vem do SAP/GMES
    name: str = ""                # nome no Excel/banco ("" = igual à origem)
    keep: bool = True
    type: str = "auto"

    @property
    def final_name(self) -> str:
        return (self.name or "").strip() or self.source

    @staticmethod
    def from_dict(d: dict | None) -> "ColumnRule":
        return _from_dict(ColumnRule, d)


@dataclass
class OutputConfig:
    excel_enabled: bool = True
    excel_folder: str = ""
    excel_filename: str = "{robo}_{data}_{hora}"
    excel_overwrite: bool = False
    mysql_enabled: bool = False
    mysql_profile: str = ""
    mysql_table: str = ""
    mysql_mode: str = "replace"
    mysql_keys: str = ""
    add_timestamp_column: bool = True
    mysql_missing: str = "keep"        # upsert: linhas que sumiram do SAP → keep | delete
    mysql_history: bool = False        # também acumula em <tabela>_historico
    retention_months: int = 0          # acumular/histórico: 0 = guardar para sempre
    columns: list[ColumnRule] = field(default_factory=list)   # vazio = todas as colunas, como vierem
    columns_new: str = "ignore"        # coluna nova que aparecer no sistema → ignore | include
    columns_excel: bool = True         # a escolha de colunas vale também para o Excel

    @staticmethod
    def from_dict(d: dict | None) -> "OutputConfig":
        d = d or {}
        o = _from_dict(OutputConfig, {k: v for k, v in d.items() if k != "columns"})
        o.columns = [ColumnRule.from_dict(c) for c in d.get("columns") or []
                     if isinstance(c, dict) and c.get("source")]
        return o


WEEKDAY_NAMES = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]

SCHEDULE_MODES: dict[str, str] = {
    "manual": "Manual",
    "interval": "Repetir a cada X minutos/horas",
    "times": "Horários fixos nos dias escolhidos",
    "days": "A cada N dias",
    "monthly": "Mensal (dias do mês)",
}


def _fmt_interval(minutes: int) -> str:
    if minutes % 60 == 0:
        h = minutes // 60
        return f"{h} h" if h != 1 else "1 hora"
    return f"{minutes} min"


@dataclass
class Schedule:
    mode: str = "manual"          # manual | interval | times | days | monthly
    interval_min: int = 60
    window_start: str = "06:00"
    window_end: str = "22:00"
    times: str = "07:00"          # horários fixos (vale para times/days/monthly)
    weekdays: list[int] = field(default_factory=lambda: [0, 1, 2, 3, 4])  # 0=Seg … 6=Dom
    every_days: int = 2
    start_date: str = ""          # âncora do "a cada N dias" (YYYY-MM-DD)
    month_days: str = "1"         # ex.: "1, 15, U" (U = último dia do mês)
    catch_up: bool = True         # app fechado no horário → executa ao abrir (mesmo dia)
    weekdays_only: bool = True    # legado (versões antigas)

    @staticmethod
    def from_dict(d: dict | None) -> "Schedule":
        d = dict(d or {})
        if "weekdays" not in d:   # migra o antigo "somente dias úteis"
            d["weekdays"] = [0, 1, 2, 3, 4] if d.get("weekdays_only", True) else list(range(7))
        return _from_dict(Schedule, d)

    def days_text(self) -> str:
        wd = sorted(set(self.weekdays))
        if wd == list(range(7)) or not wd:
            return "todos os dias"
        if wd == [0, 1, 2, 3, 4]:
            return "dias úteis"
        return ", ".join(WEEKDAY_NAMES[i] for i in wd)

    def describe(self) -> str:
        if self.mode == "interval":
            return (f"A cada {_fmt_interval(self.interval_min)} ({self.window_start}–{self.window_end})"
                    f" · {self.days_text()}")
        if self.mode == "times":
            return f"Às {self.times} · {self.days_text()}"
        if self.mode == "days":
            return f"A cada {self.every_days} dias às {self.times}"
        if self.mode == "monthly":
            return f"Mensal: dia(s) {self.month_days.replace('U', 'último')} às {self.times}"
        return "Manual"

    def short(self) -> str:
        if self.mode == "interval":
            return f"A cada {_fmt_interval(self.interval_min)}"
        if self.mode == "times":
            n = len([t for t in self.times.replace(";", ",").split(",") if t.strip()])
            wd = sorted(set(self.weekdays))
            if len(wd) in (0, 7):
                return f"{n}× ao dia"
            if wd == [0, 1, 2, 3, 4]:
                return f"{n}× por dia útil"
            return f"{n * len(wd)}× por semana"
        if self.mode == "days":
            return f"A cada {self.every_days} dias"
        if self.mode == "monthly":
            return "Mensal"
        return "Manual"


@dataclass
class Robot:
    id: str = field(default_factory=new_id)
    name: str = "Novo robô"
    description: str = ""
    system: str = "SAP"
    profile_id: str = ""
    steps: list[Step] = field(default_factory=list)
    extract: ExtractConfig = field(default_factory=ExtractConfig)
    output: OutputConfig = field(default_factory=OutputConfig)
    schedule: Schedule = field(default_factory=Schedule)
    manual_minutes: int = 15      # tempo que a pessoa gastaria fazendo manualmente
    enabled: bool = True
    exclusive_group: str = ""     # robôs com a mesma fila nunca rodam juntos (um espera o outro)
    timeout_min: int = 20         # tempo máximo; passou disso é interrompido e libera a vaga
    retries: int = 1              # falha passageira (rede, tela lenta) → tenta de novo N vezes
    code: str = ""                # código curto e único neste agente (SAP-001, MES-002…) — vazio = automático
    owner: str = field(default_factory=lambda: _windows_user())   # responsável (quem chamar se falhar)
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "Robot":
        r = _from_dict(Robot, {k: v for k, v in d.items()
                               if k not in ("steps", "extract", "output", "schedule")})
        r.steps = [Step.from_dict(s) for s in d.get("steps", [])]
        r.extract = ExtractConfig.from_dict(d.get("extract"))
        r.output = OutputConfig.from_dict(d.get("output"))
        r.schedule = Schedule.from_dict(d.get("schedule"))
        return r

    def clone(self) -> "Robot":
        c = Robot.from_dict(self.to_dict())
        c.id = new_id()
        c.code = ""   # a cópia ganha o próximo código livre ao salvar
        c.name = f"{self.name} (cópia)"
        c.created_at = datetime.now().isoformat(timespec="seconds")
        return c


# --------------------------------------------------------------------------- conexões

@dataclass
class SapProfile:
    id: str = field(default_factory=new_id)
    name: str = "SAP Produção"
    connection: str = ""          # nome exato da entrada no SAP Logon
    client: str = ""              # mandante
    user: str = ""
    language: str = "PT"
    date_format: str = "DD.MM.YYYY"
    decimal_sep: str = ","
    reuse_open: bool = True       # aproveita SAP já logado (não pede login de novo)
    minimize: bool = True         # janelas dos robôs ficam minimizadas
    max_sessions: int = 4         # SAP permite 6 sessões por conexão

    @staticmethod
    def from_dict(d: dict) -> "SapProfile":
        return _from_dict(SapProfile, d)


@dataclass
class MesProfile:
    """Sistema web (GMES/MES). Seletores vazios = detectar automaticamente."""
    id: str = field(default_factory=new_id)
    name: str = "GMES"
    base_url: str = ""            # ex.: https://gmes.empresa.com
    login_url: str = ""           # vazio = base_url
    user: str = ""
    user_selector: str = ""       # campo usuário (vazio = 1º campo de texto do login)
    password_selector: str = ""   # campo senha  (vazio = input[type=password])
    submit_selector: str = ""     # botão entrar (vazio = botão submit / "Entrar")
    logged_selector: str = ""     # opcional: elemento que só existe logado (ex.: text=Sair)
    browser: str = "msedge"       # navegador preferido: msedge | chrome | chromium | firefox
    browser_fallback: bool = True  # se o preferido não abrir/carregar o sistema, tenta os outros
    headless: bool = True         # True = navegador invisível (segundo plano)
    max_parallel: int = 3         # robôs simultâneos neste sistema
    date_format: str = "YYYY-MM-DD"   # campos <input type=date> exigem AAAA-MM-DD
    decimal_sep: str = ","
    timeout_s: int = 30           # espera máxima por elemento/página
    light_mode: bool = True       # não carrega imagens (mais rápido, menos memória)
    auto_close_popups: bool = True  # fecha sozinho avisos/comunicados que o sistema mostra (ex.: após login)
    popup_close_selector: str = ""  # opcional: botão que fecha o aviso, se a detecção automática não achar

    @staticmethod
    def from_dict(d: dict) -> "MesProfile":
        return _from_dict(MesProfile, d)


@dataclass
class MySqlProfile:
    id: str = field(default_factory=new_id)
    name: str = "MySQL"
    host: str = "localhost"
    port: int = 3306
    database: str = ""
    user: str = "root"

    @staticmethod
    def from_dict(d: dict) -> "MySqlProfile":
        return _from_dict(MySqlProfile, d)


@dataclass
class AppSettings:
    default_excel_folder: str = ""
    max_parallel: int = 3
    scheduler_enabled: bool = True
    close_to_tray: bool = True    # legado: hoje o X SEMPRE manda para a bandeja (agente)
    close_asked: bool = False     # legado
    ui_scale: int = 100           # tamanho da interface em % (acessibilidade / monitores grandes)
    saplogon_path: str = ""
    keep_temp_files: bool = False
    # agente (segundo plano)
    autostart: bool = False       # inicia junto com o Windows (abre maximizado)
    auto_restart: bool = True     # vigia: reabre se o app fechar sem ser pelo "Sair"
    # identificação e monitoramento (intranet)
    agent_id: str = ""            # gerado uma vez por instalação — identifica este PC/servidor
    agent_name: str = ""          # nome amigável (padrão: nome do computador)
    monitor_json: bool = True     # grava status_<agente>.json a cada 30 s
    monitor_json_dir: str = ""    # vazio = %APPDATA%/RPAHub/monitor
    monitor_mysql: bool = False   # envia para as tabelas rpa_agentes / rpa_robos / rpa_execucoes
    monitor_mysql_profile: str = ""

    @staticmethod
    def from_dict(d: dict) -> "AppSettings":
        return _from_dict(AppSettings, d)

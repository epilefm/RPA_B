"""Variáveis dinâmicas usadas em valores de passos e nomes de arquivo.

Exemplos:  {hoje}  {ontem}  {hoje-7}  {hoje+1}  {inicio_mes}  {fim_mes}
           {inicio_mes_anterior}  {fim_mes_anterior}  {inicio_ano}  {usuario}
Nome de arquivo: {robo}  {data}  {hora}
"""
from __future__ import annotations

import calendar
import getpass
import re
from datetime import date, datetime, timedelta

VARIABLE_HELP: list[tuple[str, str]] = [
    ("{hoje}", "Data de hoje"),
    ("{ontem}", "Data de ontem"),
    ("{hoje-7}", "Hoje menos N dias (qualquer número)"),
    ("{hoje+1}", "Hoje mais N dias"),
    ("{inicio_mes}", "1º dia do mês atual"),
    ("{fim_mes}", "Último dia do mês atual"),
    ("{inicio_mes_anterior}", "1º dia do mês passado"),
    ("{fim_mes_anterior}", "Último dia do mês passado"),
    ("{inicio_ano}", "1º de janeiro"),
    ("{usuario}", "Usuário do Windows"),
]

_PATTERN = re.compile(r"\{(\w+)([+-]\d+)?\}")


def format_sap_date(d: date, fmt: str = "DD.MM.YYYY") -> str:
    return (fmt.replace("YYYY", f"{d.year:04d}")
               .replace("MM", f"{d.month:02d}")
               .replace("DD", f"{d.day:02d}"))


def _date_value(name: str, today: date) -> date | None:
    first = today.replace(day=1)
    if name == "hoje":
        return today
    if name == "ontem":
        return today - timedelta(days=1)
    if name == "amanha":
        return today + timedelta(days=1)
    if name == "inicio_mes":
        return first
    if name == "fim_mes":
        return today.replace(day=calendar.monthrange(today.year, today.month)[1])
    if name == "fim_mes_anterior":
        return first - timedelta(days=1)
    if name == "inicio_mes_anterior":
        return (first - timedelta(days=1)).replace(day=1)
    if name == "inicio_ano":
        return today.replace(month=1, day=1)
    return None


def render(text: str, date_format: str = "DD.MM.YYYY", extra: dict | None = None) -> str:
    if not text or "{" not in text:
        return text
    today = date.today()
    extra = extra or {}

    def repl(m: re.Match) -> str:
        name, offset = m.group(1).lower(), m.group(2)
        d = _date_value(name, today)
        if d is not None:
            if offset:
                d = d + timedelta(days=int(offset))
            return format_sap_date(d, date_format)
        if name == "usuario":
            return getpass.getuser()
        if name in extra:
            return str(extra[name])
        return m.group(0)

    return _PATTERN.sub(repl, text)


def render_filename(pattern: str, robot_name: str) -> str:
    now = datetime.now()
    safe_robot = re.sub(r'[\\/:*?"<>|]+', "_", robot_name).strip() or "robo"
    out = render(pattern or "{robo}", "YYYY-MM-DD", {
        "robo": safe_robot,
        "data": now.strftime("%Y-%m-%d"),
        "hora": now.strftime("%H%M%S"),
    })
    return re.sub(r'[\\/:*?"<>|]+', "_", out)

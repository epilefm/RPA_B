"""Gravador web: abre o navegador do Playwright (codegen); você clica no sistema e os passos
viram passos editáveis do robô — como o Alt+F12 do SAP.

* Abre já logado (usa a sessão salva do perfil), então normalmente nem grava o login.
* Se a gravação tiver login, esses passos são removidos (o login é do perfil, e a senha
  nunca fica salva nos passos) e os seletores de login são sugeridos para o perfil.
* Cliques dentro de `with page.expect_download()` viram passos "Clicar e baixar arquivo".
"""
from __future__ import annotations

import ast
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from ..models import MesProfile, Step
from ..paths import temp_dir
from .web import CHANNELS, browser_in_use, state_path

ACTIONS = {"click": "click", "dblclick": "click", "fill": "fill", "select_option": "select",
           "check": "check", "uncheck": "uncheck", "press": "press", "set_checked": "check"}
_PASSWORD_HINT = re.compile(r"senha|password|passwd|pwd|\bpass\b", re.I)
INTERNAL_URLS = ("edge://", "chrome://", "about:", "devtools://", "chrome-extension://")


@dataclass
class RecordResult:
    steps: list[Step] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    login_hints: dict[str, str] = field(default_factory=dict)
    has_download: bool = False


def _locator_text(node: ast.AST, src: str = "") -> str:
    text = (ast.get_source_segment(src, node) if src else None) or ast.unparse(node)
    return text[5:] if text.startswith("page.") else re.sub(r"^page\d+\.", "", text)


def _friendly(target: str) -> str:
    m = re.search(r'name="([^"]+)"', target) or re.search(r'\("([^"]+)"', target)
    return m.group(1)[:40] if m else target[:40]


def _walk(body: list[ast.stmt], out: list[tuple[str, str, str, bool]], in_download: bool = False,
          src: str = ""):
    """Coleta (ação, alvo, valor, é_download) na ordem do script."""
    for st in body:
        if isinstance(st, ast.With):
            is_dl = any("expect_download" in ast.unparse(item.context_expr) for item in st.items)
            _walk(st.body, out, in_download or is_dl, src)
            continue
        if isinstance(st, ast.FunctionDef):
            _walk(st.body, out, in_download, src)
            continue
        if not isinstance(st, ast.Expr) or not isinstance(st.value, ast.Call):
            continue
        call = st.value
        if not isinstance(call.func, ast.Attribute):
            continue
        action = call.func.attr
        owner = call.func.value
        owner_txt = ast.unparse(owner)
        args = []
        for a in call.args:
            try:
                args.append(ast.literal_eval(a))
            except ValueError:
                args.append(ast.unparse(a))
        kwargs = {}
        for kw in call.keywords:
            try:
                kwargs[kw.arg] = ast.literal_eval(kw.value)
            except ValueError:
                pass
        root = re.match(r"^(page\d*)(?=\.|$)", owner_txt)
        if re.fullmatch(r"page\d*\.keyboard", owner_txt):
            if action == "press" and args:
                out.append(("press", "", str(args[0]), in_download))
            elif action in ("type", "insert_text") and args:
                out.append(("type", "", str(args[0]), in_download))
            continue
        if re.fullmatch(r"page\d*\.mouse", owner_txt):
            out.append(("mouse", "", "", False))
            continue
        if action == "goto" and root and owner_txt == root.group(1):
            url = str(args[0]) if args else ""
            if url.lower().startswith(INTERNAL_URLS):
                # ex.: o Edge abre edge://downloads-hub sozinho após baixar — não é passo do robô
                out.append(("other_page", root.group(1), url, False))
                continue
            out.append(("goto", "", url, False))
        elif action in ACTIONS and root:
            # ações em abas abertas pelo sistema (page1…) entram normalmente: na execução o robô
            # passa automaticamente para a aba nova
            value = ""
            if action in ("fill", "press", "select_option"):
                v = args[0] if args else (kwargs.get("label") or kwargs.get("value") or "")
                value = v if not isinstance(v, list) else (v[0] if v else "")
            raw_action = "dblclick" if action == "dblclick" else ACTIONS[action]
            out.append((raw_action, _locator_text(owner, src), str(value), in_download))
        elif action.startswith("to_be_visible") and owner_txt.startswith("expect("):
            inner = owner.args[0] if isinstance(owner, ast.Call) and owner.args else None
            if inner is not None:
                out.append(("wait_for", _locator_text(inner, src), "", False))


def _date_to_variable(value: str, date_format: str) -> str:
    """'2026-11-24' gravado hoje → '{hoje}'; ontem → '{hoje-1}'. Só converte datas dos últimos
    ~3 meses e no MESMO formato do perfil (senão o campo receberia outro formato)."""
    from datetime import date, timedelta

    from ..variables import format_sap_date
    v = (value or "").strip()
    if not v or len(v) != len(date_format):
        return ""
    today = date.today()
    for delta in range(0, 93):
        if format_sap_date(today - timedelta(days=delta), date_format) == v:
            return "{hoje}" if delta == 0 else f"{{hoje-{delta}}}"
    if format_sap_date(today + timedelta(days=1), date_format) == v:
        return "{hoje+1}"
    return ""


def _strip_login(raw: list[tuple[str, str, str, bool]], res: "RecordResult") -> list[tuple[str, str, str, bool]]:
    """Remove o bloco de login inteiro: cliques, digitação e teclas (Tab/Enter) nos campos de
    usuário e senha, o clique em 'Entrar' e a abertura da página de login logo antes."""
    pw_idx = next((i for i, (a, t, _, _) in enumerate(raw) if a == "fill" and _PASSWORD_HINT.search(t)), None)
    if pw_idx is None:
        return raw
    pw_target = raw[pw_idx][1]
    user_idx = next((k for k in range(pw_idx - 1, max(-1, pw_idx - 9), -1)
                     if raw[k][0] == "fill" and raw[k][1] != pw_target), None)
    user_target = raw[user_idx][1] if user_idx is not None else ""
    login_targets = {pw_target} | ({user_target} if user_target else set())
    field_actions = ("click", "fill", "press")
    start = pw_idx
    while start > 0 and raw[start - 1][0] in field_actions and raw[start - 1][1] in login_targets:
        start -= 1
    end = pw_idx
    while end + 1 < len(raw) and raw[end + 1][0] in field_actions and raw[end + 1][1] in login_targets:
        end += 1
    submit = ""
    submitted_by_enter = raw[end][0] == "press" and str(raw[end][2]).lower() == "enter"
    if not submitted_by_enter and end + 1 < len(raw) and raw[end + 1][0] in ("click", "press"):
        end += 1
        submit = raw[end][1] if raw[end][0] == "click" else ""
    login_url = ""
    if start > 0 and raw[start - 1][0] == "goto":
        start -= 1
        login_url = raw[start][2]
    res.login_hints = {"login_url": login_url, "user_selector": user_target,
                       "password_selector": pw_target, "submit_selector": submit}
    res.warnings.append("Os passos de login da gravação foram removidos: o login é feito pelo perfil "
                        "MES (a senha nunca fica salva nos passos).")
    return raw[:start] + raw[end + 1:]


def parse_codegen(code: str, profile: MesProfile | None = None) -> RecordResult:
    res = RecordResult()
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        res.warnings.append(f"Não consegui ler a gravação: {exc}")
        return res
    raw: list[tuple[str, str, str, bool]] = []
    _walk(tree.body, raw, src=code)

    # ---- páginas internas do navegador e cliques por coordenada
    if any(r[0] == "other_page" for r in raw):
        res.warnings.append("Páginas internas do navegador (ex.: lista de downloads do Edge) foram ignoradas.")
    if any(r[0] == "mouse" for r in raw):
        res.warnings.append("Cliques por posição do mouse foram ignorados (quebram se a tela mudar). "
                            "Grave clicando direto no botão/campo.")
    raw = [r for r in raw if r[0] not in ("other_page", "mouse")]

    # ---- remove o login gravado (senha nunca fica nos passos)
    raw = _strip_login(raw, res)

    # ---- converte; cliques redundantes antes de "fill" no mesmo campo são descartados
    for i, (action, target, value, is_dl) in enumerate(raw):
        nxt = raw[i + 1] if i + 1 < len(raw) else None
        if action == "click" and nxt and nxt[0] == "fill" and nxt[1] == target:
            continue
        if action in ("click", "dblclick") and is_dl:
            res.steps.append(Step("download", target, "", "", f"Baixar: {_friendly(target)}"))
            res.has_download = True
        elif action == "dblclick":
            res.steps.append(Step("click", target, "", "dblclick", f"Duplo clique: {_friendly(target)}"))
        elif action == "type":
            res.steps.append(Step("type", "", value, "", "Digitar"))
        elif action == "press" and not target:
            res.steps.append(Step("press", "", value, "", f"Tecla {value}"))
        elif action == "goto":
            url = value
            if profile and profile.base_url and url.startswith(profile.base_url.rstrip("/")):
                url = url[len(profile.base_url.rstrip("/")):] or "/"
            res.steps.append(Step("goto", "", url, "", f"Abrir {url}"))
        else:
            if action == "fill" and profile is not None:
                dyn = _date_to_variable(value, profile.date_format)
                if dyn:
                    res.warnings.append(f"A data {value} virou {dyn} — assim o filtro acompanha o dia da "
                                        "execução. Troque no passo se quiser uma data fixa.")
                    value = dyn
            res.steps.append(Step(action, target, value, "", _friendly(target)))
    if not res.steps:
        res.warnings.append("Nenhuma ação encontrada na gravação.")
    elif not res.has_download:
        res.warnings.append("Nenhum download foi gravado — o robô vai ler a tabela da página. "
                            "Para baixar o Excel, grave o clique no botão de exportar.")
    return res


def start_recorder(profile: MesProfile) -> tuple[subprocess.Popen, Path]:
    """Abre o gravador do Playwright no navegador do perfil (já logado, se houver sessão)."""
    out = temp_dir() / f"gravacao_{profile.id}.py"
    out.unlink(missing_ok=True)
    cmd = [sys.executable, "-m", "playwright", "codegen", "--target", "python", "-o", str(out),
           "--lang", "pt-BR", "--viewport-size", "1440,900"]
    name, _ = browser_in_use(profile)   # se o preferido está falhando, grava no que funciona
    if name == "firefox":
        cmd += ["--browser", "firefox"]
    else:
        channel = CHANNELS.get(name, "msedge")
        if channel:
            cmd += ["--channel", channel]
    sp = state_path(profile.id)
    if sp.exists():
        cmd += ["--load-storage", str(sp)]
    url = profile.base_url or profile.login_url
    if url:
        cmd.append(url)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(cmd, creationflags=flags), out

"""Importa uma gravação do SAP GUI (Alt+F12 → Gravação e reprodução de scripts → .vbs)
e converte em passos editáveis do robô.

Detecta automaticamente:
  * okcode /nXXXX + Enter     → passo "Abrir transação"
  * Shift+F5 + V-LOW + F8     → passo "Carregar variante"
  * exportação manual (Excel / arquivo local / %pc) → é desativada, pois o robô
    extrai os dados sozinho, e a grade usada vira o alvo da extração.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from ..models import Step

_LINE = re.compile(r'session\.findById\("([^"]+)"\)((?:\.\w+)+)\s*(=\s*(.+)|(.*))$', re.I)
_SKIP_METHODS = {"setfocus", "maximize", "restore", "resizeworkingpane", "iconify",
                 "caretposition", "verticalscrollbar.position_skip"}
_EXPORT_ITEMS = {"&XXL", "&PC", "%PC", "&MB_EXPORT", "&MB_EXPORT_DIRECT"}
_PREFIXES = ("ctxt", "txt", "pwd", "chk", "rad", "cmb", "btn", "tabp", "tabs", "lbl", "cntl",
             "shell", "sub", "okcd")


@dataclass
class ImportResult:
    steps: list[Step] = field(default_factory=list)
    grid_id: str = ""
    extract_method: str = ""
    warnings: list[str] = field(default_factory=list)


def _parse_literal(token: str):
    t = token.strip()
    if t.startswith('"') and t.endswith('"') and len(t) >= 2:
        return t[1:-1].replace('""', '"')
    if t.lower() in ("true", "false"):
        return t.lower() == "true"
    try:
        return int(t)
    except ValueError:
        try:
            return float(t)
        except ValueError:
            return t


def _split_args(text: str) -> list:
    args, cur, in_str = [], "", False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == '"':
            if in_str and i + 1 < len(text) and text[i + 1] == '"':
                cur += '""'
                i += 2
                continue
            in_str = not in_str
            cur += ch
        elif ch == "," and not in_str:
            args.append(cur)
            cur = ""
        else:
            cur += ch
        i += 1
    if cur.strip():
        args.append(cur)
    return [_parse_literal(a) for a in args]


_KNOWN_BUTTONS = {
    "wnd[0]/tbar[1]/btn[8]": "Executar (F8)",
    "wnd[0]/tbar[0]/btn[3]": "Voltar (F3)",
    "wnd[0]/tbar[0]/btn[11]": "Gravar",
    "wnd[0]/tbar[1]/btn[17]": "Obter variante",
    "wnd[1]/tbar[0]/btn[0]": "Confirmar pop-up",
    "wnd[1]/tbar[0]/btn[8]": "Confirmar pop-up (F8)",
    "wnd[1]/tbar[0]/btn[12]": "Cancelar pop-up",
}


def friendly_name(element_id: str) -> str:
    if element_id in _KNOWN_BUTTONS:
        return _KNOWN_BUTTONS[element_id]
    last = element_id.rstrip("/").split("/")[-1]
    for p in _PREFIXES:
        if last.startswith(p) and len(last) > len(p):
            last = last[len(p):]
            break
    return last


def parse_vbs(text: str) -> ImportResult:
    raw: list[tuple[str, str, object]] = []   # (id, membro, valor|args)
    kinds: list[str] = []                    # "set" | "call"
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("'") or "session.findById" not in line:
            continue
        m = _LINE.search(line)
        if not m:
            continue
        element_id, member = m.group(1), m.group(2).lstrip(".")
        if m.group(4) is not None:
            raw.append((element_id, member, _parse_literal(m.group(4))))
            kinds.append("set")
        else:
            raw.append((element_id, member, _split_args(m.group(5) or "")))
            kinds.append("call")

    res = ImportResult()
    exporting = False
    i = 0
    while i < len(raw):
        eid, member, val = raw[i]
        kind = kinds[i]
        low = member.lower()
        nxt = raw[i + 1] if i + 1 < len(raw) else None

        if low in _SKIP_METHODS or (kind == "set" and low == "caretposition"):
            i += 1
            continue

        # marcadores de exportação manual
        args_upper = [str(a).upper() for a in val] if isinstance(val, list) else []
        okcd_value = str(val).strip().upper() if kind == "set" and eid.endswith("okcd") else ""
        if not exporting and (any(a in _EXPORT_ITEMS for a in args_upper) or okcd_value == "%PC"):
            exporting = True
            if "shell" in eid and okcd_value != "%PC":
                res.grid_id = eid
                res.extract_method = "grid_export"
            else:
                res.extract_method = "list_pc"
            res.warnings.append("A exportação manual da gravação foi desativada: o robô extrai "
                                "e trata os dados automaticamente.")

        step: Step | None = None
        consumed = 1
        if kind == "set" and eid.endswith("tbar[0]/okcd") and low == "text":
            code = str(val).strip()
            is_enter = (nxt and nxt[1].lower() == "sendvkey" and nxt[0] == "wnd[0]"
                        and nxt[2] in ([0], []))
            if code and not code.startswith("%") and not code.lower().startswith("/o") and is_enter:
                tcode = code[2:] if code.lower().startswith("/n") else code
                step = Step("transaction", "", tcode, "", f"Transação {tcode.upper()}")
                consumed = 2
            else:
                step = Step("set", eid, code, "text", "Código de comando")
        elif kind == "call" and low == "sendvkey" and val == [17] or \
                (kind == "call" and low == "press" and eid.endswith("tbar[1]/btn[17]")):
            # Shift+F5: tenta montar um passo de variante
            variant, j = None, i + 1
            while j < len(raw) and raw[j][0].startswith("wnd[1]"):
                if raw[j][0].endswith("txtV-LOW") and raw[j][1].lower() == "text":
                    variant = str(raw[j][2])
                if raw[j][0].endswith("tbar[0]/btn[8]") and raw[j][1].lower() == "press":
                    j += 1
                    break
                j += 1
            if variant:
                step = Step("variant", "", variant, "", f"Variante {variant}")
                consumed = j - i
            else:
                step = Step("vkey", "wnd[0]", "17", "", "Obter variante")
        elif kind == "set":
            v = val if not isinstance(val, bool) else ("true" if val else "false")
            step = Step("set", eid, str(v), member, friendly_name(eid))
        elif low == "press":
            step = Step("press", eid, "", "", friendly_name(eid))
        elif low == "sendvkey":
            step = Step("vkey", eid, str(val[0] if val else 0), "", "")
        elif low == "select" and not val:
            step = Step("select", eid, "", "", friendly_name(eid))
        else:
            step = Step("call", eid, json.dumps(val, ensure_ascii=False), member,
                        f"{member} {friendly_name(eid)}")

        if exporting:
            step.enabled = False
            step.note = f"[desativado: exportação manual] {step.note}".strip()
        res.steps.append(step)
        i += consumed

    # Se não havia exportação, marca F8 final como ponto de extração automática.
    if not res.extract_method:
        res.extract_method = "auto"
    if not res.steps:
        res.warnings.append("Nenhum comando session.findById encontrado no arquivo.")
    return res

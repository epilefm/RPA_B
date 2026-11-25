"""Modelos para criar robôs rapidamente."""
from __future__ import annotations

from ..models import Robot, Step

# Sugestões de transações comuns (só preenchem o campo — não dependem de IDs de tela)
COMMON_TCODES: list[tuple[str, str]] = [
    ("MB52", "Estoque por depósito"),
    ("MB51", "Movimentos de material"),
    ("MMBE", "Visão de estoque"),
    ("COOIS", "Ordens de produção"),
    ("ME2N", "Pedidos de compra"),
    ("MD04", "Necessidades/estoque"),
    ("VA05", "Ordens de venda"),
    ("IW38", "Ordens de manutenção"),
    ("CO03", "Exibir ordem"),
    ("ZSE16N", "SE16N / tabelas"),
]


def report_with_variant(name: str, tcode: str, variant: str, profile_id: str = "") -> Robot:
    """O jeito mais rápido e robusto: o usuário salva uma variante no SAP com os filtros
    e o robô só carrega a variante e executa (F8)."""
    steps = [Step("transaction", "", tcode.strip().upper(), "", f"Transação {tcode.upper()}")]
    if variant.strip():
        steps.append(Step("variant", "", variant.strip(), "", f"Variante {variant.strip()}"))
    steps.append(Step("vkey", "wnd[0]", "8", "", "Executar (F8)"))
    r = Robot(name=name or tcode.upper(), profile_id=profile_id, steps=steps)
    r.description = f"{tcode.upper()}" + (f" · variante {variant}" if variant else "")
    return r


def blank(profile_id: str = "", system: str = "SAP") -> Robot:
    r = Robot(profile_id=profile_id, system=system)
    if system == "MES":
        r.name = "Robô MES"
        r.steps = [Step("goto", "", "/", "", "Abrir página inicial")]
    return r

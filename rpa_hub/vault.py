"""Cofre de senhas — usa o Gerenciador de Credenciais do Windows (keyring).

As senhas nunca são gravadas em texto no data.json.
Chaves:
  sap:<perfil>       senha atual do SAP
  sap-new:<perfil>   nova senha a aplicar quando o SAP pedir troca (senha expirada)
  mysql:<perfil>     senha do banco
"""
from __future__ import annotations

import keyring
from keyring.errors import PasswordDeleteError

SERVICE = "RPAHub"


def get(kind: str, profile_id: str) -> str:
    try:
        return keyring.get_password(SERVICE, f"{kind}:{profile_id}") or ""
    except Exception:
        return ""


def set(kind: str, profile_id: str, password: str) -> None:  # noqa: A001 - API simples
    key = f"{kind}:{profile_id}"
    if password:
        keyring.set_password(SERVICE, key, password)
    else:
        delete(kind, profile_id)


def delete(kind: str, profile_id: str) -> None:
    try:
        keyring.delete_password(SERVICE, f"{kind}:{profile_id}")
    except (PasswordDeleteError, Exception):
        pass


def delete_profile(profile_id: str) -> None:
    for kind in ("sap", "sap-new", "mes", "mysql"):
        delete(kind, profile_id)

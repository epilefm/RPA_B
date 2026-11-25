"""Locais de arquivos graváveis (config, histórico, temporários)."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def data_dir() -> Path:
    """%APPDATA%/RPAHub — sobrevive a atualizações do executável."""
    base = os.environ.get("APPDATA") or str(Path.home())
    p = Path(base) / "RPAHub"
    p.mkdir(parents=True, exist_ok=True)
    return p


def temp_dir() -> Path:
    p = data_dir() / "tmp"
    p.mkdir(parents=True, exist_ok=True)
    return p


def logs_dir() -> Path:
    p = data_dir() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def default_export_dir() -> Path:
    return Path.home() / "Documents" / "RPA Hub"


def resource_dir() -> Path:
    """Arquivos somente-leitura empacotados (PyInstaller usa _MEIPASS)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent

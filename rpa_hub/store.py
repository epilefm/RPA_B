"""Persistência em JSON (%APPDATA%/RPAHub/data.json). Senhas NÃO ficam aqui (ver vault.py)."""
from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import asdict
from pathlib import Path

from .models import AppSettings, MesProfile, MySqlProfile, Robot, SapProfile, new_id
from .paths import data_dir


class Store:
    def __init__(self, path: Path | None = None):
        self.path = path or (data_dir() / "data.json")
        self._lock = threading.RLock()
        self.settings = AppSettings()
        self.sap_profiles: list[SapProfile] = []
        self.mes_profiles: list[MesProfile] = []
        self.mysql_profiles: list[MySqlProfile] = []
        self.robots: list[Robot] = []
        self.load()

    # ------------------------------------------------------------------ io
    def load(self) -> None:
        with self._lock:
            if not self.path.exists():
                self._migrate()
                return
            raw = json.loads(self.path.read_text(encoding="utf-8") or "{}")
            self.settings = AppSettings.from_dict(raw.get("settings"))
            self.sap_profiles = [SapProfile.from_dict(p) for p in raw.get("sap_profiles", [])]
            self.mes_profiles = [MesProfile.from_dict(p) for p in raw.get("mes_profiles", [])]
            self.mysql_profiles = [MySqlProfile.from_dict(p) for p in raw.get("mysql_profiles", [])]
            self.robots = [Robot.from_dict(r) for r in raw.get("robots", [])]
        self._migrate()

    def _migrate(self) -> None:
        """Identidade do agente e códigos dos robôs (instalações antigas não tinham)."""
        with self._lock:
            changed = False
            s = self.settings
            if not s.agent_id:
                s.agent_id = new_id()
                changed = True
            if not s.agent_name:
                s.agent_name = (os.environ.get("COMPUTERNAME") or "agente").upper()
                changed = True
            for r in self.robots:
                if not r.code:
                    r.code = self.next_code(r.system)
                    changed = True
            if changed:   # o ID do agente precisa ser o mesmo em toda abertura
                self.save()

    def save(self) -> None:
        with self._lock:
            raw = {
                "settings": asdict(self.settings),
                "sap_profiles": [asdict(p) for p in self.sap_profiles],
                "mes_profiles": [asdict(p) for p in self.mes_profiles],
                "mysql_profiles": [asdict(p) for p in self.mysql_profiles],
                "robots": [r.to_dict() for r in self.robots],
            }
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)  # gravação atômica

    # ------------------------------------------------------------------ helpers
    def robot(self, rid: str) -> Robot | None:
        return next((r for r in self.robots if r.id == rid), None)

    def sap_profile(self, pid: str) -> SapProfile | None:
        return next((p for p in self.sap_profiles if p.id == pid), None)

    def mes_profile(self, pid: str) -> MesProfile | None:
        return next((p for p in self.mes_profiles if p.id == pid), None)

    def mysql_profile(self, pid: str) -> MySqlProfile | None:
        return next((p for p in self.mysql_profiles if p.id == pid), None)

    def profiles_for(self, system: str) -> list:
        return self.mes_profiles if system == "MES" else self.sap_profiles

    def next_code(self, system: str) -> str:
        """Próximo código livre do sistema: SAP-001, SAP-002… / MES-001…"""
        prefix = "MES" if system == "MES" else "SAP"
        used = [int(m.group(1)) for r in self.robots
                if (m := re.fullmatch(rf"{prefix}-(\d+)", (r.code or "").strip().upper()))]
        return f"{prefix}-{max(used, default=0) + 1:03d}"

    def code_owner(self, code: str, exclude_id: str = "") -> Robot | None:
        c = code.strip().upper()
        return next((r for r in self.robots if r.id != exclude_id and r.code.strip().upper() == c), None)

    def table_owners(self, table: str, exclude_id: str = "") -> list[Robot]:
        """Robôs que já gravam nessa tabela MySQL."""
        return [r for r in self.robots if r.id != exclude_id and r.output.mysql_table
                and r.output.mysql_table == table]

    def unique_table(self, base: str, exclude_id: str = "") -> str:
        """Nome de tabela que nenhum outro robô usa: base, base_2, base_3…"""
        name, n = base, 2
        while self.table_owners(name, exclude_id):
            name = f"{base}_{n}"[:60]
            n += 1
        return name

    def _list_for(self, profile) -> list:
        if isinstance(profile, SapProfile):
            return self.sap_profiles
        if isinstance(profile, MesProfile):
            return self.mes_profiles
        return self.mysql_profiles

    def upsert_robot(self, robot: Robot) -> None:
        with self._lock:
            if not robot.code.strip() or self.code_owner(robot.code, robot.id):
                robot.code = self.next_code(robot.system)
            for i, r in enumerate(self.robots):
                if r.id == robot.id:
                    self.robots[i] = robot
                    break
            else:
                self.robots.append(robot)
            self.save()

    def delete_robot(self, rid: str) -> None:
        with self._lock:
            self.robots = [r for r in self.robots if r.id != rid]
            self.save()

    def upsert_profile(self, profile) -> None:
        with self._lock:
            target = self._list_for(profile)
            for i, p in enumerate(target):
                if p.id == profile.id:
                    target[i] = profile
                    break
            else:
                target.append(profile)
            self.save()

    def delete_profile(self, profile) -> None:
        with self._lock:
            target = self._list_for(profile)
            target[:] = [p for p in target if p.id != profile.id]
            self.save()

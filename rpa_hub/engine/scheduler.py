"""Agendador: dispara robôs por intervalo (a cada N min dentro de uma janela) ou horários fixos."""
from __future__ import annotations

from datetime import date, datetime, time as dtime, timedelta

from PySide6.QtCore import QObject, QTimer, Signal

from .. import history
from ..models import Robot
from ..store import Store
from .runner import RunManager

CATCH_UP = timedelta(minutes=20)   # horário fixo perdido há mais que isso não roda


def _parse_hhmm(s: str) -> dtime | None:
    try:
        h, m = s.strip().split(":")
        return dtime(int(h), int(m))
    except (ValueError, AttributeError):
        return None


def parse_times(text: str) -> list[dtime]:
    out = [_parse_hhmm(t) for t in text.replace(";", ",").split(",") if t.strip()]
    return sorted(t for t in out if t)


def parse_month_days(text: str) -> tuple[set[int], bool]:
    """'1, 15, U' → ({1, 15}, True)  (U/último = último dia do mês)."""
    days, last = set(), False
    for tok in text.replace(";", ",").split(","):
        tok = tok.strip().upper()
        if tok in ("U", "ULTIMO", "ÚLTIMO", "L"):
            last = True
        elif tok.isdigit() and 1 <= int(tok) <= 31:
            days.add(int(tok))
    return days, last


def _day_matches(s, d: date, anchor: date) -> bool:
    if s.mode in ("interval", "times"):
        wd = set(s.weekdays) if s.weekdays else set(range(7))
        return d.weekday() in wd
    if s.mode == "days":
        delta = (d - anchor).days
        return delta >= 0 and delta % max(1, s.every_days) == 0
    if s.mode == "monthly":
        days, last = parse_month_days(s.month_days)
        is_last = (d + timedelta(days=1)).month != d.month
        # dia 31 em mês de 30 dias → roda no último dia
        return d.day in days or (last and is_last) or (is_last and any(x > d.day for x in days))
    return False


def next_run(robot: Robot, last: datetime | None, now: datetime | None = None) -> datetime | None:
    """Próxima execução prevista. `last` = último disparo (manual ou agendado)."""
    s = robot.schedule
    now = now or datetime.now()
    if s.mode == "manual" or not robot.enabled:
        return None
    if last is None and s.mode != "interval":
        # robô recém-criado não dispara na hora por um horário que já passou
        try:
            last = datetime.fromisoformat(robot.created_at)
        except (TypeError, ValueError):
            last = None
    try:
        anchor = date.fromisoformat(s.start_date) if s.start_date else None
    except ValueError:
        anchor = None
    if anchor is None:
        try:
            anchor = datetime.fromisoformat(robot.created_at).date()
        except (TypeError, ValueError):
            anchor = now.date()
    horizon = 400 if s.mode in ("days", "monthly") else 15
    for day in range(0, horizon):
        d = (now + timedelta(days=day)).date()
        if not _day_matches(s, d, anchor):
            continue
        if s.mode == "interval":
            start = _parse_hhmm(s.window_start) or dtime(0, 0)
            end = _parse_hhmm(s.window_end) or dtime(23, 59)
            w_start, w_end = datetime.combine(d, start), datetime.combine(d, end)
            step = timedelta(minutes=max(1, s.interval_min))
            cand = max(w_start, last + step) if last else max(w_start, now)
            if cand <= w_end:
                return max(cand, now)
            continue
        # times / days / monthly → horários fixos no dia
        for t in parse_times(s.times) or [dtime(7, 0)]:
            cand = datetime.combine(d, t)
            if last is not None and last >= cand:
                continue
            if cand >= now:
                return cand
            # horário já passou e não rodou (app fechado?)
            limit = datetime.combine(cand.date(), dtime(23, 59, 59)) if s.catch_up else cand + CATCH_UP
            if now <= limit:
                return now
    return None


def upcoming(robot: Robot, count: int = 4, last: datetime | None = None,
             now: datetime | None = None) -> list[datetime]:
    """Próximas N execuções (para mostrar no editor)."""
    now = now or datetime.now()
    out: list[datetime] = []
    for _ in range(count):
        nxt = next_run(robot, last, now)
        if nxt is None:
            break
        out.append(nxt)
        last = nxt
        now = nxt + timedelta(seconds=1)
    return out


class Scheduler(QObject):
    tick = Signal()

    def __init__(self, store: Store, runner: RunManager, parent=None):
        super().__init__(parent)
        self.store, self.runner = store, runner
        self.timer = QTimer(self)
        self.timer.setInterval(20_000)
        self.timer.timeout.connect(self.check)
        self._last_fire: dict[str, datetime] = {}
        self._overlap_noted: dict[str, datetime] = {}

    def start(self) -> None:
        self.timer.start()
        QTimer.singleShot(3000, self.check)

    def stop(self) -> None:
        self.timer.stop()

    def last_trigger(self, robot: Robot) -> datetime | None:
        h = history.last_start(robot.id)
        mem = self._last_fire.get(robot.id)
        return max([x for x in (h, mem) if x], default=None)

    def next_for(self, robot: Robot) -> datetime | None:
        return next_run(robot, self.last_trigger(robot))

    def check(self) -> None:
        if not self.store.settings.scheduler_enabled:
            return
        now = datetime.now()
        for robot in list(self.store.robots):
            if robot.schedule.mode == "manual" or not robot.enabled:
                continue
            nxt = self.next_for(robot)
            if nxt is None or nxt > now:
                continue
            if self.runner.is_running(robot.id):
                # o horário chegou, mas a execução anterior DESTE robô ainda não terminou
                if robot.schedule.mode == "interval":
                    # repetição frequente: pula esta vez (a próxima vem no intervalo normal)
                    self._last_fire[robot.id] = now
                    self.runner.log.emit(robot.id, "warn",
                                         f"Execução das {nxt:%H:%M} pulada: a anterior ainda está rodando.")
                elif self._overlap_noted.get(robot.id) != nxt:
                    # horário fixo: não perde — roda assim que a atual terminar
                    self._overlap_noted[robot.id] = nxt
                    self.runner.log.emit(robot.id, "warn",
                                         f"Horário das {nxt:%H:%M} chegou com a execução anterior "
                                         "ainda rodando — roda logo em seguida.")
                continue
            self._last_fire[robot.id] = now
            self._overlap_noted.pop(robot.id, None)
            self.runner.run(robot, trigger="agendado")
        self.tick.emit()

"""Periodes de vacances (recurrentes MM-JJ ou absolues AAAA-MM-JJ) et dates perso.

Un voyage appartient a une periode s'il part le premier jour ou apres et revient le dernier jour ou avant.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Iterable

if TYPE_CHECKING:
    from .config import Config

RECURRING = re.compile(r"^(\d{2})-(\d{2})$")
ABSOLUTE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
CUSTOM_STAYS = (3, 5, 7, 10, 14)
CUSTOM_EMOJI = "📅"
CUSTOM_NAME = "Mes dates"


@dataclass(frozen=True)
class Period:
    id: str
    name: str
    emoji: str = "🗓️"
    start: str = ""  # "MM-DD" (chaque annee) ou "YYYY-MM-DD"
    end: str = ""
    stays: tuple[int, ...] = (4, 7)

    @property
    def absolute(self) -> bool:
        return bool(ABSOLUTE.match(self.start))


@dataclass(frozen=True)
class Window:
    period: Period
    first: date  # premier jour de depart possible
    last: date  # dernier jour de retour possible

    def contains(self, depart: date, ret: date) -> bool:
        return self.first <= depart and ret <= self.last


def valid_day(value: str) -> bool:
    """`value` est-il un MM-JJ ou AAAA-MM-JJ qui existe vraiment ?"""
    try:
        if RECURRING.match(value):
            date(2028, int(value[:2]), int(value[3:]))  # annee bissextile : 02-29 accepte
            return True
        if ABSOLUTE.match(value):
            date.fromisoformat(value)
            return True
    except ValueError:
        return False
    return False


def _occurrence(p: Period, year: int) -> tuple[date, date] | None:
    """Fenetre [debut, fin] d'une periode recurrente qui commence l'annee `year` (fin l'annee suivante si besoin)."""
    try:
        start = date(year, int(p.start[:2]), int(p.start[3:]))
        end = date(year, int(p.end[:2]), int(p.end[3:]))
    except ValueError:  # 29/02 une annee non bissextile
        return None
    if end < start:
        end = date(year + 1, end.month, end.day)
    return start, end


def _window(p: Period, start: date, end: date, today: date, min_lead: int, max_lead: int) -> Window | None:
    first = max(start, today + timedelta(days=min_lead))
    last = min(end, today + timedelta(days=max_lead))  # au-dela, Google ne vend pas encore : retour trop loin
    shortest = min(p.stays)
    if first + timedelta(days=shortest) > last:
        return None  # plus aucun sejour ne tient dans ce qu'il reste de la periode (ou de l'horizon de vente)
    return Window(p, first, last)


def resolve(p: Period, today: date, min_lead: int, max_lead: int) -> Window | None:
    """Prochaine occurrence atteignable de la periode, ou None."""
    if p.absolute:
        return _window(p, date.fromisoformat(p.start), date.fromisoformat(p.end), today, min_lead, max_lead)
    for year in (today.year - 1, today.year, today.year + 1):
        occ = _occurrence(p, year)
        if occ:
            w = _window(p, occ[0], occ[1], today, min_lead, max_lead)
            if w:
                return w
    return None


def active_windows(cfg: "Config", today: date, extra: Iterable[Period] = ()) -> list[Window]:
    """Periodes de config.yaml (liste + dates perso) puis `extra` (dates perso des telephones), resolues."""
    out: list[Window] = []
    seen: set[tuple[str, str]] = set()
    for p in [*cfg.periods.list, *cfg.periods.custom, *extra]:
        if (p.start, p.end) in seen:
            continue
        w = resolve(p, today, cfg.min_lead_days, cfg.periods.max_lead_days)
        if w:
            seen.add((p.start, p.end))
            out.append(w)
    return out


def periods_of(windows: Iterable[Window], depart: date, ret: date) -> list[Window]:
    return [w for w in windows if w.contains(depart, ret)]


def custom_period(start: str, end: str, idx: int | str, name: str = CUSTOM_NAME) -> Period | None:
    """Dates perso absolues (AAAA-MM-JJ) ; None si invalides ou a l'envers."""
    start, end = str(start or "").strip(), str(end or "").strip()
    if not (ABSOLUTE.match(start) and ABSOLUTE.match(end) and valid_day(start) and valid_day(end)):
        return None
    length = (date.fromisoformat(end) - date.fromisoformat(start)).days
    if length < 1:
        return None
    stays = tuple(s for s in CUSTOM_STAYS if s <= length) or (length,)
    return Period(id=f"perso-{idx}", name=name or CUSTOM_NAME, emoji=CUSTOM_EMOJI, start=start, end=end, stays=stays)


def badge(windows: Iterable[Window]) -> list[dict]:
    """Etiquettes d'un deal pour le site / les notifs."""
    return [{"id": w.period.id, "name": w.period.name, "emoji": w.period.emoji} for w in windows]

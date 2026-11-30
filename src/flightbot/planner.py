"""Choix des requetes : on visite d'abord les routes (origine -> destination) les moins recemment vues."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Sequence

from .config import Config
from .periods import Window, active_windows
from .store import Store

EMPTY_ROUTE_SLOWDOWN = 4


@dataclass(frozen=True)
class Task:
    origin: str
    dest: str
    depart: date
    ret: date
    kind: str  # short | long
    period: str | None = field(default=None, compare=False)  # id de la periode de vacances visee (hors cle)

    @property
    def key(self) -> str:
        return f"{self.origin}-{self.dest}-{self.depart:%Y%m%d}-{self.ret:%Y%m%d}"

    @property
    def route(self) -> tuple[str, str]:
        return (self.origin, self.dest)

    @property
    def stay(self) -> int:
        return (self.ret - self.depart).days


def random_task(cfg: Config, origin: str, dest_code: str, kind: str, today: date, rng: random.Random) -> Task:
    """Une date de depart au hasard dans la fenetre, avec un sejour tire dans `stays[kind]`."""
    offset = rng.randint(cfg.min_lead_days, cfg.horizon_days)
    depart = today + timedelta(days=offset)
    stay = rng.choice(cfg.stays[kind])
    return Task(origin, dest_code, depart, depart + timedelta(days=stay), kind)


def period_task(origin: str, dest_code: str, kind: str, window: Window, rng: random.Random) -> Task | None:
    """Un voyage tire DANS la fenetre de la periode (sejour pris dans `stays` de la periode), ou None."""
    span = (window.last - window.first).days
    stays = [s for s in window.period.stays if s <= span]
    if not stays:
        return None
    stay = rng.choice(stays)
    depart = window.first + timedelta(days=rng.randint(0, span - stay))
    return Task(origin, dest_code, depart, depart + timedelta(days=stay), kind, period=window.period.id)


def pick(
    cfg: Config,
    store: Store,
    limit: int,
    today: date,
    now: float,
    rng: random.Random | None = None,
    windows: Sequence[Window] | None = None,
    share: float | None = None,
) -> list[Task]:
    """Les `limit` routes les plus "perimees" (jamais vues d'abord), chacune avec une date au hasard.

    Une route long-courrier est revisitee plus souvent (`revisit_long_hours`) qu'une route courte
    (`revisit_short_hours`) : c'est la que se cachent les plus grosses erreurs de tarif.
    Une route qui n'a renvoye aucune offre (aeroport sans ce vol) est revisitee 4x moins souvent.
    """
    rng = rng or random.Random()
    state = store.route_state()
    routes = cfg.routes()
    rng.shuffle(routes)  # departage aleatoire des egalites

    def urgency(item) -> float:
        origin, dest = item
        seen = state.get((origin, dest.code))
        if seen is None:
            return float("inf")
        last_ts, last_min = seen
        interval = cfg.scan.revisit_long_hours if dest.kind == "long" else cfg.scan.revisit_short_hours
        if last_min is None:
            interval *= EMPTY_ROUTE_SLOWDOWN
        return (now - last_ts) / (interval * 3600.0)

    ranked = sorted(routes, key=urgency, reverse=True)[:limit]
    windows = active_windows(cfg, today) if windows is None else list(windows)
    share = cfg.periods.share if share is None else share
    tasks = []
    for o, d in ranked:
        task = None
        if windows and rng.random() < share:
            task = period_task(o, d.code, d.kind, rng.choice(windows), rng)
        tasks.append(task or random_task(cfg, o, d.code, d.kind, today, rng))
    return tasks


def neighbors(cfg: Config, task: Task, today: date, count: int, windows: Sequence[Window] = ()) -> list[Task]:
    """Dates voisines d'un bon prix : memes sejours decales de quelques jours, et autres durees le meme jour.

    Une tache de periode de vacances garde sa periode et reste dans sa fenetre.
    """
    window = next((w for w in windows if w.period.id == task.period), None) if task.period else None
    stays = window.period.stays if window else cfg.stays[task.kind]

    def ok(depart: date, ret: date) -> bool:
        if window:
            return window.contains(depart, ret)
        return today + timedelta(days=cfg.min_lead_days) <= depart <= today + timedelta(days=cfg.horizon_days)

    found: list[Task] = []
    for shift in (-2, 2, -5, 5):
        d = task.depart + timedelta(days=shift)
        if ok(d, d + timedelta(days=task.stay)):
            found.append(Task(task.origin, task.dest, d, d + timedelta(days=task.stay), task.kind, task.period))
    for stay in stays:
        r = task.depart + timedelta(days=stay)
        if stay != task.stay and ok(task.depart, r):
            found.append(Task(task.origin, task.dest, task.depart, r, task.kind, task.period))
    return found[:count]

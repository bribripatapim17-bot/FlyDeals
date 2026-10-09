"""Choix des requetes : on visite d'abord les routes (origine -> destination) les moins recemment vues."""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta

from .config import Config
from .store import Store

EMPTY_ROUTE_SLOWDOWN = 4


@dataclass(frozen=True)
class Task:
    origin: str
    dest: str
    depart: date
    ret: date
    kind: str  # short | long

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


def pick(cfg: Config, store: Store, limit: int, today: date, now: float, rng: random.Random | None = None) -> list[Task]:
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
    return [random_task(cfg, o, d.code, d.kind, today, rng) for o, d in ranked]


def neighbors(cfg: Config, task: Task, today: date, count: int) -> list[Task]:
    """Dates voisines d'un bon prix : memes sejours decales de quelques jours, et autres durees le meme jour."""
    last_day = today + timedelta(days=cfg.horizon_days)
    found: list[Task] = []
    for shift in (-2, 2, -5, 5):
        d = task.depart + timedelta(days=shift)
        if today + timedelta(days=cfg.min_lead_days) <= d <= last_day:
            found.append(Task(task.origin, task.dest, d, d + timedelta(days=task.stay), task.kind))
    for stay in cfg.stays[task.kind]:
        if stay != task.stay:
            found.append(Task(task.origin, task.dest, task.depart, task.depart + timedelta(days=stay), task.kind))
    return found[:count]

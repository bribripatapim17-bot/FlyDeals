"""Detection des bons plans et des erreurs de tarif."""

from __future__ import annotations

import statistics
from dataclasses import dataclass, replace
from datetime import date

from .config import Config, Destination, Filters
from .planner import Task
from .search import Offer
from .store import Store

TIER_GOOD = "good"
TIER_GREAT = "great"
TIER_ERROR = "error"

TIER_RANK = {TIER_GOOD: 1, TIER_GREAT: 2, TIER_ERROR: 3}


@dataclass(frozen=True)
class Alt:
    """Une autre date interessante pour la meme route."""

    depart: date
    ret: date
    price: int
    airlines: tuple[str, ...]
    stops: int

    @property
    def stay(self) -> int:
        return (self.ret - self.depart).days


@dataclass(frozen=True)
class Deal:
    task: Task
    offer: Offer
    ref: int
    ref_source: str  # "historique route (N obs.)", "historique destination (N obs.)" ou "estimation"
    pct_off: float
    saving: int
    tier: str
    alternatives: tuple[Alt, ...] = ()  # autres dates de la meme route, de la moins chere a la plus chere
    sample: bool = False  # True = offre fictive du test-notify, jamais issue d'une vraie recherche
    periods: tuple = ()  # periodes de vacances (periods.Window) couvertes par au moins une des dates

    def all_dates(self) -> list[tuple[date, date]]:
        return [(self.task.depart, self.task.ret)] + [(a.depart, a.ret) for a in self.alternatives]

    @property
    def price(self) -> int:
        return self.offer.price


def passes_filters(offer: Offer, filters: Filters) -> bool:
    if filters.max_stops is not None and offer.stops > filters.max_stops:
        return False
    if filters.max_flight_hours is not None and offer.flight_minutes > filters.max_flight_hours * 60:
        return False
    return True


def cheapest(offers: list[Offer], filters: Filters) -> Offer | None:
    ok = [o for o in offers if passes_filters(o, filters)]
    return min(ok, key=lambda o: o.price) if ok else None


def reference_price(store: Store, task: Task, dest: Destination, cfg: Config, now: float) -> tuple[int, str]:
    """Prix "normal" : mediane observee de la route, sinon de la destination, sinon estimation de config.yaml."""
    since = now - cfg.history.window_days * 86400
    prices = store.history(task.origin, task.dest, since)
    if len(prices) >= cfg.history.min_samples:
        return int(statistics.median(prices)), f"historique route ({len(prices)} obs.)"
    pooled = store.history_dest(task.dest, since)
    if len(pooled) >= cfg.history.dest_min_samples:
        return int(statistics.median(pooled)), f"historique destination ({len(pooled)} obs.)"
    return dest.ref_price, "estimation"


def classify(pct_off: float, cfg: Config) -> str | None:
    t = cfg.thresholds
    if pct_off >= t.error_pct:
        return TIER_ERROR
    if pct_off >= t.great_pct:
        return TIER_GREAT
    if pct_off >= t.good_pct:
        return TIER_GOOD
    return None


def discount_pct(price: int, ref: int) -> float:
    return (ref - price) / ref * 100.0 if ref > 0 else 0.0


def evaluate(task: Task, best: Offer, ref: int, source: str, cfg: Config) -> Deal | None:
    """Compare l'offre la moins chere a la reference (calculee AVANT d'enregistrer ce prix dans l'historique)."""
    if ref <= 0:
        return None
    saving = ref - best.price
    pct = discount_pct(best.price, ref)
    tier = classify(pct, cfg)
    if tier is None:
        return None
    if source == "estimation" and pct < cfg.thresholds.estimation_min_pct:
        return None  # reference non calibree : on n'alerte que sur un ecart net
    if tier == TIER_ERROR and not source.startswith("historique route"):
        # Le jackpot (avec mention @toi) exige le prix habituel de CETTE route. Une estimation, ou une mediane
        # de destination qui melange toutes les origines et toutes les dates (Charleroi low-cost et Strasbourg
        # a Noel dans le meme panier), gonfle le "prix habituel" et fabrique de faux jackpots.
        tier = TIER_GREAT
    min_saving = cfg.thresholds.min_saving_long if task.kind == "long" else cfg.thresholds.min_saving_short
    if saving < min_saving:
        return None
    return Deal(task=task, offer=best, ref=ref, ref_source=source, pct_off=pct, saving=saving, tier=tier)


def with_alternatives(main: Deal, candidates: list[tuple[Task, Offer]], cfg: Config) -> Deal:
    """Ajoute les autres dates de la meme route (vues pendant ce run) proches du meilleur prix."""
    ceiling = main.price * (1 + cfg.alerts.alt_max_over_best_pct / 100.0)
    seen = {(main.task.depart, main.task.ret)}
    alts: list[Alt] = []
    for task, offer in sorted(candidates, key=lambda c: c[1].price):
        dates = (task.depart, task.ret)
        if task.route != main.task.route or dates in seen or offer.price > ceiling:
            continue
        seen.add(dates)
        alts.append(Alt(task.depart, task.ret, offer.price, offer.airlines, offer.stops))
        if len(alts) >= cfg.alerts.max_dates - 1:
            break
    if not alts:
        return main
    return Deal(
        task=main.task, offer=main.offer, ref=main.ref, ref_source=main.ref_source, pct_off=main.pct_off,
        saving=main.saving, tier=main.tier, alternatives=tuple(alts), sample=main.sample, periods=main.periods,
    )


def with_periods(deal: Deal, windows) -> Deal:
    """Etiquette le deal avec les periodes de vacances que couvre au moins une de ses dates."""
    hit = tuple(w for w in windows if any(w.contains(d, r) for d, r in deal.all_dates()))
    return replace(deal, periods=hit) if hit != deal.periods else deal

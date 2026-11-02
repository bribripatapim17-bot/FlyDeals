from __future__ import annotations

import json
from datetime import date

import pytest

from flightbot.config import Config, parse_config
from flightbot.planner import Task
from flightbot.search import Leg, Offer


@pytest.fixture(autouse=True)
def no_registry(monkeypatch):
    """Aucun test ne joint le vrai registre du site."""
    import flightbot.webpush as wp

    monkeypatch.setattr(wp, "fetch_registry", lambda site_url, key, timeout=15: [])
    monkeypatch.setattr(wp, "remove_from_registry", lambda site_url, key, endpoint: None)


@pytest.fixture
def cfg() -> Config:
    return parse_config(
        {
            "origins": {
                "LYS": {"name": "Lyon", "country": "FR"},
                "FRA": {"name": "Francfort", "country": "DE"},
                "CRL": {"name": "Charleroi", "country": "BE", "kinds": ["short"]},
            },
            "destinations": [
                {"code": "BCN", "name": "Barcelone", "country": "ES", "kind": "short", "ref_price": 200},
                {"code": "HKG", "name": "Hong Kong", "country": "HK", "kind": "long", "ref_price": 900},
            ],
            "channels": ["discord_webhook"],
            "horizon_days": 40,
            "min_lead_days": 7,
            "stays": {"short": [3, 5], "long": [7, 14]},
            "scan": {"delay_min": 0, "delay_max": 0, "per_run_limit": 50},
        }
    )


def make_offer(price: int, stops: int = 0, airlines=("Vueling",), minutes: int = 100) -> Offer:
    codes = ["LYS"] + [f"X{i}" for i in range(stops)] + ["BCN"]
    legs = tuple(Leg(codes[i], codes[i + 1], minutes) for i in range(len(codes) - 1))
    return Offer(price=price, airlines=tuple(airlines), legs=legs)


def make_task(origin="LYS", dest="BCN", depart=date(2026, 11, 20), stay=4, kind="short") -> Task:
    from datetime import timedelta

    return Task(origin, dest, depart, depart + timedelta(days=stay), kind)


def make_deal_for_tier(cfg, tier: str, sample: bool = False):
    """Un Deal minimal d'un niveau donne (pour tester le routage par salon)."""
    from datetime import date as _date

    from flightbot.analyze import Deal

    task = make_task(dest="BCN", depart=_date(2026, 11, 20))
    pct = {"good": 30.0, "great": 48.0, "error": 75.0}[tier]
    return Deal(task=task, offer=make_offer(100), ref=200, ref_source="historique route (12 obs.)",
                pct_off=pct, saving=100, tier=tier, sample=sample)


def _leg(frm: str, to: str, minutes: int) -> list:
    leg = [None] * 22
    leg[3], leg[6], leg[11] = frm, to, minutes
    return leg


def _entry(price: int, airlines: list[str], legs: list[list]) -> list:
    return [[None, airlines, legs], [[None, price]]]


def google_page(best: list | None, other: list | None, *, error: bool = False) -> str:
    """Page Google Flights synthetique au format reel (script.ds:1)."""
    if error:
        data = "errorHasStatus: true"
    else:
        payload = [None, None, [best] if best is not None else None, [other] if other is not None else None, None]
        data = json.dumps(payload)
    return (
        "<html><body><script class=\"ds:1\" nonce=\"x\">"
        f"AF_initDataCallback({{key: 'ds:1', hash: '2', data:{data}, sideChannel: {{}}}});"
        "</script></body></html>"
    )


@pytest.fixture
def entry():
    return _entry


@pytest.fixture
def leg():
    return _leg

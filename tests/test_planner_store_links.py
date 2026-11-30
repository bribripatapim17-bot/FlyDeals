import random
from datetime import date, timedelta

import pytest

from flightbot import planner
from flightbot.config import ConfigError, load_config, parse_config
from flightbot.links import google_flights_url, skyscanner_url
from flightbot.store import Store

TODAY = date(2026, 10, 7)
NOW = 1_000_000_000.0
H = 3600.0


def test_skyscanner_url_format():
    url = skyscanner_url("LYS", "HKG", date(2026, 10, 27), date(2026, 11, 3))
    assert url == (
        "https://www.skyscanner.fr/transport/vols/lys/hkg/261027/261103/"
        "?adultsv2=1&cabinclass=economy&rtn=1&preferdirects=false"
    )


def test_google_flights_url():
    url = google_flights_url("LYS", "BCN", date(2026, 11, 20), date(2026, 11, 24))
    assert url.startswith("https://www.google.com/travel/flights/search?tfs=") and "curr=EUR" in url


# --- routes / kinds ---------------------------------------------------------------
def test_routes_respect_origin_kinds(cfg):
    routes = {(o, d.code) for o, d in cfg.routes()}
    assert routes == {("LYS", "BCN"), ("LYS", "HKG"), ("FRA", "BCN"), ("FRA", "HKG"), ("CRL", "BCN")}


def test_config_rejects_typos_bad_kinds_and_channels():
    base = {"origins": ["LYS"], "destinations": [{"code": "BCN"}]}
    with pytest.raises(ConfigError):
        parse_config({**base, "thresholds": {"good_pcnt": 30}})
    with pytest.raises(ConfigError):
        parse_config({**base, "channels": ["sms"]})
    with pytest.raises(ConfigError):
        parse_config({"origins": ["LYS"], "destinations": []})
    with pytest.raises(ConfigError):
        parse_config({"origins": {"LYS": {"name": "Lyon", "kinds": ["huge"]}}, "destinations": [{"code": "BCN"}]})
    with pytest.raises(ConfigError):  # aucune route : origine court-courrier + destination long-courrier
        parse_config({"origins": {"CRL": {"kinds": ["short"]}}, "destinations": [{"code": "HKG", "kind": "long"}]})


def test_shipped_config_is_valid_and_coherent():
    cfg = load_config("config.yaml")
    assert len(cfg.destinations) == 57 and len({d.code for d in cfg.destinations}) == 57
    assert {"LUX", "FRA", "BRU", "CDG", "ORY", "LYS"} <= set(cfg.origins)
    short = [d for d in cfg.destinations if d.kind == "short"]
    big = [o for o in cfg.origins if o not in cfg.origin_kinds]
    small = list(cfg.origin_kinds)
    assert len(cfg.routes()) == len(big) * 57 + len(small) * len(short)
    assert all(d.country and len(d.country) == 2 for d in cfg.destinations)
    assert [p.id for p in cfg.periods.list] == ["nouvel-an", "noel", "hiver", "printemps", "ete", "toussaint"]
    assert 0 < cfg.periods.share < 1


# --- planner ----------------------------------------------------------------------
def test_pick_never_scanned_first_then_stalest(cfg):
    store = Store(":memory:")
    store.record_scan("LYS", "BCN", 100, NOW - 30 * H)  # tres perimee
    store.record_scan("FRA", "BCN", 100, NOW - 1 * H)  # fraiche
    store.record_scan("CRL", "BCN", 100, NOW - 10 * H)
    picked = planner.pick(cfg, store, limit=5, today=TODAY, now=NOW, rng=random.Random(1))
    routes = [t.route for t in picked]
    assert set(routes[:2]) == {("LYS", "HKG"), ("FRA", "HKG")}  # jamais vues d'abord
    assert routes[2:] == [("LYS", "BCN"), ("CRL", "BCN"), ("FRA", "BCN")]  # puis de la plus ancienne a la plus recente


def test_pick_long_haul_is_revisited_sooner_than_short(cfg):
    store = Store(":memory:")
    for o, d in [("LYS", "BCN"), ("LYS", "HKG"), ("FRA", "BCN"), ("FRA", "HKG"), ("CRL", "BCN")]:
        store.record_scan(o, d, 100, NOW - 13 * H)  # 13 h : > 12 h (long) mais < 24 h (court)
    picked = planner.pick(cfg, store, limit=2, today=TODAY, now=NOW, rng=random.Random(1))
    assert {t.dest for t in picked} == {"HKG"}


def test_pick_slows_down_routes_with_no_offers(cfg):
    store = Store(":memory:")
    for o, d in [("LYS", "HKG"), ("FRA", "BCN"), ("FRA", "HKG"), ("CRL", "BCN")]:
        store.record_scan(o, d, 100, NOW - 20 * H)
    store.record_scan("LYS", "BCN", None, NOW - 30 * H)  # plus ancienne mais SANS offre -> intervalle x4
    picked = planner.pick(cfg, store, limit=1, today=TODAY, now=NOW, rng=random.Random(1))
    assert picked[0].route != ("LYS", "BCN")


def test_random_task_stays_in_window_and_uses_configured_stays(cfg):
    rng = random.Random(3)
    for _ in range(200):
        t = planner.random_task(cfg, "LYS", "HKG", "long", TODAY, rng)
        assert TODAY + timedelta(days=cfg.min_lead_days) <= t.depart <= TODAY + timedelta(days=cfg.horizon_days)
        assert t.stay in cfg.stays["long"]


def test_neighbors_stay_in_window(cfg):
    task = planner.Task("LYS", "BCN", TODAY + timedelta(days=8), TODAY + timedelta(days=12), "short")
    found = planner.neighbors(cfg, task, TODAY, 10)
    assert found
    for n in found:
        assert TODAY + timedelta(days=cfg.min_lead_days) <= n.depart <= TODAY + timedelta(days=cfg.horizon_days)
        assert n.key != task.key and n.route == task.route


# --- store ------------------------------------------------------------------------
def test_store_alert_dedup():
    s = Store(":memory:")
    assert s.should_alert("k", 100, 0, 24, 10)  # jamais alerte
    s.mark_alerted("k", 100, 0)
    assert not s.should_alert("k", 100, 3600, 24, 10)  # meme prix, trop tot
    assert not s.should_alert("k", 95, 3600, 24, 10)  # baisse de 5 % seulement
    assert s.should_alert("k", 89, 3600, 24, 10)  # baisse >= 10 %
    assert s.should_alert("k", 100, 25 * 3600, 24, 10)  # delai ecoule


def test_followup_prices_do_not_enter_the_history():
    s = Store(":memory:")
    s.record_scan("LYS", "BCN", 100, now=1.0)
    s.record_scan("LYS", "BCN", 40, now=2.0, record_price=False)  # date voisine choisie car bon marche
    assert s.history("LYS", "BCN", 0) == [100]
    assert s.route_state()[("LYS", "BCN")] == (2.0, 40)  # mais la route est bien marquee comme revue


def test_store_persists_across_connections(tmp_path):
    db = tmp_path / "state" / "f.db"
    s = Store(db)
    s.record_scan("LYS", "BCN", 99, now=5.0)
    s.set_meta("a", "b")
    s.close()
    s2 = Store(db)
    assert s2.route_state() == {("LYS", "BCN"): (5.0, 99)} and s2.get_meta("a") == "b"
    assert s2.history("LYS", "BCN", 0) == [99] and s2.history_dest("BCN", 0) == [99]


# --- periodes de vacances -----------------------------------------------------------
from flightbot.periods import Period, Window, active_windows  # noqa: E402

XMAS = Period(id="noel", name="Christmas Deals", emoji="🎄", start="12-19", end="01-04", stays=[5, 7])


def test_pick_uses_period_share(cfg):
    cfg.periods.list = [XMAS]
    windows = active_windows(cfg, TODAY)
    (w,) = windows
    tasks = planner.pick(cfg, Store(":memory:"), limit=6, today=TODAY, now=NOW, rng=random.Random(2), share=1.0)
    assert len(tasks) == 5  # toutes les routes du cfg de test
    for t in tasks:
        assert t.period == "noel" and w.contains(t.depart, t.ret) and t.stay in (5, 7)
    plain = planner.pick(cfg, Store(":memory:"), limit=6, today=TODAY, now=NOW, rng=random.Random(2), share=0.0)
    assert all(t.period is None for t in plain)
    # la periode ne change pas la cle (meme voyage = meme tache)
    t = tasks[0]
    assert t.key == planner.Task(t.origin, t.dest, t.depart, t.ret, t.kind).key


def test_period_neighbors_stay_in_their_window(cfg):
    w = Window(XMAS, date(2026, 12, 19), date(2027, 1, 4))
    task = planner.Task("LYS", "BCN", date(2026, 12, 20), date(2026, 12, 27), "short", period="noel")
    found = planner.neighbors(cfg, task, TODAY, 10, windows=[w])
    assert found
    for n in found:
        assert w.contains(n.depart, n.ret) and n.period == "noel"


def test_period_task_none_when_nothing_fits(cfg):
    w = Window(Period(id="x", name="x", start="12-19", end="12-21", stays=[7]), date(2026, 12, 19), date(2026, 12, 21))
    assert planner.period_task("LYS", "BCN", "short", w, random.Random(0)) is None

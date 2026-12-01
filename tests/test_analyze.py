from datetime import date

from flightbot import analyze
from flightbot.analyze import TIER_ERROR, TIER_GOOD, TIER_GREAT
from flightbot.config import Filters
from flightbot.store import Store

from conftest import make_offer, make_task


def test_classify_tiers(cfg):
    assert analyze.classify(10, cfg) is None
    assert analyze.classify(30, cfg) == TIER_GOOD
    assert analyze.classify(55, cfg) == TIER_GREAT
    assert analyze.classify(80, cfg) == TIER_ERROR


def test_cheapest_applies_filters():
    offers = [make_offer(50, stops=3), make_offer(90, stops=1), make_offer(70, stops=2)]
    assert analyze.cheapest(offers, Filters(max_stops=2)).price == 70
    assert analyze.cheapest(offers, Filters(max_stops=0)) is None
    assert analyze.cheapest(offers, Filters(max_stops=None)).price == 50
    assert analyze.cheapest(offers, Filters(max_stops=None, max_flight_hours=1)) is None  # 100 min/leg


def test_evaluate_deal_with_observed_reference_can_be_a_jackpot(cfg):
    task = make_task()  # BCN
    deal = analyze.evaluate(task, make_offer(60), 200, "historique route (12 obs.)", cfg)
    assert deal is not None
    assert deal.tier == TIER_ERROR and round(deal.pct_off) == 70 and deal.saving == 140


def test_estimate_alone_never_makes_a_jackpot(cfg):
    # -70 % face a une simple estimation : au mieux "gros deal", jamais jackpot (pas de mention @toi)
    deal = analyze.evaluate(make_task(), make_offer(60), 200, "estimation", cfg)
    assert deal is not None and deal.tier == TIER_GREAT and round(deal.pct_off) == 70
    # la mediane de destination melange toutes les origines et dates : pas assez fiable pour un jackpot non plus
    pooled = analyze.evaluate(make_task(), make_offer(60), 200, "historique destination (20 obs.)", cfg)
    assert pooled.tier == TIER_GREAT
    # seul l'historique propre a la route autorise le jackpot
    route = analyze.evaluate(make_task(), make_offer(60), 200, "historique route (9 obs.)", cfg)
    assert route.tier == TIER_ERROR


HISTORY = "historique route (12 obs.)"


def test_evaluate_requires_minimum_saving(cfg):
    # -50 % mais seulement 25 EUR d'economie sur un court trajet (seuil 40)
    assert analyze.evaluate(make_task(), make_offer(25), 50, HISTORY, cfg) is None
    assert analyze.evaluate(make_task(), make_offer(140), 200, HISTORY, cfg) is not None  # -30 %, 60 EUR


def test_evaluate_not_a_deal(cfg):
    assert analyze.evaluate(make_task(), make_offer(180), 200, HISTORY, cfg) is None


def test_uncalibrated_estimate_needs_a_clearer_gap(cfg):
    # -30 % : alerte si le prix habituel est observe, pas si c'est seulement une estimation de config.yaml
    assert analyze.evaluate(make_task(), make_offer(140), 200, HISTORY, cfg) is not None
    assert analyze.evaluate(make_task(), make_offer(140), 200, "estimation", cfg) is None
    assert analyze.evaluate(make_task(), make_offer(115), 200, "estimation", cfg) is not None  # -42,5 % >= 40 %


def _fill(store, origin, dest, prices, ts):
    for price in prices:
        store.record_scan(origin, dest, price, ts)


def test_reference_static_then_route_history(cfg):
    store = Store(":memory:")
    task, dest = make_task(), cfg.destinations[0]
    now = 1_000_000_000.0
    assert analyze.reference_price(store, task, dest, cfg, now) == (200, "estimation")

    _fill(store, "LYS", "BCN", [100, 110, 120, 130, 140, 150, 400, 90], now - 3600)  # 8 obs = min_samples
    ref, source = analyze.reference_price(store, task, dest, cfg, now)
    assert ref == 125 and "historique route" in source  # mediane robuste au prix aberrant (400)


def test_reference_falls_back_to_destination_history(cfg):
    store = Store(":memory:")
    now = 1_000_000_000.0
    # 3 obs pour LYS>BCN (insuffisant) mais 20 obs vers BCN toutes origines confondues
    _fill(store, "LYS", "BCN", [100, 100, 100], now - 100)
    _fill(store, "FRA", "BCN", [160] * 17, now - 100)
    ref, source = analyze.reference_price(store, make_task(), cfg.destinations[0], cfg, now)
    assert ref == 160 and "historique destination" in source


def test_history_ignores_other_routes_and_old_data(cfg):
    store = Store(":memory:")
    now = 1_000_000_000.0
    _fill(store, "FRA", "BCN", [50] * 8, now - 100)  # autre origine : < dest_min_samples, ne compte pas pour la route
    _fill(store, "LYS", "BCN", [50] * 8, now - 90 * 86400)  # trop ancien
    assert analyze.reference_price(store, make_task(), cfg.destinations[0], cfg, now) == (200, "estimation")


def test_with_alternatives_keeps_same_route_close_prices_only(cfg):
    main = analyze.evaluate(make_task(depart=date(2026, 11, 20)), make_offer(100), 200, "estimation", cfg)
    cands = [
        (make_task(depart=date(2026, 11, 22)), make_offer(110)),  # ok (+10 %)
        (make_task(depart=date(2026, 11, 25)), make_offer(124)),  # ok (+24 %)
        (make_task(depart=date(2026, 11, 28)), make_offer(140)),  # trop cher (+40 %)
        (make_task(origin="FRA", depart=date(2026, 11, 23)), make_offer(105)),  # autre route
        (make_task(depart=date(2026, 11, 20)), make_offer(100)),  # la date principale elle-meme
    ]
    deal = analyze.with_alternatives(main, cands, cfg)
    assert [a.price for a in deal.alternatives] == [110, 124]
    assert deal.price == 100 and deal.tier == main.tier


def test_with_alternatives_respects_max_dates(cfg):
    cfg.alerts.max_dates = 3
    main = analyze.evaluate(make_task(), make_offer(100), 200, "estimation", cfg)
    cands = [(make_task(depart=date(2026, 12, d)), make_offer(100 + d)) for d in range(1, 9)]
    assert len(analyze.with_alternatives(main, cands, cfg).alternatives) == 2  # main + 2 = 3 dates


def test_jackpot_needs_enough_route_samples(cfg):
    cfg.thresholds.error_min_samples = 15
    thin = analyze.evaluate(make_task(), make_offer(60), 200, "historique route (10 obs.)", cfg)
    solid = analyze.evaluate(make_task(), make_offer(60), 200, "historique route (15 obs.)", cfg)
    assert thin.tier == TIER_GREAT and solid.tier == TIER_ERROR

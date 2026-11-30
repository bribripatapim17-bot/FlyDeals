from datetime import date

import pytest

from flightbot.config import ConfigError, parse_config
from flightbot.periods import Period, active_windows, custom_period, periods_of


def _cfg(periods, **extra):
    raw = {
        "origins": {"LYS": "Lyon"},
        "destinations": [{"code": "JFK", "kind": "long", "ref_price": 500}],
        "min_lead_days": 7,
        "horizon_days": 150,
        "periods": periods,
    }
    raw.update(extra)
    return parse_config(raw)


NY = {"id": "nouvel-an", "name": "New Year Deals", "emoji": "🎆", "from": "12-28", "to": "01-03", "stays": [4, 5, 6]}
ETE = {"id": "ete", "name": "Summer Deals", "emoji": "🌞", "from": "07-03", "to": "08-31", "stays": [7, 14]}


def test_cross_year_window():
    cfg = _cfg({"list": [NY]})
    (w,) = active_windows(cfg, date(2026, 11, 28))
    assert (w.first, w.last) == (date(2026, 12, 28), date(2027, 1, 3))
    assert [x.period.id for x in periods_of([w], date(2026, 12, 30), date(2027, 1, 3))] == ["nouvel-an"]
    assert periods_of([w], date(2026, 12, 30), date(2027, 1, 4)) == []  # retour apres la fenetre
    assert periods_of([w], date(2026, 12, 27), date(2027, 1, 2)) == []  # depart avant


def test_active_clamps_to_min_lead():
    cfg = _cfg({"list": [NY]})
    (w,) = active_windows(cfg, date(2026, 12, 22))  # J+7 = 29/12
    assert w.first == date(2026, 12, 29)
    assert w.last == date(2027, 1, 3)
    # J+7 = 31/12 : un sejour de 4 j ne tient plus avant le 03/01 ; l'an prochain est a J+369 (pas en vente)
    assert active_windows(cfg, date(2026, 12, 24)) == []
    (w2,) = active_windows(_cfg({"list": [NY], "max_lead_days": 400}), date(2026, 12, 24))
    assert w2.first == date(2027, 12, 28)


def test_active_skips_unreachable():
    cfg = _cfg({"list": [ETE], "max_lead_days": 200})
    assert active_windows(cfg, date(2026, 11, 28)) == []  # ete 2027 a J+217
    cfg = _cfg({"list": [ETE]})  # max_lead 330 par defaut
    (w,) = active_windows(cfg, date(2026, 11, 28))
    assert (w.first, w.last) == (date(2027, 7, 3), date(2027, 8, 31))


def test_absolute_custom_window():
    cfg = _cfg({"custom": [{"name": "Road trip", "from": "2027-07-10", "to": "2027-07-31"}]})
    (w,) = active_windows(cfg, date(2026, 11, 28))
    assert w.period.id == "perso-1" and w.period.name == "Road trip"
    assert (w.first, w.last) == (date(2027, 7, 10), date(2027, 7, 31))
    # deja passee : ignoree
    assert active_windows(cfg, date(2027, 8, 1)) == []
    p = custom_period("2027-02-01", "2027-02-06", 2)
    assert p.id == "perso-2" and p.emoji == "📅" and max(p.stays) <= 5
    assert custom_period("2027-02-06", "2027-02-01", 1) is None
    assert custom_period("pas une date", "2027-02-01", 1) is None


def test_extra_periods_are_added():
    cfg = _cfg({"list": [NY]})
    extra = [custom_period("2027-04-10", "2027-04-20", 1)]
    ids = [w.period.id for w in active_windows(cfg, date(2026, 11, 28), extra)]
    assert ids == ["nouvel-an", "perso-1"]


def test_config_periods_parsed():
    cfg = _cfg({"share": 0.5, "list": [NY, ETE]})
    assert cfg.periods.share == 0.5
    assert [p.id for p in cfg.periods.list] == ["nouvel-an", "ete"]
    assert cfg.periods.list[0].stays == (4, 5, 6)


def test_unknown_period_key_rejected():
    with pytest.raises(ConfigError):
        _cfg({"list": [{**NY, "colour": "red"}]})
    with pytest.raises(ConfigError):
        _cfg({"list": [{**NY, "from": "31-12"}]})
    with pytest.raises(ConfigError):
        _cfg({"share": 1.5})


def test_no_periods_section_is_fine():
    cfg = parse_config({"origins": {"LYS": "Lyon"}, "destinations": [{"code": "JFK", "kind": "long"}]})
    assert cfg.periods.list == [] and active_windows(cfg, date(2026, 11, 28)) == []


def test_window_end_capped_at_sale_horizon():
    autumn = {"id": "toussaint", "name": "Autumn Deals", "from": "10-17", "to": "11-02", "stays": [4, 7]}
    cfg = _cfg({"list": [autumn]})
    (w,) = active_windows(cfg, date(2026, 11, 30))
    assert w.first == date(2027, 10, 17) and w.last == date(2027, 10, 26)  # J+330, pas le 02/11


def test_bad_numbers_in_periods_give_config_error():
    with pytest.raises(ConfigError):
        _cfg({"share": "35%"})
    with pytest.raises(ConfigError):
        _cfg({"list": [{**NY, "stays": [7, "deux"]}]})


def test_period_windows_are_hashable():
    cfg = _cfg({"list": [NY]})
    (w,) = active_windows(cfg, date(2026, 11, 28))
    assert hash(w) == hash(w)


def test_priceless_period_scan_keeps_route_not_empty(tmp_path):
    from flightbot.store import Store

    store = Store(str(tmp_path / "s.db"))
    store.record_scan("LYS", "JFK", 450, 1000.0)
    store.record_scan("LYS", "JFK", None, 2000.0, record_price=False)
    last_min = store._db.execute("SELECT last_min FROM routes WHERE origin='LYS' AND dest='JFK'").fetchone()[0]
    store.close()
    assert last_min == 450


def test_period_deal_has_its_own_anti_duplicate():
    from flightbot.cli import route_key
    from flightbot.planner import Task

    plain = Task("LYS", "JFK", date(2027, 3, 1), date(2027, 3, 8), "long")
    summer = Task("LYS", "JFK", date(2027, 7, 10), date(2027, 7, 20), "long", period="ete")
    assert route_key(plain) != route_key(summer)

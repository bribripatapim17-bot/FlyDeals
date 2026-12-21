import json
import random
from datetime import date

import pytest

from flightbot import notify, site_export, webpush
from flightbot.analyze import TIER_ERROR, TIER_GOOD, TIER_GREAT, Alt, Deal
from flightbot.cli import run_scan, sample_deals
from flightbot.config import ConfigError, parse_config
from flightbot.store import Store

from conftest import make_deal_for_tier, make_offer, make_task
from test_scan_notify import FakeClient, Recorder

NOW = 1_000_000.0


def big_deal(cfg):
    task = make_task(dest="HKG", kind="long", stay=14, depart=date(2026, 11, 21))
    return Deal(task=task, offer=make_offer(189, stops=1, airlines=("Cathay Pacific",)), ref=900, ref_source="historique route (9 obs.)",
                pct_off=79.04, saving=711, tier=TIER_ERROR,
                alternatives=(Alt(date(2026, 11, 23), date(2026, 12, 7), 205, ("Cathay Pacific",), 0),))


# --- export du site ----------------------------------------------------------------
def test_deal_to_dict_has_everything_the_site_needs(cfg):
    d = site_export.deal_to_dict(big_deal(cfg), cfg, NOW)
    assert d["id"] == f"LYS-HKG-{int(NOW)}" and d["tier"] == "error" and d["pct"] == 79.0
    assert [x["price"] for x in d["dates"]] == [189, 205]
    assert all(x["sky"].startswith("https://www.skyscanner.fr/transport/vols/lys/hkg/") for x in d["dates"])
    assert d["google"].startswith("https://www.google.com/travel/flights") and d["sample"] is False
    json.dumps(d)  # serialisable


def test_export_writes_three_files_with_windows(cfg, tmp_path):
    store = Store(":memory:")
    store.log_deal("recent", NOW - 3600, {"id": "recent"})
    store.log_deal("old", NOW - 20 * 86400, {"id": "old"})  # > 14 jours : pas affiche
    store.log_observation(NOW - 60, {"price": 1})
    store.log_observation(NOW - 72 * 3600, {"price": 2})  # > 48 h
    store.set_meta("last_scan", json.dumps({"at": "x", "requests": 3}))
    counts = site_export.export_site(cfg, store, tmp_path, now=NOW, vapid_public="PUBKEY")
    assert counts == {"meta.json": 1, "deals.json": 1, "live.json": 1}
    meta = json.loads((tmp_path / "meta.json").read_text(encoding="utf-8"))
    assert meta["vapidPublicKey"] == "PUBKEY" and meta["last_scan"]["requests"] == 3
    assert meta["calibration"]["routes_total"] == len(cfg.routes()) and meta["origins"]["LYS"]["name"] == "Lyon"
    assert [d["id"] for d in json.loads((tmp_path / "deals.json").read_text(encoding="utf-8"))] == ["recent"]


def test_calibration_counts_routes_and_destinations(cfg):
    store = Store(":memory:")
    for _ in range(8):
        store.record_scan("LYS", "BCN", 100, NOW)
    for _ in range(7):
        store.record_scan("FRA", "BCN", 100, NOW)
    c = store.calibration(0, min_route=8, min_dest=15)
    assert c == {"routes_with_history": 1, "dests_with_history": 1, "observations": 15}


def test_scan_logs_observations_deals_and_last_scan(cfg):
    store = Store(":memory:")
    res = run_scan(cfg, store, FakeClient({"BCN": 40, "HKG": 300}), [Recorder()], dry_run=False, limit=20,
                   today=date(2026, 10, 7), now_fn=lambda: NOW, sleep=lambda s: None, rng=random.Random(0))
    deals = store.recent_deals(0)
    assert len(deals) == len(res.sent) > 0 and {d["dest"] for d in deals} == {"BCN", "HKG"}
    assert len(store.recent_observations(0, 1000)) == res.requests
    last = json.loads(store.get_meta("last_scan"))
    assert last["requests"] == res.requests and last["alerts"] == len(res.sent) and last["dry_run"] is False


def test_dry_run_logs_observations_but_no_deals(cfg):
    store = Store(":memory:")
    run_scan(cfg, store, FakeClient({"BCN": 40}), [Recorder()], dry_run=True, limit=10,
             today=date(2026, 10, 7), now_fn=lambda: NOW, sleep=lambda s: None, rng=random.Random(0))
    assert store.recent_observations(0, 100) and not store.recent_deals(0)


# --- cles et abonnements --------------------------------------------------------------
def test_vapid_keys_roundtrip():
    private, public = webpush.generate_vapid()
    assert webpush.public_key_from_private(private) == public
    # erreurs de copie courantes dans les secrets GitHub
    for pasted in (f"VAPID_PRIVATE_KEY={private}", f'"{private}"', f"  {private}\n"):
        assert webpush.public_key_from_private(pasted) == public
    with pytest.raises(ValueError, match="illisible"):
        webpush.public_key_from_private(private[:20])
    assert len(webpush._b64url(b"x" * 65)) == len(public)  # point non compresse : 65 octets


REAL_FETCH_REGISTRY = webpush.fetch_registry  # garde l'original : conftest le remplace pendant les tests

SUB = {"endpoint": "https://web.push.apple.com/abc", "keys": {"p256dh": "P", "auth": "A"}, "expirationTime": None}


def test_parse_subscriptions_accepts_one_or_many_and_skips_junk():
    no_prefs = {"tiers": None, "dests": [], "origins": [], "trains": {"max": False, "dests": [], "from": ""}}
    assert webpush.parse_subscriptions(json.dumps(SUB)) == [{"endpoint": SUB["endpoint"], "keys": SUB["keys"], "prefs": no_prefs}]
    many = webpush.parse_subscriptions(json.dumps([SUB, {"endpoint": "http://insecure"}, {"nope": 1}, SUB]))
    assert len(many) == 2
    assert webpush.parse_subscriptions("") == []
    with pytest.raises(notify.NotifyError):
        webpush.parse_subscriptions("{pas du json")


# --- envoi ------------------------------------------------------------------------------
class FakeSender:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail or {}

    def __call__(self, **kw):
        self.calls.append(kw)
        status = self.fail.get(kw["subscription_info"]["endpoint"])
        if status:
            err = Exception("boom")
            err.response = type("R", (), {"status_code": status})()
            raise err


def notifier(cfg, sender, subs=None, **settings):
    for k, v in settings.items():
        setattr(cfg.webpush, k, v)
    return webpush.WebPushNotifier("KEY", subs or [SUB], cfg.webpush, sender=sender)


def payloads(sender):
    return [json.loads(c["data"]) for c in sender.calls]


def test_one_notification_per_deal_with_link_and_urgency(cfg):
    sender = FakeSender()
    notifier(cfg, sender, min_tier="good").send_deals([big_deal(cfg), make_deal_for_tier(cfg, TIER_GOOD)], cfg)
    p = payloads(sender)
    assert len(p) == 2 and p[0]["title"].startswith("🚨") and "dès 189 €" in p[0]["title"]
    assert p[0]["url"] == f"{cfg.webpush.site_url}/#LYS-HKG" and "2 dates" in p[0]["body"]
    assert sender.calls[0]["headers"]["Urgency"] == "high" and sender.calls[1]["headers"]["Urgency"] == "normal"
    assert sender.calls[0]["vapid_claims"]["sub"].startswith("https://") and sender.calls[0]["ttl"] > 0


def test_min_tier_filters_and_summary_beyond_max(cfg):
    sender = FakeSender()
    notifier(cfg, sender, min_tier="great").send_deals([make_deal_for_tier(cfg, TIER_GOOD)], cfg)
    assert not sender.calls  # sous le niveau minimum

    sender = FakeSender()
    deals = [make_deal_for_tier(cfg, TIER_GREAT) for _ in range(6)]
    notifier(cfg, sender, min_tier="good", max_per_run=4).send_deals(deals, cfg)
    p = payloads(sender)
    assert len(p) == 1 and p[0]["title"].startswith("✈️ 6 bons plans") and p[0]["tag"] == "flydeals-resume"


def test_samples_are_marked_fictive_in_notifications(cfg):
    sender = FakeSender()
    notifier(cfg, sender).send_deals(sample_deals(cfg), cfg)
    assert payloads(sender) and all("FICTIF" in p["title"] for p in payloads(sender))


def test_expired_subscription_is_reported_but_other_devices_still_get_it(cfg):
    other = {**SUB, "endpoint": "https://fcm.googleapis.com/xyz"}
    sender = FakeSender(fail={SUB["endpoint"]: 410})
    notifier(cfg, sender, subs=[SUB, other]).send_text("coucou")  # 1 appareil sur 2 : pas d'exception
    assert len(sender.calls) == 2

    with pytest.raises(notify.NotifyError, match="expiré"):
        notifier(cfg, FakeSender(fail={SUB["endpoint"]: 410})).send_text("coucou")


def test_build_notifiers_webpush(cfg):
    ns, problems = notify.build_notifiers(["webpush"], {}, None, cfg.webpush)
    assert not ns and "VAPID_PRIVATE_KEY" in problems[0]
    ns, problems = notify.build_notifiers(["webpush"], {"VAPID_PRIVATE_KEY": "k", "WEBPUSH_SUBSCRIPTIONS": "[]"}, None, cfg.webpush)
    assert not ns and "aucun téléphone" in problems[0]
    ns, problems = notify.build_notifiers(
        ["webpush"], {"VAPID_PRIVATE_KEY": "k", "WEBPUSH_SUBSCRIPTIONS": json.dumps(SUB)}, None, cfg.webpush
    )
    assert [n.name for n in ns] == ["webpush"] and not problems


# --- registre : l'appli s'enregistre toute seule ---------------------------------------------
def test_registry_alone_is_enough_and_wins_over_secret(cfg, monkeypatch):
    fresh = {**SUB, "prefs": {"tiers": ["error"], "dests": [], "origins": []}}
    other = {**SUB, "endpoint": "https://web.push.apple.com/autre"}
    monkeypatch.setattr(webpush, "fetch_registry", lambda url, key, timeout=15: webpush.parse_subscriptions(json.dumps([fresh, other])))
    ns, problems = notify.build_notifiers(["webpush"], {"VAPID_PRIVATE_KEY": "k"}, None, cfg.webpush)
    assert not problems and len(ns[0]._subs) == 2
    ns, _ = notify.build_notifiers(["webpush"], {"VAPID_PRIVATE_KEY": "k", "WEBPUSH_SUBSCRIPTIONS": json.dumps(SUB)}, None, cfg.webpush)
    subs = {s["endpoint"]: s for s in ns[0]._subs}
    assert len(subs) == 2 and subs[SUB["endpoint"]]["prefs"]["tiers"] == ["error"]


def test_registry_down_falls_back_to_secret(cfg, monkeypatch):
    def down(url, key, timeout=15):
        raise notify.NotifyError("registre : HTTP 503")

    monkeypatch.setattr(webpush, "fetch_registry", down)
    ns, problems = notify.build_notifiers(
        ["webpush"], {"VAPID_PRIVATE_KEY": "k", "WEBPUSH_SUBSCRIPTIONS": json.dumps(SUB)}, None, cfg.webpush
    )
    assert [n.name for n in ns] == ["webpush"] and "503" in problems[0]


def test_expired_subscription_is_removed_from_registry(cfg, monkeypatch):
    removed = []
    monkeypatch.setattr(webpush, "fetch_registry", lambda url, key, timeout=15: webpush.parse_subscriptions(json.dumps(SUB)))
    monkeypatch.setattr(webpush, "remove_from_registry", lambda url, key, endpoint: removed.append(endpoint))
    ns, _ = notify.build_notifiers(["webpush"], {"VAPID_PRIVATE_KEY": "k"}, None, cfg.webpush)
    ns[0]._send_raw = FakeSender(fail={SUB["endpoint"]: 410})
    with pytest.raises(notify.NotifyError, match="expiré"):
        ns[0].send_text("coucou")
    assert removed == [SUB["endpoint"]]


def test_registry_key_is_stable_and_tolerant():
    assert webpush.registry_key("abc") == webpush.registry_key(" VAPID_PRIVATE_KEY=abc\n") != webpush.registry_key("abd")


# --- preferences choisies dans l'appli ---------------------------------------------------
def test_prefs_are_parsed_and_sanitized():
    raw = {**SUB, "prefs": {"tiers": ["error", "great", "bidon"], "dests": ["lis", "BKK", "trop-long", 3], "origins": "pas une liste"}}
    sub = webpush.parse_subscriptions(json.dumps(raw))[0]
    assert sub["prefs"] == {"tiers": ["great", "error"], "dests": ["BKK", "LIS"], "origins": [], "trains": {"max": False, "dests": [], "from": ""}}


def test_device_prefs_filter_tiers_destinations_and_origins(cfg):
    jack, good = big_deal(cfg), make_deal_for_tier(cfg, TIER_GOOD)  # LYS>HKG jackpot, LYS>BCN bonne affaire
    s = cfg.webpush
    s.min_tier = "good"
    only_big = {**SUB, "prefs": {"tiers": ["great", "error"], "dests": [], "origins": []}}
    assert webpush.wants(only_big, jack, s) and not webpush.wants(only_big, good, s)
    only_bcn = {**SUB, "prefs": {"tiers": None, "dests": ["BCN"], "origins": []}}
    assert webpush.wants(only_bcn, good, s) and not webpush.wants(only_bcn, jack, s)
    only_fra = {**SUB, "prefs": {"tiers": None, "dests": [], "origins": ["FRA"]}}
    assert not webpush.wants(only_fra, good, s)
    nothing = {**SUB, "prefs": {"tiers": [], "dests": [], "origins": []}}
    assert not webpush.wants(nothing, jack, s)
    # sans preferences : regle par defaut de config.yaml
    s.min_tier = "great"
    assert webpush.wants(SUB, jack, s) and not webpush.wants(SUB, good, s)


def test_each_device_gets_only_what_it_asked_for(cfg):
    phone = {**SUB, "endpoint": "https://web.push.apple.com/phone", "prefs": {"tiers": ["error"], "dests": [], "origins": []}}
    tablet = {**SUB, "endpoint": "https://fcm.googleapis.com/tab", "prefs": {"tiers": ["good", "great", "error"], "dests": [], "origins": []}}
    sender = FakeSender()
    notifier(cfg, sender, subs=[phone, tablet]).send_deals([big_deal(cfg), make_deal_for_tier(cfg, TIER_GOOD)], cfg)
    by_device = {}
    for c in sender.calls:
        by_device.setdefault(c["subscription_info"]["endpoint"], []).append(json.loads(c["data"])["tier"])
        assert set(c["subscription_info"]) == {"endpoint", "keys"}  # les preferences ne partent pas chez Apple
    assert by_device == {phone["endpoint"]: ["error"], tablet["endpoint"]: ["error", "good"]}


def test_no_matching_deal_is_not_an_error(cfg):
    sender = FakeSender()
    sub = {**SUB, "prefs": {"tiers": ["error"], "dests": [], "origins": []}}
    notifier(cfg, sender, subs=[sub]).send_deals([make_deal_for_tier(cfg, TIER_GOOD)], cfg)
    assert not sender.calls


def test_webpush_config_is_validated():
    base = {"origins": ["LYS"], "destinations": [{"code": "BCN"}]}
    cfg = parse_config({**base, "webpush": {"site_url": "https://x.pages.dev/", "min_tier": "great"}})
    assert cfg.webpush.site_url == "https://x.pages.dev" and cfg.webpush.min_tier == "great"
    with pytest.raises(ConfigError):
        parse_config({**base, "webpush": {"min_tier": "mega"}})


class FakeResponse:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        if isinstance(self._body, str):
            raise ValueError("pas du JSON")
        return self._body


@pytest.mark.parametrize("status,body,match", [
    (200, "<!doctype html><html>", "non JSON"),     # site publie sans le registre : renvoie la page d'accueil
    (503, {"ok": False, "error": "registre non configuré"}, "503"),
    (401, {"ok": False, "error": "accès refusé"}, "401"),
])
def test_fetch_registry_never_crashes_on_odd_answers(monkeypatch, status, body, match):
    monkeypatch.setattr(webpush.requests, "get", lambda *a, **k: FakeResponse(status, body))
    with pytest.raises(notify.NotifyError, match=match):
        REAL_FETCH_REGISTRY("https://x.pages.dev", "k")


def test_fetch_registry_reads_subscriptions(monkeypatch):
    seen = {}

    def fake_get(url, headers, timeout):
        seen.update(url=url, auth=headers["Authorization"])
        return FakeResponse(200, {"ok": True, "subscriptions": [{"id": "x", **SUB}, {"bidon": 1}]})

    monkeypatch.setattr(webpush.requests, "get", fake_get)
    subs = REAL_FETCH_REGISTRY("https://x.pages.dev", "k")
    assert [s["endpoint"] for s in subs] == [SUB["endpoint"]]
    assert seen["url"] == "https://x.pages.dev/api/subscriptions" and seen["auth"] == f"Bearer {webpush.registry_key('k')}"

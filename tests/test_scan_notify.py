import random
from datetime import date, timedelta

import requests

from flightbot import notify
from flightbot.analyze import TIER_ERROR, TIER_GREAT, Alt, Deal
from flightbot.cli import run_scan, sample_deals
from flightbot.search import BlockedError, SearchError
from flightbot.store import Store

from conftest import make_offer, make_task

TODAY = date(2026, 10, 7)
NOW = 1_000_000.0


class FakeClient:
    """Renvoie un prix par destination (ou calcule par une fonction) ; permet de simuler des erreurs."""

    def __init__(self, prices=None, error=None, price_fn=None):
        self.prices = prices or {}
        self.error = error
        self.price_fn = price_fn
        self.calls = []

    def search(self, origin, dest, depart, ret):
        self.calls.append((origin, dest, depart, ret))
        if self.error:
            raise self.error
        price = self.price_fn(origin, dest, depart, ret) if self.price_fn else self.prices.get(dest, 9999)
        return [make_offer(price), make_offer(price + 40, stops=1)]


class Recorder:
    name = "recorder"

    def __init__(self):
        self.deals, self.texts = [], []

    def send_deals(self, deals, cfg):
        self.deals.append(list(deals))

    def send_text(self, text):
        self.texts.append(text)


def scan(cfg, store, client, rec, *, now, dry_run=False, limit=20):
    return run_scan(cfg, store, client, [rec], dry_run=dry_run, limit=limit, today=TODAY,
                    now_fn=lambda: now, sleep=lambda s: None, rng=random.Random(0))


def routes_of(messages):
    return {(d.task.origin, d.task.dest) for msg in messages for d in msg}


# --- run_scan ---------------------------------------------------------------------
def test_one_alert_per_route_with_several_dates_then_deduped(cfg):
    store, rec = Store(":memory:"), Recorder()
    client = FakeClient({"BCN": 40, "HKG": 300})  # BCN ref 200 -> -80 % ; HKG ref 900 -> -67 %
    res = scan(cfg, store, client, rec, now=NOW)

    assert len(rec.deals) == 1
    sent = rec.deals[0]
    assert len(sent) == len({d.task.route for d in sent}) == 5, "une seule alerte par route"
    # prix habituel = simple estimation : au mieux "gros deal", jamais jackpot
    assert {d.tier for d in sent if d.task.dest == "BCN"} == {TIER_GREAT}
    assert all(d.price in (40, 300) for d in sent)  # le prix retenu est le moins cher, pas le 2e
    assert any(d.alternatives for d in sent), "les dates voisines re-scannees doivent devenir des alternatives"
    assert res.sent == sent

    # 1 h plus tard, memes prix : rien de nouveau (anti-doublon par route, meme si les dates visitees changent)
    scan(cfg, store, client, rec, now=NOW + 3600)
    assert len(rec.deals) == 1

    # un prix qui baisse encore d'au moins 10 % est re-annonce
    scan(cfg, store, FakeClient({"BCN": 30, "HKG": 300}), rec, now=NOW + 7200)
    assert len(rec.deals) == 2 and {d.task.dest for d in rec.deals[1]} == {"BCN"}


def test_alerts_come_again_after_cooldown(cfg):
    store, rec = Store(":memory:"), Recorder()
    client = FakeClient({"BCN": 40, "HKG": 300})
    scan(cfg, store, client, rec, now=NOW)
    scan(cfg, store, client, rec, now=NOW + 25 * 3600)
    assert len(rec.deals) == 2


def test_dry_run_does_not_send_nor_mark_alerts(cfg):
    store, rec = Store(":memory:"), Recorder()
    res = scan(cfg, store, FakeClient({"BCN": 40}), rec, now=NOW, dry_run=True)
    assert res.sent and not rec.deals
    dry_routes = {d.task.route for d in res.sent}
    res2 = scan(cfg, store, FakeClient({"BCN": 40}), rec, now=NOW + 10)
    assert routes_of(rec.deals) == dry_routes and res2.sent  # le dry-run n'a pas consomme l'anti-doublon


def test_no_deal_when_prices_are_normal(cfg):
    store, rec = Store(":memory:"), Recorder()
    res = scan(cfg, store, FakeClient({"BCN": 190, "HKG": 880}), rec, now=NOW)
    assert not res.deals and not rec.deals and res.requests > 0


def test_cap_per_run_then_leftover_routes_next_run(cfg):
    cfg.alerts.max_per_run = 2
    store, rec = Store(":memory:"), Recorder()
    client = FakeClient({"BCN": 40, "HKG": 100})
    scan(cfg, store, client, rec, now=NOW)
    scan(cfg, store, client, rec, now=NOW + 60)
    assert len(rec.deals) == 2 and len(rec.deals[0]) == 2 and len(rec.deals[1]) == 2
    assert not routes_of(rec.deals[:1]) & routes_of(rec.deals[1:])  # routes retenues par le plafond -> run suivant


def test_alternatives_are_distinct_dates_of_the_same_route_sorted_by_price(cfg):
    cfg.alerts.max_dates = 4
    store, rec = Store(":memory:"), Recorder()
    client = FakeClient(price_fn=lambda o, d, dep, ret: 90 + (dep.day % 5) * 3 if d == "BCN" else 9999)
    scan(cfg, store, client, rec, now=NOW)
    deals = [d for d in rec.deals[0] if d.alternatives]
    assert deals
    for d in deals:
        assert 1 <= len(d.alternatives) <= 3
        dates = [(d.task.depart, d.task.ret)] + [(a.depart, a.ret) for a in d.alternatives]
        assert len(set(dates)) == len(dates)
        assert [a.price for a in d.alternatives] == sorted(a.price for a in d.alternatives)
        assert all(a.price <= d.price * 1.25 and a.price >= d.price for a in d.alternatives)


def test_followups_are_not_chained_and_capped_by_budget(cfg):
    cfg.scan.followups_per_hit = 2
    cfg.scan.max_followups = 100
    client = FakeClient({"BCN": 100, "HKG": 450})  # tout est a -50 % : chaque tache declencherait des voisins
    scan(cfg, Store(":memory:"), client, Recorder(), now=NOW, limit=400)
    # 5 routes initiales, chacune ajoute au plus 2 voisins, et ces voisins n'en ajoutent pas d'autres
    assert 5 < len(client.calls) <= 5 + 5 * 2
    assert len(set(client.calls)) == len(client.calls)  # aucun doublon

    client = FakeClient({"BCN": 100, "HKG": 450})
    scan(cfg, Store(":memory:"), client, Recorder(), now=NOW, limit=8)
    assert len(client.calls) <= 5 + 8 // 4  # plafond : un quart du budget


def test_blocked_aborts_and_alerts_once(cfg):
    store, rec = Store(":memory:"), Recorder()
    client = FakeClient(error=BlockedError("captcha"))
    res = scan(cfg, store, client, rec, now=NOW)
    assert res.aborted and len(client.calls) == 1 and len(rec.texts) == 1
    scan(cfg, store, client, rec, now=NOW + 3600)  # < 12 h : pas de 2e alerte
    assert len(rec.texts) == 1
    scan(cfg, store, client, rec, now=NOW + 13 * 3600)
    assert len(rec.texts) == 2


def test_consecutive_failures_abort(cfg):
    cfg.scan.max_consecutive_failures = 3
    client = FakeClient(error=SearchError("page inattendue"))
    res = scan(cfg, Store(":memory:"), client, Recorder(), now=NOW)
    assert res.aborted and len(client.calls) == 3 and res.failures == 3


# --- mise en forme ----------------------------------------------------------------
def make_deal(cfg, sample=False):
    task = make_task(dest="HKG", kind="long", stay=14, depart=date(2026, 11, 21))
    alts = (
        Alt(date(2026, 11, 23), date(2026, 12, 7), 205, ("Cathay Pacific",), 0),
        Alt(date(2026, 11, 28), date(2026, 12, 12), 219, ("Qatar Airways", "IndiGo"), 1),
    )
    return Deal(task=task, offer=make_offer(189, stops=1, airlines=("Cathay Pacific",)), ref=900,
                ref_source="estimation", pct_off=79.0, saving=711, tier=TIER_ERROR, alternatives=alts, sample=sample)


def test_helpers():
    assert notify.flag("fr") == "🇫🇷" and notify.flag("HK") == "🇭🇰" and notify.flag("") == "" and notify.flag("xyz") == ""
    assert notify.discount_bar(79) == "▰▰▰▰▰▰▰▰▱▱" and notify.discount_bar(0) == "▱" * 10 and notify.discount_bar(150) == "▰" * 10
    assert notify.fmt_range(date(2026, 11, 21), date(2026, 12, 5)) == "21 nov. → 5 déc."
    assert notify.short_airlines(("A", "B", "C")) == "A +2" and notify.short_airlines(()) == "n/c"


def test_embed_shows_price_discount_flags_and_all_dates_with_links(cfg):
    emb = notify.deal_embed(make_deal(cfg), cfg)
    assert "Lyon" in emb["title"] and "Hong Kong" in emb["title"] and "🇫🇷" in emb["title"] and "🇭🇰" in emb["title"]
    assert "189 €" in emb["description"] and "~~900 €~~" in emb["description"] and "−79 %" in emb["description"]
    assert emb["url"].startswith("https://www.skyscanner.fr/transport/vols/lys/hkg/261121/261205")
    dates_field = next(f for f in emb["fields"] if f["name"].startswith("📅"))
    lines = dates_field["value"].split("\n")
    assert len(lines) == 3 and "3 dates" in dates_field["name"]
    assert lines[0].startswith("🥇") and "189 €" in lines[0]
    assert all("skyscanner.fr/transport/vols/lys/hkg/" in line for line in lines)
    best_field = next(f for f in emb["fields"] if f["name"].startswith("✈️"))
    assert "google.com/travel/flights" in best_field["value"]
    assert "timestamp" in emb


def test_embed_respects_discord_limits_even_with_many_dates(cfg):
    from dataclasses import replace

    base = make_deal(cfg)
    many = tuple(Alt(date(2026, 12, 1) + timedelta(days=i), date(2026, 12, 15) + timedelta(days=i), 200 + i,
                     ("Qatar Airways", "IndiGo"), 1) for i in range(12))
    emb = notify.deal_embed(replace(base, alternatives=many), cfg)
    assert all(len(f["value"]) <= 1024 and len(f["name"]) <= 256 for f in emb["fields"])
    assert len(emb["title"]) <= 256 and len(emb["description"]) <= 4096 and notify._embed_chars(emb) <= 6000
    assert emb["fields"][1]["name"].startswith("📅") and emb["fields"][1]["value"].startswith("🥇")  # les meilleures restent


def test_email_has_prices_all_dates_and_buttons(cfg):
    deal = make_deal(cfg)
    text, html = notify.email_bodies([deal], cfg)
    assert html.count("Skyscanner</a>") == 3 and "line-through" in html and "−79" in html
    assert "21 nov. → 5 déc." in html and "28 nov. → 12 déc." in html
    assert "skyscanner.fr" in text and "189 EUR" in text
    subject = notify.email_subject([deal], cfg)
    assert subject.startswith("🚨") and "dès 189 €" in subject


def test_sample_deals_are_unmistakably_marked_as_fake(cfg):
    fakes = sample_deals(cfg)
    assert fakes and all(d.sample for d in fakes) and any(d.alternatives for d in fakes)
    fake, real = fakes[0], make_deal(cfg)

    emb = notify.deal_embed(fake, cfg)
    assert "FICTIF" in emb["title"] and "n'existe pas" in emb["description"]
    assert "FICTIF" in notify._discord_chunks([fake], cfg)[0]["content"]
    text, html = notify.email_bodies([fake], cfg)
    assert "FICTIVE" in text and "FICTIVE" in html and "FICTIF" in notify.email_subject([fake], cfg)

    # une vraie offre ne porte jamais ces mentions
    emb = notify.deal_embed(real, cfg)
    assert "FICTIF" not in emb["title"] and "FICTIVE" not in emb["description"]
    assert "FICTIF" not in notify._discord_chunks([real], cfg)[0]["content"]
    assert "FICTIF" not in notify.email_subject([real], cfg)


class FakeResp:
    def __init__(self, status, body=None):
        self.status_code, self._body, self.text = status, body or {}, str(body)

    def json(self):
        return self._body


def test_webhook_payload_mention_and_rate_limit_retry(cfg, monkeypatch):
    calls = []
    answers = [FakeResp(429, {"retry_after": 0}), FakeResp(204)]

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append((url, json))
        return answers.pop(0)

    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(notify.time, "sleep", lambda s: None)
    notify.DiscordWebhook("https://discord.test/hook", user_id="42").send_deals([make_deal(cfg)], cfg)

    assert len(calls) == 2  # 429 puis succes
    payload = calls[-1][1]
    assert "<@42>" in payload["content"] and payload["allowed_mentions"] == {"users": ["42"]}
    assert "dès 189 €" in payload["content"] and len(payload["embeds"]) == 1


def test_sample_never_pings_the_user(cfg, monkeypatch):
    calls = []
    monkeypatch.setattr(requests, "post", lambda url, json=None, headers=None, timeout=None: calls.append(json) or FakeResp(204))
    notify.DiscordWebhook("https://discord.test/hook", user_id="42").send_deals([make_deal(cfg, sample=True)], cfg)
    assert "<@42>" not in calls[0]["content"]


def test_discord_chunks_respect_embed_count_and_char_budget(cfg):
    deals = [make_deal(cfg) for _ in range(23)]
    chunks = notify._discord_chunks(deals, cfg)
    assert sum(len(c["embeds"]) for c in chunks) == 23
    for c in chunks:
        assert len(c["embeds"]) <= notify.DISCORD_MAX_EMBEDS
        assert sum(notify._embed_chars(e) for e in c["embeds"]) <= notify.DISCORD_MAX_CHARS
    assert len(chunks) >= 3


def test_dm_opens_channel_then_posts_with_bot_header(cfg, monkeypatch):
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append((url, json, headers))
        return FakeResp(200, {"id": "chan123"})

    monkeypatch.setattr(requests, "post", fake_post)
    dm = notify.DiscordDM("TOKEN", "42")
    dm.send_text("salut")
    dm.send_text("re")
    assert calls[0][0].endswith("/users/@me/channels") and calls[0][1] == {"recipient_id": "42"}
    assert calls[1][0].endswith("/channels/chan123/messages")
    assert calls[1][2]["Authorization"] == "Bot TOKEN"
    assert len(calls) == 3  # le salon n'est ouvert qu'une fois


def test_build_notifiers_reports_missing_secrets():
    ns, problems = notify.build_notifiers(["discord_webhook", "discord_dm", "email"], {"DISCORD_WEBHOOK_URL": "u"})
    assert [n.name for n in ns] == ["discord_webhook"] and len(problems) == 2
    ns, _ = notify.build_notifiers(["email"], {"SMTP_USER": "a@b.c", "SMTP_APP_PASSWORD": "pw"})
    assert ns[0].name == "email"


def test_one_failing_channel_does_not_block_others(cfg):
    class Boom(Recorder):
        name = "boom"

        def send_deals(self, deals, cfg):
            raise notify.NotifyError("down")

    ok = Recorder()
    assert notify.notify_deals([Boom(), ok], [make_deal(cfg)], cfg) == 1 and ok.deals


# --- periodes de vacances -----------------------------------------------------------
from flightbot.periods import Period, active_windows  # noqa: E402

NY = Period(id="nouvel-an", name="New Year Deals", emoji="🎆", start="12-28", end="01-03", stays=[4, 5, 6])


def test_periods_only_scans_inside_the_windows_and_keeps_history_clean(cfg):
    cfg.periods.list = [NY]
    (w,) = active_windows(cfg, TODAY)
    store, client = Store(":memory:"), FakeClient(prices={"BCN": 200, "HKG": 900})
    res = run_scan(cfg, store, client, [Recorder()], dry_run=True, limit=5, today=TODAY,
                   now_fn=lambda: NOW, sleep=lambda s: None, rng=random.Random(0), periods_only=True)
    assert res.requests == 5 and client.calls
    assert all(w.contains(d, r) for _, _, d, r in client.calls)
    assert store.history("LYS", "BCN", 0) == [] and store.history_dest("HKG", 0) == []  # pas dans l'historique
    assert store.route_state()  # mais les routes sont bien marquees vues


def test_periods_only_without_active_period_does_nothing(cfg):
    client = FakeClient(prices={"BCN": 200})
    res = run_scan(cfg, Store(":memory:"), client, [Recorder()], dry_run=True, limit=5, today=TODAY,
                   now_fn=lambda: NOW, sleep=lambda s: None, rng=random.Random(0), periods_only=True)
    assert res.requests == 0 and not client.calls


def test_extra_periods_from_phones_are_scanned(cfg):
    from flightbot.periods import custom_period
    extra = [custom_period("2026-11-10", "2026-11-20", 1)]
    client = FakeClient(prices={"BCN": 200, "HKG": 900})
    run_scan(cfg, Store(":memory:"), client, [Recorder()], dry_run=True, limit=4, today=TODAY,
             now_fn=lambda: NOW, sleep=lambda s: None, rng=random.Random(0), periods_only=True, extra_periods=extra)
    assert client.calls and all(date(2026, 11, 10) <= d and r <= date(2026, 11, 20) for _, _, d, r in client.calls)

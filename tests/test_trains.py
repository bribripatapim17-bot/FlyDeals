from __future__ import annotations

import json
from datetime import datetime, timezone

from flightbot import trains, webpush

NOW = datetime(2026, 11, 2, 8, 0, tzinfo=timezone.utc)
PARIS = "PARIS (intramuros)"


def row(dest, dep, arr, ok=True, day="2026-11-07", no="2500", origin="NANCY", axe="EST"):
    return {"date": day, "train_no": no, "axe": axe, "origine": origin, "destination": dest,
            "heure_depart": dep, "heure_arrivee": arr, "od_happy_card": "OUI" if ok else "NON"}


def sources(extra=(), **kw):
    base = dict(
        rows=[
            row(PARIS, "06:10", "07:40", no="2550"),
            row(PARIS, "09:00", "10:30", ok=False, no="2552"),
            row("MARSEILLE ST CHARLES", "06:12", "11:48", ok=False, no="5500"),
            row("STRASBOURG", "08:00", "09:05", day="2026-11-01", no="1"),  # passe : ignore
            row("BORDEAUX ST JEAN", "09:10", "11:20", origin=PARIS, no="8501"),   # 90 min de correspondance
            row("BORDEAUX ST JEAN", "12:10", "14:20", origin=PARIS, no="8505"),   # arrive plus tard
            row("RENNES", "08:00", "09:30", origin=PARIS, no="8001"),             # 20 min : trop court
            row("MARSEILLE ST CHARLES", "09:30", "12:50", origin=PARIS, no="6101"),  # deja en direct depuis Nancy
            row("NANCY", "17:00", "18:30", ok=False, origin=PARIS, no="2559"),
            row("BORDEAUX ST JEAN", "07:00", "09:00", origin="LYON (intramuros)", no="4401", axe="SUD EST"),
            row("LYON (intramuros)", "07:10", "07:18", origin="LYON (intramuros)", no="4402", axe="SUD EST"),  # meme ville
            *extra,
        ],
        fares_tgv=[
            {"gare_origine": "NANCY", "gare_destination": "PARIS EST", "profil_tarifaire": "Tarif Normal", "prix_minimum": 20.0, "prix_maximum": 89.0},
            {"gare_origine": "NANCY", "gare_destination": "PARIS EST", "profil_tarifaire": "Tarif Elève - Etudiant - Apprenti", "prix_minimum": 18.0, "prix_maximum": 18.0},
            {"gare_origine": "NANCY", "gare_destination": "MARSEILLE ST CHARLES", "profil_tarifaire": "Tarif Normal", "prix_minimum": 26.4, "prix_maximum": 143.0},
            {"gare_origine": "NANCY", "gare_destination": "MARSEILLE ST CHARLES", "profil_tarifaire": "Tarif Réglementé", "prix_minimum": 1.0, "prix_maximum": 1.0},
            {"gare_origine": "PARIS MONTPARNASSE", "gare_destination": "BORDEAUX ST JEAN", "profil_tarifaire": "Tarif Normal", "prix_minimum": 25.0, "prix_maximum": 120.0},
            {"gare_origine": "LYON PART DIEU", "gare_destination": "BORDEAUX ST JEAN", "profil_tarifaire": "Tarif Normal", "prix_minimum": 30.0, "prix_maximum": 99.0},
        ],
        fares_ic=[],
        modified="2026-11-02T05:23:11+00:00",
        stations=[
            {"nom": "Marseille Saint-Charles", "position_geographique": {"lat": 43.3027, "lon": 5.3806}},
            {"nom": "Bordeaux Saint-Jean", "position_geographique": {"lat": 44.8259, "lon": -0.5566}},
        ],
    )
    base.update(kw)
    return trains.Sources(**base)


def test_names_and_matching():
    assert trains.pretty("PARIS (intramuros)") == "Paris"
    assert trains.pretty("CHALON SUR SAONE") == "Chalon sur Saone"
    assert trains.norm("Marseille Saint-Charles") == trains.norm("MARSEILLE ST CHARLES")
    table = {trains.norm("ST DIE DES VOSGES"): 1, trains.norm("BESANCON - F COMTE TGV"): 2, trains.norm("PARIS EST"): 3}
    assert trains.lookup("ST DIE", table) == 1                       # prefixe
    assert trains.lookup("BESANCON FRANCHE COMTE TGV", table) == 2   # FRANCHE -> F
    assert trains.lookup("PARIS (intramuros)", table) == 3
    assert trains.lookup("TOUL", table) is None
    assert trains.slug("Tours (St-Pierre-des-Corps)") == "tours-st-pierre-des-corps"
    assert trains.slug("Besançon TGV") == "besancon-tgv"


def test_build_one_file_per_station():
    data = trains.build(sources(), now=NOW)
    assert set(data["origins"]) == {"nancy", "paris", "lyon"}       # seulement les gares presentes ce jour-la
    nancy = data["origins"]["nancy"]
    assert nancy["origin"] == {"id": "nancy", "name": "Nancy", "coords": (48.690, 6.174)}
    direct = [t for t in nancy["trips"] if "via" not in t]
    assert [t["to"] for t in direct] == [PARIS, "MARSEILLE ST CHARLES", PARIS]  # tri par heure, passe exclu
    via = [t for t in nancy["trips"] if "via" in t]
    assert len(via) == 1 and via[0]["to"] == "BORDEAUX ST JEAN"       # Rennes trop serre, Marseille deja en direct
    assert via[0]["arr"] == "11:20" and via[0]["wait"] == 90 and via[0]["max"]
    d = nancy["destinations"]
    assert d[PARIS]["fares"] == {"normal": [20, 89], "jeune": [18, 18]}
    assert d["MARSEILLE ST CHARLES"]["fares"] == {"normal": [26, 143]}  # tarif reglemente ignore
    assert d["MARSEILLE ST CHARLES"]["coords"] == (43.303, 5.381) and d[PARIS]["coords"]
    assert d[PARIS]["max"] == 1 and d[PARIS]["trains"] == 2
    assert d["BORDEAUX ST JEAN"]["direct"] is False and d["BORDEAUX ST JEAN"]["next_max"] == "2026-11-07"


def test_paris_has_no_connection_and_fares_follow_the_station():
    data = trains.build(sources(), now=NOW)
    paris, lyon = data["origins"]["paris"], data["origins"]["lyon"]
    assert not any("via" in t for t in paris["trips"])               # Paris est la correspondance
    assert paris["destinations"]["BORDEAUX ST JEAN"]["fares"] == {"normal": [25, 120]}   # toutes les gares de Paris
    assert lyon["destinations"]["BORDEAUX ST JEAN"]["fares"] == {"normal": [30, 99]}     # pas les tarifs de Nancy
    assert lyon["destinations"]["BORDEAUX ST JEAN"]["direct"]
    assert "LYON (intramuros)" not in lyon["destinations"]
    idx = trains.index(data)
    assert [o["id"] for o in idx["origins"]] == ["lyon", "nancy", "paris"]
    assert idx["origins"][1]["max"] == 2 and "trips" not in idx["origins"][1]


def test_new_seats_carry_their_station():
    data = trains.build(sources(), now=NOW)
    assert trains.new_max_seats(None, data) == []
    seen = trains.all_seat_keys(data) - {trains.seat_key("lyon", data["origins"]["lyon"]["trips"][0])}
    new = trains.new_max_seats(seen, data)
    assert [(t["origin"], t["from"], t["to"]) for t in new] == [("lyon", "Lyon", "BORDEAUX ST JEAN")]


def test_train_prefs_follow_the_chosen_station():
    trip = {"date": "2026-11-07", "dep": "06:10", "to": "BORDEAUX ST JEAN", "train": "1", "max": True,
            "origin": "lyon", "from": "Lyon"}
    sub = lambda trains_prefs: {"prefs": webpush._prefs({"trains": trains_prefs})}
    assert trains.wants_train(sub({"max": True, "origin": "lyon", "dests": ["BORDEAUX ST JEAN"]}), trip)
    assert not trains.wants_train(sub({"max": True, "origin": "paris"}), trip)          # autre gare
    assert not trains.wants_train(sub({"max": True}), trip)                             # pas de gare = Nancy (v1)
    assert trains.wants_train(sub({"max": True}), {**trip, "origin": "nancy"})
    assert not trains.wants_train({"prefs": webpush._prefs({})}, trip)                  # desactive par defaut
    n = trains.seats_notification([trip, {**trip, "to": "RENNES", "dep": "07:00"}], "https://x.dev")
    assert n["title"] == "🚄 0 € Lyon → Bordeaux St Jean · sam. 7 nov. 06:10"
    assert "2 nouvelles places" in n["body"] and n["url"] == "https://x.dev/?mode=train"


class FakeNotifier:
    def __init__(self, subs):
        self.subs, self.sent = subs, []

    def send_each(self, make):
        for s in self.subs:
            p = make(s)
            if p:
                self.sent.append(p)
        return len(self.sent)


NOW = datetime(2026, 11, 3, 6, tzinfo=timezone.utc)  # les trains des fixtures sont en novembre 2026


def test_run_writes_one_file_per_station_and_notifies_once(tmp_path):
    state, out = tmp_path / "state", tmp_path / "site" / "trains"
    fan = FakeNotifier([{"prefs": webpush._prefs({"trains": {"max": True, "origin": "nancy"}})}])
    first = sources(rows=[r for r in sources().rows if r["destination"] != "BORDEAUX ST JEAN"])
    (out).mkdir(parents=True)
    (out / "vieille-gare.json").write_text("{}", encoding="utf-8")
    trains.run(state, out, "https://x.dev", fan, fetch=lambda: first, now=NOW)
    assert {p.name for p in out.iterdir()} == {"index.json", "lyon.json", "nancy.json", "paris.json"}  # gare disparue retiree
    assert not fan.sent                                             # premier passage : pas d'avalanche
    res = trains.run(state, out, "https://x.dev", fan, fetch=lambda: sources(modified="2026-11-03"), now=NOW)
    assert res["changed"] and res["origins"] == 3
    assert len(fan.sent) == 1 and "Nancy → Bordeaux" in fan.sent[0]["title"]   # la place de Lyon n'est pas pour lui
    trains.run(state, out, "https://x.dev", fan, fetch=lambda: sources(modified="2026-11-03"), now=NOW)
    assert len(fan.sent) == 1                                      # memes places : pas de nouvelle notif
    assert json.loads((out / "index.json").read_text(encoding="utf-8"))["source_updated"] == "2026-11-03"
    assert not (state / "trains.json").exists()                     # l'etat de la v1 n'est pas touche


def test_registry_keeps_train_prefs():
    raw = {"trains": {"max": True, "dests": ["  RENNES ", "", "x" * 100], "origin": " Lyon "}}
    p = webpush._prefs(raw)["trains"]
    assert p["max"] is True and p["dests"] == ["RENNES", "x" * 60] and p["origin"] == "lyon"
    assert webpush._prefs({"trains": {"max": "oui"}})["trains"]["max"] is False
    assert webpush._prefs({"trains": {"origin": "../etc"}})["trains"]["origin"] is None

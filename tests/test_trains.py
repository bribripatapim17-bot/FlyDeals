from __future__ import annotations

import json
from datetime import datetime, timezone

from flightbot import trains, webpush

NOW = datetime(2026, 11, 2, 8, 0, tzinfo=timezone.utc)


def row(dest, dep, arr, ok=True, day="2026-11-07", no="2500", origin="NANCY", axe="EST", iata="FRENC"):
    return {"date": day, "train_no": no, "axe": axe, "origine": origin, "origine_iata": iata, "destination": dest,
            "heure_depart": dep, "heure_arrivee": arr, "od_happy_card": "OUI" if ok else "NON"}


def sources(nancy=None, hub=None, extra=None, **kw):
    nancy = nancy if nancy is not None else [
            row("PARIS (intramuros)", "06:10", "07:40", no="2550"),
            row("PARIS (intramuros)", "09:00", "10:30", ok=False, no="2552"),
            row("MARSEILLE ST CHARLES", "06:12", "11:48", ok=False, no="5500"),
            row("STRASBOURG", "08:00", "09:05", day="2026-11-01", no="1"),  # passe : ignore
        ]
    hub = hub if hub is not None else [
            row("BORDEAUX ST JEAN", "09:10", "11:20", origin="PARIS (intramuros)", no="8501"),   # 90 min de correspondance
            row("BORDEAUX ST JEAN", "12:10", "14:20", origin="PARIS (intramuros)", no="8505"),   # arrive plus tard
            row("RENNES", "08:00", "09:30", origin="PARIS (intramuros)", no="8001"),             # 20 min : trop court
            row("MARSEILLE ST CHARLES", "09:30", "12:50", origin="PARIS (intramuros)", no="6101"),  # deja en direct
        ]
    base = dict(
        rows=nancy + hub + (extra or []),
        fares_tgv=[
            {"gare_origine": "NANCY", "gare_destination": "PARIS EST", "profil_tarifaire": "Tarif Normal", "prix_minimum": 20.0, "prix_maximum": 89.0},
            {"gare_origine": "NANCY", "gare_destination": "PARIS EST", "profil_tarifaire": "Tarif Elève - Etudiant - Apprenti", "prix_minimum": 18.0, "prix_maximum": 18.0},
            {"gare_origine": "NANCY", "gare_destination": "MARSEILLE ST CHARLES", "profil_tarifaire": "Tarif Normal", "prix_minimum": 26.4, "prix_maximum": 143.0},
            {"gare_origine": "NANCY", "gare_destination": "MARSEILLE ST CHARLES", "profil_tarifaire": "Tarif Réglementé", "prix_minimum": 1.0, "prix_maximum": 1.0},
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


def test_build_direct_connections_fares_and_coords():
    data = trains.build(sources(), now=NOW)
    direct = [t for t in data["trips"] if "via" not in t]
    assert [t["to"] for t in direct] == ["PARIS (intramuros)", "MARSEILLE ST CHARLES", "PARIS (intramuros)"]  # tri par heure, passe exclu
    via = [t for t in data["trips"] if "via" in t]
    assert len(via) == 1 and via[0]["to"] == "BORDEAUX ST JEAN"       # Rennes trop serre, Marseille deja en direct
    assert via[0]["arr"] == "11:20" and via[0]["wait"] == 90 and via[0]["max"]
    d = data["destinations"]
    assert d["PARIS (intramuros)"]["fares"] == {"normal": [20, 89], "jeune": [18, 18]}
    assert d["MARSEILLE ST CHARLES"]["fares"] == {"normal": [26, 143]}  # tarif reglemente ignore
    assert d["MARSEILLE ST CHARLES"]["coords"] == (43.303, 5.381) and d["PARIS (intramuros)"]["coords"]
    assert d["PARIS (intramuros)"]["max"] == 1 and d["PARIS (intramuros)"]["trains"] == 2
    assert d["BORDEAUX ST JEAN"]["direct"] is False and d["BORDEAUX ST JEAN"]["next_max"] == "2026-11-07"


def test_new_seats_only_after_first_run():
    built = trains.build_all(sources(), now=NOW)
    assert trains.new_max_seats(None, built) == []
    seen = {trains.seat_key(t) for t in trains.max_seats(built) if (t["from"], t["to"]) != ("NANCY", "BORDEAUX ST JEAN")}
    new = trains.new_max_seats(seen, built)
    assert [(t["from"], t["to"]) for t in new] == [("NANCY", "BORDEAUX ST JEAN")]


def test_all_french_stations_get_their_own_file():
    lyon = [row("MARSEILLE ST CHARLES", "07:00", "08:40", origin="LYON (intramuros)", no="6001", iata="FRLPE"),
            row("LYON (intramuros)", "07:00", "07:08", origin="LYON (intramuros)", no="6002", iata="FRLPE")]
    berlin = [row("PARIS (intramuros)", "07:00", "15:00", origin="BERLIN HBF", no="9", iata="DEHBF")]
    built = trains.build_all(sources(extra=lyon + berlin), now=NOW)
    ids = [o["id"] for o in built["index"]["origins"]]
    assert ids == ["lyon", "nancy", "paris"]                    # Berlin (etranger) exclu, tri alphabetique
    assert built["index"]["default"] == "nancy"
    ly = built["origins"]["lyon"]
    assert ly["origin"]["name"] == "Lyon" and ly["origin"]["coords"] == trains.COORDS["LYON (intramuros)"]
    assert [t["to"] for t in ly["trips"]] == ["MARSEILLE ST CHARLES"]
    assert not any("via" in t for t in built["origins"]["paris"]["trips"])   # pas de correspondance « par Paris » depuis Paris
    nancy = next(o for o in built["index"]["origins"] if o["id"] == "nancy")
    assert nancy["max"] == 2 and nancy["trips"] == 3


def test_paris_fares_merge_all_paris_stations():
    table = trains.fares_by_origin([
        {"gare_origine": "PARIS EST", "gare_destination": "NANCY", "profil_tarifaire": "Tarif Normal", "prix_minimum": 20.0, "prix_maximum": 90.0},
        {"gare_origine": "PARIS GARE DE LYON", "gare_destination": "LYON PART DIEU", "profil_tarifaire": "Tarif Normal", "prix_minimum": 25.0, "prix_maximum": 120.0},
    ], [])
    paris = trains.origin_fares("PARIS (intramuros)", table)
    assert paris[trains.norm("NANCY")]["normal"] == [20, 90] and paris[trains.norm("LYON PART DIEU")]["normal"] == [25, 120]


def test_train_prefs_and_notification():
    trip = {"date": "2026-11-07", "dep": "06:10", "to": "BORDEAUX ST JEAN", "train": "1", "max": True}
    sub = {"prefs": webpush._prefs({"trains": {"max": True, "dests": ["BORDEAUX ST JEAN"]}})}
    assert trains.wants_train(sub, trip)
    assert not trains.wants_train({"prefs": webpush._prefs({})}, trip)                       # desactive par defaut
    assert not trains.wants_train({"prefs": webpush._prefs({"trains": {"max": True, "dests": ["RENNES"]}})}, trip)
    lyon = {"prefs": webpush._prefs({"trains": {"max": True, "from": "LYON (intramuros)"}})}
    assert not trains.wants_train(lyon, trip)                                                 # Nancy par defaut
    assert trains.wants_train(lyon, {**trip, "from": "LYON (intramuros)"})
    n = trains.seats_notification([trip, {**trip, "to": "RENNES", "dep": "07:00"}], "https://x.dev")
    assert n["title"] == "🚄 0 € Nancy → Bordeaux St Jean · sam. 7 nov. 06:10"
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


def test_run_writes_site_files_and_notifies_new_seats_once(tmp_path):
    state, out = tmp_path / "state", tmp_path / "site"
    fan = FakeNotifier([{"prefs": webpush._prefs({"trains": {"max": True}})}])
    first = sources(hub=[])
    trains.run(state, out, "https://x.dev", fan, fetch=lambda: first, now=NOW)
    assert (out / "trains" / "index.json").exists() and (out / "trains" / "nancy.json").exists()
    assert (out / "trains.json").exists() and not fan.sent       # premier passage : pas d'avalanche
    res = trains.run(state, out, "https://x.dev", fan, fetch=lambda: sources(modified="2026-11-03"), now=NOW)
    assert res["changed"] and len(fan.sent) == 1 and "Nancy → Bordeaux" in fan.sent[0]["title"]
    trains.run(state, out, "https://x.dev", fan, fetch=lambda: sources(modified="2026-11-03"), now=NOW)
    assert len(fan.sent) == 1                                      # meme places : pas de nouvelle notif
    assert json.loads((out / "trains.json").read_text(encoding="utf-8"))["source_updated"] == "2026-11-03"


def test_old_seen_format_counts_as_first_run(tmp_path):
    state, out = tmp_path / "state", tmp_path / "site"
    state.mkdir()
    (state / "trains_seen.json").write_text(json.dumps(["2026-11-07|2550|PARIS (intramuros)"]), encoding="utf-8")
    fan = FakeNotifier([{"prefs": webpush._prefs({"trains": {"max": True}})}])
    trains.run(state, out, "https://x.dev", fan, fetch=lambda: sources(), now=NOW)
    assert fan.sent == []                                          # pas d'avalanche apres la mise a jour


def test_registry_keeps_train_prefs():
    raw = {"trains": {"max": True, "dests": ["  RENNES ", "", "x" * 100]}}
    p = webpush._prefs(raw)["trains"]
    assert p["max"] is True and p["dests"] == ["RENNES", "x" * 60] and p["from"] == ""
    assert webpush._prefs({"trains": {"from": " LYON (intramuros) "}})["trains"]["from"] == "LYON (intramuros)"
    assert webpush._prefs({"trains": {"max": "oui"}})["trains"]["max"] is False

"""TrainDeals : trains au depart des grandes gares de France, d'apres l'open data officiel SNCF (aucun scraping).

- `tgvmax` : tous les TGV INOUI / Intercites des 30 prochains jours, avec pour chaque trajet
  `od_happy_card` = OUI quand une place MAX JEUNE / MAX SENIOR (0 EUR) est disponible. Mis a jour chaque matin.
- `tarifs-tgv-inoui-ouigo` et `tarifs-intercites` : fourchette de prix officielle (min-max) par trajet et profil.

On en tire `site/data/trains/<gare>.json` (direct + 1 correspondance a Paris pour les places 0 EUR) et, d'un jour
sur l'autre, la liste des places 0 EUR nouvellement liberees (notifications).
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

import requests

log = logging.getLogger(__name__)

ODS = "https://ressources.data.sncf.com/api/explore/v2.1/catalog/datasets"
HUB = "PARIS (intramuros)"
MIN_TRANSFER = 75   # minutes : changement de gare a Paris (Est -> Lyon / Montparnasse...)
MAX_TRANSFER = 240
MAX_PER_DEVICE = 1  # une notif resume par telephone et par passage
LEGACY_ORIGIN = "nancy"  # telephones abonnes avant le choix de la gare (v1 : Nancy seulement)

# Gares de depart proposees dans l'appli : nom exact dans tgvmax -> nom affiche.
# Les grandes villes de France ; une gare absente des donnees du jour est simplement sautee.
ORIGINS = {
    "PARIS (intramuros)": "Paris", "LYON (intramuros)": "Lyon", "MARSEILLE ST CHARLES": "Marseille",
    "BORDEAUX ST JEAN": "Bordeaux", "TOULOUSE MATABIAU": "Toulouse", "LILLE (intramuros)": "Lille",
    "NANTES": "Nantes", "STRASBOURG": "Strasbourg", "RENNES": "Rennes", "MONTPELLIER SAINT ROCH": "Montpellier",
    "NICE VILLE": "Nice", "GRENOBLE": "Grenoble", "DIJON VILLE": "Dijon", "ANGERS SAINT LAUD": "Angers",
    "ST PIERRE DES CORPS": "Tours (St-Pierre-des-Corps)", "LE MANS": "Le Mans", "REIMS": "Reims",
    "METZ VILLE": "Metz", "NANCY": "Nancy", "MULHOUSE VILLE": "Mulhouse", "BESANCON FRANCHE COMTE TGV": "Besançon TGV",
    "CLERMONT FERRAND": "Clermont-Ferrand", "LIMOGES BENEDICTINS": "Limoges", "POITIERS": "Poitiers",
    "LA ROCHELLE VILLE": "La Rochelle", "BREST": "Brest", "QUIMPER": "Quimper", "LE HAVRE": "Le Havre",
    "ROUEN RIVE DROITE": "Rouen", "LES AUBRAIS ORLEANS": "Orléans (Les Aubrais)",
    "TOULON": "Toulon", "AIX EN PROVENCE TGV": "Aix-en-Provence TGV", "AVIGNON TGV": "Avignon TGV",
    "NIMES CENTRE": "Nîmes", "PERPIGNAN": "Perpignan", "PAU": "Pau", "BAYONNE": "Bayonne",
    "ANNECY": "Annecy", "CHAMBERY CHALLES LES EAUX": "Chambéry",
}

# Coordonnees : l'open data `gares-de-voyageurs` (rapproche par nom) ; ici seulement les villes regroupees
# « (intramuros) » de tgvmax et Nancy. Une gare introuvable reste dans les listes, sans point sur la carte.
COORDS = {
    "NANCY": (48.690, 6.174), "PARIS (intramuros)": (48.857, 2.352), "LYON (intramuros)": (45.760, 4.860),
    "LILLE (intramuros)": (50.637, 3.071), "MARSEILLE (intramuros)": (43.303, 5.380),
}
_SMALL = {"de", "du", "des", "la", "le", "les", "sur", "en", "et", "d", "l"}


def slug(label: str) -> str:
    """'Tours (St-Pierre-des-Corps)' -> 'tours-st-pierre-des-corps' : nom de fichier et identifiant stable."""
    txt = unicodedata.normalize("NFD", label).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", txt).strip("-")


def pretty(name: str) -> str:
    """'MARSEILLE ST CHARLES' -> 'Marseille St Charles' ; 'PARIS (intramuros)' -> 'Paris'."""
    name = re.sub(r"\s*\(intramuros\)\s*", "", name, flags=re.I).strip()
    words = re.split(r"(\s+|-|')", name.lower())
    out = []
    for i, w in enumerate(words):
        out.append(w if (i and w in _SMALL) else w[:1].upper() + w[1:])
    return re.sub(r"\bTgv\b", "TGV", "".join(out))


def norm(name: str) -> str:
    """Nom de gare comparable : « Marseille Saint-Charles » == « MARSEILLE ST CHARLES »."""
    txt = unicodedata.normalize("NFD", name or "").encode("ascii", "ignore").decode().upper()
    txt = re.sub(r"\(INTRAMUROS\)", " ", txt)
    txt = re.sub(r"[^A-Z0-9]+", " ", txt)
    txt = re.sub(r"\bSAINTE?\b", lambda m: "STE" if m.group(0) == "SAINTE" else "ST", txt)
    txt = re.sub(r"\bFRANCHE\b", "F", txt)
    return re.sub(r"\s+", " ", txt).strip()


def lookup(name: str, table: dict[str, object]):
    """Valeur de `table` (cles deja normalisees) pour une gare : nom exact, sinon prefixe, sinon 1er mot s'il est unique."""
    n = norm(name)
    if n in table:
        return table[n]
    pref = sorted((k for k in table if k.startswith(n + " ") or n.startswith(k + " ")), key=len)
    if pref:
        return table[pref[0]]
    first = n.split(" ")[0]
    same = [k for k in table if k.split(" ")[0] == first]
    return table[same[0]] if len(same) == 1 and len(first) > 3 else None


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")[:2]
    return int(h) * 60 + int(m)


def _duration(dep: str, arr: str) -> int:
    d = _minutes(arr) - _minutes(dep)
    return d + 24 * 60 if d < 0 else d


# --------------------------------------------------------------------------- open data
def _get(url: str, params: dict | None = None, timeout: int = 60):
    res = requests.get(url, params=params, timeout=timeout, headers={"User-Agent": "TrainDeals (open data SNCF)"})
    res.raise_for_status()
    return res.json()


def dataset_modified(dataset: str) -> str:
    """Date de derniere mise a jour du jeu de donnees (sert a ne retelecharger que si besoin)."""
    meta = _get(f"{ODS}/{dataset}").get("metas", {}).get("default", {})
    return str(meta.get("data_processed") or meta.get("modified") or "")


def export(dataset: str, where: str | None = None, select: str | None = None) -> list[dict]:
    params = {k: v for k, v in (("where", where), ("select", select)) if v}
    return _get(f"{ODS}/{dataset}/exports/json", params, timeout=120)


@dataclass
class Sources:
    rows: list[dict]    # trajets tgvmax (OUI et NON) au depart des gares de ORIGINS ; Paris sert aussi de correspondance
    fares_tgv: list[dict]
    fares_ic: list[dict]
    modified: str
    stations: list[dict] = None  # gares-de-voyageurs : nom + position_geographique


TGVMAX_FIELDS = "date,train_no,axe,origine,destination,heure_depart,heure_arrivee,od_happy_card"


def fetch_sources() -> Sources:
    names = ", ".join(f'"{o}"' for o in ORIGINS)
    return Sources(
        rows=export("tgvmax", f"origine in ({names})", TGVMAX_FIELDS),
        fares_tgv=export("tarifs-tgv-inoui-ouigo", 'classe="2"'),
        fares_ic=export("tarifs-intercites", 'classe="2"'),
        modified=dataset_modified("tgvmax"),
        stations=export("gares-de-voyageurs", select="nom,position_geographique"),
    )


# --------------------------------------------------------------------------- calcul
def _profile(p: str) -> str | None:
    p = (p or "").lower()
    if "normal" in p:
        return "normal"
    if "etudiant" in p or "étudiant" in p or "apprenti" in p:
        return "jeune"
    if "avantage" in p:
        return "avantage"
    return None


def fares_by_dest(fares_tgv: Iterable[dict], fares_ic: Iterable[dict]) -> dict[str, dict]:
    """{destination: {normal: [min, max], jeune: [...], avantage: [...]}} (2de classe, place assise)."""
    out: dict[str, dict] = {}

    def add(dest, profile, lo, hi):
        if not dest or profile is None or lo is None or hi is None:
            return
        slot = out.setdefault(dest, {})
        cur = slot.get(profile)
        slot[profile] = [min(cur[0], lo), max(cur[1], hi)] if cur else [lo, hi]

    for f in fares_tgv:
        add(f.get("gare_destination"), _profile(f.get("profil_tarifaire")), f.get("prix_minimum"), f.get("prix_maximum"))
    for f in fares_ic:
        if f.get("type_place") not in (None, "assise"):
            continue
        add(f.get("destination"), _profile(f.get("profil_tarifaire")), f.get("prix_min"), f.get("prix_max"))
    for slot in out.values():
        for k, (lo, hi) in slot.items():
            slot[k] = [round(lo), round(hi)]
    return out


def station_coords(stations: Iterable[dict] | None) -> dict[str, tuple[float, float]]:
    out = {}
    for st in stations or ():
        pos = st.get("position_geographique") or {}
        if st.get("nom") and pos.get("lat") is not None:
            out.setdefault(norm(st["nom"]), (round(pos["lat"], 3), round(pos["lon"], 3)))
    return out


def _trip(r: dict) -> dict:
    return {
        "date": r["date"][:10], "train": str(r.get("train_no", "")), "to": r["destination"],
        "dep": r["heure_depart"][:5], "arr": r["heure_arrivee"][:5],
        "min": _duration(r["heure_depart"], r["heure_arrivee"]),
        "axe": r.get("axe", ""), "max": r.get("od_happy_card") == "OUI",
    }


def fares_from(origin: str, fares_tgv: list[dict], fares_ic: list[dict]) -> tuple[list[dict], list[dict]]:
    """Lignes de tarifs au depart d'une gare tgvmax. Les villes « (intramuros) » prennent toutes leurs gares
    (Paris Est, Paris Gare de Lyon...) ; les autres sont rapprochees par nom comme les destinations."""
    keys = {norm(f.get("gare_origine") or "") for f in fares_tgv} | {norm(f.get("origine") or "") for f in fares_ic}
    keys.discard("")
    if "(intramuros)" in origin.lower():
        city = norm(origin).split(" ")[0]
        ok = {k for k in keys if k.split(" ")[0] == city}
    else:
        hit = lookup(origin, {k: k for k in keys})
        ok = {hit} if hit else set()
    return ([f for f in fares_tgv if norm(f.get("gare_origine") or "") in ok],
            [f for f in fares_ic if norm(f.get("origine") or "") in ok])


def connections(origin: str, rows: Iterable[dict], hub: Iterable[dict], direct_dests: set[str]) -> list[dict]:
    """Places 0 EUR origine -> Paris + Paris -> X le meme jour (X non desservie en direct), meilleure arrivee par (jour, X)."""
    to_paris = [r for r in rows if r.get("destination") == HUB and r.get("od_happy_card") == "OUI"]
    by_date: dict[str, list[dict]] = {}
    for r in hub:
        if r.get("od_happy_card") == "OUI" and r.get("destination") not in direct_dests | {origin}:
            by_date.setdefault(r["date"][:10], []).append(r)
    best: dict[tuple[str, str], dict] = {}
    for a in to_paris:
        day = a["date"][:10]
        arr_paris = _minutes(a["heure_arrivee"])
        for b in by_date.get(day, ()):
            wait = _minutes(b["heure_depart"]) - arr_paris
            if not MIN_TRANSFER <= wait <= MAX_TRANSFER:
                continue
            total = _duration(a["heure_depart"], b["heure_arrivee"]) if _minutes(b["heure_arrivee"]) >= _minutes(a["heure_depart"]) else None
            if total is None:
                continue
            key = (day, b["destination"])
            cand = {
                "date": day, "train": f'{a.get("train_no", "")}+{b.get("train_no", "")}', "to": b["destination"],
                "dep": a["heure_depart"][:5], "arr": b["heure_arrivee"][:5], "min": total, "axe": b.get("axe", ""),
                "max": True, "via": "PARIS", "wait": wait,
                "legs": [{k: leg[k] for k in ("train", "to", "dep", "arr")} for leg in (_trip(a), _trip(b))],
            }
            if key not in best or (cand["arr"], -_minutes(cand["dep"])) < (best[key]["arr"], -_minutes(best[key]["dep"])):
                best[key] = cand
    return sorted(best.values(), key=lambda t: (t["date"], t["dep"], t["to"]))


def build_origin(origin: str, rows: list[dict], hub: list[dict], fares_tgv: list[dict], fares_ic: list[dict],
                 geo: dict, modified: str, now: datetime) -> dict:
    """Contenu de site/data/trains/<gare>.json pour une gare de depart."""
    today = now.date().isoformat()
    rows = [r for r in rows if r.get("destination") != origin]  # Lyon Perrache -> Lyon Part-Dieu : meme ville
    direct = sorted((_trip(r) for r in rows if r["date"][:10] >= today), key=lambda t: (t["date"], t["dep"], t["to"]))
    direct_dests = {t["to"] for t in direct}
    via = [] if origin == HUB else [t for t in connections(origin, rows, hub, direct_dests) if t["date"] >= today]
    fares = {norm(k): v for k, v in fares_by_dest(*fares_from(origin, fares_tgv, fares_ic)).items()}

    dests: dict[str, dict] = {}
    for t in direct + via:
        d = dests.setdefault(t["to"], {"name": pretty(t["to"]), "trains": 0, "max": 0, "next_max": None, "direct": False,
                                       "fastest": None, "coords": COORDS.get(t["to"]) or lookup(t["to"], geo)})
        d["direct"] = d["direct"] or "via" not in t
        if "via" not in t:
            d["trains"] += 1
            d["fastest"] = t["min"] if d["fastest"] is None else min(d["fastest"], t["min"])
        if t["max"]:
            d["max"] += 1
            d["next_max"] = t["date"] if d["next_max"] is None else min(d["next_max"], t["date"])
    for code, d in dests.items():
        d["fares"] = lookup(code, fares) or {}
    label = ORIGINS.get(origin, pretty(origin))
    return {
        "generated": now.isoformat(timespec="seconds"),
        "source_updated": modified,
        "origin": {"id": slug(label), "name": label, "coords": COORDS.get(origin) or lookup(origin, geo)},
        "destinations": dests,
        "trips": direct + via,
    }


def build(src: Sources, now: datetime | None = None) -> dict:
    """{generated, source_updated, origins: {id: contenu de la gare}} pour les gares presentes dans les donnees."""
    now = now or datetime.now(timezone.utc)
    by_origin: dict[str, list[dict]] = {}
    for r in src.rows:
        by_origin.setdefault(r.get("origine"), []).append(r)
    hub = [r for r in by_origin.get(HUB, ()) if r.get("od_happy_card") == "OUI"]
    geo = station_coords(src.stations)
    out = {}
    for origin in ORIGINS:
        if origin not in by_origin:
            log.info("trains : %s absente des donnees du jour", origin)
            continue
        data = build_origin(origin, by_origin[origin], hub, src.fares_tgv, src.fares_ic, geo, src.modified, now)
        out[data["origin"]["id"]] = data
    return {"generated": now.isoformat(timespec="seconds"), "source_updated": src.modified, "origins": out}


def index(all_data: dict) -> dict:
    """site/data/trains/index.json : la liste des gares pour le menu de l'appli (sans les trajets)."""
    rows = [{"id": oid, "name": d["origin"]["name"], "coords": d["origin"]["coords"],
             "max": sum(t["max"] for t in d["trips"]), "dests": len(d["destinations"])}
            for oid, d in all_data["origins"].items()]
    rows.sort(key=lambda o: slug(o["name"]))
    return {"generated": all_data["generated"], "source_updated": all_data["source_updated"], "origins": rows}


# --------------------------------------------------------------------------- nouvelles places 0 EUR
def seat_key(origin_id: str, t: dict) -> str:
    return f'{origin_id}|{t["date"]}|{t["train"]}|{t["to"]}'


def all_seat_keys(all_data: dict) -> set[str]:
    return {seat_key(oid, t) for oid, d in all_data["origins"].items() for t in d["trips"] if t["max"]}


def new_max_seats(previous: set[str] | None, all_data: dict) -> list[dict]:
    """Places 0 EUR apparues depuis le dernier passage, avec leur gare de depart (`origin`, `from`).
    Premier passage (previous=None) : rien (pas d'avalanche)."""
    if previous is None:
        return []
    return [{**t, "origin": oid, "from": d["origin"]["name"]}
            for oid, d in all_data["origins"].items() for t in d["trips"]
            if t["max"] and seat_key(oid, t) not in previous]


def wants_train(sub: dict, trip: dict) -> bool:
    p = (sub.get("prefs") or {}).get("trains") or {}
    if not p.get("max") or (p.get("origin") or LEGACY_ORIGIN) != trip.get("origin", LEGACY_ORIGIN):
        return False
    dests = p.get("dests") or []
    return not dests or trip["to"] in dests


MONTHS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
DAYS = ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."]


def day_label(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]}"


def seats_notification(trips: list[dict], site_url: str) -> dict:
    """Une notif resume : la premiere place (la plus proche) en titre, le reste en compte."""
    trips = sorted(trips, key=lambda t: (t["date"], t["dep"]))
    first = trips[0]
    names = []
    for t in trips:
        n = pretty(t["to"])
        if n not in names:
            names.append(n)
    title = f"🚄 0 € {first.get('from', 'Nancy')} → {pretty(first['to'])} · {day_label(first['date'])} {first['dep']}"
    body = "Place MAX JEUNE libérée" if len(trips) == 1 else f"{len(trips)} nouvelles places 0 € : {', '.join(names[:5])}{'…' if len(names) > 5 else ''}"
    return {"title": title, "body": body, "url": f"{site_url}/?mode=train", "tag": "traindeals-max"}


def notify_new_seats(notifier, new: list[dict], site_url: str) -> int:
    """Envoie a chaque telephone qui a active les trains 0 EUR les places nouvelles de sa gare. Renvoie le nb d'appareils notifies."""
    def payload(sub):
        mine = [t for t in new if wants_train(sub, t)]
        return seats_notification(mine, site_url) if mine else None

    return notifier.send_each(payload)


# --------------------------------------------------------------------------- etat
def write_site(all_data: dict, out_dir: Path) -> None:
    """site/data/trains/index.json + un fichier par gare ; les fichiers des gares disparues sont retires."""
    out_dir.mkdir(parents=True, exist_ok=True)
    keep = {"index.json"}
    for oid, d in all_data["origins"].items():
        (out_dir / f"{oid}.json").write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        keep.add(f"{oid}.json")
    (out_dir / "index.json").write_text(json.dumps(index(all_data), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for old in out_dir.glob("*.json"):
        if old.name not in keep:
            old.unlink()


def run(state_dir: Path, out_dir: Path, site_url: str, notifier=None,
        fetch: Callable[[], Sources] = fetch_sources, force: bool = False, now: datetime | None = None) -> dict:
    """Met a jour site/data/trains/ (seulement si l'open data a change) et notifie les nouvelles places 0 EUR."""
    state_dir.mkdir(parents=True, exist_ok=True)
    # fichiers propres a la v2 : l'etat « Nancy seule » de la v1 (trains.json / trains_seen.json) n'est pas relu
    cache, seen_path = state_dir / "trains_v2.json", state_dir / "trains_seen_v2.json"
    previous = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else None
    try:
        modified = dataset_modified("tgvmax") if fetch is fetch_sources else None
    except requests.RequestException as exc:
        modified = None
        log.warning("open data SNCF injoignable (%s)", type(exc).__name__)
    if previous and not force and modified and modified == previous.get("source_updated"):
        data, changed = previous, False
    else:
        try:
            data, changed = build(fetch(), now), True
            if not data["origins"]:
                raise ValueError("aucune gare dans les donnees")
        except (requests.RequestException, KeyError, ValueError) as exc:
            if not previous:
                raise
            log.warning("trains : on garde les donnees precedentes (%s)", exc)
            data, changed = previous, False
    write_site(data, out_dir)
    sent, new = 0, []
    if changed:
        seen = set(json.loads(seen_path.read_text(encoding="utf-8"))) if seen_path.exists() else None
        new = new_max_seats(seen, data)
        if new and notifier is not None:
            sent = notify_new_seats(notifier, new, site_url)
        seen_path.write_text(json.dumps(sorted(all_seat_keys(data))), encoding="utf-8")
        cache.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    trips = sum(len(d["trips"]) for d in data["origins"].values())
    if changed:
        log.info("trains : %d gares, %d trajets, %d places 0 EUR (%d nouvelles), %d appareil(s) notifie(s)",
                 len(data["origins"]), trips, len(all_seat_keys(data)), len(new), sent)
    else:
        log.info("trains : open data inchange (%s)", data.get("source_updated"))
    return {"changed": changed, "sent": sent, "origins": len(data["origins"]), "trips": trips}

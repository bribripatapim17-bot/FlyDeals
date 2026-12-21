"""TrainDeals : trains au depart de toutes les gares de France (Nancy par defaut), d'apres l'open data officiel SNCF (aucun scraping).

- `tgvmax` : tous les TGV INOUI / Intercites des 30 prochains jours, avec pour chaque trajet
  `od_happy_card` = OUI quand une place MAX JEUNE / MAX SENIOR (0 EUR) est disponible. Mis a jour chaque matin.
- `tarifs-tgv-inoui-ouigo` et `tarifs-intercites` : fourchette de prix officielle (min-max) par trajet et profil.

On en tire `site/data/trains/<gare>.json` + `index.json` (direct + 1 correspondance a Paris pour les places 0 EUR) et, d'un jour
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
ORIGIN = "NANCY"
HUB = "PARIS (intramuros)"
MIN_TRANSFER = 75   # minutes : changement de gare a Paris (Est -> Lyon / Montparnasse...)
MAX_TRANSFER = 240
MAX_PER_DEVICE = 1  # une notif resume par telephone et par passage

# Coordonnees : l'open data `gares-de-voyageurs` (rapproche par nom) ; ici seulement les villes regroupees
# « (intramuros) » de tgvmax et Nancy. Une gare introuvable reste dans les listes, sans point sur la carte.
COORDS = {
    "NANCY": (48.690, 6.174), "PARIS (intramuros)": (48.857, 2.352), "LYON (intramuros)": (45.760, 4.860),
    "LILLE (intramuros)": (50.637, 3.071), "MARSEILLE (intramuros)": (43.303, 5.380),
    # gares que `gares-de-voyageurs` ne retrouve pas par leur nom tgvmax
    "AEROPORT ROISSY CDG 2 TGV": (49.004, 2.571), "TGV HAUTE PICARDIE": (49.859, 2.832),
    "BOULOGNE VILLE": (50.717, 1.611), "ST MAIXENT (DEUX SEVRES)": (46.411, -0.208),
    "MONTDAUPHIN GUILLESTRE": (44.669, 6.612),
}
_SMALL = {"de", "du", "des", "la", "le", "les", "sur", "en", "et", "d", "l"}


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
    rows: list[dict]    # tous les trajets tgvmax des 30 jours (toutes gares, OUI et NON)
    fares_tgv: list[dict]
    fares_ic: list[dict]
    modified: str
    stations: list[dict] = None  # gares-de-voyageurs : nom + position_geographique


FIELDS = "date,train_no,axe,origine,origine_iata,destination,heure_depart,heure_arrivee,od_happy_card"


def fetch_sources() -> Sources:
    return Sources(
        rows=export("tgvmax", select=FIELDS),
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


def fares_by_origin(fares_tgv: Iterable[dict], fares_ic: Iterable[dict]) -> dict[str, dict]:
    """{gare de depart normalisee: {destination normalisee: fourchettes}}."""
    tgv: dict[str, list] = {}
    ic: dict[str, list] = {}
    for f in fares_tgv:
        tgv.setdefault(norm(f.get("gare_origine", "")), []).append(f)
    for f in fares_ic:
        ic.setdefault(norm(f.get("origine", "")), []).append(f)
    out = {}
    for key in set(tgv) | set(ic):
        out[key] = {norm(k): v for k, v in fares_by_dest(tgv.get(key, ()), ic.get(key, ())).items()}
    return out


def origin_fares(origin: str, table: dict[str, dict]) -> dict[str, dict]:
    """Tarifs au depart d'une gare ; une ville « (intramuros) » regroupe toutes ses gares (Paris Est, Gare de Lyon...)."""
    if "INTRAMUROS" in origin.upper():
        n = norm(origin)
        merged: dict[str, dict] = {}
        for key, dests in table.items():
            if key == n or key.startswith(n + " "):
                for dest, slot in dests.items():
                    cur = merged.setdefault(dest, {})
                    for prof, (lo, hi) in slot.items():
                        c = cur.get(prof)
                        cur[prof] = [min(c[0], lo), max(c[1], hi)] if c else [lo, hi]
        return merged
    return lookup(origin, table) or {}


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


def connections(rows: Iterable[dict], hub: Iterable[dict], direct_dests: set[str], origin: str = ORIGIN) -> list[dict]:
    """Places 0 EUR origine -> Paris + Paris -> X le meme jour (X non desservie en direct), meilleure arrivee par (jour, X)."""
    if origin == HUB:
        return []
    to_paris = [r for r in rows if r.get("destination") == HUB and r.get("od_happy_card") == "OUI"]
    if not to_paris:
        return []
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
            if _minutes(b["heure_arrivee"]) < _minutes(a["heure_depart"]):
                continue
            total = _duration(a["heure_depart"], b["heure_arrivee"])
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


def slug(origin: str) -> str:
    """Nom de fichier d'une gare : 'MARSEILLE ST CHARLES' -> 'marseille-st-charles', 'PARIS (intramuros)' -> 'paris'."""
    return norm(origin).lower().replace(" ", "-") or "gare"


def is_french(r: dict) -> bool:
    code = r.get("origine_iata")
    return not code or str(code).upper().startswith("FR")


def build_origin(origin: str, rows: list[dict], hub: list[dict], fares: dict, geo: dict, modified: str,
                 now: datetime) -> dict:
    """Contenu de site/data/trains/<gare>.json pour une gare de depart."""
    today = now.date().isoformat()
    rows = [r for r in rows if r.get("destination") != origin]  # Lyon -> Lyon (deux gares de la meme ville) : inutile
    direct = sorted((_trip(r) for r in rows if r["date"][:10] >= today), key=lambda t: (t["date"], t["dep"], t["to"]))
    direct_dests = {t["to"] for t in direct}
    via = [t for t in connections(rows, hub, direct_dests, origin) if t["date"] >= today]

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
    return {
        "generated": now.isoformat(timespec="seconds"),
        "source_updated": modified,
        "origin": {"id": slug(origin), "code": origin, "name": pretty(origin),
                   "coords": COORDS.get(origin) or lookup(origin, geo)},
        "destinations": dests,
        "trips": direct + via,
    }


def build_all(src: Sources, now: datetime | None = None) -> dict:
    """{"index": liste des gares de depart, "origins": {id: contenu du fichier de la gare}} (gares de France seulement)."""
    now = now or datetime.now(timezone.utc)
    by_origin: dict[str, list[dict]] = {}
    for r in src.rows:
        if is_french(r) and r.get("origine"):
            by_origin.setdefault(r["origine"], []).append(r)
    hub = [r for r in by_origin.get(HUB, ()) if r.get("od_happy_card") == "OUI"]
    fares = fares_by_origin(src.fares_tgv, src.fares_ic)
    geo = station_coords(src.stations)
    origins, index = {}, []
    for origin, rows in by_origin.items():
        data = build_origin(origin, rows, hub, origin_fares(origin, fares), geo, src.modified, now)
        if not data["trips"]:
            continue
        origins[data["origin"]["id"]] = data
        index.append({**data["origin"], "trips": sum("via" not in t for t in data["trips"]),
                      "max": sum(t["max"] for t in data["trips"])})
    index.sort(key=lambda o: norm(o["name"]))
    return {
        "index": {"generated": now.isoformat(timespec="seconds"), "source_updated": src.modified,
                  "default": slug(ORIGIN), "origins": index},
        "origins": origins,
    }


def build(src: Sources, now: datetime | None = None, origin: str = ORIGIN) -> dict:
    """Une seule gare (Nancy par defaut)."""
    now = now or datetime.now(timezone.utc)
    return build_all(src, now)["origins"].get(slug(origin)) or build_origin(
        origin, [], [], {}, {}, src.modified, now)


# --------------------------------------------------------------------------- nouvelles places 0 EUR
def seat_key(t: dict, origin: str = ORIGIN) -> str:
    return f'{t.get("from", origin)}|{t["date"]}|{t["train"]}|{t["to"]}'


def max_seats(built: dict) -> list[dict]:
    """Toutes les places 0 EUR, chacune avec sa gare de depart (`from`)."""
    return [{**t, "from": data["origin"]["code"]} for data in built["origins"].values() for t in data["trips"] if t["max"]]


def new_max_seats(previous: set[str] | None, built: dict) -> list[dict]:
    """Places 0 EUR apparues depuis le dernier passage. Premier passage (previous=None) : rien (pas d'avalanche)."""
    if previous is None:
        return []
    return [t for t in max_seats(built) if seat_key(t) not in previous]


def wants_train(sub: dict, trip: dict) -> bool:
    p = (sub.get("prefs") or {}).get("trains") or {}
    if not p.get("max"):
        return False
    if (p.get("from") or ORIGIN) != trip.get("from", ORIGIN):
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
    title = f"🚄 0 € {pretty(first.get('from', ORIGIN))} → {pretty(first['to'])} · {day_label(first['date'])} {first['dep']}"
    body = "Place MAX JEUNE libérée" if len(trips) == 1 else f"{len(trips)} nouvelles places 0 € : {', '.join(names[:5])}{'…' if len(names) > 5 else ''}"
    return {"title": title, "body": body, "url": f"{site_url}/?mode=train", "tag": "traindeals-max"}


def notify_new_seats(notifier, new: list[dict], site_url: str) -> int:
    """Envoie a chaque telephone qui a active les trains 0 EUR ses places nouvelles. Renvoie le nb d'appareils notifies."""
    def payload(sub):
        mine = [t for t in new if wants_train(sub, t)]
        return seats_notification(mine, site_url) if mine else None

    return notifier.send_each(payload)


# --------------------------------------------------------------------------- etat
def _dump(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def _write_site(built: dict, out_dir: Path) -> None:
    """site/data/trains/index.json + un fichier par gare ; trains.json = Nancy (anciennes versions de l'appli)."""
    folder = out_dir / "trains"
    if folder.exists():
        for old in folder.glob("*.json"):
            old.unlink()
    for oid, data in built["origins"].items():
        _dump(folder / f"{oid}.json", data)
    _dump(folder / "index.json", built["index"])
    default = built["origins"].get(built["index"]["default"])
    if default:
        _dump(out_dir / "trains.json", default)


def _load_seen(path: Path) -> set[str] | None:
    """Places deja vues ; l'ancien format (sans gare de depart) compte comme un premier passage."""
    if not path.exists():
        return None
    keys = json.loads(path.read_text(encoding="utf-8"))
    if any(k.count("|") < 3 for k in keys):
        return None
    return set(keys)


def run(state_dir: Path, out_dir: Path, site_url: str, notifier=None,
        fetch: Callable[[], Sources] = fetch_sources, force: bool = False, now: datetime | None = None) -> dict:
    """Met a jour les fichiers trains du site (seulement si l'open data a change) et notifie les nouvelles places 0 EUR."""
    state_dir.mkdir(parents=True, exist_ok=True)
    cache, seen_path = state_dir / "trains_site", state_dir / "trains_seen.json"
    index_path = cache / "trains" / "index.json"
    previous = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else None
    try:
        modified = dataset_modified("tgvmax") if fetch is fetch_sources else None
    except requests.RequestException as exc:
        modified = None
        log.warning("open data SNCF injoignable (%s)", type(exc).__name__)
    built = None
    if not (previous and not force and modified and modified == previous.get("source_updated")):
        try:
            built = build_all(fetch(), now)
        except (requests.RequestException, KeyError, ValueError) as exc:
            if not previous:
                raise
            log.warning("trains : on garde les donnees precedentes (%s)", exc)
    sent = 0
    if built is not None:
        _write_site(built, cache)
        new = new_max_seats(_load_seen(seen_path), built)
        if new and notifier is not None:
            sent = notify_new_seats(notifier, new, site_url)
        seen = max_seats(built)
        _dump(seen_path, sorted(seat_key(t) for t in seen))
        log.info("trains : %d gares, %d places 0 EUR (%d nouvelles), %d appareil(s) notifie(s)",
                 len(built["origins"]), len(seen), len(new), sent)
    else:
        log.info("trains : open data inchange (%s)", previous.get("source_updated"))
    # recopie le cache dans le site (le dossier site/ est neuf a chaque passage du workflow)
    out_dir.mkdir(parents=True, exist_ok=True)
    folder = out_dir / "trains"
    if folder.exists():
        for old in folder.glob("*.json"):
            old.unlink()
    folder.mkdir(parents=True, exist_ok=True)
    for f in (cache / "trains").glob("*.json"):
        (folder / f.name).write_bytes(f.read_bytes())
    if (cache / "trains.json").exists():
        (out_dir / "trains.json").write_bytes((cache / "trains.json").read_bytes())
    index = json.loads(index_path.read_text(encoding="utf-8"))
    return {"changed": built is not None, "sent": sent, "origins": len(index["origins"]),
            "trips": sum(o["trips"] for o in index["origins"])}

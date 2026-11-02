"""TrainDeals : trains au depart de Nancy, d'apres l'open data officiel SNCF (aucun scraping).

- `tgvmax` : tous les TGV INOUI / Intercites des 30 prochains jours, avec pour chaque trajet
  `od_happy_card` = OUI quand une place MAX JEUNE / MAX SENIOR (0 EUR) est disponible. Mis a jour chaque matin.
- `tarifs-tgv-inoui-ouigo` et `tarifs-intercites` : fourchette de prix officielle (min-max) par trajet et profil.

On en tire `site/data/trains.json` (direct + 1 correspondance a Paris pour les places 0 EUR) et, d'un jour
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
    nancy: list[dict]   # tous les trajets tgvmax au depart de Nancy (OUI et NON)
    hub: list[dict]     # trajets tgvmax au depart de Paris avec une place 0 EUR (pour les correspondances)
    fares_tgv: list[dict]
    fares_ic: list[dict]
    modified: str
    stations: list[dict] = None  # gares-de-voyageurs : nom + position_geographique


def fetch_sources() -> Sources:
    return Sources(
        nancy=export("tgvmax", f'origine="{ORIGIN}"'),
        hub=export("tgvmax", f'origine="{HUB}" and od_happy_card="OUI"'),
        fares_tgv=export("tarifs-tgv-inoui-ouigo", f'gare_origine="{ORIGIN}" and classe="2"'),
        fares_ic=export("tarifs-intercites", f'origine="{ORIGIN}" and classe="2"'),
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


def connections(nancy: Iterable[dict], hub: Iterable[dict], direct_dests: set[str]) -> list[dict]:
    """Places 0 EUR Nancy -> Paris + Paris -> X le meme jour (X non desservie en direct), meilleure arrivee par (jour, X)."""
    to_paris = [r for r in nancy if r.get("destination") == HUB and r.get("od_happy_card") == "OUI"]
    by_date: dict[str, list[dict]] = {}
    for r in hub:
        if r.get("od_happy_card") == "OUI" and r.get("destination") not in direct_dests | {ORIGIN}:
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


def build(src: Sources, now: datetime | None = None) -> dict:
    """Contenu de site/data/trains.json."""
    now = now or datetime.now(timezone.utc)
    today = now.date().isoformat()
    direct = sorted((_trip(r) for r in src.nancy if r["date"][:10] >= today), key=lambda t: (t["date"], t["dep"], t["to"]))
    direct_dests = {t["to"] for t in direct}
    via = [t for t in connections(src.nancy, src.hub, direct_dests) if t["date"] >= today]
    fares = {norm(k): v for k, v in fares_by_dest(src.fares_tgv, src.fares_ic).items()}
    geo = station_coords(src.stations)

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
        "source_updated": src.modified,
        "origin": {"name": pretty(ORIGIN), "coords": COORDS[ORIGIN]},
        "destinations": dests,
        "trips": direct + via,
    }


# --------------------------------------------------------------------------- nouvelles places 0 EUR
def seat_key(t: dict) -> str:
    return f'{t["date"]}|{t["train"]}|{t["to"]}'


def new_max_seats(previous: set[str] | None, data: dict) -> list[dict]:
    """Places 0 EUR apparues depuis le dernier passage. Premier passage (previous=None) : rien (pas d'avalanche)."""
    if previous is None:
        return []
    return [t for t in data["trips"] if t["max"] and seat_key(t) not in previous]


def wants_train(sub: dict, trip: dict) -> bool:
    p = (sub.get("prefs") or {}).get("trains") or {}
    if not p.get("max"):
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
    title = f"🚄 0 € Nancy → {pretty(first['to'])} · {day_label(first['date'])} {first['dep']}"
    body = "Place MAX JEUNE libérée" if len(trips) == 1 else f"{len(trips)} nouvelles places 0 € : {', '.join(names[:5])}{'…' if len(names) > 5 else ''}"
    return {"title": title, "body": body, "url": f"{site_url}/?mode=train", "tag": "traindeals-max"}


def notify_new_seats(notifier, new: list[dict], site_url: str) -> int:
    """Envoie a chaque telephone qui a active les trains 0 EUR ses places nouvelles. Renvoie le nb d'appareils notifies."""
    def payload(sub):
        mine = [t for t in new if wants_train(sub, t)]
        return seats_notification(mine, site_url) if mine else None

    return notifier.send_each(payload)


# --------------------------------------------------------------------------- etat
def run(state_dir: Path, out_path: Path, site_url: str, notifier=None,
        fetch: Callable[[], Sources] = fetch_sources, force: bool = False) -> dict:
    """Met a jour trains.json (seulement si l'open data a change) et notifie les nouvelles places 0 EUR."""
    state_dir.mkdir(parents=True, exist_ok=True)
    cache, seen_path = state_dir / "trains.json", state_dir / "trains_seen.json"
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
            data, changed = build(fetch()), True
        except (requests.RequestException, KeyError, ValueError) as exc:
            if not previous:
                raise
            log.warning("trains : on garde les donnees precedentes (%s)", exc)
            data, changed = previous, False
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    sent = 0
    if changed:
        seen = set(json.loads(seen_path.read_text(encoding="utf-8"))) if seen_path.exists() else None
        new = new_max_seats(seen, data)
        if new and notifier is not None:
            sent = notify_new_seats(notifier, new, site_url)
        seen_path.write_text(json.dumps(sorted(seat_key(t) for t in data["trips"] if t["max"])), encoding="utf-8")
        cache.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        log.info("trains : %d trajets, %d places 0 EUR (%d nouvelles), %d appareil(s) notifie(s)",
                 len(data["trips"]), sum(t["max"] for t in data["trips"]), len(new), sent)
    else:
        log.info("trains : open data inchange (%s)", data.get("source_updated"))
    return {"changed": changed, "sent": sent, "trips": len(data["trips"])}

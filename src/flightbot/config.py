"""Chargement et validation de config.yaml."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import yaml

from .periods import Period, custom_period, valid_day

CHANNELS = ("discord_channels", "discord_webhook", "discord_dm", "email", "webpush")
KINDS = ("short", "long")
DISCORD_SLOTS = ("good", "great", "error", "status")  # un salon par niveau d'alerte + un salon d'infos du bot


class ConfigError(Exception):
    pass


@dataclass
class Destination:
    code: str
    name: str
    kind: str = "short"  # short = court/moyen-courrier, long = long-courrier
    ref_price: int = 200  # prix aller-retour "normal" estime (EUR), remplace par l'historique observe
    country: str = ""  # code pays ISO2 (drapeau dans les alertes)


@dataclass
class Thresholds:
    good_pct: float = 25.0  # 🟢 bonne affaire     (de good_pct a great_pct)
    great_pct: float = 42.0  # 🔥 gros deal          (de great_pct a error_pct)
    error_pct: float = 60.0  # 🚨 jackpot / erreur de tarif probable (error_pct et plus)
    min_saving_short: int = 40  # economie minimale (EUR) pour alerter, courts trajets
    min_saving_long: int = 120  # idem long-courrier
    # Tant que le prix "habituel" n'est qu'une estimation de config.yaml (pas d'historique observe),
    # on exige au moins cet ecart pour alerter : evite les fausses alertes des premiers jours.
    estimation_min_pct: float = 40.0


@dataclass
class Filters:
    max_stops: int | None = 2  # escales max par sens
    max_flight_hours: float | None = None  # duree de vol cumulee max par sens


@dataclass
class History:
    min_samples: int = 8  # observations d'une route avant d'utiliser sa mediane
    dest_min_samples: int = 15  # idem pour la mediane de la destination (toutes origines)
    window_days: int = 60


@dataclass
class Scan:
    per_run_limit: int = 60  # requetes Google par execution
    delay_min: float = 2.0  # pause aleatoire entre requetes (s)
    delay_max: float = 5.0
    max_consecutive_failures: int = 6  # puis on arrete le run (blocage probable)
    followups_per_hit: int = 6  # dates voisines a re-scanner quand un bon prix apparait
    max_followups: int = 24
    followup_pct: float = 30.0  # ecart minimal vs reference qui declenche les voisins
    revisit_long_hours: float = 12.0  # une route long-courrier est revisitee au bout de ~N h
    revisit_short_hours: float = 24.0


@dataclass
class Alerts:
    realert_after_hours: float = 24.0
    rebound_drop_pct: float = 10.0  # re-alerte avant le delai si le prix baisse encore de X %
    max_per_run: int = 8  # nombre max de routes par execution
    max_dates: int = 5  # dates proposees par alerte (la meilleure + alternatives)
    alt_max_over_best_pct: float = 25.0  # une date alternative doit coûter au plus +X % de la meilleure


@dataclass
class Discord:
    """Salons du serveur Discord (remplis par `python -m flightbot setup-discord`)."""

    category: str = "✈️ FLYDEALS"
    channels: dict[str, str] = field(default_factory=lambda: {slot: "" for slot in DISCORD_SLOTS})  # slot -> ID


@dataclass
class Webpush:
    """Notifications du site (PWA). Les cles et abonnements sont des secrets (.env / GitHub)."""

    site_url: str = "https://flydeals.pages.dev"
    min_tier: str = "good"  # good | great | error : niveau minimum notifie
    max_per_run: int = 4  # au-dela, une seule notification resume
    registry: bool = True  # lit les telephones enregistres par l'appli ({site_url}/api/subscriptions)


@dataclass
class Periods:
    """Periodes de vacances cherchees en plus de la veille au hasard (voir periods.py)."""

    share: float = 0.35  # part des requetes de chaque passage tiree dans une periode active
    max_lead_days: int = 330  # Google Flights vend ~11 mois a l'avance
    list: list[Period] = field(default_factory=list)
    custom: list[Period] = field(default_factory=lambda: [])  # dates perso (AAAA-MM-JJ)


@dataclass
class Config:
    origins: dict[str, str]
    destinations: list[Destination]
    origin_kinds: dict[str, tuple[str, ...]] = field(default_factory=dict)  # kinds explores par origine
    origin_country: dict[str, str] = field(default_factory=dict)
    origin_note: dict[str, str] = field(default_factory=dict)  # ex: "~3 h 30 depuis Nancy" (affichage seulement)
    horizon_days: int = 150
    min_lead_days: int = 7
    stays: dict[str, list[int]] = field(default_factory=lambda: {"short": [3, 5], "long": [7, 14]})
    thresholds: Thresholds = field(default_factory=Thresholds)
    filters: Filters = field(default_factory=Filters)
    history: History = field(default_factory=History)
    scan: Scan = field(default_factory=Scan)
    alerts: Alerts = field(default_factory=Alerts)
    discord: Discord = field(default_factory=Discord)
    webpush: Webpush = field(default_factory=Webpush)
    periods: Periods = field(default_factory=Periods)
    channels: list[str] = field(default_factory=lambda: ["discord_webhook"])

    def dest_name(self, code: str) -> str:
        for d in self.destinations:
            if d.code == code:
                return d.name
        return code

    def dest_country(self, code: str) -> str:
        for d in self.destinations:
            if d.code == code:
                return d.country
        return ""

    def origin_name(self, code: str) -> str:
        return self.origins.get(code, code)

    def routes(self) -> list[tuple[str, Destination]]:
        """Toutes les routes (origine, destination) a explorer, en respectant `kinds` de chaque origine."""
        out = []
        for origin in self.origins:
            kinds = self.origin_kinds.get(origin, KINDS)
            for dest in self.destinations:
                if dest.code != origin and dest.kind in kinds:
                    out.append((origin, dest))
        return out


def _build(cls, data: Any, where: str):
    if data is None:
        return cls()
    if not isinstance(data, dict):
        raise ConfigError(f"'{where}' doit etre un bloc cle: valeur")
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ConfigError(f"Cle(s) inconnue(s) dans '{where}': {', '.join(sorted(unknown))}")
    return cls(**data)


def _parse_origins(raw) -> tuple[dict[str, str], dict[str, tuple[str, ...]], dict[str, str], dict[str, str]]:
    """`origins` : liste de codes, ou code: nom, ou code: {name, kinds, country, note}."""
    names: dict[str, str] = {}
    kinds: dict[str, tuple[str, ...]] = {}
    countries: dict[str, str] = {}
    notes: dict[str, str] = {}
    if isinstance(raw, list):
        raw = {str(c): str(c) for c in raw}
    if not isinstance(raw, dict) or not raw:
        raise ConfigError("'origins' est obligatoire (liste de codes IATA, code: nom, ou code: {name, kinds})")
    for code, val in raw.items():
        code = str(code).upper()
        if isinstance(val, dict):
            unknown = set(val) - {"name", "kinds", "country", "note"}
            if unknown:
                raise ConfigError(f"origins.{code}: cle(s) inconnue(s) {sorted(unknown)}")
            names[code] = str(val.get("name", code))
            countries[code] = str(val.get("country", ""))
            notes[code] = str(val.get("note", ""))
            if "kinds" in val:
                k = tuple(val["kinds"])
                if not k or any(x not in KINDS for x in k):
                    raise ConfigError(f"origins.{code}.kinds doit etre une liste de 'short' et/ou 'long'")
                kinds[code] = k
        else:
            names[code] = str(val)
    return names, kinds, countries, notes


PERIOD_KEYS = {"id", "name", "emoji", "from", "to", "stays"}


def _parse_periods(raw) -> Periods:
    if raw is None:
        return Periods()
    if not isinstance(raw, dict):
        raise ConfigError("'periods' doit etre un bloc cle: valeur")
    unknown = set(raw) - {"share", "max_lead_days", "list", "custom"}
    if unknown:
        raise ConfigError(f"Cle(s) inconnue(s) dans 'periods': {', '.join(sorted(unknown))}")
    try:
        out = Periods(share=float(raw.get("share", 0.35)), max_lead_days=int(raw.get("max_lead_days", 330)))
    except (TypeError, ValueError):
        raise ConfigError("periods.share (nombre entre 0 et 1) et periods.max_lead_days (jours) doivent etre des nombres")
    if not 0 <= out.share <= 1:
        raise ConfigError("periods.share doit etre entre 0 et 1")
    ids: set[str] = set()
    for i, item in enumerate(raw.get("list") or []):
        where = f"periods.list[{i}]"
        if not isinstance(item, dict) or not {"id", "from", "to"} <= set(item):
            raise ConfigError(f"{where} doit avoir au moins id, from et to")
        unknown = set(item) - PERIOD_KEYS
        if unknown:
            raise ConfigError(f"{where}: cle(s) inconnue(s) {sorted(unknown)}")
        start, end = str(item["from"]), str(item["to"])
        if not (valid_day(start) and valid_day(end)) or len(start) != len(end):
            raise ConfigError(f"{where}: from/to au format MM-JJ (chaque annee) ou AAAA-MM-JJ")
        try:
            stays = tuple(int(x) for x in item.get("stays") or [4, 7])
        except (TypeError, ValueError):
            raise ConfigError(f"{where}.stays doit etre une liste de durees en jours, ex. [5, 7, 10]")
        if not stays or min(stays) < 1:
            raise ConfigError(f"{where}.stays doit contenir des durees >= 1 jour")
        pid = str(item["id"])
        if pid in ids:
            raise ConfigError(f"{where}: id '{pid}' en double")
        ids.add(pid)
        out.list.append(Period(id=pid, name=str(item.get("name", pid)), emoji=str(item.get("emoji", "🗓️")),
                               start=start, end=end, stays=stays))
    for i, item in enumerate(raw.get("custom") or []):
        if not isinstance(item, dict):
            raise ConfigError(f"periods.custom[{i}] doit avoir from et to (AAAA-MM-JJ)")
        p = custom_period(item.get("from"), item.get("to"), i + 1, str(item.get("name") or ""))
        if p is None:
            raise ConfigError(f"periods.custom[{i}]: from/to au format AAAA-MM-JJ, to apres from")
        out.custom.append(p)
    return out


def parse_config(raw: dict[str, Any]) -> Config:
    if not isinstance(raw, dict):
        raise ConfigError("config.yaml vide ou invalide")

    names, kinds, countries, notes = _parse_origins(raw.get("origins"))

    dests: list[Destination] = []
    for i, d in enumerate(raw.get("destinations") or []):
        if not isinstance(d, dict) or "code" not in d:
            raise ConfigError(f"destinations[{i}] doit avoir au moins 'code'")
        dest = _build(Destination, {"name": d["code"], **d}, f"destinations[{i}]")
        dest.code = dest.code.upper()
        if dest.kind not in KINDS:
            raise ConfigError(f"destinations[{i}].kind doit valoir 'short' ou 'long'")
        dests.append(dest)
    if not dests:
        raise ConfigError("'destinations' est vide")

    channels = raw.get("channels", ["discord_webhook"])
    bad = [c for c in channels if c not in CHANNELS]
    if bad:
        raise ConfigError(f"Canal inconnu: {bad}. Valeurs possibles: {', '.join(CHANNELS)}")

    discord = _build(Discord, raw.get("discord"), "discord")
    unknown_slots = set(discord.channels) - set(DISCORD_SLOTS)
    if unknown_slots:
        raise ConfigError(f"discord.channels: salon(s) inconnu(s) {sorted(unknown_slots)} (attendu: {', '.join(DISCORD_SLOTS)})")
    discord.channels = {slot: str(discord.channels.get(slot) or "") for slot in DISCORD_SLOTS}
    webpush = _build(Webpush, raw.get("webpush"), "webpush")
    if webpush.min_tier not in ("good", "great", "error"):
        raise ConfigError("webpush.min_tier doit valoir good, great ou error")
    webpush.site_url = webpush.site_url.rstrip("/")

    simple = {k: raw[k] for k in ("horizon_days", "min_lead_days") if k in raw}
    stays = raw.get("stays")
    cfg = Config(
        origins=names,
        origin_kinds=kinds,
        origin_country=countries,
        origin_note=notes,
        destinations=dests,
        channels=list(channels),
        thresholds=_build(Thresholds, raw.get("thresholds"), "thresholds"),
        filters=_build(Filters, raw.get("filters"), "filters"),
        history=_build(History, raw.get("history"), "history"),
        scan=_build(Scan, raw.get("scan"), "scan"),
        alerts=_build(Alerts, raw.get("alerts"), "alerts"),
        discord=discord,
        webpush=webpush,
        periods=_parse_periods(raw.get("periods")),
        **simple,
    )
    if stays:
        cfg.stays = {k: [int(x) for x in v] for k, v in stays.items()}
    for kind in KINDS:
        if not cfg.stays.get(kind):
            raise ConfigError(f"'stays.{kind}' doit contenir au moins une duree de sejour")
    if cfg.horizon_days <= cfg.min_lead_days:
        raise ConfigError("'horizon_days' doit etre superieur a 'min_lead_days'")
    if not cfg.routes():
        raise ConfigError("Aucune route a explorer (verifie 'kinds' des origines et 'kind' des destinations)")
    return cfg


def load_config(path: str | Path) -> Config:
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"Fichier de config introuvable: {p}")
    with p.open(encoding="utf-8") as fh:
        return parse_config(yaml.safe_load(fh))

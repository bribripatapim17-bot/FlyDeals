"""Recherche de vols sur Google Flights.

On n'utilise `fast-flights` que pour construire la requete (create_query). Son parseur
ignore la section "meilleurs vols" (payload[2]) qui contient justement les vols directs
les moins chers, donc on parse nous-memes les deux sections.
"""

from __future__ import annotations

import html as htmllib
import json
import logging
import random
import re
import time
from dataclasses import dataclass
from datetime import date

from fast_flights import FlightQuery, Query, create_query
from primp import Client
from selectolax.lexbor import LexborHTMLParser

log = logging.getLogger(__name__)

FLIGHTS_URL = "https://www.google.com/travel/flights"
MIN_VALID_PRICE = 10  # en dessous: tres probablement une erreur de parsing, pas un tarif


class SearchError(Exception):
    """Echec ponctuel (reseau, page inattendue)."""


class BlockedError(SearchError):
    """Google bloque les requetes (captcha / consentement impossible)."""


@dataclass(frozen=True)
class Leg:
    from_code: str
    to_code: str
    duration_min: int


@dataclass(frozen=True)
class Offer:
    price: int  # prix aller-retour total (EUR) pour cet itineraire aller
    airlines: tuple[str, ...]
    legs: tuple[Leg, ...]  # segments du trajet ALLER

    @property
    def stops(self) -> int:
        return max(len(self.legs) - 1, 0)

    @property
    def flight_minutes(self) -> int:
        return sum(leg.duration_min for leg in self.legs)

    @property
    def route(self) -> str:
        if not self.legs:
            return ""
        return " > ".join([self.legs[0].from_code] + [leg.to_code for leg in self.legs])


def build_query(origin: str, dest: str, depart: date, ret: date) -> Query:
    return create_query(
        flights=[
            FlightQuery(date=depart, from_airport=origin, to_airport=dest),
            FlightQuery(date=ret, from_airport=dest, to_airport=origin),
        ],
        trip="round-trip",
        seat="economy",
        currency="EUR",
        language="fr",
    )


def _extract_payload(page: str):
    """Renvoie le JSON de donnees de la page, [] si Google dit "aucun vol", None si page inattendue."""
    script = LexborHTMLParser(page).css_first(r"script.ds\:1")
    if script is None:
        return None
    text = script.text()
    if "data:" not in text:
        return None
    data = text.split("data:", 1)[1].rsplit(",", 1)[0]
    if data.rstrip().endswith("errorHasStatus: true"):
        return []
    return json.loads(data)


def _parse_entry(entry) -> Offer | None:
    flight = entry[0]
    price = int(entry[1][0][1])
    if price < MIN_VALID_PRICE:
        return None
    legs = tuple(Leg(from_code=s[3], to_code=s[6], duration_min=int(s[11] or 0)) for s in flight[2])
    if not legs:
        return None
    return Offer(price=price, airlines=tuple(flight[1] or ()), legs=legs)


def parse_offers(page: str) -> list[Offer]:
    """Extrait toutes les offres (meilleurs vols + autres vols). Leve SearchError si page inattendue."""
    try:
        payload = _extract_payload(page)
    except (ValueError, IndexError) as exc:
        raise SearchError(f"payload illisible: {exc}") from exc
    if payload is None:
        raise SearchError("bloc de donnees Google Flights introuvable (page inattendue)")
    if not payload:
        return []

    offers: list[Offer] = []
    for idx in (2, 3):  # 2 = meilleurs vols, 3 = autres vols
        try:
            section = payload[idx]
            entries = section[0] if section else None
        except (IndexError, TypeError):
            continue
        for entry in entries or []:
            try:
                offer = _parse_entry(entry)
            except (IndexError, TypeError, ValueError, KeyError):
                log.debug("entree ignoree (format inattendu)", exc_info=True)
                continue
            if offer:
                offers.append(offer)
    return offers


_FORM_RE = re.compile(r"<form\b[^>]*?\saction=\"([^\"]*)\"[^>]*>(.*?)</form>", re.S)
_INPUT_RE = re.compile(r"<input\b[^>]*>")


def _reject_form(page: str) -> tuple[str, dict[str, str]] | None:
    """Trouve le formulaire "Tout refuser" de la page de consentement Google (set_eom=true)."""
    for m in _FORM_RE.finditer(page):
        action, body = htmllib.unescape(m.group(1)), m.group(2)
        fields: dict[str, str] = {}
        for tag in _INPUT_RE.findall(body):
            name = re.search(r'name="([^"]*)"', tag)
            value = re.search(r'value="([^"]*)"', tag)
            if name:
                fields[name.group(1)] = htmllib.unescape(value.group(1)) if value else ""
        if fields.get("set_eom") == "true" and "set_sc" not in fields:
            return action, fields
    return None


class GoogleFlightsClient:
    def __init__(self, proxy: str | None = None, timeout: float = 30.0, retries: int = 2):
        self._proxy = proxy or None
        self._timeout = timeout
        self._retries = retries
        self._client: Client | None = None

    def _http(self) -> Client:
        if self._client is None:
            self._client = Client(
                impersonate="chrome_145",
                impersonate_os="macos",
                referer=True,
                cookie_store=True,
                proxy=self._proxy,
                timeout=self._timeout,
            )
        return self._client

    def _fetch_html(self, query: Query) -> str:
        client = self._http()
        res = client.get(FLIGHTS_URL, params=query.params())
        url = str(res.url)

        if "consent.google.com" in url:
            # Mur de consentement cookies (UE). On choisit "Tout refuser" : le plus protecteur.
            form = _reject_form(res.text)
            if form is None:
                raise BlockedError("page de consentement Google sans bouton 'Tout refuser'")
            action, fields = form
            res = client.post(action, data=fields)
            url = str(res.url)
            if "consent.google.com" in url:
                raise BlockedError("consentement Google non valide apres 'Tout refuser'")

        if "/sorry/" in url or res.status_code == 429:
            raise BlockedError(f"Google bloque les requetes (HTTP {res.status_code}, {url[:80]})")
        if res.status_code >= 400:
            raise SearchError(f"HTTP {res.status_code}")
        return res.text

    def search(self, origin: str, dest: str, depart: date, ret: date) -> list[Offer]:
        query = build_query(origin, dest, depart, ret)
        last: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                return parse_offers(self._fetch_html(query))
            except BlockedError:
                raise
            except Exception as exc:  # reseau, parsing: on retente avec backoff
                last = exc
                if attempt < self._retries:
                    wait = (4 * (attempt + 1)) + random.uniform(0, 2)
                    log.debug("echec %s->%s (%s), nouvel essai dans %.0fs", origin, dest, exc, wait)
                    time.sleep(wait)
        raise SearchError(f"{origin}->{dest} {depart}: {last}") from last

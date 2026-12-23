"""Liens de reservation / comparaison."""

from __future__ import annotations

import os
from datetime import date
from urllib.parse import quote

from .search import build_query


def skyscanner_url(origin: str, dest: str, depart: date, ret: date) -> str:
    """Lien Skyscanner pre-rempli (aller-retour, 1 adulte, eco). Dates au format YYMMDD."""
    return (
        f"https://www.skyscanner.fr/transport/vols/{origin.lower()}/{dest.lower()}/"
        f"{depart:%y%m%d}/{ret:%y%m%d}/"
        "?adultsv2=1&cabinclass=economy&rtn=1&preferdirects=false"
    )


def google_flights_url(origin: str, dest: str, depart: date, ret: date) -> str:
    return build_query(origin, dest, depart, ret).url()


def aviasales_url(origin: str, dest: str, depart: date, ret: date, marker: str) -> str:
    """Lien Aviasales (programme d'affiliation Travelpayouts) : ~1,1 a 1,3 % du prix du billet reverses."""
    path = f"{origin.upper()}{depart:%d%m}{dest.upper()}{ret:%d%m}1"
    return f"https://www.aviasales.com/search/{path}?marker={quote(marker)}&currency=eur&locale=fr"


def affiliate_marker() -> str:
    """Identifiant partenaire Travelpayouts (variable TRAVELPAYOUTS_MARKER). Vide = pas d'affiliation."""
    return (os.environ.get("TRAVELPAYOUTS_MARKER") or "").strip()


def book_url(origin: str, dest: str, depart: date, ret: date) -> str:
    """Lien « Reserver » : Aviasales affilie si un marker est configure, sinon Skyscanner."""
    marker = affiliate_marker()
    if marker:
        return aviasales_url(origin, dest, depart, ret, marker)
    return skyscanner_url(origin, dest, depart, ret)

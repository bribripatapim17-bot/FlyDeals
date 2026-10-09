"""Liens de reservation / comparaison."""

from __future__ import annotations

from datetime import date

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

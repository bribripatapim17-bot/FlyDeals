"""Notifications du site (PWA) envoyees sans serveur.

- Une paire de cles VAPID : la privee est un secret (VAPID_PRIVATE_KEY), la publique est donnee au site.
- Les abonnements (un par telephone) sont copies depuis le site vers le secret WEBPUSH_SUBSCRIPTIONS
  (un objet JSON, ou une liste d'objets pour plusieurs appareils).
"""

from __future__ import annotations

import base64
import json
import logging
from typing import Callable

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import Vapid

from .analyze import TIER_ERROR, TIER_RANK, Deal
from .config import Config, Webpush
from .notify import TIER_STYLE, NotifyError

log = logging.getLogger(__name__)
TTL_SECONDS = 12 * 3600  # une notif reste en attente 12 h si le telephone est hors ligne


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def generate_vapid() -> tuple[str, str]:
    """(cle privee brute en base64url, cle publique 'applicationServerKey' en base64url)."""
    key = ec.generate_private_key(ec.SECP256R1())
    private_raw = key.private_numbers().private_value.to_bytes(32, "big")
    return _b64url(private_raw), public_key_of(key)


def public_key_of(key) -> str:
    point = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return _b64url(point)


def clean_key(raw: str) -> str:
    """Tolere les erreurs de copie courantes : ligne entiere `VAPID_PRIVATE_KEY=...`, guillemets, espaces."""
    key = (raw or "").strip()
    if key.upper().startswith("VAPID_PRIVATE_KEY="):
        key = key.split("=", 1)[1]
    return key.strip().strip("'\"").strip()


def public_key_from_private(private_b64: str) -> str:
    """Leve ValueError si la cle n'est pas lisible."""
    try:
        return public_key_of(Vapid.from_string(clean_key(private_b64)).private_key)
    except Exception as exc:
        raise ValueError(
            "VAPID_PRIVATE_KEY illisible : recolle seulement la valeur apres `VAPID_PRIVATE_KEY=` (43 caracteres)"
        ) from exc


def parse_subscriptions(raw: str) -> list[dict]:
    """Accepte un abonnement JSON ou une liste ; ignore ce qui n'a pas endpoint + cles."""
    raw = (raw or "").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise NotifyError(f"WEBPUSH_SUBSCRIPTIONS n'est pas du JSON valide ({exc})") from exc
    items = data if isinstance(data, list) else [data]
    subs = []
    for item in items:
        keys = item.get("keys", {}) if isinstance(item, dict) else {}
        if isinstance(item, dict) and item.get("endpoint", "").startswith("https://") and keys.get("p256dh") and keys.get("auth"):
            subs.append({"endpoint": item["endpoint"], "keys": {"p256dh": keys["p256dh"], "auth": keys["auth"]}})
    return subs


def deal_notification(deal: Deal, cfg: Config) -> dict:
    emoji, label, _ = TIER_STYLE[deal.tier]
    t = deal.task
    dates = 1 + len(deal.alternatives)
    prefix = "🧪 EXEMPLE FICTIF · " if deal.sample else ""
    return {
        "title": f"{prefix}{emoji} {cfg.origin_name(t.origin)} → {cfg.dest_name(t.dest)} dès {deal.price} €",
        "body": f"−{deal.pct_off:.0f} % (habituel {deal.ref} €) · {dates} date{'s' if dates > 1 else ''} · {label}",
        "url": f"{cfg.webpush.site_url}/#{t.origin}-{t.dest}",
        "tag": f"{t.origin}-{t.dest}",
        "tier": deal.tier,
    }


class WebPushNotifier:
    name = "webpush"

    def __init__(self, private_key: str, subscriptions: list[dict], settings: Webpush, sender: Callable | None = None):
        if sender is None:
            from pywebpush import webpush as sender  # import tardif : dependance lourde
        self._key = clean_key(private_key)
        self._subs = subscriptions
        self._settings = settings
        self._send_raw = sender

    def _push(self, payload: dict, urgent: bool = False) -> None:
        """Envoie a chaque appareil ; echoue seulement si AUCUN n'a recu la notification."""
        delivered, problems = 0, []
        for sub in self._subs:
            try:
                self._send_raw(
                    subscription_info=sub,
                    data=json.dumps(payload, ensure_ascii=False),
                    vapid_private_key=self._key,
                    vapid_claims={"sub": self._settings.site_url},
                    ttl=TTL_SECONDS,
                    headers={"Urgency": "high" if urgent else "normal"},
                    timeout=15,
                )
                delivered += 1
            except Exception as exc:  # pywebpush.WebPushException ou reseau
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status in (404, 410):
                    problems.append("abonnement expiré (réactive les notifs dans le site et recopie le code)")
                else:
                    problems.append(f"échec {status or type(exc).__name__}")
        if problems and not delivered:
            raise NotifyError("Web push : " + "; ".join(problems))
        if problems:
            log.warning("web push partiel (%d/%d appareils) : %s", delivered, len(self._subs), "; ".join(problems))

    def send_deals(self, deals: list[Deal], cfg: Config) -> None:
        floor = TIER_RANK[self._settings.min_tier]
        chosen = sorted(
            (d for d in deals if TIER_RANK[d.tier] >= floor), key=lambda d: (-TIER_RANK[d.tier], -d.pct_off)
        )
        if not chosen:
            return
        if len(chosen) > self._settings.max_per_run:
            best = chosen[0]
            first = deal_notification(best, cfg)
            summary = {
                **first,
                "title": f"✈️ {len(chosen)} bons plans — {first['title']}",
                "url": f"{cfg.webpush.site_url}/",
                "tag": "flydeals-resume",
            }
            self._push(summary, urgent=any(d.tier == TIER_ERROR for d in chosen))
            return
        for d in chosen:
            self._push(deal_notification(d, cfg), urgent=d.tier == TIER_ERROR)

    def send_text(self, text: str) -> None:
        self._push({"title": "✈️ FlyDeals", "body": text[:180], "url": f"{self._settings.site_url}/", "tag": "flydeals-info"})

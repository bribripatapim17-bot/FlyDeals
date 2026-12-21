"""Notifications du site (PWA).

- Une paire de cles VAPID : la privee est un secret (VAPID_PRIVATE_KEY), la publique est donnee au site.
- Les abonnements (un par telephone) viennent du registre du site : l'appli s'y enregistre toute seule
  (Cloudflare KV via /api/subscribe) et le bot le lit avec une cle derivee de la cle VAPID. En secours,
  le secret WEBPUSH_SUBSCRIPTIONS (un objet JSON ou une liste) est toujours lu.
  Chaque abonnement peut porter ses preferences : {"prefs": {"tiers": [...], "dests": [...], "origins": [...]}}.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
from typing import Callable

import requests

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import Vapid

from .analyze import TIER_ERROR, TIER_RANK, Deal
from .config import Config, Webpush
from .notify import TIER_STYLE, NotifyError

log = logging.getLogger(__name__)
TTL_SECONDS = 12 * 3600  # une notif reste en attente 12 h si le telephone est hors ligne
TIER_KEYS = ("good", "great", "error")
_IATA = re.compile(r"^[A-Z0-9]{3}$")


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


def _codes(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return sorted({str(v).strip().upper() for v in value if _IATA.match(str(v).strip().upper())})


def _stations(value) -> list[str]:
    """Noms de gares de l'open data SNCF (ex. « MARSEILLE ST CHARLES »)."""
    if not isinstance(value, list):
        return []
    return sorted({str(v).strip()[:60] for v in value if str(v).strip()})[:200]


def _prefs(raw) -> dict:
    """Preferences d'un appareil. `tiers` = None : pas choisi -> regle par defaut de config.yaml."""
    raw = raw if isinstance(raw, dict) else {}
    tiers = raw.get("tiers")
    tiers = [t for t in TIER_KEYS if t in tiers] if isinstance(tiers, list) else None
    trains = raw.get("trains") if isinstance(raw.get("trains"), dict) else {}
    return {
        "tiers": tiers, "dests": _codes(raw.get("dests")), "origins": _codes(raw.get("origins")),
        "trains": {"max": trains.get("max") is True, "dests": _stations(trains.get("dests")),
                   "from": (_stations([trains.get("from")]) or [""])[0] if isinstance(trains.get("from"), str) else ""},
    }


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
            subs.append({
                "endpoint": item["endpoint"],
                "keys": {"p256dh": keys["p256dh"], "auth": keys["auth"]},
                "prefs": _prefs(item.get("prefs")),
            })
    return subs


def device_id(sub: dict) -> str:
    """Empreinte courte et stable d'un appareil (fin de son adresse push), pour les journaux."""
    return "…" + sub["endpoint"].rstrip("/")[-6:]


def registry_key(private_key: str) -> str:
    """Cle d'acces du bot au registre : derivee de la cle VAPID (aucun secret de plus a copier)."""
    return hmac.new(clean_key(private_key).encode(), b"flydeals-subs", hashlib.sha256).hexdigest()


def fetch_registry(site_url: str, private_key: str, timeout: int = 15) -> list[dict]:
    """Telephones enregistres par l'appli. Leve NotifyError si le registre est injoignable ou refuse."""
    try:
        res = requests.get(
            f"{site_url}/api/subscriptions",
            headers={"Authorization": f"Bearer {registry_key(private_key)}"},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise NotifyError(f"registre injoignable ({type(exc).__name__})") from exc
    try:
        data = res.json()
    except ValueError:
        data = None
    if not isinstance(data, dict):  # ex. page HTML : le site publie n'a pas encore le registre
        raise NotifyError(f"registre absent du site (HTTP {res.status_code}, réponse non JSON)")
    if res.status_code != 200:
        reason = data.get("error")
        raise NotifyError(f"registre : HTTP {res.status_code}" + (f" ({reason})" if reason else ""))
    items = data.get("subscriptions")
    return parse_subscriptions(json.dumps(items if isinstance(items, list) else []))


def remove_from_registry(site_url: str, private_key: str, endpoint: str) -> None:
    """Retire un abonnement expire du registre (sans echec si le registre ne repond pas)."""
    try:
        requests.delete(
            f"{site_url}/api/subscriptions",
            params={"id": hashlib.sha256(endpoint.encode()).hexdigest()},
            headers={"Authorization": f"Bearer {registry_key(private_key)}"},
            timeout=15,
        )
    except requests.RequestException:
        pass


def merge_subscriptions(*groups: list[dict]) -> list[dict]:
    """Un abonnement par adresse push ; le dernier groupe l'emporte (le registre est le plus a jour)."""
    merged: dict[str, dict] = {}
    for group in groups:
        for sub in group:
            merged[sub["endpoint"]] = sub
    return list(merged.values())


def wants(sub: dict, deal: Deal, settings: Webpush) -> bool:
    """Cet appareil veut-il etre notifie de ce deal ?"""
    p = sub.get("prefs") or {}
    tiers = p.get("tiers")
    if tiers is None:
        if TIER_RANK[deal.tier] < TIER_RANK[settings.min_tier]:
            return False
    elif deal.tier not in tiers:
        return False
    if p.get("dests") and deal.task.dest not in p["dests"]:
        return False
    if p.get("origins") and deal.task.origin not in p["origins"]:
        return False
    return True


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

    def __init__(
        self,
        private_key: str,
        subscriptions: list[dict],
        settings: Webpush,
        sender: Callable | None = None,
        on_expired: Callable[[dict], None] | None = None,
    ):
        if sender is None:
            from pywebpush import webpush as sender  # import tardif : dependance lourde
        self._key = clean_key(private_key)
        self._subs = subscriptions
        self._settings = settings
        self._send_raw = sender
        self._on_expired = on_expired

    def _push_one(self, sub: dict, payload: dict, urgent: bool) -> str | None:
        """Envoie a un appareil. Renvoie None si OK, sinon la raison de l'echec."""
        try:
            self._send_raw(
                subscription_info={"endpoint": sub["endpoint"], "keys": sub["keys"]},
                data=json.dumps(payload, ensure_ascii=False),
                vapid_private_key=self._key,
                vapid_claims={"sub": self._settings.site_url},
                ttl=TTL_SECONDS,
                headers={"Urgency": "high" if urgent else "normal"},
                timeout=15,
            )
            return None
        except Exception as exc:  # pywebpush.WebPushException ou reseau
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):
                if self._on_expired:
                    self._on_expired(sub)
                return "abonnement expiré (réactive les notifs dans le site et recopie le code)"
            return f"échec {status or type(exc).__name__}"

    @staticmethod
    def _conclude(attempts: int, problems: list[str]) -> None:
        """Echoue seulement si AUCUNE notification tentee n'est partie."""
        if problems and len(problems) == attempts:
            raise NotifyError("Web push : " + "; ".join(sorted(set(problems))))
        if problems:
            log.warning("web push partiel (%d/%d) : %s", attempts - len(problems), attempts, "; ".join(problems))

    def send_deals(self, deals: list[Deal], cfg: Config) -> None:
        attempts, problems = 0, []
        for sub in self._subs:
            chosen = sorted(
                (d for d in deals if wants(sub, d, self._settings)), key=lambda d: (-TIER_RANK[d.tier], -d.pct_off)
            )
            if not chosen:
                log.info("web push %s : 0 notif (aucune offre ne correspond a ses choix)", device_id(sub))
                continue
            if len(chosen) > self._settings.max_per_run:
                first = deal_notification(chosen[0], cfg)
                batch = [({
                    **first,
                    "title": f"✈️ {len(chosen)} bons plans — {first['title']}",
                    "url": f"{cfg.webpush.site_url}/",
                    "tag": "flydeals-resume",
                }, any(d.tier == TIER_ERROR for d in chosen))]
            else:
                batch = [(deal_notification(d, cfg), d.tier == TIER_ERROR) for d in chosen]
            sent = 0
            for payload, urgent in batch:
                attempts += 1
                problem = self._push_one(sub, payload, urgent)
                if problem:
                    problems.append(problem)
                else:
                    sent += 1
            log.info("web push %s : %d notif envoyee(s) sur %d", device_id(sub), sent, len(batch))
        self._conclude(attempts, problems)

    def send_each(self, make_payload: Callable[[dict], dict | None]) -> int:
        """Une notif sur mesure par appareil (None = rien pour lui). Renvoie le nombre d'appareils notifies."""
        sent, attempts, problems = 0, 0, []
        for sub in self._subs:
            payload = make_payload(sub)
            if payload is None:
                continue
            attempts += 1
            problem = self._push_one(sub, payload, False)
            log.info("web push %s : %s", device_id(sub), problem or "notif envoyee")
            if problem:
                problems.append(problem)
            else:
                sent += 1
        self._conclude(attempts, problems)
        return sent

    def send_text(self, text: str, urgent: bool = False) -> None:
        payload = {"title": "✈️ FlyDeals", "body": text[:180], "url": f"{self._settings.site_url}/", "tag": "flydeals-info"}
        self._push(payload, urgent)

    def _push(self, payload: dict, urgent: bool = False) -> None:
        """Notification libre a tous les appareils (messages ponctuels)."""
        problems = []
        for sub in self._subs:
            problem = self._push_one(sub, payload, urgent)
            log.info("web push %s : %s", device_id(sub), problem or "accepte par le service push")
            if problem:
                problems.append(problem)
        self._conclude(len(self._subs), problems)

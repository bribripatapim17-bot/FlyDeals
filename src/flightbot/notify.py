"""Canaux d'alerte : webhook Discord, MP Discord (bot), email SMTP."""

from __future__ import annotations

import html
import logging
import smtplib
import time
from datetime import date, datetime, timezone
from email.message import EmailMessage
from typing import Mapping, Protocol

import requests

from .analyze import TIER_ERROR, TIER_GOOD, TIER_GREAT, TIER_RANK, Deal
from .config import Config, Webpush
from .links import book_url, google_flights_url

log = logging.getLogger(__name__)

# emoji, libelle, couleur
TIER_STYLE = {
    TIER_GOOD: ("🟢", "Bonne affaire", 0x2ECC71),
    TIER_GREAT: ("🔥", "Gros deal", 0xE67E22),
    TIER_ERROR: ("🚨", "JACKPOT · erreur de tarif probable · à ne pas rater", 0xE74C3C),
}
DISCLAIMER = "Prix Google Flights à re-vérifier avant de réserver : les erreurs de tarif disparaissent vite."
SAMPLE_WARNING = "⚠️ OFFRE FICTIVE : exemple pour tester la mise en forme, ce vol n'existe pas."
MONTHS_FR = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]

DISCORD_FIELD_MAX = 1024  # limite Discord par champ d'embed
DISCORD_MAX_EMBEDS = 10
DISCORD_MAX_CHARS = 5200  # limite Discord : 6000 caracteres de texte d'embed par message


class NotifyError(Exception):
    pass


class Notifier(Protocol):
    name: str

    def send_deals(self, deals: list[Deal], cfg: Config) -> None: ...

    def send_text(self, text: str) -> None: ...


# --- mise en forme commune -----------------------------------------------------
def fmt_duration(minutes: int) -> str:
    h, m = divmod(int(minutes), 60)
    return f"{h}h{m:02d}"


def stops_text(stops: int) -> str:
    return "direct" if stops == 0 else f"{stops} escale{'s' if stops > 1 else ''}"


def fmt_day(d: date) -> str:
    return f"{d.day} {MONTHS_FR[d.month - 1]}"


def fmt_range(depart: date, ret: date) -> str:
    return f"{fmt_day(depart)} → {fmt_day(ret)}"


def flag(iso2: str) -> str:
    """Drapeau emoji depuis un code pays ISO2 ('' si invalide)."""
    iso2 = (iso2 or "").upper()
    if len(iso2) != 2 or not iso2.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in iso2)


def discount_bar(pct: float, width: int = 10) -> str:
    filled = max(0, min(width, round(pct / 100 * width)))
    return "▰" * filled + "▱" * (width - filled)


def short_airlines(airlines: tuple[str, ...]) -> str:
    if not airlines:
        return "n/c"
    return airlines[0] if len(airlines) == 1 else f"{airlines[0]} +{len(airlines) - 1}"


def _links(origin: str, dest: str, depart: date, ret: date) -> tuple[str, str]:
    return book_url(origin, dest, depart, ret), google_flights_url(origin, dest, depart, ret)


def _dates(deal: Deal) -> list[tuple[date, date, int, tuple[str, ...], int]]:
    """Toutes les dates proposees : la meilleure d'abord, puis les alternatives (depart, retour, prix, compagnies, escales)."""
    o = deal.offer
    rows = [(deal.task.depart, deal.task.ret, deal.price, o.airlines, o.stops)]
    rows += [(a.depart, a.ret, a.price, a.airlines, a.stops) for a in deal.alternatives]
    return rows


def route_label(deal: Deal, cfg: Config, flags: bool = True) -> str:
    """"Lyon 🇫🇷 ✈️ Hong Kong 🇭🇰". `flags=False` pour l'email : Windows affiche les drapeaux en lettres ("FR")."""
    t = deal.task
    o_flag = flag(cfg.origin_country.get(t.origin, "")) if flags else ""
    d_flag = flag(cfg.dest_country(t.dest)) if flags else ""
    return f"{cfg.origin_name(t.origin)}{(' ' + o_flag) if o_flag else ''} ✈️ {cfg.dest_name(t.dest)}{(' ' + d_flag) if d_flag else ''}"


def deal_title(deal: Deal, cfg: Config) -> str:
    emoji, _, _ = TIER_STYLE[deal.tier]
    t = deal.task
    prefix = "🧪 EXEMPLE FICTIF · " if deal.sample else ""
    return f"{prefix}{emoji} {cfg.origin_name(t.origin)} → {cfg.dest_name(t.dest)} · dès {deal.price} €"


# --- Discord ---------------------------------------------------------------------
def deal_embed(deal: Deal, cfg: Config) -> dict:
    emoji, label, color = TIER_STYLE[deal.tier]
    t, o = deal.task, deal.offer
    rows = _dates(deal)
    lines = []
    medals = ["🥇", "🥈", "🥉"]
    for i, (dep, ret, price, airlines, stops) in enumerate(rows):
        sky = book_url(t.origin, t.dest, dep, ret)
        lead = medals[i] if i < len(medals) else "▫️"
        lines.append(
            f"{lead} **{fmt_range(dep, ret)}** · {(ret - dep).days} j · **{price} €** · "
            f"{short_airlines(airlines)} · {stops_text(stops)} · [Réserver]({sky})"
        )
    # Discord refuse un champ > 1024 caracteres (et donc tout le message) : on retire des dates plutot que d'echouer.
    while len(lines) > 1 and len("\n".join(lines)) > DISCORD_FIELD_MAX:
        lines.pop()
    gf_best = google_flights_url(t.origin, t.dest, rows[0][0], rows[0][1])
    warning = f"**{SAMPLE_WARNING}**\n" if deal.sample else ""
    title_prefix = "🧪 EXEMPLE FICTIF · " if deal.sample else ""
    embed = {
        "title": f"{title_prefix}{emoji} {route_label(deal, cfg)}",
        "url": _links(t.origin, t.dest, rows[0][0], rows[0][1])[0],
        "color": color,
        "description": (
            f"{warning}## {deal.price} €  ~~{deal.ref} €~~\n"
            f"`{discount_bar(deal.pct_off)}` **−{deal.pct_off:.0f} %** · économie ≈ **{deal.saving} €**\n"
            f"**{label}**"
        ),
        "fields": [
            {
                "name": "✈️ Meilleur vol",
                "value": (
                    f"{', '.join(o.airlines) or 'n/c'} · {stops_text(o.stops)} · {fmt_duration(o.flight_minutes)} de vol\n"
                    f"`{o.route}` · [Google Flights]({gf_best})"
                ),
                "inline": False,
            },
            {
                "name": f"📅 {len(lines)} date{'s' if len(lines) > 1 else ''} à regarder",
                "value": "\n".join(lines),
                "inline": False,
            },
        ],
        "footer": {"text": f"Prix habituel {deal.ref} € ({deal.ref_source}) · A/R · 1 adulte · éco · à re-vérifier avant de réserver"},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    return embed


def _embed_chars(embed: dict) -> int:
    n = len(embed.get("title", "")) + len(embed.get("description", ""))
    n += sum(len(f["name"]) + len(f["value"]) for f in embed.get("fields", []))
    n += len(embed.get("footer", {}).get("text", ""))
    return n


def _headline(deals: list[Deal], cfg: Config) -> str:
    best = max(deals, key=lambda d: (TIER_RANK[d.tier], d.pct_off))
    emoji, _, _ = TIER_STYLE[best.tier]
    t = best.task
    one = f"{emoji} **{cfg.origin_name(t.origin)} → {cfg.dest_name(t.dest)} dès {best.price} €** (−{best.pct_off:.0f} %)"
    if best.sample:
        return f"🧪 **EXEMPLE FICTIF** — {one}"
    return one if len(deals) == 1 else f"✈️ **{len(deals)} bons plans** — meilleur : {one}"


def _discord_chunks(deals: list[Deal], cfg: Config, mention: str = "") -> list[dict]:
    """Messages Discord : 10 embeds max et ~5200 caracteres de texte par message."""
    deals = sorted(deals, key=lambda d: (-TIER_RANK[d.tier], -d.pct_off))
    chunks: list[list[Deal]] = []
    current: list[Deal] = []
    chars = 0
    for d in deals:
        size = _embed_chars(deal_embed(d, cfg))
        if current and (len(current) >= DISCORD_MAX_EMBEDS or chars + size > DISCORD_MAX_CHARS):
            chunks.append(current)
            current, chars = [], 0
        current.append(d)
        chars += size
    if current:
        chunks.append(current)
    return [
        {"content": f"{mention} {_headline(part, cfg)}".strip(), "embeds": [deal_embed(d, cfg) for d in part]}
        for part in chunks
    ]


def _discord_post(url: str, payload: dict, headers: dict | None = None) -> requests.Response:
    for attempt in range(4):
        resp = requests.post(url, json=payload, headers=headers or {}, timeout=20)
        if resp.status_code == 429:
            wait = 2.0
            try:
                wait = float(resp.json().get("retry_after", wait))
            except ValueError:
                pass
            time.sleep(min(wait, 30) + 0.5)
            continue
        return resp
    raise NotifyError("Discord: trop de 429 (rate limit)")


class DiscordWebhook:
    name = "discord_webhook"

    def __init__(self, url: str, user_id: str | None = None):
        self._url = url
        self._user_id = user_id

    def _post(self, payload: dict) -> None:
        payload = {"username": "Flight Deals", **payload}
        if self._user_id:
            payload["allowed_mentions"] = {"users": [self._user_id]}
        resp = _discord_post(self._url, payload)
        if resp.status_code >= 300:
            raise NotifyError(f"Webhook Discord HTTP {resp.status_code}: {resp.text[:200]}")

    def send_deals(self, deals: list[Deal], cfg: Config) -> None:
        real_errors = any(d.tier == TIER_ERROR and not d.sample for d in deals)
        mention = f"<@{self._user_id}>" if self._user_id and real_errors else ""
        for payload in _discord_chunks(deals, cfg, mention):
            self._post(payload)

    def send_text(self, text: str) -> None:
        self._post({"content": text})


class DiscordChannels:
    """Bot Discord qui poste chaque niveau d'alerte dans son propre salon (voir `setup-discord`)."""

    name = "discord_channels"
    API = "https://discord.com/api/v10"

    def __init__(self, token: str, channels: dict[str, str], user_id: str | None = None):
        self._headers = {"Authorization": f"Bot {token}"}
        self._channels = {slot: cid for slot, cid in channels.items() if cid}
        self._user_id = user_id

    def _post(self, channel_id: str, payload: dict) -> None:
        if self._user_id:
            payload = {**payload, "allowed_mentions": {"users": [self._user_id]}}
        resp = _discord_post(f"{self.API}/channels/{channel_id}/messages", payload, self._headers)
        if resp.status_code >= 300:
            hint = ""
            if '"code": 50001' in resp.text or '"code": 50013' in resp.text:
                hint = " (le bot n'a pas le droit d'écrire dans ce salon)"
            elif '"code": 10003' in resp.text:
                hint = " (salon introuvable : relance `python -m flightbot setup-discord`)"
            raise NotifyError(f"Discord salon {channel_id} HTTP {resp.status_code}: {resp.text[:160]}{hint}")

    def send_deals(self, deals: list[Deal], cfg: Config) -> None:
        errors = []
        for tier in (TIER_ERROR, TIER_GREAT, TIER_GOOD):
            group = [d for d in deals if d.tier == tier]
            if not group:
                continue
            channel_id = self._channels.get(tier)
            if not channel_id:
                errors.append(f"salon '{tier}' non configuré")
                continue
            mention = f"<@{self._user_id}>" if self._user_id and tier == TIER_ERROR and any(not d.sample for d in group) else ""
            for payload in _discord_chunks(group, cfg, mention):
                self._post(channel_id, payload)
        if errors:
            raise NotifyError("; ".join(errors) + " (lance `python -m flightbot setup-discord`)")

    def send_text(self, text: str) -> None:
        channel_id = self._channels.get("status") or self._channels.get(TIER_ERROR)
        if not channel_id:
            raise NotifyError("aucun salon d'infos configuré")
        self._post(channel_id, {"content": text})


class DiscordDM:
    name = "discord_dm"
    API = "https://discord.com/api/v10"

    def __init__(self, token: str, user_id: str):
        self._headers = {"Authorization": f"Bot {token}"}
        self._user_id = user_id
        self._channel_id: str | None = None

    def _channel(self) -> str:
        if self._channel_id is None:
            resp = _discord_post(f"{self.API}/users/@me/channels", {"recipient_id": self._user_id}, self._headers)
            if resp.status_code >= 300:
                raise NotifyError(f"Discord DM (ouverture du salon) HTTP {resp.status_code}: {resp.text[:200]}")
            self._channel_id = resp.json()["id"]
        return self._channel_id

    def _post(self, payload: dict) -> None:
        resp = _discord_post(f"{self.API}/channels/{self._channel()}/messages", payload, self._headers)
        if resp.status_code >= 300:
            hint = ""
            if '"code": 50007' in resp.text:
                hint = " (le bot doit partager un serveur avec toi et tes MP serveur doivent être autorisés)"
            raise NotifyError(f"Discord DM HTTP {resp.status_code}: {resp.text[:200]}{hint}")

    def send_deals(self, deals: list[Deal], cfg: Config) -> None:
        for payload in _discord_chunks(deals, cfg):
            self._post(payload)

    def send_text(self, text: str) -> None:
        self._post({"content": text})


# --- Email -----------------------------------------------------------------------
def email_subject(deals: list[Deal], cfg: Config) -> str:
    best = max(deals, key=lambda d: (TIER_RANK[d.tier], d.pct_off))
    emoji, _, _ = TIER_STYLE[best.tier]
    t = best.task
    one = f"{emoji} {cfg.origin_name(t.origin)} → {cfg.dest_name(t.dest)} dès {best.price} € (-{best.pct_off:.0f} %)"
    if len(deals) > 1:
        one = f"✈️ {len(deals)} bons plans — meilleur : {one}"
    return f"🧪 EXEMPLE FICTIF — {one}" if best.sample else one


def _email_card(d: Deal, cfg: Config) -> tuple[str, str]:
    """(texte, html) d'une alerte."""
    emoji, label, color = TIER_STYLE[d.tier]
    color_hex = f"#{color:06x}"
    t, o = d.task, d.offer
    rows = _dates(d)
    route = route_label(d, cfg, flags=False)

    text =(f"{SAMPLE_WARNING}\n" if d.sample else "")
    text += f"{emoji} {route}\n  {d.price} EUR (habituel {d.ref} EUR, -{d.pct_off:.0f} %) - {label}\n"
    text += f"  Vol : {', '.join(o.airlines)} - {stops_text(o.stops)} - {fmt_duration(o.flight_minutes)} ({o.route})\n  Dates :\n"
    date_rows = []
    for dep, ret, price, airlines, stops in rows:
        sky, gf = _links(t.origin, t.dest, dep, ret)
        text += f"   - {fmt_range(dep, ret)} ({(ret - dep).days} j) : {price} EUR, {short_airlines(airlines)}, {stops_text(stops)}\n     {sky}\n"
        date_rows.append(
            "<tr>"
            f"<td style='padding:10px 0;border-top:1px solid #eef0f3;font-size:14px;color:#111827'>"
            f"<b>{html.escape(fmt_range(dep, ret))}</b><br>"
            f"<span style='color:#6b7280;font-size:12px'>{(ret - dep).days} j · {html.escape(short_airlines(airlines))} · {stops_text(stops)}</span></td>"
            f"<td align='right' style='padding:10px 0;border-top:1px solid #eef0f3;white-space:nowrap'>"
            f"<span style='font-size:18px;font-weight:800;color:#111827;margin-right:10px'>{price}&nbsp;€</span>"
            f"<a href='{sky}' style='display:inline-block;background:#2563eb;color:#ffffff;text-decoration:none;font-size:13px;font-weight:700;padding:8px 14px;border-radius:999px'>Réserver</a> "
            f"<a href='{gf}' style='color:#6b7280;font-size:12px;margin-left:4px'>Google</a></td></tr>"
        )
    warn = (
        f"<div style='background:#fef3c7;color:#92400e;font-size:13px;font-weight:700;padding:8px 12px;border-radius:8px;margin-bottom:12px'>{html.escape(SAMPLE_WARNING)}</div>"
        if d.sample else ""
    )
    card = (
        "<tr><td style='padding:8px 24px 0 24px'>"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' "
        f"style='background:#ffffff;border:1px solid #e5e7eb;border-top:4px solid {color_hex};border-radius:14px;margin:12px 0'>"
        "<tr><td style='padding:18px 20px'>"
        f"{warn}"
        f"<div style='font-size:12px;font-weight:800;letter-spacing:.6px;color:{color_hex};text-transform:uppercase'>{emoji} {html.escape(label)}</div>"
        f"<div style='font-size:20px;font-weight:800;color:#111827;margin:4px 0 8px 0'>{html.escape(route)}</div>"
        f"<div><span style='font-size:38px;font-weight:900;color:#111827'>{d.price}&nbsp;€</span> "
        f"<span style='font-size:16px;color:#9ca3af;text-decoration:line-through;margin-left:6px'>{d.ref}&nbsp;€</span> "
        f"<span style='display:inline-block;background:{color_hex};color:#fff;font-size:13px;font-weight:800;padding:4px 10px;border-radius:999px;margin-left:6px'>−{d.pct_off:.0f}&nbsp;%</span></div>"
        f"<div style='font-size:13px;color:#6b7280;margin:6px 0 12px 0'>Économie ≈ {d.saving}&nbsp;€ · "
        f"{html.escape(', '.join(o.airlines))} · {stops_text(o.stops)} · {fmt_duration(o.flight_minutes)} de vol · <code>{html.escape(o.route)}</code></div>"
        f"<div style='font-size:12px;font-weight:800;color:#374151;margin-bottom:2px'>📅 {len(rows)} date{'s' if len(rows) > 1 else ''} à regarder</div>"
        f"<table role='presentation' width='100%' cellpadding='0' cellspacing='0'>{''.join(date_rows)}</table>"
        f"<div style='font-size:11px;color:#9ca3af;margin-top:10px'>Prix habituel {d.ref}&nbsp;€ ({html.escape(d.ref_source)}) · aller-retour · 1 adulte · éco</div>"
        "</td></tr></table></td></tr>"
    )
    return text, card


def email_bodies(deals: list[Deal], cfg: Config) -> tuple[str, str]:
    texts, cards = [], []
    for d in deals:
        text, card = _email_card(d, cfg)
        texts.append(text)
        cards.append(card)
    plain = "\n".join(texts) + f"\n{DISCLAIMER}\n"
    body = (
        "<!doctype html><html><body style='margin:0;padding:0;background:#f3f4f6'>"
        "<table role='presentation' width='100%' cellpadding='0' cellspacing='0' style='background:#f3f4f6;padding:24px 0'>"
        "<tr><td align='center'>"
        "<table role='presentation' width='600' cellpadding='0' cellspacing='0' "
        "style='width:100%;max-width:600px;font-family:Segoe UI,Helvetica,Arial,sans-serif'>"
        "<tr><td style='background:linear-gradient(135deg,#0f172a,#1d4ed8);border-radius:16px;padding:22px 24px;margin:0 24px'>"
        "<div style='font-size:13px;color:#93c5fd;font-weight:700;letter-spacing:1px'>FLIGHT DEALS</div>"
        f"<div style='font-size:24px;font-weight:900;color:#ffffff;margin-top:4px'>✈️ {len(deals)} alerte{'s' if len(deals) > 1 else ''} vol</div>"
        "</td></tr>"
        + "".join(cards)
        + f"<tr><td style='padding:14px 28px 4px 28px;font-size:12px;color:#6b7280;text-align:center'>{html.escape(DISCLAIMER)}</td></tr>"
        "</table></td></tr></table></body></html>"
    )
    return plain, body


class EmailSMTP:
    name = "email"

    def __init__(self, user: str, app_password: str, to: str, host: str = "smtp.gmail.com", port: int = 465):
        self._user, self._pwd, self._to, self._host, self._port = user, app_password, to, host, port

    def _send(self, subject: str, text: str, body_html: str | None = None) -> None:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = self._user
        msg["To"] = self._to
        msg.set_content(text)
        if body_html:
            msg.add_alternative(body_html, subtype="html")
        try:
            with smtplib.SMTP_SSL(self._host, self._port, timeout=30) as smtp:
                smtp.login(self._user, self._pwd)
                smtp.send_message(msg)
        except (smtplib.SMTPException, OSError) as exc:
            raise NotifyError(f"Email SMTP: {exc}") from exc

    def send_deals(self, deals: list[Deal], cfg: Config) -> None:
        ordered = sorted(deals, key=lambda d: (-TIER_RANK[d.tier], -d.pct_off))
        text, body = email_bodies(ordered, cfg)
        self._send(email_subject(ordered, cfg), text, body)

    def send_text(self, text: str) -> None:
        self._send("✈️ Flight Deals — information", text)


# --- Telegram (canal public) -------------------------------------------------------
TELEGRAM_FOOTER = "Prix à re-vérifier avant de réserver. Lien partenaire : petite commission pour FlyDeals, sans surcoût pour toi."


def telegram_text(deal: Deal, cfg: Config, site_url: str = "") -> str:
    """Message HTML court pour un canal Telegram public (limite 4096 caracteres)."""
    emoji, label, _ = TIER_STYLE[deal.tier]
    t, o = deal.task, deal.offer
    lines = [
        f"{emoji} <b>{html.escape(route_label(deal, cfg))}</b>",
        f"<b>{deal.price} €</b> au lieu de ~{deal.ref} € (−{deal.pct_off:.0f} %) · {html.escape(label)}",
        f"{html.escape(', '.join(o.airlines) or 'n/c')} · {stops_text(o.stops)} · A/R 1 adulte",
        "",
    ]
    for dep, ret, price, airlines, stops in _dates(deal)[:5]:
        url = book_url(t.origin, t.dest, dep, ret)
        lines.append(f"📅 {fmt_range(dep, ret)} ({(ret - dep).days} j) · <b>{price} €</b> · <a href=\"{html.escape(url)}\">Réserver</a>")
    if site_url:
        lines += ["", f"📱 Tous les bons plans : {html.escape(site_url)}"]
    lines += ["", f"<i>{html.escape(TELEGRAM_FOOTER)}</i>"]
    return "\n".join(lines)


class TelegramChannel:
    """Poste chaque bon plan dans un canal Telegram public (le bot doit y etre administrateur)."""

    name = "telegram"

    def __init__(self, token: str, chat_id: str, min_tier: str = TIER_GOOD, site_url: str = ""):
        self._url = f"https://api.telegram.org/bot{token}/sendMessage"
        self._chat_id = chat_id
        self._min_rank = TIER_RANK[min_tier]
        self._site_url = site_url

    def _post(self, text: str) -> None:
        payload = {"chat_id": self._chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
        for _ in range(3):
            resp = requests.post(self._url, json=payload, timeout=20)
            if resp.status_code == 429:
                try:
                    wait = float(resp.json().get("parameters", {}).get("retry_after", 3))
                except ValueError:
                    wait = 3.0
                time.sleep(min(wait, 30) + 0.5)
                continue
            if resp.status_code >= 300:
                raise NotifyError(f"Telegram HTTP {resp.status_code}: {resp.text[:160]}")
            return
        raise NotifyError("Telegram: trop de 429 (rate limit)")

    def send_deals(self, deals: list[Deal], cfg: Config) -> None:
        # Jamais d'offre fictive sur un canal public.
        public = [d for d in deals if not d.sample and TIER_RANK[d.tier] >= self._min_rank]
        for d in sorted(public, key=lambda d: (-TIER_RANK[d.tier], -d.pct_off)):
            self._post(telegram_text(d, cfg, self._site_url))

    def send_text(self, text: str) -> None:
        # Les infos techniques (scan bloque...) ne vont pas sur le canal public.
        log.debug("telegram: message technique ignoré (%s)", text[:60])


# --- fabrique --------------------------------------------------------------------
def build_notifiers(
    channels: list[str],
    env: Mapping[str, str],
    discord_channels: Mapping[str, str] | None = None,
    webpush_settings: Webpush | None = None,
) -> tuple[list[Notifier], list[str]]:
    """Construit les canaux demandes. Renvoie (notifiers, problemes de configuration)."""
    notifiers: list[Notifier] = []
    problems: list[str] = []
    user_id = env.get("DISCORD_USER_ID") or None
    for ch in channels:
        if ch == "telegram":
            token, chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHANNEL")
            if token and chat:
                settings = webpush_settings or Webpush()
                min_tier = env.get("TELEGRAM_MIN_TIER") or TIER_GOOD
                if min_tier not in TIER_RANK:
                    min_tier = TIER_GOOD
                notifiers.append(TelegramChannel(token, chat, min_tier, settings.site_url))
            else:
                problems.append("telegram: TELEGRAM_BOT_TOKEN et/ou TELEGRAM_CHANNEL manquant")
        elif ch == "webpush":
            key, raw_subs = env.get("VAPID_PRIVATE_KEY"), env.get("WEBPUSH_SUBSCRIPTIONS") or ""
            settings = webpush_settings or Webpush()
            if not key:
                problems.append("webpush: VAPID_PRIVATE_KEY manquant")
                continue
            from . import webpush  # import tardif (evite un cycle)

            pasted, registered = [], []
            try:
                pasted = webpush.parse_subscriptions(raw_subs)
            except NotifyError as exc:
                problems.append(f"webpush: WEBPUSH_SUBSCRIPTIONS ignoré : {exc}")
            if settings.registry:
                try:
                    registered = webpush.fetch_registry(settings.site_url, key)
                except NotifyError as exc:
                    problems.append(f"webpush: {exc}")
            subs = webpush.merge_subscriptions(pasted, registered)
            if not subs:
                problems.append("webpush: aucun téléphone abonné (active les notifications dans l'appli)")
                continue
            log.info("web push : %d appareil(s) (%d du registre, %d du secret)", len(subs), len(registered), len(pasted))
            on_expired = None
            if settings.registry:
                def on_expired(sub, _url=settings.site_url, _key=key):
                    webpush.remove_from_registry(_url, _key, sub["endpoint"])
            notifiers.append(webpush.WebPushNotifier(key, subs, settings, on_expired=on_expired))
        elif ch == "discord_channels":
            slots = dict(discord_channels or {})
            if not env.get("DISCORD_BOT_TOKEN"):
                problems.append("discord_channels: DISCORD_BOT_TOKEN manquant")
            elif not all(slots.get(s) for s in (TIER_GOOD, TIER_GREAT, TIER_ERROR)):
                problems.append("discord_channels: salons non configurés (lance `python -m flightbot setup-discord`)")
            else:
                notifiers.append(DiscordChannels(env["DISCORD_BOT_TOKEN"], slots, user_id))
        elif ch == "discord_webhook":
            if env.get("DISCORD_WEBHOOK_URL"):
                notifiers.append(DiscordWebhook(env["DISCORD_WEBHOOK_URL"], user_id))
            else:
                problems.append("discord_webhook: DISCORD_WEBHOOK_URL manquant")
        elif ch == "discord_dm":
            if env.get("DISCORD_BOT_TOKEN") and user_id:
                notifiers.append(DiscordDM(env["DISCORD_BOT_TOKEN"], user_id))
            else:
                problems.append("discord_dm: DISCORD_BOT_TOKEN et/ou DISCORD_USER_ID manquant")
        elif ch == "email":
            if env.get("SMTP_USER") and env.get("SMTP_APP_PASSWORD"):
                notifiers.append(
                    EmailSMTP(
                        env["SMTP_USER"],
                        env["SMTP_APP_PASSWORD"],
                        env.get("EMAIL_TO") or env["SMTP_USER"],
                        env.get("SMTP_HOST") or "smtp.gmail.com",
                        int(env.get("SMTP_PORT") or 465),
                    )
                )
            else:
                problems.append("email: SMTP_USER et/ou SMTP_APP_PASSWORD manquant")
    return notifiers, problems


def notify_deals(notifiers: list[Notifier], deals: list[Deal], cfg: Config) -> int:
    """Envoie sur tous les canaux ; un canal en echec n'empeche pas les autres. Renvoie le nb de canaux OK."""
    ok = 0
    for n in notifiers:
        try:
            n.send_deals(deals, cfg)
            ok += 1
            log.info("alerte envoyee via %s (%d offre(s))", n.name, len(deals))
        except Exception as exc:
            log.error("echec d'envoi via %s: %s", n.name, exc)
    return ok


def notify_text(notifiers: list[Notifier], text: str) -> int:
    ok = 0
    for n in notifiers:
        try:
            n.send_text(text)
            ok += 1
        except Exception as exc:
            log.error("echec d'envoi via %s: %s", n.name, exc)
    return ok

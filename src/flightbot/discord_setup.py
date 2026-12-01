"""Cree sur ton serveur Discord UNE categorie "✈️ FLYDEALS" avec un salon par niveau d'alerte.

Idempotent : relancer la commande reutilise ce qui existe (par ID de config, puis par nom). On ne
supprime ni ne modifie jamais autre chose que les salons de cette categorie (nom et description).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

import requests

from .config import Config

API = "https://discord.com/api/v10"
CATEGORY_TYPE = 4
TEXT_TYPE = 0
# Voir les salons (1<<10) + Gerer les salons (1<<4) + Envoyer (1<<11) + Liens integres (1<<14) + Historique (1<<16)
INVITE_PERMISSIONS = (1 << 10) | (1 << 4) | (1 << 11) | (1 << 14) | (1 << 16)


class SetupError(Exception):
    pass


@dataclass(frozen=True)
class SlotSpec:
    slot: str
    name: str
    topic: str


def slot_specs(cfg: Config) -> list[SlotSpec]:
    t = cfg.thresholds
    return [
        SlotSpec(
            "good", "🟢┃bonnes-affaires",
            f"Prix {t.good_pct:.0f} à {t.great_pct:.0f} % sous l'habituel. Sympa à saisir si les dates te vont.",
        ),
        SlotSpec(
            "great", "🔥┃gros-deals",
            f"Prix {t.great_pct:.0f} à {t.error_pct:.0f} % sous l'habituel. À regarder sérieusement.",
        ),
        SlotSpec(
            "error", "🚨┃jackpot-à-ne-pas-rater",
            f"{t.error_pct:.0f} % et plus sous l'habituel, sur un trajet suivi depuis au moins {t.error_min_samples} relevés : "
            "erreur de tarif probable. Ça disparaît en quelques heures, fonce vérifier.",
        ),
        SlotSpec("status", "🛰️┃radar", "Infos techniques du bot (scan bloqué, etc.). Rien à faire en général."),
    ]


def normalize(name: str) -> str:
    """Discord met les noms de salons en minuscules, remplace les espaces et peut retirer le sélecteur d'emoji."""
    return name.lower().replace("️", "").replace(" ", "-").strip()


class DiscordAPI:
    def __init__(self, token: str):
        self._headers = {"Authorization": f"Bot {token}"}

    def request(self, method: str, path: str, json: dict | None = None) -> requests.Response:
        for _ in range(4):
            resp = requests.request(method, f"{API}{path}", json=json, headers=self._headers, timeout=20)
            if resp.status_code == 429:
                try:
                    wait = float(resp.json().get("retry_after", 2.0))
                except ValueError:
                    wait = 2.0
                time.sleep(min(wait, 30) + 0.5)
                continue
            return resp
        raise SetupError("Discord: trop de 429 (rate limit)")


def invite_url(api: DiscordAPI) -> str:
    resp = api.request("GET", "/oauth2/applications/@me")
    if not resp.ok:
        raise SetupError(f"token refuse par Discord (HTTP {resp.status_code})")
    return f"https://discord.com/oauth2/authorize?client_id={resp.json()['id']}&scope=bot&permissions={INVITE_PERMISSIONS}"


def _check(resp: requests.Response, what: str) -> dict | list:
    if resp.status_code == 403:
        raise SetupError(
            f"{what} : le bot n'a pas la permission « Gérer les salons ». Réinvite-le avec le lien de "
            "`python -m flightbot setup-discord` (il inclut les bons droits) ou donne-lui ce droit dans les rôles du serveur."
        )
    if not resp.ok:
        raise SetupError(f"{what} : HTTP {resp.status_code} {resp.text[:200]}")
    return resp.json()


def pick_guild(api: DiscordAPI, guild_id: str | None = None) -> dict:
    """Le serveur sur lequel travailler (le seul où est le bot, ou celui de --guild-id)."""
    me = api.request("GET", "/users/@me")
    if not me.ok:
        raise SetupError(f"token refuse par Discord (HTTP {me.status_code})")

    guilds = _check(api.request("GET", "/users/@me/guilds"), "liste des serveurs")
    if guilds and guild_id:
        guilds = [g for g in guilds if g["id"] == str(guild_id)]
    if not guilds:
        raise SetupError(
            "Le bot n'est invité sur aucun serveur" + (f" (ID {guild_id})" if guild_id else "")
            + f".\nInvite-le avec ce lien, choisis ton serveur, puis relance la commande :\n{invite_url(api)}"
        )
    if len(guilds) > 1:
        listing = ", ".join(f"{g['name']} ({g['id']})" for g in guilds)
        raise SetupError(f"Le bot est sur plusieurs serveurs : {listing}. Relance avec --guild-id <ID>.")
    return guilds[0]


def run_setup(cfg: Config, token: str, guild_id: str | None = None, dry_run: bool = False) -> tuple[str, dict[str, str]]:
    """Cree/retrouve la categorie et les salons. Renvoie (nom du serveur, {slot: id})."""
    api = DiscordAPI(token)
    guild = pick_guild(api, guild_id)
    gid = guild["id"]

    existing = _check(api.request("GET", f"/guilds/{gid}/channels"), "lecture des salons")
    by_id = {c["id"]: c for c in existing}

    # --- categorie ---
    wanted_cat = normalize(cfg.discord.category)
    category = next((c for c in existing if c["type"] == CATEGORY_TYPE and normalize(c["name"]) == wanted_cat), None)
    if category is None:
        if dry_run:
            category = {"id": "(a creer)", "name": cfg.discord.category}
        else:
            category = _check(
                api.request("POST", f"/guilds/{gid}/channels", {"name": cfg.discord.category, "type": CATEGORY_TYPE}),
                "création de la catégorie",
            )

    # --- salons ---
    ids: dict[str, str] = {}
    for spec in slot_specs(cfg):
        channel = by_id.get(cfg.discord.channels.get(spec.slot, ""))
        if channel is None:
            channel = next(
                (
                    c for c in existing
                    if c["type"] == TEXT_TYPE and c.get("parent_id") == category["id"] and normalize(c["name"]) == normalize(spec.name)
                ),
                None,
            )
        if channel is None:
            if dry_run:
                ids[spec.slot] = "(a creer)"
                continue
            channel = _check(
                api.request(
                    "POST", f"/guilds/{gid}/channels",
                    {"name": spec.name, "type": TEXT_TYPE, "parent_id": category["id"], "topic": spec.topic},
                ),
                f"création du salon {spec.name}",
            )
        elif channel.get("topic") != spec.topic and not dry_run:
            _check(api.request("PATCH", f"/channels/{channel['id']}", {"topic": spec.topic}), f"description de {spec.name}")
        ids[spec.slot] = channel["id"]
    return guild["name"], ids


_SLOT_LINE = re.compile(r"^(\s+)(good|great|error|status):\s*(?:\"[^\"]*\"|'[^']*'|\d*)\s*(#.*)?$")


def write_ids(config_path: str | Path, ids: dict[str, str]) -> None:
    """Ecrit les IDs dans le bloc `discord.channels` de config.yaml en gardant les commentaires."""
    path = Path(config_path)
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    in_block, done = False, set()
    for i, line in enumerate(lines):
        if re.match(r"^discord:\s*(#.*)?$", line):
            in_block = True
            continue
        if in_block and re.match(r"^\S", line):  # prochaine cle de premier niveau
            in_block = False
        if in_block:
            m = _SLOT_LINE.match(line.rstrip("\r\n"))
            if m and m.group(2) in ids:
                comment = f"  {m.group(3)}" if m.group(3) else ""
                eol = "\r\n" if line.endswith("\r\n") else "\n"
                lines[i] = f'{m.group(1)}{m.group(2)}: "{ids[m.group(2)]}"{comment}{eol}'
                done.add(m.group(2))
    missing = set(ids) - done
    if missing:
        raise SetupError(f"bloc `discord.channels` incomplet dans {path} (lignes manquantes : {sorted(missing)})")
    path.write_text("".join(lines), encoding="utf-8")


_CHANNELS_LINE = re.compile(r"^(channels:\s*)\[([^\]]*)\](.*)$", re.M)


def use_discord_channels(config_path: str | Path) -> bool:
    """Dans `channels: [...]`, remplace `discord_webhook` par `discord_channels` (evite les doublons)."""
    path = Path(config_path)
    text = path.read_text(encoding="utf-8")
    m = _CHANNELS_LINE.search(text)
    if not m:
        return False
    items = [x.strip() for x in m.group(2).split(",") if x.strip()]
    new = ["discord_channels" if x == "discord_webhook" else x for x in items]
    if "discord_channels" not in new:
        new.insert(0, "discord_channels")
    new = list(dict.fromkeys(new))
    if new == items:
        return False
    path.write_text(text[: m.start()] + f"{m.group(1)}[{', '.join(new)}]{m.group(3)}" + text[m.end():], encoding="utf-8")
    return True

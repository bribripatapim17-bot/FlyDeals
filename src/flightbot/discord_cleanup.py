"""Suppression de salons Discord, a lancer TOI-MEME dans un terminal (`python -m flightbot delete-channels`).

Garde-fous : simulation par defaut ; la suppression exige --yes, un vrai terminal (stdin interactif) et la
phrase « SUPPRIMER <nombre> » tapee a la main ; les salons FlyDeals et les archives sont intouchables.
La suppression d'un salon est DEFINITIVE : ses messages ne peuvent pas etre recuperes.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from typing import Callable

from .config import Config
from .discord_setup import SetupError, DiscordAPI, _check, pick_guild

CATEGORY_TYPE = 4
ARCHIVE_CATEGORY = "📚 ARCHIVES & PROMPTS"
MIN_PATTERN_LEN = 3  # evite qu'un motif trop court ("a") vise tout le serveur


def fold(text: str) -> str:
    """Minuscules, sans accents ni selecteurs d'emoji : « Épées » ~ « epees »."""
    text = unicodedata.normalize("NFKD", text.replace("️", ""))
    return "".join(c for c in text if not unicodedata.combining(c)).casefold()


@dataclass(frozen=True)
class Target:
    id: str
    name: str
    kind: str  # "salon" ou "categorie"
    category: str


@dataclass
class CleanupPlan:
    targets: list[Target] = field(default_factory=list)
    protected: list[Target] = field(default_factory=list)  # correspondaient mais sont intouchables


@dataclass
class CleanupResult:
    plan: CleanupPlan
    deleted: list[Target] = field(default_factory=list)
    failed: list[tuple[Target, str]] = field(default_factory=list)
    executed: bool = False


def _protected_category_ids(channels: list[dict], cfg: Config) -> set[str]:
    wanted = {fold(cfg.discord.category), fold(ARCHIVE_CATEGORY)}
    return {c["id"] for c in channels if c["type"] == CATEGORY_TYPE and fold(c["name"]) in wanted}


def build_plan(
    channels: list[dict], cfg: Config, matches: list[str], categories: list[str], empty_categories: bool
) -> CleanupPlan:
    """Salons visés par --match (nom) et --category (tout le contenu), hors zones protégées."""
    for pattern in [*matches, *categories]:
        if len(pattern.strip()) < MIN_PATTERN_LEN:
            raise SetupError(f"motif trop court : « {pattern} » (minimum {MIN_PATTERN_LEN} caractères)")
    if not matches and not categories:
        raise SetupError("précise au moins un --match <texte> ou --category <texte>")

    cat_names = {c["id"]: c["name"] for c in channels if c["type"] == CATEGORY_TYPE}
    prot_cats = _protected_category_ids(channels, cfg)
    prot_ids = {cid for cid in cfg.discord.channels.values() if cid}
    m_fold = [fold(m) for m in matches]
    c_fold = [fold(c) for c in categories]

    plan = CleanupPlan()
    chosen: set[str] = set()
    for ch in sorted(channels, key=lambda c: (cat_names.get(c.get("parent_id"), ""), c["name"])):
        if ch["type"] == CATEGORY_TYPE:
            continue
        parent = ch.get("parent_id")
        cat_name = cat_names.get(parent, "—")
        hit = any(m in fold(ch["name"]) for m in m_fold) or any(c in fold(cat_name) for c in c_fold)
        if not hit:
            continue
        target = Target(ch["id"], ch["name"], "salon", cat_name)
        if ch["id"] in prot_ids or parent in prot_cats:
            plan.protected.append(target)
        else:
            plan.targets.append(target)
            chosen.add(ch["id"])

    if empty_categories:
        by_parent: dict[str, list[dict]] = {}
        for ch in channels:
            if ch["type"] != CATEGORY_TYPE and ch.get("parent_id"):
                by_parent.setdefault(ch["parent_id"], []).append(ch)
        for cat_id, cat_name in cat_names.items():
            kids = by_parent.get(cat_id, [])
            if cat_id in prot_cats or not kids:
                continue  # protegee, ou deja vide (pas touchee : elle n'est pas liee a cette operation)
            if all(k["id"] in chosen for k in kids):
                plan.targets.append(Target(cat_id, cat_name, "categorie", "—"))
    return plan


def run_cleanup(
    cfg: Config,
    token: str,
    guild_id: str | None,
    matches: list[str],
    categories: list[str],
    empty_categories: bool,
    confirm: Callable[[CleanupPlan], bool] | None,
    api: DiscordAPI | None = None,
) -> tuple[str, CleanupResult]:
    """`confirm=None` : simulation. Sinon `confirm(plan)` doit renvoyer True pour supprimer."""
    api = api or DiscordAPI(token)
    guild = pick_guild(api, guild_id)
    channels = _check(api.request("GET", f"/guilds/{guild['id']}/channels"), "lecture des salons")
    plan = build_plan(channels, cfg, matches, categories, empty_categories)
    result = CleanupResult(plan=plan)
    if confirm is None or not plan.targets or not confirm(plan):
        return guild["name"], result

    result.executed = True
    # salons d'abord, categories ensuite (une categorie supprimee laisserait ses salons orphelins)
    for target in sorted(plan.targets, key=lambda t: t.kind == "categorie"):
        resp = api.request("DELETE", f"/channels/{target.id}")
        if resp.ok:
            result.deleted.append(target)
        else:
            hint = " (le bot n'a pas le droit « Gérer les salons »)" if resp.status_code == 403 else ""
            result.failed.append((target, f"HTTP {resp.status_code}{hint}"))
    return guild["name"], result

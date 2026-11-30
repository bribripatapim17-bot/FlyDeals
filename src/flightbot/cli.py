"""Point d'entree : python -m flightbot [scan|test-notify|push-test|list|preview] [options]."""

from __future__ import annotations

import argparse
import json
import logging
import os
import random
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Sequence

from dotenv import load_dotenv

from . import analyze, planner, site_export
from .analyze import TIER_ERROR, TIER_GOOD, TIER_GREAT, Alt, Deal
from .config import Config, ConfigError, load_config
from .periods import Period, active_windows
from .discord_cleanup import CleanupPlan, run_cleanup
from .discord_setup import SetupError, run_setup, use_discord_channels, write_ids
from .notify import (
    TIER_STYLE,
    Notifier,
    build_notifiers,
    email_bodies,
    email_subject,
    notify_deals,
    notify_text,
)
from .search import BlockedError, GoogleFlightsClient, Leg, Offer, SearchError
from .store import Store

log = logging.getLogger("flightbot")

BLOCKED_ALERT_COOLDOWN_H = 12


@dataclass
class ScanResult:
    requests: int = 0
    failures: int = 0
    aborted: str | None = None
    deals: list[Deal] = field(default_factory=list)  # tous les deals detectes (par date)
    sent: list[Deal] = field(default_factory=list)  # alertes (une par route) notifiees / a notifier
    observations: list[tuple[planner.Task, Offer, int, float]] = field(default_factory=list)
    windows: list = field(default_factory=list)  # periodes de vacances actives pendant ce scan


def route_key(task: planner.Task) -> str:
    # une periode de vacances a son propre anti-doublon : une alerte de dates ordinaires ne la masque pas
    return f"{task.origin}-{task.dest}" + (f"@{task.period}" if task.period else "")


def _group_by_route(deals: list[Deal]) -> list[list[Deal]]:
    """Regroupe les deals par route ; dans chaque groupe le moins cher d'abord, groupes tries par interet."""
    groups: dict[tuple, list[Deal]] = {}
    for d in deals:
        groups.setdefault((d.task.route, d.task.period), []).append(d)  # une periode = un groupe a part
    for g in groups.values():
        g.sort(key=lambda d: (d.price, d.task.depart))
    return sorted(groups.values(), key=lambda g: (-analyze.TIER_RANK[g[0].tier], -g[0].pct_off))


def run_scan(
    cfg: Config,
    store: Store,
    client,
    notifiers: list[Notifier],
    *,
    dry_run: bool,
    limit: int,
    today: date | None = None,
    now_fn=time.time,
    sleep=time.sleep,
    rng: random.Random | None = None,
    extra_periods: Sequence[Period] = (),
    periods_only: bool = False,
) -> ScanResult:
    today = today or date.today()
    rng = rng or random.Random()
    res = ScanResult()
    dests = {d.code: d for d in cfg.destinations}
    windows = active_windows(cfg, today, extra_periods)
    res.windows = windows
    if periods_only and not windows:
        log.warning("scan --periods-only : aucune periode de vacances active (voir 'periods' dans config.yaml)")
        return res

    store.prune(now_fn())
    queue = deque(planner.pick(cfg, store, limit, today, now_fn(), rng, windows=windows,
                               share=1.0 if periods_only else None))
    seen = {t.key for t in queue}
    followup_keys: set[str] = set()  # taches ajoutees par re-scan : elles n'en declenchent pas d'autres
    # le re-scan des dates voisines ne doit jamais manger plus d'un quart du budget
    followups_left = min(cfg.scan.max_followups, limit // 4)
    consecutive = 0
    found: dict[str, Deal] = {}

    log.info("scan: %d requete(s) max sur %d routes (%d origines)", limit, len(cfg.routes()), len(cfg.origins))
    while queue and res.requests < limit:
        task = queue.popleft()
        res.requests += 1
        try:
            offers = client.search(task.origin, task.dest, task.depart, task.ret)
        except BlockedError as exc:
            res.failures += 1
            res.aborted = f"Google bloque les requetes: {exc}"
            break
        except SearchError as exc:
            res.failures += 1
            consecutive += 1
            log.warning("echec %s", exc)
            if consecutive >= cfg.scan.max_consecutive_failures:
                res.aborted = f"{consecutive} echecs consecutifs (derniere erreur: {exc})"
                break
            sleep(rng.uniform(cfg.scan.delay_min, cfg.scan.delay_max))
            continue
        consecutive = 0

        now = now_fn()
        best = analyze.cheapest(offers, cfg.filters)
        if best is not None:
            dest = dests[task.dest]
            ref, source = analyze.reference_price(store, task, dest, cfg, now)
            pct = analyze.discount_pct(best.price, ref)
            res.observations.append((task, best, ref, pct))
            store.log_observation(now, site_export.observation_to_dict(task, best, ref, source, pct, now))
            deal = analyze.evaluate(task, best, ref, source, cfg)
            log.info(
                "%s>%s %s->%s : %d EUR (ref %d, %+.0f%%)%s",
                task.origin, task.dest, task.depart, task.ret, best.price, ref, -pct,
                f"  <-- {deal.tier.upper()}" if deal else "",
            )
            if deal:
                found[task.key] = deal
            if task.key not in followup_keys and pct >= cfg.scan.followup_pct and followups_left > 0:
                new = [
                    n
                    for n in planner.neighbors(cfg, task, today, cfg.scan.followups_per_hit, windows)
                    if n.key not in seen
                ][:followups_left]
                for n in reversed(new):
                    queue.appendleft(n)
                    seen.add(n.key)
                    followup_keys.add(n.key)
                followups_left -= len(new)
        store.record_scan(
            task.origin, task.dest, best.price if best else None, now,
            # echantillon aleatoire seulement (voir Store.record_scan) : ni dates voisines, ni periodes de vacances
            # (plus cheres que l'annee moyenne, elles fausseraient le prix habituel)
            record_price=task.key not in followup_keys and task.period is None,
        )
        if queue and res.requests < limit:
            sleep(rng.uniform(cfg.scan.delay_min, cfg.scan.delay_max))

    now = now_fn()
    res.deals = sorted(found.values(), key=lambda d: (-analyze.TIER_RANK[d.tier], -d.pct_off))
    # Anti-doublon PAR ROUTE (les dates visitees sont aleatoires : une erreur de tarif qui dure serait
    # sinon re-annoncee a chaque visite sur une autre date).
    groups = [
        g
        for g in _group_by_route(res.deals)
        if store.should_alert(
            route_key(g[0].task), g[0].price, now, cfg.alerts.realert_after_hours, cfg.alerts.rebound_drop_pct
        )
    ]
    # plafond a part pour les periodes de vacances : un gros deal ordinaire ne chasse pas une bonne affaire d'ete
    selected = ([g for g in groups if not g[0].task.period][: cfg.alerts.max_per_run]
                + [g for g in groups if g[0].task.period][: cfg.alerts.max_per_run])
    if len(groups) > len(selected):
        log.info("%d autre(s) route(s) non envoyee(s) (plafond max_per_run)", len(groups) - len(selected))

    seen_offers = [(t, o) for t, o, _, _ in res.observations]
    to_send = [analyze.with_periods(analyze.with_alternatives(g[0], seen_offers, cfg), windows) for g in selected]

    if to_send and not dry_run:
        if notify_deals(notifiers, to_send, cfg) > 0:
            for g in selected:
                store.mark_alerted(route_key(g[0].task), g[0].price, now)
            for d in to_send:  # le site affiche les alertes annoncees
                store.log_deal(site_export.deal_id(d, now), now, site_export.deal_to_dict(d, cfg, now))
            res.sent = to_send
        else:
            log.error("aucun canal n'a pu envoyer l'alerte : elle sera retentee au prochain run")
    elif to_send:
        res.sent = to_send  # dry-run: "ce qui serait envoye"

    store.set_meta("last_scan", json.dumps({
        "at": site_export.iso(now), "requests": res.requests, "failures": res.failures,
        "aborted": res.aborted, "alerts": len(res.sent), "dry_run": dry_run,
    }))

    if res.aborted:
        log.error("scan interrompu: %s", res.aborted)
        last = store.get_meta("blocked_alert_ts")
        if not dry_run and notifiers and (last is None or now - float(last) > BLOCKED_ALERT_COOLDOWN_H * 3600):
            if notify_text(notifiers, f"⚠️ **Flight Deals** : scan interrompu — {res.aborted}"):
                store.set_meta("blocked_alert_ts", str(now))
    return res


def print_summary(res: ScanResult, cfg: Config, dry_run: bool) -> None:
    print()
    print(f"=== Resume : {res.requests} requete(s), {res.failures} echec(s), {len(res.deals)} date(s) en deal ===")
    if res.observations:
        print("Meilleurs ecarts observes (vs prix habituel) :")
        for task, offer, ref, pct in sorted(res.observations, key=lambda x: -x[3])[:10]:
            print(
                f"  {task.origin}->{task.dest} {task.depart:%d/%m}-{task.ret:%d/%m} : {offer.price:>5} EUR "
                f"(habituel {ref}, {-pct:+.0f}%) {', '.join(offer.airlines)} {offer.route}"
            )
    for w in res.windows:
        inside = sorted((x for x in res.observations if w.contains(x[0].depart, x[0].ret)), key=lambda x: x[1].price)
        print(f"{w.period.emoji} {w.period.name} ({w.first:%d/%m/%Y} -> {w.last:%d/%m/%Y}) : "
              f"{len(inside)} prix releve(s) ce passage")
        for task, offer, ref, pct in inside[:5]:
            print(f"    {task.origin}->{task.dest} {task.depart:%d/%m}-{task.ret:%d/%m} : {offer.price:>5} EUR "
                  f"({-pct:+.0f}% vs habituel) {', '.join(offer.airlines)}")
    for d in res.sent:
        emoji, label, _ = TIER_STYLE[d.tier]
        dates = 1 + len(d.alternatives)
        print(
            f"  {emoji} {label}: {cfg.origin_name(d.task.origin)} -> {cfg.dest_name(d.task.dest)} "
            f"des {d.price} EUR (-{d.pct_off:.0f}%), {dates} date(s)"
        )
    if dry_run and res.sent:
        print(f"[dry-run] {len(res.sent)} alerte(s) auraient ete envoyees.")


def sample_deals(cfg: Config) -> list[Deal]:
    """Offres FICTIVES (jamais de vraies recherches) pour tester la mise en forme."""
    origins = list(cfg.origins)
    o1, o2 = origins[0], origins[1] if len(origins) > 1 else origins[0]
    d0 = date.today() + timedelta(days=45)

    hkg = planner.Task(o1, "HKG", d0, d0 + timedelta(days=14), "long")
    hkg_deal = Deal(
        task=hkg, offer=Offer(189, ("Cathay Pacific",), (Leg(o1, "HKG", 745),)),
        ref=900, ref_source="estimation", pct_off=79.0, saving=711, tier=TIER_ERROR,
        alternatives=(
            Alt(d0 + timedelta(days=2), d0 + timedelta(days=16), 205, ("Cathay Pacific",), 0),
            Alt(d0 + timedelta(days=7), d0 + timedelta(days=21), 219, ("Qatar Airways",), 1),
            Alt(d0 - timedelta(days=5), d0 + timedelta(days=9), 241, ("Turkish Airlines",), 1),
        ),
        sample=True,
    )
    d1 = date.today() + timedelta(days=30)
    bcn = planner.Task(o2, "BCN", d1, d1 + timedelta(days=3), "short")
    bcn_deal = Deal(
        task=bcn, offer=Offer(89, ("Vueling",), (Leg(o2, "BCN", 95),)),
        ref=140, ref_source="historique route (24 obs.)", pct_off=36.0, saving=51, tier=TIER_GOOD,
        alternatives=(Alt(d1 + timedelta(days=7), d1 + timedelta(days=10), 94, ("Vueling",), 0),),
        sample=True,
    )
    d2 = date.today() + timedelta(days=60)
    dxb = planner.Task(o2, "DXB", d2, d2 + timedelta(days=10), "long")
    dxb_deal = Deal(
        task=dxb, offer=Offer(249, ("Emirates",), (Leg(o2, "DXB", 400),)),
        ref=480, ref_source="historique route (31 obs.)", pct_off=48.0, saving=231, tier=TIER_GREAT,
        alternatives=(
            Alt(d2 + timedelta(days=3), d2 + timedelta(days=13), 262, ("Emirates",), 0),
            Alt(d2 - timedelta(days=4), d2 + timedelta(days=6), 279, ("Turkish Airlines",), 1),
        ),
        sample=True,
    )
    return [hkg_deal, dxb_deal, bcn_deal]


def cmd_setup_discord(cfg: Config, config_path: str, guild_id: str | None, dry_run: bool) -> int:
    token = os.environ.get("DISCORD_BOT_TOKEN")
    if not token:
        print("DISCORD_BOT_TOKEN manquant dans .env", file=sys.stderr)
        return 2
    try:
        guild_name, ids = run_setup(cfg, token, guild_id, dry_run)
    except SetupError as exc:
        print(f"[setup-discord] {exc}", file=sys.stderr)
        return 1
    print(f"Serveur : {guild_name}\nCatégorie : {cfg.discord.category}")
    for slot, cid in ids.items():
        print(f"  {slot:7} -> {cid}")
    if dry_run:
        print("[dry-run] rien n'a été créé ni écrit.")
        return 0
    write_ids(config_path, ids)
    switched = use_discord_channels(config_path)
    print(f"IDs écrits dans {config_path}" + (" ; canal d'alerte basculé sur discord_channels." if switched else "."))
    return 0


def _print_plan(plan: CleanupPlan) -> None:
    if plan.targets:
        print(f"\n{len(plan.targets)} élément(s) visé(s) :")
        for t in plan.targets:
            where = f"  [catégorie : {t.category}]" if t.kind == "salon" else ""
            print(f"  - {'📁' if t.kind == 'categorie' else '#'} {t.name}{where}")
    else:
        print("\nAucun salon ne correspond.")
    if plan.protected:
        print(f"\n{len(plan.protected)} salon(s) correspondent mais sont PROTÉGÉS (FlyDeals / archives), ils ne seront pas touchés :")
        for t in plan.protected:
            print(f"  - {t.name}")


def cmd_delete_channels(cfg: Config, args) -> int:
    token = os.environ.get("DISCORD_BOT_TOKEN")
    if not token:
        print("DISCORD_BOT_TOKEN manquant dans .env", file=sys.stderr)
        return 2
    if args.yes and not sys.stdin.isatty():
        print("--yes exige un vrai terminal interactif : lance cette commande toi-même dans ton terminal.", file=sys.stderr)
        return 2

    def confirm(plan: CleanupPlan) -> bool:
        _print_plan(plan)
        n = len(plan.targets)
        print("\n⚠️  La suppression est DÉFINITIVE : les messages de ces salons seront perdus, sans retour possible.")
        return input(f"Pour confirmer, tape exactement « SUPPRIMER {n} » (autre chose = annuler) : ").strip() == f"SUPPRIMER {n}"

    try:
        guild_name, result = run_cleanup(
            cfg, token, args.guild_id, args.match or [], args.category or [], args.empty_categories,
            confirm if args.yes else None,
        )
    except SetupError as exc:
        print(f"[delete-channels] {exc}", file=sys.stderr)
        return 1

    print(f"\nServeur : {guild_name}")
    if not result.executed:
        if not args.yes:
            _print_plan(result.plan)
            if result.plan.targets:
                print("\nSimulation : rien n'a été supprimé. Pour supprimer, relance la même commande avec --yes.")
        elif result.plan.targets:
            print("Annulé : rien n'a été supprimé.")
        return 0
    print(f"Supprimés : {len(result.deleted)}")
    for target, reason in result.failed:
        print(f"  échec : {target.name} -> {reason}")
    return 1 if result.failed else 0


def cmd_export_site(cfg: Config, db: str, out_dir: str) -> int:
    """Ecrit meta.json / deals.json / live.json pour le site, a partir de l'etat SQLite."""
    vapid_public = ""
    if os.environ.get("VAPID_PRIVATE_KEY"):
        from .webpush import public_key_from_private

        try:
            vapid_public = public_key_from_private(os.environ["VAPID_PRIVATE_KEY"])
        except ValueError as exc:  # une cle mal copiee ne doit pas priver le site de ses donnees
            print(f"[export-site] {exc} -> notifications du site desactivees", file=sys.stderr)
    store = Store(db)
    try:
        counts = site_export.export_site(cfg, store, out_dir, vapid_public=vapid_public)
    finally:
        store.close()
    print(f"Site : {counts['deals.json']} alerte(s), {counts['live.json']} relevé(s) -> {out_dir}"
          + ("" if vapid_public else "  (pas de VAPID_PRIVATE_KEY : notifications du site désactivées)"))
    return 0


def cmd_serve_site(port: int, directory: str) -> int:
    """Sert site/ en local avec les bons types MIME (sous Windows, http.server envoie .js en text/plain
    et le service worker refuse alors de demarrer)."""
    import functools
    import http.server

    class Handler(http.server.SimpleHTTPRequestHandler):
        extensions_map = {
            **http.server.SimpleHTTPRequestHandler.extensions_map,
            ".js": "application/javascript",
            ".webmanifest": "application/manifest+json",
            ".json": "application/json",
        }

    root = Path(directory).resolve()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(Handler, directory=str(root)))
    print(f"Site local : http://localhost:{port}  (Ctrl+C pour arrêter)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def cmd_vapid_keys(env_path: Path) -> int:
    """Cree la paire de cles des notifications du site et range la PRIVEE dans .env (jamais affichee)."""
    from .webpush import generate_vapid, public_key_from_private

    existing = os.environ.get("VAPID_PRIVATE_KEY")
    if existing:
        print("VAPID_PRIVATE_KEY existe déjà dans .env : je la garde (supprime la ligne pour en générer une autre).")
        print("Clé publique :", public_key_from_private(existing))
        return 0
    private, public = generate_vapid()
    with env_path.open("a", encoding="utf-8") as fh:
        fh.write(f"\n# Notifications du site (cree par `python -m flightbot vapid-keys`) - SECRET\nVAPID_PRIVATE_KEY={private}\n")
    print(f"Clé privée ajoutée dans {env_path} (VAPID_PRIVATE_KEY). Copie-la aussi dans les secrets GitHub.")
    print("Clé publique :", public)
    return 0


def cmd_test_notify(cfg: Config, channels: list[str] | None) -> int:
    notifiers, problems = build_notifiers(channels or cfg.channels, os.environ, cfg.discord.channels, cfg.webpush)
    for p in problems:
        print(f"[config] {p}")
    if not notifiers:
        print("Aucun canal utilisable : renseigne .env (voir .env.example).")
        return 2
    deals = sample_deals(cfg)
    code = 0
    for n in notifiers:
        try:
            n.send_text("🧪 Test Flight Deals : ce canal fonctionne. Les exemples qui suivent sont FICTIFS.")
            n.send_deals(deals, cfg)
            print(f"[ok] {n.name}")
        except Exception as exc:
            print(f"[ECHEC] {n.name}: {exc}")
            code = 1
    return code


def cmd_push_test(cfg: Config) -> int:
    """Une seule notif (pas d'offre fictive) a chaque telephone abonne : verifie toute la chaine bot -> iPhone."""
    notifiers, problems = build_notifiers(["webpush"], os.environ, cfg.discord.channels, cfg.webpush)
    for p in problems:
        print(f"[config] {p}")
    if not notifiers:
        return 2
    try:
        notifiers[0].send_text("🧪 Notif de test envoyée par le bot. Si tu la vois, tout marche.", urgent=True)
    except Exception as exc:
        print(f"[ECHEC] {exc}")
        return 1
    print("[ok] notif acceptee par le service push (Apple/Google) pour au moins un appareil")
    return 0


def cmd_trains(cfg: Config, out_dir: str, state_dir: str, dry_run: bool) -> int:
    """TrainDeals : met a jour site/data/trains/ depuis l'open data SNCF et notifie les nouvelles places 0 EUR."""
    from . import trains

    notifier = None
    if not dry_run and "webpush" in cfg.channels:
        notifiers, problems = build_notifiers(["webpush"], os.environ, cfg.discord.channels, cfg.webpush)
        for p in problems:
            log.warning("canal ignore - %s", p)
        notifier = notifiers[0] if notifiers else None
    try:
        res = trains.run(Path(state_dir), Path(out_dir) / "trains", cfg.webpush.site_url, notifier)
    except Exception as exc:  # l'open data indisponible ne doit pas faire echouer le scan des vols
        log.warning("trains : echec (%s)", exc)
        return 1
    print(f"Trains : {res['origins']} gares, {res['trips']} trajets ({'mis a jour' if res['changed'] else 'inchange'}), {res['sent']} notif(s)")
    return 0


def cmd_preview(cfg: Config, out_dir: str) -> int:
    """Ecrit un apercu HTML de l'email (offres fictives) pour juger le design sans rien envoyer."""
    deals = sample_deals(cfg)
    text, body = email_bodies(deals, cfg)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "email.html").write_text(body, encoding="utf-8")
    (out / "email.txt").write_text(f"Sujet : {email_subject(deals, cfg)}\n\n{text}", encoding="utf-8")
    print(f"Apercu ecrit dans {out / 'email.html'}")
    return 0


def cmd_list(cfg: Config) -> int:
    """Liste (en Markdown) les aeroports de depart et toutes les destinations explorees."""
    routes = cfg.routes()
    print("# Aéroports de départ et destinations\n")
    print(f"**{len(cfg.origins)} aéroports de départ × {len(cfg.destinations)} destinations = {len(routes)} routes explorées**\n")
    print("## Départs\n")
    print("| Code | Aéroport | Destinations explorées | Trajet depuis Nancy |")
    print("|---|---|---|---|")
    for code, name in cfg.origins.items():
        kinds = cfg.origin_kinds.get(code, ("short", "long"))
        scope = "toutes" if set(kinds) == {"short", "long"} else ("court/moyen-courrier" if kinds == ("short",) else "long-courrier")
        print(f"| {code} | {name} | {scope} | {cfg.origin_note.get(code, '')} |")
    for kind, title in (("short", "Europe, Maghreb et proche (court/moyen-courrier)"), ("long", "Long-courrier")):
        items = [d for d in cfg.destinations if d.kind == kind]
        print(f"\n## {title} — {len(items)} destinations\n")
        print("| Code | Ville | Prix habituel estimé (A/R) |")
        print("|---|---|---|")
        for d in items:
            print(f"| {d.code} | {d.name} | ~{d.ref_price} € |")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    load_dotenv(Path.cwd() / ".env")

    ap = argparse.ArgumentParser(prog="flightbot", description="Chasse aux vols pas chers et erreurs de tarif.")
    ap.add_argument("command", nargs="?", default="scan",
                    choices=["scan", "test-notify", "push-test", "trains", "list", "preview", "setup-discord", "delete-channels",
                             "export-site", "vapid-keys", "serve-site"])
    ap.add_argument("--port", type=int, default=8765, help="pour serve-site : port local")
    ap.add_argument("--guild-id", help="pour setup-discord / delete-channels : ID du serveur (si le bot est sur plusieurs)")
    ap.add_argument("--match", action="append", metavar="TEXTE",
                    help="pour delete-channels : salons dont le nom contient TEXTE (répétable, ≥ 3 caractères)")
    ap.add_argument("--category", action="append", metavar="TEXTE",
                    help="pour delete-channels : tous les salons des catégories dont le nom contient TEXTE (répétable)")
    ap.add_argument("--empty-categories", action="store_true",
                    help="pour delete-channels : supprime aussi les catégories qui se retrouvent vides")
    ap.add_argument("--yes", action="store_true",
                    help="pour delete-channels : supprime pour de vrai (terminal interactif + confirmation tapée)")
    ap.add_argument("--config", default=os.environ.get("FLIGHTBOT_CONFIG", "config.yaml"))
    ap.add_argument("--db", default=os.environ.get("FLIGHTBOT_DB", "state/flights.db"))
    ap.add_argument("--limit", type=int, help="nombre max de requetes Google (defaut: scan.per_run_limit)")
    ap.add_argument("--dry-run", action="store_true", help="n'envoie aucune alerte, affiche ce qui serait envoye")
    ap.add_argument("--channel", action="append",
                    choices=["discord_channels", "discord_webhook", "discord_dm", "email", "webpush"],
                    help="pour test-notify : limite a ce(s) canal(aux)")
    ap.add_argument("--out", help="pour preview (defaut: preview) / export-site (defaut: site/data) : dossier de sortie")
    ap.add_argument("--periods-only", action="store_true",
                    help="scan : tout le budget sur les periodes de vacances actives (config.yaml `periods`, dates perso)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    # Les libs tierces (primp...) sont bavardes en INFO : on ne garde que flightbot, sauf avec -v.
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("flightbot").setLevel(logging.DEBUG if args.verbose else logging.INFO)
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"Erreur de configuration: {exc}", file=sys.stderr)
        return 2

    if args.command == "test-notify":
        return cmd_test_notify(cfg, args.channel)
    if args.command == "push-test":
        return cmd_push_test(cfg)
    if args.command == "trains":
        return cmd_trains(cfg, args.out or "site/data", str(Path(args.db).parent), args.dry_run)
    if args.command == "list":
        return cmd_list(cfg)
    if args.command == "preview":
        return cmd_preview(cfg, args.out or "preview")
    if args.command == "export-site":
        return cmd_export_site(cfg, args.db, args.out or "site/data")
    if args.command == "vapid-keys":
        return cmd_vapid_keys(Path.cwd() / ".env")
    if args.command == "serve-site":
        return cmd_serve_site(args.port, args.out or "site")
    if args.command == "setup-discord":
        return cmd_setup_discord(cfg, args.config, args.guild_id, args.dry_run)
    if args.command == "delete-channels":
        return cmd_delete_channels(cfg, args)

    notifiers, problems = build_notifiers(cfg.channels, os.environ, cfg.discord.channels, cfg.webpush)
    for p in problems:
        log.warning("canal ignore - %s", p)
    if not notifiers and not args.dry_run:
        print("Aucun canal d'alerte utilisable (voir .env.example). Utilise --dry-run pour tester sans alerte.", file=sys.stderr)
        return 2

    # dates perso reglees dans l'appli (« Mes dates ») : cherchees en plus des periodes de config.yaml
    extra = [p for n in notifiers if hasattr(n, "custom_periods") for p in n.custom_periods()]
    store = Store(args.db)
    client = GoogleFlightsClient(proxy=os.environ.get("FLIGHTBOT_PROXY"))
    try:
        res = run_scan(
            cfg, store, client, notifiers,
            dry_run=args.dry_run,
            limit=args.limit or cfg.scan.per_run_limit,
            extra_periods=extra,
            periods_only=args.periods_only,
        )
    finally:
        store.close()
    print_summary(res, cfg, args.dry_run)
    return 0

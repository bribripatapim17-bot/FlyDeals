# Périodes de vacances : plan d'implémentation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (natif, une seule session à la fois). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal :** périodes de vacances et dates perso cherchées en continu par le bot, étiquetées sur les deals, réglables et notifiables dans l'appli.

**Architecture :** nouveau module `periods.py` (résolution des fenêtres, appartenance d'un voyage). Le planner y pioche une part du budget. Les deals reçoivent leurs périodes à l'export et à la notif. Les prefs de l'appareil ajoutent catégories, dates perso, budget max et direct.

**Tech stack :** Python 3 + pytest, PWA vanilla JS.

**Spec :** `docs/superpowers/specs/2026-11-28-periodes-vacances-design.md`

## Global Constraints
- Branche `v2` locale : **pas de commit ni de push** sans accord de Martin (les étapes « commit » sont remplacées par « tests verts »).
- Prefs sans `periods`, `custom`, `maxPrice` ou `direct` : même comportement qu'avant.
- Rythme Google inchangé (`scan.per_run_limit`).
- Fichiers `site/*.js` écrits en UTF-8 (outil Write/Edit), `VERSION` du service worker incrémentée.

## Review Focus
- Fenêtre à cheval sur deux années (`12-28` → `01-03`) : le 30/12 → 03/01 appartient à la période (test `test_cross_year_window`).
- Période déjà commencée : les départs restent ≥ J+min_lead (test `test_active_clamps_to_min_lead`).
- Période trop lointaine (> max_lead) ou trop courte pour le plus petit séjour : ignorée (test `test_active_skips_unreachable`).
- Dates perso invalides envoyées par un téléphone (`to` avant `from`, texte) : ignorées sans planter (test `test_prefs_custom_sanitized`).
- Prix des tâches de période jamais dans l'historique (test `test_period_tasks_not_in_history`).

---

### Task 1 : module `periods.py` + config
**Files :** create `src/flightbot/periods.py`, modify `src/flightbot/config.py`, `config.yaml` ; test `tests/test_periods.py`

**Interfaces (produit) :**
- `@dataclass Period(id: str, name: str, emoji: str, start: str, end: str, stays: list[int])` : `start`/`end` en `MM-DD` (récurrent) ou `YYYY-MM-DD` (absolu).
- `@dataclass Periods(share: float = 0.35, max_lead_days: int = 330, list: list[Period], custom: list[Period])` dans `Config.periods`.
- `@dataclass Window(period: Period, first: date, last: date)` : `first` = premier départ, `last` = dernier retour.
- `active_windows(cfg, today, extra: list[Period] = ()) -> list[Window]`
- `periods_of(windows, depart, ret) -> list[Window]` : départ ≥ first et retour ≤ last.
- `custom_period(start, end, idx) -> Period | None` : id `perso-<idx>`, nom « Mes dates », emoji 📅, séjours 3, 5, 7, 10 et 14 limités à la fenêtre.

- [ ] Tests : `test_cross_year_window`, `test_active_clamps_to_min_lead`, `test_active_skips_unreachable`, `test_absolute_custom_window`, `test_config_periods_parsed`, `test_unknown_period_key_rejected`
- [ ] Implémentation et tests verts

### Task 2 : planner et scan
**Files :** modify `planner.py`, `cli.py` ; tests `tests/test_planner_store_links.py`, `tests/test_scan_notify.py`

**Interfaces :**
- `Task.period: str | None = None` (`field(compare=False)`, pas dans `key`)
- `pick(cfg, store, limit, today, now, rng=None, windows=None, share=None)` : la probabilité `share` (défaut `cfg.periods.share`) d'une date de période
- `period_task(origin, dest, kind, window, rng, today, cfg) -> Task | None`
- `neighbors` : une tâche de période reste dans sa fenêtre
- `run_scan(..., extra_periods=(), periods_only=False)` : `record_price` est faux pour les tâches de période
- CLI : `--periods-only`. Les dates perso sont lues depuis les abonnements du notifier web push, via `WebPushNotifier.custom_periods()`.

- [ ] Tests : `test_pick_uses_period_share`, `test_neighbors_stay_in_window`, `test_period_tasks_not_in_history`, `test_periods_only`
- [ ] Implémentation et tests verts

### Task 3 : étiquetage, notifs, prefs
**Files :** modify `webpush.py`, `notify.py`, `site_export.py`, `functions/_lib.js` ; tests `tests/test_site_webpush.py`

**Interfaces :**
- prefs `periods: [id]`, `custom: [{from, to}]` (3 maximum, dates ISO valides), `maxPrice: int | None`, `direct: bool`
- `wants(sub, deal, settings, windows=())` : un deal dans une période cochée ou une date perso passe outre `tiers` ; ensuite `maxPrice` et `direct` filtrent
- le titre de la notif est préfixé « emoji Nom · » si le deal tombe dans une période
- `deal_to_dict` ajoute `periods: [{id, name, emoji}]`
- `export_site` écrit `periods.json` : `[{id, name, emoji, first, last, best: [obs…]}]`

- [ ] Tests : `test_prefs_custom_sanitized`, `test_wants_period_overrides_tier`, `test_wants_max_price_direct`, `test_notification_period_prefix`, `test_export_periods_json`
- [ ] Implémentation et tests verts

### Task 4 : appli (site)
**Files :** modify `site/app.js`, `site/index.html`, `site/styles.css`, `site/sw.js`

- [ ] Onglet Avions : bloc « Périodes » (une puce par période, les moins chers trouvés) et badge de période sur les cartes
- [ ] Réglages : interrupteurs pour les catégories, « Mes dates » (2 × input date, ajouter/supprimer, 3 maximum), « Budget max » (nombre) et « Vols directs seulement »
- [ ] `prefsForCode` envoie les nouveaux champs. `DEFAULT_PREFS` est migré.
- [ ] Vérifier dans l'aperçu `flydeals-v2-site` : pas d'erreur console, affichage mobile 375 px

### Task 5 : destinations monde et vérification finale
- [ ] Ajouter ~17 destinations long-courrier à `config.yaml`
- [ ] Tests : tout `pytest -q` vert. Lancer `scan --dry-run --periods-only --limit 3` (vraies requêtes Google), puis `export-site`.

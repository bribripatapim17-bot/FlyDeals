# FlyDeals — notes pour Claude

Bot Python qui repère les vols pas chers / erreurs de tarif (Google Flights) au départ des aéroports à ≤ 4 h de Nancy, et prévient sur Discord + notifications de la PWA. L'utilisateur parle français : répondre en français, simplement.

## Commandes

- Tests : `.venv/Scripts/python.exe -m pytest -q` (relancés automatiquement après chaque modif de `src/` ou `tests/` par un hook)
- Scan local sans alerte : `.venv/Scripts/python.exe -m flightbot --dry-run --limit 10`
- Notif de test au téléphone : `/test-push` ; état du dernier scan cloud : `/etat-bot`
- Site en local : preview `flydeals-site` (port 8766) — ne pas utiliser `python -m http.server` (mauvais type MIME pour .js sous Windows)

## Où tourne quoi

- Cloud : GitHub Actions `bribripatapim17-bot/FlyDeals`, `.github/workflows/scan.yml`, toutes les 2 h, 45 requêtes, état SQLite gardé via `actions/cache`.
- Secrets = **Environment secrets** de l'environnement GitHub nommé `DISCORD_BOT_TOKEN` (pas des repository secrets).
- Site : Cloudflare Pages, projet `flydeals`, https://flydeals-2ho.pages.dev, publié par le workflow (`site/` + `site/data/` exporté).
- La tâche planifiée Windows locale est désactivée : un seul mode à la fois, sinon doublons d'alertes.

## TrainDeals (mode Trains de la même appli)

- `src/flightbot/trains.py` + `site/trains.js` : trains au départ des ~40 grandes gares de France (`trains.ORIGINS`) d'après l'open data SNCF (`tgvmax` = places MAX JEUNE à 0 €, `tarifs-tgv-inoui-ouigo` / `tarifs-intercites` = fourchettes de prix). Mis à jour par la SNCF chaque matin ; le bot ne retélécharge que si `data_processed` change.
- Sortie : `site/data/trains/index.json` (les gares) + `site/data/trains/<id>.json` (une par gare, Paris ≈ 4 Mo). Correspondances 0 € seulement via Paris. État : `state/trains_v2.json` + `state/trains_seen_v2.json` (l'état v1 Nancy n'est pas relu, donc pas d'avalanche au passage en v2).
- Commande : `.venv/Scripts/python.exe -m flightbot trains --dry-run --out site/data` (~1 min, ~175 000 trajets). Notifs : seulement les places 0 € apparues depuis le passage précédent, pour les téléphones qui ont activé `prefs.trains.max`, et seulement pour leur gare `prefs.trains.origin` (absente = `nancy`, les téléphones de la v1).
- Branche `v2` (dossier `Desktop/flydeals-v2`, worktree git) : la v1 Nancy tourne toujours depuis `main`. Ne rien pousser ni déployer depuis `v2` sans accord.
- Pas de prix payants en direct : SNCF Connect et Trainline sont protégés anti-robots (DataDome) — ne pas les scraper.

## Périodes de vacances (v2)

- `src/flightbot/periods.py` + `config.yaml` `periods:` (New Year, Christmas, Winter, Spring, Summer, Autumn Deals ; `MM-JJ` = chaque année, `AAAA-MM-JJ` = une fois). `share` (35 %) des requêtes de chaque passage tire sa date DANS une période active, jusqu'à `max_lead_days` (330). Les prix de ces dates n'entrent pas dans l'historique (`record_price=False`).
- Les deals sont étiquetés (`Deal.periods`, `deals.json` → `periods`) ; `site/data/periods.json` = meilleurs prix par période (7 jours). Notifs : prefs `periods` (catégories : passent outre les niveaux), `custom` (« Mes dates », 3 max, que le bot cherche aussi), `maxPrice`, `direct`.
- Scan ciblé : `.venv/Scripts/python.exe -m flightbot --dry-run --periods-only --limit 10`.
- Spec et plan : `docs/superpowers/specs|plans/2026-11-28-periodes-vacances*`.

## Registre des téléphones

- `functions/api/subscribe.js` (appli) et `functions/api/subscriptions.js` (bot, clé dérivée de VAPID_PRIVATE_KEY) sur Cloudflare KV `flydeals-subs`. Le jeton `CLOUDFLARE_API_TOKEN` doit avoir « Workers KV Storage: Edit », sinon le workflow avertit et le bot retombe sur le secret WEBPUSH_SUBSCRIPTIONS.

## Pièges connus

- Ne jamais lire ni afficher `.env` ou un secret (un hook bloque `.env`). Ne jamais créer de compte ni saisir de token à la place de l'utilisateur.
- `WEBPUSH_SUBSCRIPTIONS` : le code copié depuis l'iPhone est souvent abîmé par un chat (guillemets typographiques, coupures). Passer par un fichier texte, jamais par le chat. Après une réinstallation de l'appli, l'abonnement change : celui du `.env` local peut être périmé, le secret GitHub fait foi.
- « Accepté par le service push » ne prouve pas la réception (Apple a accepté des notifs jamais affichées). Comparer l'empreinte `…xxxxxx` des logs avec la fin de l'adresse push affichée dans l'appli.
- Discord : champ d'embed ≤ 1024 caractères, ≤ 10 embeds et ~6000 caractères par message.
- PowerShell 5.1 écrit en ANSI par défaut : écrire les fichiers (surtout `site/*.js`) avec l'outil Write ou en UTF-8 explicite.
- Jackpot (`error`) seulement sur une route avec historique propre ; sinon rétrogradé en gros deal. Les prix des relances « dates voisines » n'entrent pas dans l'historique.
- Le service worker (`site/sw.js`) est en « réseau d'abord » : changer `VERSION` quand on modifie le shell de l'appli.

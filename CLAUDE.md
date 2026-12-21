# FlyDeals — notes pour Claude

Bot Python qui repère les vols pas chers / erreurs de tarif (Google Flights) au départ des aéroports à ≤ 4 h de Nancy, et prévient sur Discord + notifications de la PWA. L'utilisateur parle français : répondre en français, simplement.

## Commandes

- Tests : `.venv/Scripts/python.exe -m pytest -q` (relancés automatiquement après chaque modif de `src/` ou `tests/` par un hook)
- Scan local sans alerte : `.venv/Scripts/python.exe -m flightbot --dry-run --limit 10`
- Notif de test au téléphone : `/test-push` ; état du dernier scan cloud : `/etat-bot`
- Site en local : preview `flydeals-site` (port 8766) — ne pas utiliser `python -m http.server` (mauvais type MIME pour .js sous Windows)

## Où tourne quoi

- Cloud : GitHub Actions `bribripatapim17-bot/FlyDeals`, `.github/workflows/scan.yml`, toutes les heures, 150 requêtes (depuis le 07/12) (dépôt public depuis le 30/11 : minutes illimitées). Lancé à hh:07 par le worker Cloudflare `flydeals-cron` (`cron-worker/`, secret GH_TOKEN = jeton GitHub « Actions: write » qui expire dans 1 an) ; le cron GitHub (toutes les 6 h) n'est qu'un secours, état SQLite gardé via `actions/cache`.
- Secrets = **Environment secrets** de l'environnement GitHub nommé `DISCORD_BOT_TOKEN` (pas des repository secrets).
- Site : Cloudflare Pages, projet `flydeals`, https://flydeals-2ho.pages.dev, publié par le workflow (`site/` + `site/data/` exporté).
- La tâche planifiée Windows locale est désactivée : un seul mode à la fois, sinon doublons d'alertes.

## TrainDeals (mode Trains de la même appli)

- `src/flightbot/trains.py` + `site/trains.js` : trains au départ de **toutes les gares de France** (~285, Nancy par défaut ; gares étrangères exclues via `origine_iata`) d'après l'open data SNCF (`tgvmax` = places MAX JEUNE à 0 €, `tarifs-tgv-inoui-ouigo` / `tarifs-intercites` = fourchettes de prix). Mis à jour par la SNCF chaque matin ; le bot ne retélécharge que si `data_processed` change.
- Commande : `.venv/Scripts/python.exe -m flightbot trains --dry-run --out site/data` (~1 min, ~42 Mo : `site/data/trains/<gare>.json` + `index.json`, et `trains.json` = Nancy pour les anciennes versions de l'appli ; copie en cache dans `state/trains_site/`). Notifs : seulement les places 0 € apparues depuis le passage précédent, pour les téléphones qui ont activé `prefs.trains.max`, et seulement pour la gare choisie dans l'appli (`prefs.trains.from`, vide = Nancy).
- L'alerte « scan interrompu » (Google bloque) part seulement sur Discord #radar, jamais sur le téléphone (demande du 21/12).
- Pas de prix payants en direct : SNCF Connect et Trainline sont protégés anti-robots (DataDome) — ne pas les scraper.

## Registre des téléphones

- `functions/api/subscribe.js` (appli) et `functions/api/subscriptions.js` (bot, clé dérivée de VAPID_PRIVATE_KEY) sur Cloudflare KV `flydeals-subs`. Le jeton `CLOUDFLARE_API_TOKEN` doit avoir « Workers KV Storage: Edit », sinon le workflow avertit et le bot retombe sur le secret WEBPUSH_SUBSCRIPTIONS.

## Pièges connus

- Ne jamais lire ni afficher `.env` ou un secret (un hook bloque `.env`). Ne jamais créer de compte ni saisir de token à la place de l'utilisateur.
- `WEBPUSH_SUBSCRIPTIONS` : le code copié depuis l'iPhone est souvent abîmé par un chat (guillemets typographiques, coupures). Passer par un fichier texte, jamais par le chat. Après une réinstallation de l'appli, l'abonnement change : celui du `.env` local peut être périmé, le secret GitHub fait foi.
- « Accepté par le service push » ne prouve pas la réception (Apple a accepté des notifs jamais affichées). Comparer l'empreinte `…xxxxxx` des logs avec la fin de l'adresse push affichée dans l'appli.
- Discord : champ d'embed ≤ 1024 caractères, ≤ 10 embeds et ~6000 caractères par message.
- PowerShell 5.1 écrit en ANSI par défaut : écrire les fichiers (surtout `site/*.js`) avec l'outil Write ou en UTF-8 explicite.
- Jackpot (`error`) seulement à −70 % et plus, sur une route avec historique propre d'au moins 15 relevés (`thresholds.error_min_samples`) ; sinon rétrogradé en gros deal (durci le 01/12 : trop de promos easyJet/Ryanair à −63 % classées jackpot). Les prix des relances « dates voisines » n'entrent pas dans l'historique.
- Le service worker (`site/sw.js`) est en « réseau d'abord » : changer `VERSION` quand on modifie le shell de l'appli.

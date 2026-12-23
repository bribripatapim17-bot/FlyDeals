# ✈️ FlyDeals

Un bot qui cherche tout seul les vols les moins chers (et les **erreurs de tarif**) depuis **16 aéroports à ≤ 4 h de route de Nancy** vers **40 destinations**, et poste les bons plans sur **Discord** (un salon par niveau) et/ou par **email**. Pas de site web : tout arrive dans tes notifications.

Chaque alerte regroupe une route et propose **plusieurs dates** (jusqu'à 5), avec le prix, le % de réduction vs le prix habituel, la compagnie, et un **lien Skyscanner pré-rempli par date** (+ un lien Google Flights).

> **Honnêteté sur les données** : Skyscanner n'a pas d'API publique, et l'API gratuite d'Amadeus a fermé en juillet 2026. Les prix viennent donc de **Google Flights** (scraping non officiel, usage perso, volume faible). Skyscanner sert à comparer/réserver. Les vraies erreurs de tarif sont rares et durent de quelques minutes à quelques heures : **re-vérifie toujours le prix avant de réserver**.

📋 Liste complète des aéroports et destinations : [LISTE_AEROPORTS_ET_DESTINATIONS.md](LISTE_AEROPORTS_ET_DESTINATIONS.md) (ou `python -m flightbot list`).

## Les 3 niveaux d'alerte

| Salon Discord | Niveau | Réduction vs prix habituel |
|---|---|---|
| 🟢 `bonnes-affaires` | Bonne affaire | 25 à 42 % |
| 🔥 `gros-deals` | Gros deal | 42 à 70 % |
| 🚨 `jackpot-à-ne-pas-rater` | **Jackpot** : erreur de tarif probable | 70 % et plus, sur une route avec au moins 15 relevés (+ mention @toi) |
| 🛰️ `radar` | Infos techniques du bot (scan bloqué…) | — |

Seuils réglables dans `config.yaml` (`thresholds:`). Tant que le prix « habituel » n'est qu'une de mes estimations (premiers jours), il faut ≥ 40 % pour être alerté, et **le niveau jackpot (avec mention @toi) est réservé aux routes « calibrées »** : au moins 8 prix relevés sur CETTE route. Une estimation, ou une médiane qui mélange toutes les origines vers une destination, plafonne à « gros deal ».

## 💶 Gagner de l'argent avec FlyDeals (liens affiliés + canal Telegram)

Deux réglages, tous deux facultatifs (sans eux, rien ne change) :

1. **Liens affiliés Aviasales** : crée un compte gratuit sur [travelpayouts.com](https://www.travelpayouts.com/), rejoins le programme Aviasales et copie ton **marker** (Profil). Dans GitHub → *Settings → Secrets and variables → Actions → Variables* → `TRAVELPAYOUTS_MARKER`. Tous les boutons « Réserver » (Discord, email, site, Telegram) passent alors par Aviasales : ~1,1 à 1,3 % du prix du billet te revient, cookie 30 jours. Sans marker : liens Skyscanner comme avant.
2. **Canal Telegram public** : crée un canal public (ex. `@flydeals_nancy`), puis un bot avec [@BotFather](https://t.me/BotFather) (`/newbot`), et ajoute ce bot comme **administrateur** du canal. Dans l'environnement GitHub `DISCORD_BOT_TOKEN`, ajoute les secrets `TELEGRAM_BOT_TOKEN` et `TELEGRAM_CHANNEL` (`@flydeals_nancy`). Option : variable `TELEGRAM_MIN_TIER` (`good` par défaut, `great` pour moins de messages). Les offres fictives et les infos techniques ne partent jamais sur le canal.

Le plan d'action complet (contenu TikTok/Instagram, croissance) est dans le fil Claude « Créer un revenu passif ».

## 📱 Le site FlyDeals (appli sur l'écran d'accueil)

Le dossier `site/` est une appli web (PWA) : bons plans avec filtres (départ, destination, niveau, tri), flux **En direct** des derniers prix relevés, état de calibration du bot, et **notifications gratuites** sur ton téléphone. Elle est publiée sur **Cloudflare Pages** par le workflow GitHub, à chaque scan.

**Mise en place (une seule fois) :**
1. Crée un compte gratuit sur [dash.cloudflare.com](https://dash.cloudflare.com/sign-up). Note ton **Account ID** (colonne de droite de la page d'accueil, ou *Workers & Pages*).
2. *My Profile → API Tokens → Create Token → Custom token* : permission **Account → Cloudflare Pages → Edit**. Copie le jeton.
3. Dans GitHub → *Settings → Environments → DISCORD_BOT_TOKEN* → *Add environment secret* : `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, et `VAPID_PRIVATE_KEY` (la ligne du même nom dans ton `.env`, créée par `python -m flightbot vapid-keys`).
4. Lance le workflow (*Actions → scan-flights → Run workflow*). L'adresse du site s'affiche dans l'étape « Publier le site » (normalement `https://flydeals.pages.dev`). Si elle est différente, mets-la dans `webpush.site_url` de `config.yaml`.

**Sur l'iPhone :** ouvre le site dans Safari → *Partager* → *Sur l'écran d'accueil*. Ouvre FlyDeals depuis l'icône → *Réglages* → *Activer les notifications* → *Copier mon code*, puis colle-le dans le secret GitHub `WEBPUSH_SUBSCRIPTIONS` (même environnement). C'est tout : chaque nouvelle annonce t'arrive en notification, et la toucher ouvre la carte correspondante. Plusieurs appareils : `[code1, code2]`.

Aperçu local : `.\.venv\Scripts\python -m flightbot export-site` puis `.\.venv\Scripts\python -m flightbot serve-site` et ouvre <http://localhost:8765> (pas `python -m http.server` : sous Windows il envoie les `.js` avec le mauvais type et l'appli ne démarre pas).

## 1. Installation (Windows)

```powershell
cd C:\Users\Aznomy\Desktop\flight-deals-bot
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev]"
copy .env.example .env      # puis remplis .env (étape 2)
```

Test sans rien envoyer (vraies requêtes Google, aucune alerte) :

```powershell
.\run_local.ps1 -DryRun -Limit 12
```

## 2. Brancher Discord (le bot « Fly Deals »)

1. Mets le token du bot dans `.env` (`DISCORD_BOT_TOKEN`, [discord.com/developers/applications](https://discord.com/developers/applications) → ton application → Bot → *Reset Token*) et ton identifiant dans `DISCORD_USER_ID` (Discord → Paramètres → Avancé → Mode développeur, puis clic droit sur ton profil → *Copier l'identifiant*).
2. Invite le bot sur ton serveur. Le lien exact s'affiche avec :
   ```powershell
   .\.venv\Scripts\python -m flightbot setup-discord
   ```
3. Relance la même commande : elle **crée la catégorie `✈️ FLYDEALS` avec les 4 salons** (sans toucher au reste du serveur), écrit leurs IDs dans `config.yaml` et bascule l'envoi sur ces salons. Elle est relançable sans risque (pas de doublons ; `--dry-run` pour voir sans créer).
4. Teste : `.\.venv\Scripts\python -m flightbot test-notify` envoie 3 offres **FICTIVES** (une par niveau, marquées « 🧪 EXEMPLE FICTIF »).

**Faire le ménage sur le serveur** — le plus simple : **double-clique sur `menage-discord.bat`** (dans le dossier du projet) ; il te demande les mots à chercher, te montre la liste (simulation), puis te demande « OUI » avant de supprimer. En ligne de commande (à lancer toi-même, dans ton terminal) :

```powershell
# 1. Simulation (ne fait que lire) : montre ce qui serait supprimé
.\.venv\Scripts\python -m flightbot delete-channels --match nike --match fnac --empty-categories
# 2. Pour supprimer pour de vrai : même commande + --yes, puis tape « SUPPRIMER <nombre> » quand on te le demande
.\.venv\Scripts\python -m flightbot delete-channels --match nike --match fnac --empty-categories --yes
```

`--match <texte>` vise les salons dont le nom contient le texte (≥ 3 caractères, sans tenir compte des accents ni des emojis), `--category <texte>` vise tous les salons d'une catégorie, `--empty-categories` supprime aussi les catégories qui se retrouvent vides. Garde-fous : simulation par défaut, `--yes` exige un vrai terminal et la phrase tapée à la main, et les salons FlyDeals et la catégorie d'archives sont **intouchables**. La suppression est définitive (messages perdus).

Autres canaux possibles (`channels:` dans `config.yaml`) : `discord_webhook` (un seul salon via un webhook), `discord_dm` (MP du bot), `email` (Gmail : `SMTP_USER`, `SMTP_APP_PASSWORD` = *mot de passe d'application* Google, `EMAIL_TO`). Un canal dont les secrets manquent est ignoré avec un avertissement.

```powershell
.\.venv\Scripts\python -m flightbot preview     # aperçu HTML de l'email -> preview\email.html
```

## 3. Lancer

| Besoin | Commande |
|---|---|
| Un scan maintenant (envoie les alertes) | `.\run_local.ps1` |
| Simulation | `.\run_local.ps1 -DryRun` |
| Automatique **toutes les heures** (tâche planifiée Windows) | `.\setup_task.ps1` (`-EveryHours 2`, `-Remove`) |
| Logs | `logs\scan-AAAA-MM-JJ.log` |

La tâche planifiée ne tourne que quand le PC est allumé et ta session ouverte. Son IP résidentielle est la mieux acceptée par Google : c'est le mode le plus fiable.

## 4. Hébergement cloud (PC éteint)

### Option A — GitHub Actions (déjà prête, gratuit, aucun « keep-alive » à gérer)

Le workflow `.github/workflows/scan.yml` se réveille **tout seul toutes les 2 h** (pas de serveur qui s'endort, donc pas besoin d'UptimeRobot). Mise en place :

1. Dépôt → *Settings → Secrets and variables → Actions → New repository secret* : `DISCORD_BOT_TOKEN` et `DISCORD_USER_ID` (+ `SMTP_USER`, `SMTP_APP_PASSWORD`, `EMAIL_TO` pour l'email, `FLIGHTBOT_PROXY` si Google bloque).
2. **Premier test** : onglet *Actions → scan-flights → Run workflow*, coche *Dry-run* (aucun secret nécessaire). Le log dit si Google laisse passer les serveurs de GitHub.
3. Si c'est bon : le scan réel tourne seul. Sans le secret `DISCORD_BOT_TOKEN`, il est simplement sauté (pas d'échec).

Limites : le quota gratuit d'un dépôt **privé** est de 2 000 min/mois, d'où 45 requêtes toutes les 2 h (≈ 540/jour, contre ≈ 1 400 en local). Dépôt public = minutes illimitées (alors `cron: "7 * * * *"` et 60 requêtes). L'historique de prix et l'anti-doublon sont conservés via le cache GitHub. GitHub peut retarder un cron de quelques minutes.

> ⚠️ **Local + cloud en même temps = doublons d'alertes** (l'état n'est pas partagé). Quand le cloud tourne bien, désactive la tâche locale : `.\setup_task.ps1 -Remove`.
> ⚠️ Google bloque plus facilement les IP de datacenters (GitHub, Render…) que ton IP de maison. Si tu reçois « scan interrompu » dans `🛰️ radar`, garde le mode local ou renseigne `FLIGHTBOT_PROXY`.

### Option B — Render + UptimeRobot (si GitHub est bloqué par Google)

Possible, mais moins bien : Render gratuit endort le service après 15 min sans visite (UptimeRobot le réveille en le pingant toutes les 5 min), son disque est **éphémère** (l'historique de prix serait perdu à chaque redémarrage sans base externe), et ses IP sont aussi des IP de datacenter. À ne faire que si l'option A est bloquée ; il faudrait alors ajouter un mini-serveur `/health` et une base externe.

## 5. Les aéroports de départ (≤ 4 h de Nancy)

J'ai listé tous les aéroports plausibles autour de Nancy, estimé le trajet (sources web pour LUX, SXB, BSL, FRA, BRU ; calcul pour les autres, ± 20 min), puis **testé en vrai** lesquels ont des vols sur Google.

| Résultat du test | Aéroports |
|---|---|
| ✅ **Réseau complet**, scannés vers les 40 destinations | LUX, BSL, STR, FRA, CDG, ORY, ZRH, CGN, BRU, LYS, GVA, DUS |
| 🟡 **Réseau limité** (surtout low-cost), scannés vers les 23 destinations court/moyen-courrier | SXB, FKB, CRL, BVA |
| ❌ **Aucun vol** trouvé, non scannés (lignes commentées dans `config.yaml`) | ETZ (Metz-Nancy), SCN (Sarrebruck), HHN (Hahn), LGG (Liège), LIL (Lille), DIJ (Dijon) |

→ **572 routes** à surveiller. Pour en ajouter/retirer, édite `origins:` dans `config.yaml`.

## 6. Fréquence de scan

Une erreur de tarif dure **de quelques minutes à quelques heures** ; les tarifs bougent plusieurs fois par jour. Mais **le facteur limitant est la couverture** : on ne peut pas interroger 572 routes × des centaines de dates sans se faire bloquer par Google. Donc :

- **Local : 60 requêtes par heure** (≈ 1 400/jour), 2–5 s entre chaque : régulier, doux pour Google ; les alertes partent quelques minutes après la détection.
- Chaque passage visite les routes **les moins récemment vues** avec **une date au hasard** : une erreur de tarif touche en général plein de dates, un échantillon suffit à la repérer.
- Les routes **long-courrier** sont revisitées environ **toutes les 12 h**, les courtes **toutes les 24 h**. Une route sans aucune offre est revisitée 4× moins souvent.
- Dès qu'un prix est intéressant, le bot **re-scanne les dates voisines** (±2/±5 jours, autres durées) : c'est ce qui donne **plusieurs dates** dans l'alerte.

Aucune clé d'API à gérer : Google Flights n'en demande pas.

## 7. Comment ça détecte un bon plan

1. Le meilleur prix de la route est comparé à un **prix habituel** : médiane observée de la route (dès 8 relevés), sinon médiane de la destination (dès 15 relevés, toutes origines), sinon l'estimation `ref_price` de `config.yaml`. Seules les dates tirées au hasard alimentent l'historique (pas les dates voisines, choisies *parce qu'elles sont bon marché*).
2. Niveau selon le % sous l'habituel (voir le tableau en haut), avec une économie minimale (40 € court / 120 € long).
3. Anti-spam : **une alerte par route** ; même route ré-alertée seulement après 24 h ou si le prix baisse encore de ≥ 10 % ; 8 routes max par passage ; si Google bloque, une seule alerte « scan interrompu » toutes les 12 h dans `🛰️ radar`.

## 8. Régler à ta façon (`config.yaml`)

- `origins` / `destinations` : ajoute ou retire des codes IATA ; `kinds: [short]` limite un aéroport au court/moyen-courrier ; `ref_price` = ton idée du prix normal A/R.
- `thresholds` : sois plus sélectif (`good_pct: 35`) ou plus bavard (`good_pct: 15`).
- `filters.max_stops` : 0 pour direct uniquement, 1, 2…
- `alerts.max_dates` : nombre de dates proposées par alerte.

## 9. Développement

```powershell
.\.venv\Scripts\python -m pytest -q
```

Code dans `src/flightbot/` : `search.py` (Google Flights + consentement « Tout refuser »), `planner.py` (choix des routes/dates), `analyze.py`, `store.py` (SQLite), `notify.py` (Discord/email), `discord_setup.py` (création des salons), `links.py`, `cli.py`.

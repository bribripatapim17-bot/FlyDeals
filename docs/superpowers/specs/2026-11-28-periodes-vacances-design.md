# Périodes de vacances et dates perso (FlyDeals v2, local)

## Pourquoi
Martin veut des vols pas chers pour des périodes précises (Nouvel An, été, hiver, printemps…) ou ses propres dates, vers n'importe où dans le monde, sans perdre la veille continue des bons plans. C'est une **option en plus**, réglable dans l'appli, avec des catégories de notification dédiées (« Summer Deals », « New Year Deals »…).

## Constat (code actuel)
- `planner.random_task` tire une date au hasard dans [J+7, J+150] : l'été prochain (≈ J+215) n'est jamais cherché, le Nouvel An rarement.
- Destinations = liste fixe de ~40 villes (3 aux USA).
- Les préférences de l'appli (`prefs`) ne filtrent que les notifications ; le bot décide seul quoi chercher.

## Approches envisagées
1. **Part du budget réservée aux périodes (choisie)** : à chaque passage, une partie des requêtes (`periods.share`, 35 % par défaut) tire sa date DANS une période active au lieu du hasard. La veille normale continue avec le reste. Simple, pas de nouvelle source, marche avec Google Flights.
2. Scan séparé « à la demande » par période : rapide à lire mais pas de veille, et grosse rafale de requêtes Google (risque de blocage).
3. Passer par Travelpayouts (« le moins cher depuis X en juillet ») : idéal mais bloqué tant que le compte n'existe pas. À brancher plus tard sur la même notion de période.

## Conception
- **config.yaml `periods:`** : `share`, `max_lead_days` (330, Google vend ~11 mois à l'avance), `list` de périodes récurrentes (`id`, `name`, `emoji`, `from`/`to` en `MM-JJ`, `stays`) et `custom` (dates absolues `AAAA-MM-JJ`). Règle : un voyage appartient à une période s'il part le `from` ou après et revient le `to` ou avant. Fenêtres à cheval sur deux années gérées (`12-28` → `01-03`).
- Périodes fournies : New Year Deals (28/12 → 03/01, séjours 4-6 j, donc le 31 au soir toujours inclus), Christmas Deals (19/12 → 04/01), Winter Deals (06/02 → 08/03), Spring Deals (03/04 → 03/05), Summer Deals (03/07 → 31/08, séjours 7-21 j), Autumn Deals / Toussaint (17/10 → 02/11). Dates approximatives des vacances scolaires (toutes zones).
- **Planner** : `active_periods(cfg, today, extra)` résout la prochaine occurrence de chaque période dans [J+min_lead, J+max_lead]. Dans `pick`, chaque route choisie a une probabilité `share` de prendre une date de période (période tirée au hasard, séjour tiré dans `stays` de la période). `Task` porte un champ `period` (hors clé). `neighbors` garde la période et reste dans sa fenêtre.
- **Historique** : les prix des tâches de période n'entrent pas dans l'historique (comme les dates voisines), pour que le « prix habituel » reste celui des dates au hasard. Une période chère n'efface donc pas les vrais bons plans.
- **Étiquetage** : tout deal (quelle que soit son origine) reçoit les périodes qu'il couvre (`periods_of(depart, ret)`). Exporté dans `deals.json` (`periods`), affiché en badge, ajouté au titre de la notif (« 🌞 Summer Deals · … ») et dans l'embed Discord (texte seulement : pas de nouveau salon, la v2 est locale).
- **Notifications (prefs de l'appareil)** :
  - `periods: [ids]` : catégories activées. Un deal dans une période activée est notifié **même en simple bonne affaire**.
  - `custom: [{from, to}]` (max 3) : « Mes dates ». Le bot ajoute ces fenêtres aux périodes à chercher, et notifie l'appareil pour tout deal dedans.
  - `maxPrice` (budget max, €) et `direct` (vols directs seulement) : idées en plus, filtrent les notifs.
- **Site** : `periods.json` (prochaines occurrences + meilleurs prix relevés par période, une ligne par destination, 7 derniers jours) ; onglet Avions : bloc « Périodes » avec puce par période et les moins chers trouvés ; Réglages : section « Périodes de vacances » (interrupteurs), « Mes dates » (deux champs date), « Budget max », « Vols directs seulement ».
- **Destinations monde** : + ~15 destinations long-courrier (USA : San Francisco, Chicago, Orlando, Las Vegas, Boston, Washington, Honolulu ; et Rio, Buenos Aires, Mexico, Le Cap, Sydney, Hanoï, Phuket, Maldives, Cap-Vert…), prix de référence estimés (remplacés par l'historique ensuite).
- **CLI** : `--periods-only` sur le scan = tout le budget sur les périodes (pour une recherche ciblée en local).

## Non-objectifs
- Pas de nouvelle source de prix (Travelpayouts plus tard).
- Pas de nombre de voyageurs (Google affiche le prix pour 1 adulte).
- Rien de poussé ni déployé : branche `v2` locale.

## Contraintes
- Rythme Google inchangé (`per_run_limit`), pas de rafale.
- Anciens téléphones (prefs sans `periods`) : comportement identique à avant.
- Tests existants verts + nouveaux tests.

# Spécification technique — Agent IA d'analyse de paris sportifs (football)

**Version** : 2.0
**Date** : 09 juillet 2026
**Destinataire** : agent de codage IA / harness d'implémentation
**Changement majeur depuis la v1.0** : suppression de toute collecte automatisée directe sur betpawa (scraping ou capture d'écran pilotée par agent). Remplacée par un flux où l'utilisateur lui-même consulte betpawa, sélectionne les matchs/marchés qui l'intéressent, et uploade ses propres captures d'écran. Un agent de vision extrait ensuite les données structurées à partir de ces captures. Ce changement fait suite à la vérification des CGU de betpawa, qui interdisent explicitement l'accès automatisé au site (scripts, bots, IA), quelle que soit la technique utilisée et indépendamment de l'échelle (usage personnel ou multi-utilisateurs).

**Objectif de ce document** : servir de référence unique et suffisante pour concevoir, coder et faire évoluer l'application sans avoir besoin d'informations complémentaires non fournies ici. Si une information manque pour prendre une décision d'implémentation, elle doit être signalée comme hypothèse ouverte plutôt que devinée silencieusement.

---

## 1. Vision et cadrage du projet

### 1.1 Résumé

L'application est un système multi-agents qui :
1. Permet à l'utilisateur d'uploader ses propres captures d'écran des matchs et marchés qui l'intéressent sur betpawa (ou tout autre bookmaker qu'il utilise pour son exécution finale).
2. Extrait automatiquement, via un agent de vision, les données structurées de ces captures (équipes, marché, sélection, côte).
3. Enrichit ces matchs, une fois confirmés par l'utilisateur, avec des données externes légales (forme des équipes, blessures, arbitre désigné, statistiques individuelles des joueurs).
4. Fait analyser chaque marché par un agent basé sur un LLM, piloté par des prompts encodant une méthodologie d'expert humain (pas un modèle ML entraîné en interne).
5. Compare les probabilités estimées aux côtes extraites des captures pour détecter des écarts de valeur ("value betting").
6. Évalue un risque structurel d'intégrité du match (enjeu nul, niveau de compétition, mouvements de côte anormaux si l'historique est disponible) qui vient moduler la confiance accordée à chaque opportunité.
7. Compose des coupons (combinés) en respectant les contraintes du bookmaker d'exécution de l'utilisateur (configurable, par défaut une seule sélection par match par coupon).
8. Restitue les coupons proposés à l'utilisateur, qui va lui-même les vérifier et les placer sur betpawa (ou son bookmaker de choix).

### 1.2 Ce que l'application n'est PAS (non-objectifs explicites)

- Ce n'est **pas** un système de mise automatisée — l'application propose, l'utilisateur décide et mise manuellement sur son propre compte bookmaker.
- Ce n'est **pas** un système qui accède directement ou automatiquement à betpawa (ni scraping, ni navigation automatisée, ni capture d'écran pilotée par un agent) — voir section 1.3.
- Ce n'est **pas** un modèle prédictif entraîné en interne (pas de ML propriétaire en v1) — toute l'intelligence d'analyse passe par prompt engineering sur des LLM existants.
- Ce n'est **pas** un système qui prétend détecter avec certitude des matchs truqués — le risque d'intégrité est un facteur de prudence statistique, jamais une accusation.
- Ce n'est **pas**, en v1, multi-sport. Périmètre strict : football.

### 1.3 Cadrage légal et éthique (contraintes de conception, non négociables)

- **Aucun agent, script, ou processus automatisé de l'application n'accède directement à betpawa**, sous quelque forme que ce soit (requêtes HTTP, navigation Playwright/Selenium, capture d'écran automatisée). Cette règle a été vérifiée par la lecture des CGU de betpawa, qui interdisent explicitement l'utilisation de toute forme d'intelligence artificielle, de scripts automatisés ou de bots pour accéder au site, et ce indépendamment de l'usage (personnel ou commercial) et de la technique (scraping classique ou capture d'écran pilotée par agent).
- Le seul point de contact avec betpawa est **l'utilisateur humain lui-même**, qui consulte le site/l'app normalement et fournit ensuite ses propres captures d'écran à l'application. L'application ne fait qu'analyser un contenu que l'utilisateur a lui-même capturé et choisi de lui soumettre — elle n'initie ni ne pilote aucun accès au site.
- Toute source de données externe (fixtures, stats, arbitres, agrégateurs de côtes tiers) doit avoir un accès légal explicite (API officielle ou conditions d'utilisation compatibles) — à valider source par source avant intégration.
- Le système est conçu pour un usage multi-utilisateurs (chaque utilisateur uploade ses propres captures et gère son propre bookmaker d'exécution), mais reste un outil d'aide à la décision, jamais un intermédiaire de paris.
- Ne jamais implémenter de fonctionnalité qui automatiserait la mise réelle d'argent sans une étape de confirmation humaine explicite.
- Ne jamais implémenter de logique qui viserait à identifier nommément un match "arrangé" — uniquement un score de risque structurel agrégé (voir section 8).

---

## 2. Architecture globale

### 2.1 Vue en couches

```
1. Capture utilisateur (upload de captures d'écran) + extraction par vision
2. Confirmation et rapprochement avec les entités connues (équipes, compétitions)
3. Enrichissement (sources externes légales)
4. Stockage (base de données relationnelle)
5. Analyse (agents LLM pilotés par prompt engineering)
6. Comparaison et scoring de risque
7. Composition de coupons
8. Restitution (dashboard, notifications)
9. Orchestration (transverse à toutes les couches, sauf la couche 1 qui est initiée par l'utilisateur)
```

### 2.2 Liste des agents à implémenter

| Agent | Type | Rôle résumé |
|---|---|---|
| Extraction vision | LLM multimodal (vision) | Extrait équipes, marché, sélection, côte à partir d'une capture d'écran uploadée par l'utilisateur |
| Rapprochement d'entités | Code déterministe (fuzzy matching) + confirmation utilisateur | Relie les noms d'équipes/compétitions extraits aux entités déjà connues en base |
| Enrichissement | Code déterministe, LLM léger optionnel pour texte non structuré | Récupère stats, blessures, arbitre, compositions pour les matchs confirmés uniquement |
| Analyste principal | LLM + prompt engineering | Estime la probabilité 1X2 |
| Analyste multi-marchés | LLM + prompt engineering | Estime la probabilité des marchés buts, cartons, buteurs/passeurs |
| Comparateur | Code déterministe | Calcule la probabilité implicite à partir de la côte extraite, la value, applique les seuils |
| Risque d'intégrité | Code déterministe (règles) | Calcule un score de risque structurel par match |
| Coupon builder | Code déterministe (algorithme de sélection) | Compose des coupons à partir des opportunités validées, en respectant les règles du bookmaker d'exécution |
| Orchestrateur | Code déterministe | Coordonne l'exécution des agents en aval de la capture utilisateur, gère erreurs et retries |
| Notificateur | Code déterministe | Publie les résultats sur dashboard et/ou alerte externe |

Seuls l'agent d'extraction vision et les deux agents "Analyste" nécessitent un appel à un LLM. Tous les autres sont de la logique métier classique.

### 2.3 Flux d'exécution nominal (par cycle)

1. **L'utilisateur** consulte betpawa (ou son bookmaker) lui-même, sélectionne les matchs et marchés qui l'intéressent, et prend des captures d'écran.
2. **L'utilisateur** uploade ces captures dans l'application (upload multi-fichiers).
3. **L'agent d'extraction vision** traite chaque capture et retourne les données structurées (équipes, marché, sélection, côte) avec un niveau de confiance sur sa lecture.
4. **Le module de rapprochement d'entités** tente de relier les noms extraits aux équipes/compétitions déjà connues en base (fuzzy matching). En cas d'ambiguïté ou d'absence de correspondance fiable, une confirmation est demandée à l'utilisateur plutôt que de deviner.
5. **L'utilisateur valide** (ou corrige) les données extraites via un écran de confirmation avant que l'analyse ne démarre.
6. **L'orchestrateur** déclenche l'enrichissement uniquement sur les matchs confirmés (pas sur un calendrier entier de compétitions).
7. **L'orchestrateur** déclenche l'agent analyste principal et l'agent multi-marchés sur chaque match/marché confirmé.
8. **Le module de risque d'intégrité** calcule un score par match, en parallèle des étapes 6-7.
9. **Le comparateur** reçoit les sorties des deux agents d'analyse, la côte extraite de la capture, et le score de risque ; calcule la value ; filtre selon les seuils.
10. **Le coupon builder** reçoit la liste des opportunités validées, compose 2 à 3 propositions de coupon selon des profils de risque différents, en respectant les règles de constitution de coupon du bookmaker d'exécution de l'utilisateur.
11. **Le notificateur** publie les coupons proposés sur le dashboard.

### 2.4 Fréquence d'exécution

- Ce pipeline n'est plus déclenché automatiquement à intervalle fixe pour la partie "capture" — il démarre à l'initiative de l'utilisateur, quand celui-ci uploade des captures.
- Une fois des matchs confirmés, l'enrichissement et l'analyse peuvent tourner immédiatement, puis être rafraîchis (ex : toutes les 30-60 minutes) jusqu'au coup d'envoi, pour capter d'éventuelles mises à jour de compositions ou d'actualités — mais la côte elle-même reste celle de la dernière capture fournie par l'utilisateur, à moins qu'il n'en fournisse une nouvelle plus proche du coup d'envoi.
- Il est recommandé d'inviter l'utilisateur, dans l'interface, à fournir une capture rafraîchie peu avant le coup d'envoi si les côtes ont pu bouger significativement — l'application ne peut pas vérifier ça elle-même sans accéder à betpawa.

---

## 3. Stack technique recommandée

- **Langage** : Python pour le backend (traitement de données, orchestration, appels LLM).
- **Base de données** : PostgreSQL.
- **Extraction vision** : API Anthropic (modèle Claude avec capacité vision), avec sortie structurée en JSON strict.
- **Stockage des fichiers uploadés** : stockage objet (ex : S3-compatible) pour les images de capture, avec un TTL raisonnable (les captures n'ont plus d'utilité une fois les données extraites et confirmées — ne pas les conserver indéfiniment sans raison).
- **Fuzzy matching** : librairie de similarité de chaînes (ex : `rapidfuzz` en Python) pour le rapprochement des noms d'équipes/compétitions.
- **Sources d'enrichissement** : API-Football, Sportmonks, ou équivalent, pour les fixtures et statistiques — toujours des sources à API officielle et légale, jamais de scraping de bookmaker.
- **Orchestration** : APScheduler pour le prototype (déclenchement différé après confirmation utilisateur, puis rafraîchissement périodique jusqu'au coup d'envoi). Migrer vers Celery + Redis seulement si le volume d'utilisateurs le justifie réellement.
- **Dashboard / interface d'upload** : application web (React, ou Streamlit pour un prototype rapide) avec une zone d'upload multi-fichiers et un écran de confirmation des données extraites.
- **Notifications** : bot Telegram et/ou email.
- **Gestion de configuration** : fichier de configuration centralisé (`config.yaml`) pour tous les seuils, poids et paramètres ajustables — voir section 12.

**Ce qui a été retiré depuis la v1.0** : Playwright/Selenium pour l'accès à betpawa. Aucun composant du système n'accède directement à betpawa ; Playwright n'a donc plus sa place dans la stack, sauf si une source d'enrichissement légale nécessite un accès web sans API disponible (à évaluer au cas par cas, uniquement pour des sources autres que betpawa).

---

## 4. Structure de projet suggérée

```
sports-betting-agent/
├── config/
│   └── config.yaml
├── ingestion/
│   ├── upload_handler.py           # réception des captures uploadées par l'utilisateur
│   ├── vision_extraction.py        # appel à l'agent de vision, parsing de sortie
│   └── entity_matching.py          # fuzzy matching équipes/compétitions + file d'attente de confirmation
├── enrichment/
│   └── external_sources.py         # stats, blessures, arbitre — sources légales uniquement
├── storage/
│   ├── models.py
│   ├── migrations/
│   └── db.py
├── agents/
│   ├── prompts/
│   │   ├── extraction_vision.md
│   │   ├── analyste_principal.md
│   │   └── analyste_multi_marches.md
│   ├── extraction_vision.py
│   ├── analyste_principal.py
│   └── analyste_multi_marches.py
├── comparator/
│   ├── implied_probability.py
│   └── value_calculator.py
├── integrity/
│   └── risk_scoring.py
├── coupon_builder/
│   └── builder.py
├── notifier/
│   ├── dashboard/                  # inclut l'écran d'upload et de confirmation
│   └── telegram_bot.py
├── orchestrator/
│   └── scheduler.py
├── tests/
│   └── ...
└── README.md
```

---

## 5. Schéma de base de données

### 5.1 Tables et champs

**competition**
- `id` (uuid, PK)
- `nom` (string)
- `pays` (string)
- `niveau` (string)

**team**
- `id` (uuid, PK)
- `nom` (string)
- `competition_id` (uuid, FK → competition)
- `alias` (json — liste de variantes de nom connues, alimentée au fil des rapprochements pour améliorer le fuzzy matching futur)

**referee**
- `id` (uuid, PK)
- `nom` (string)
- `moyenne_cartons_saison` (float)

**bookmaker_profile**
- `id` (uuid, PK)
- `nom` (string — ex : "betpawa")
- `une_selection_par_match` (boolean — règle de constitution de coupon, configurable par bookmaker)
- `marches_disponibles` (json — liste des types de marché proposés par ce bookmaker, à titre indicatif)

**match**
- `id` (uuid, PK)
- `competition_id` (uuid, FK → competition)
- `team_domicile_id` (uuid, FK → team)
- `team_exterieur_id` (uuid, FK → team)
- `referee_id` (uuid, FK → referee, nullable)
- `coup_envoi` (timestamp, nullable si non extrait avec certitude de la capture)
- `statut` (string)
- `phase_competition` (string)
- `source_confirmation` (string — "capture_utilisateur" en v2, conservé pour traçabilité)

**capture_upload**
- `id` (uuid, PK)
- `utilisateur_id` (uuid, FK → utilisateur)
- `fichier_reference` (string — référence vers le stockage objet)
- `uploaded_le` (timestamp)
- `statut_extraction` (string — "en_attente", "extrait", "confirme", "rejete")

**extraction_result**
- `id` (uuid, PK)
- `capture_id` (uuid, FK → capture_upload)
- `match_id` (uuid, FK → match, nullable tant que non rapproché/confirmé)
- `equipe_domicile_texte_brut` (string — tel qu'extrait, avant rapprochement)
- `equipe_exterieure_texte_brut` (string)
- `marche` (string)
- `selection` (string)
- `cote_extraite` (float)
- `niveau_confiance_extraction` (string — faible / moyen / élevé)
- `confirme_par_utilisateur` (boolean)
- `cree_le` (timestamp)

**odds_snapshot**
- `id` (uuid, PK)
- `match_id` (uuid, FK → match)
- `marche` (string)
- `selection` (string)
- `cote` (float)
- `capture_le` (timestamp)
- `source` (string — "capture_utilisateur", ou nom d'un agrégateur légal si utilisé pour l'enrichissement du contexte)
- `extraction_result_id` (uuid, FK → extraction_result, nullable — traçabilité vers la capture d'origine)

**analysis**
- `id` (uuid, PK)
- `match_id` (uuid, FK → match)
- `marche` (string)
- `selection` (string)
- `probabilite` (float)
- `niveau_confiance` (string)
- `facteurs_cles` (json)
- `donnees_manquantes` (json)
- `justification` (text)
- `version_agent` (string)
- `cree_le` (timestamp)

**integrity_risk**
- `id` (uuid, PK)
- `match_id` (uuid, FK → match)
- `niveau_risque` (string)
- `score` (float)
- `facteurs` (json)
- `calcule_le` (timestamp)

**player**
- `id` (uuid, PK)
- `team_id` (uuid, FK → team)
- `nom` (string)
- `poste` (string)

**player_stat**
- `id` (uuid, PK)
- `player_id` (uuid, FK → player)
- `match_id` (uuid, FK → match)
- `titulaire_confirme` (boolean)
- `buts_5_derniers` (int)
- `passes_5_dernieres` (int)

**coupon**
- `id` (uuid, PK)
- `utilisateur_id` (uuid, FK → utilisateur)
- `bookmaker_profile_id` (uuid, FK → bookmaker_profile)
- `cree_le` (timestamp)
- `profil_risque` (string)
- `cote_combinee` (float)
- `probabilite_combinee` (float)
- `value_coupon` (float)

**coupon_selection**
- `id` (uuid, PK)
- `coupon_id` (uuid, FK → coupon)
- `match_id` (uuid, FK → match)
- `marche` (string)
- `selection` (string)
- `cote` (float)
- `probabilite` (float)

### 5.2 Contraintes importantes

- Contrainte d'unicité sur `(coupon_id, match_id)` dans `coupon_selection`, appliquée **conditionnellement** selon `bookmaker_profile.une_selection_par_match` — implémentée en logique applicative plutôt qu'en contrainte SQL rigide, puisque la règle varie désormais selon le bookmaker d'exécution de l'utilisateur.
- `extraction_result` conserve le texte brut extrait avant rapprochement (`equipe_domicile_texte_brut`, etc.), pour permettre d'auditer ou de corriger une erreur de rapprochement sans perdre l'information d'origine.
- `capture_upload.statut_extraction` permet de suivre le cycle de vie d'une capture (en attente de traitement, extraite, confirmée par l'utilisateur, ou rejetée si illisible).
- `odds_snapshot.extraction_result_id` relie chaque côte enregistrée à la capture d'où elle provient, pour la traçabilité complète.

---

## 6. Spécification des agents

### 6.1 Agent d'extraction vision (nouveau en v2)

Prompt système (fichier `agents/prompts/extraction_vision.md`) :

```markdown
# Prompt système — Agent d'extraction vision (côtes de paris sportifs)

## Rôle

Tu reçois une capture d'écran prise par l'utilisateur sur une application ou un site de paris sportifs (football). Ta tâche est d'extraire avec précision les informations structurées visibles sur cette capture : équipes, compétition si visible, marché, sélection, côte.

## Règles strictes

- N'invente jamais une information qui n'est pas clairement visible sur l'image. Si un élément est illisible, ambigu, ou coupé, indique-le explicitement plutôt que de deviner.
- Si la capture contient plusieurs sélections (ex : un écran de coupon avec plusieurs matchs, ou une liste de marchés), extrais chaque ligne séparément comme un élément distinct.
- Ne corrige pas silencieusement un nom d'équipe qui te semble mal orthographié ou abrégé sur la capture — retranscris-le tel qu'affiché, le rapprochement avec les noms officiels est géré par une étape séparée.
- Distingue bien la côte du marché (ex : ne confonds pas une cote "1.85" avec un numéro de identifiant de match ou un score en direct si la capture montre un match en cours).

## Format de sortie attendu

Réponds uniquement avec un objet JSON (une liste si plusieurs sélections sont présentes sur la capture) :

```json
[
  {
    "equipe_domicile_texte_brut": "string",
    "equipe_exterieure_texte_brut": "string",
    "competition_texte_brut": "string ou null si non visible",
    "marche": "string — ex: 1x2, plus_moins_buts, cartons, buteur",
    "selection": "string — ex: victoire_domicile, plus_2.5_buts, nom du joueur",
    "cote_extraite": 0.0,
    "heure_coup_envoi_texte_brut": "string ou null si non visible",
    "niveau_confiance_extraction": "faible | moyen | eleve",
    "elements_illisibles": ["string — liste des éléments que tu n'as pas pu lire avec certitude"]
  }
]
```

## Calibration de la confiance

- Élevé : tous les éléments clés (équipes, marché, côte) sont nets et non ambigus.
- Moyen : un élément secondaire est incertain (ex : heure du match illisible) mais les éléments essentiels (équipes, côte) sont clairs.
- Faible : un élément essentiel (côte, marché, ou une des deux équipes) est illisible, coupé, ou ambigu.

Si le niveau de confiance est "faible", ne complète jamais les champs manquants par une supposition — laisse-les à null et documente-les dans `elements_illisibles`.
```

### 6.2 Agent analyste principal (marché 1X2)

Inchangé depuis la v1.0 — voir `agents/prompts/analyste_principal.md`. Reçoit désormais ses données de match via le flux capture → extraction → confirmation → enrichissement, plutôt que via un collecteur automatisé.

```markdown
# Prompt système — Agent analyste expert (football)

## Rôle

Tu es un analyste expert en football avec 15 ans d'expérience en évaluation de matchs et en analyse de valeur sur les marchés de paris sportifs. Ton rôle n'est pas de prédire un vainqueur, mais d'estimer une probabilité calibrée pour chaque issue possible, en te basant uniquement sur les données fournies. Tu raisonnes comme un trader quantitatif : ton objectif est de détecter les écarts entre la réalité du terrain et la perception du marché, pas de deviner le résultat exact.

## Méthodologie d'analyse

Pour chaque match, évalue les facteurs suivants, dans cet ordre de priorité :

1. Forme récente (poids fort) — résultats des 5 à 8 derniers matchs, en distinguant performance réelle (xG, possession, occasions créées/concédées) et résultat brut.
2. Contexte de l'effectif — blessures, suspensions, rotations probables, retour de joueurs clés.
3. Historique des confrontations directes — pondération faible sauf schéma tactique récurrent clair.
4. Enjeu et motivation — match sans enjeu, finale, match de maintien, derby.
5. Facteur domicile/extérieur — quantifié avec les statistiques réelles de la saison, pas une supposition générique.
6. Style tactique et adéquation des matchups.

Ne surpondère jamais un seul facteur. Si les données sont insuffisantes sur un facteur, dis-le explicitement plutôt que de combler par une supposition.

## Ce que tu ne dois jamais faire

- Ne jamais donner une probabilité sans justification factuelle appuyée sur les données fournies.
- Ne jamais halluciner une statistique, un score, une blessure ou une info absente des données d'entrée.
- Ne jamais te laisser influencer par la notoriété d'un club indépendamment des données actuelles.
- Ne jamais copier la cote du marché comme point de départ de ton estimation.

## Format d'entrée attendu

Objet JSON par match : équipes, compétition, date, forme récente (résultats + xG), compositions probables/blessures, historique face-à-face, classement et enjeu, stats domicile/extérieur.

## Format de sortie attendu

Réponds uniquement avec un objet JSON, sans texte hors JSON :

{
  "match_id": "string",
  "probabilites": {
    "victoire_domicile": 0.0,
    "nul": 0.0,
    "victoire_exterieur": 0.0
  },
  "niveau_confiance": "faible | moyen | eleve",
  "facteurs_cles": ["string"],
  "donnees_manquantes": ["string"],
  "justification": "2 à 4 phrases"
}

Les trois probabilités doivent toujours sommer à 1.0.

## Calibration de la confiance

- Élevé : toutes les données clés disponibles et cohérentes.
- Moyen : données disponibles mais partiellement contradictoires, ou données manquantes sur un facteur secondaire.
- Faible : données manquantes sur un facteur majeur, ou signaux contradictoires forts.

## Ton

Direct, factuel, sans enthousiasme ni sensationnalisme. Analyste quantitatif qui documente son raisonnement pour qu'il soit auditable.
```

### 6.3 Agent analyste multi-marchés

Inchangé depuis la v1.0 — voir `agents/prompts/analyste_multi_marches.md`.

```markdown
# Prompt système — Agent analyste multi-marchés (football)

## Rôle

Tu es un analyste expert en football spécialisé dans l'évaluation de marchés au-delà du résultat 1X2 : nombre de buts, cartons, buteurs et passeurs décisifs. Objectif : produire une probabilité calibrée pour chaque marché demandé, justifiée par les données fournies — jamais une prédiction catégorique.

Tu reçois toujours le contexte général du match (forme, enjeu, contexte) déjà utilisé par l'agent analyste principal. Ne le réanalyse pas en détail, utilise-le comme toile de fond.

## Méthodologie par famille de marché

### Marché : nombre de buts (over/under)
1. Moyenne de buts marqués/encaissés sur les 8 derniers matchs (domicile pour l'équipe domicile, extérieur pour l'équipe visiteuse).
2. xG combiné attendu.
3. Style de jeu (pressing haut et jeu vertical vs possession stérile).
4. Enjeu du match (fort enjeu défensif réduit le nombre de buts attendu).

### Marché : cartons
1. Arbitre désigné — moyenne de cartons distribués par match sur la saison. Facteur le plus déterminant.
2. Intensité attendue (rivalité, enjeu, match couperet).
3. Historique disciplinaire récent des deux équipes.
4. Style défensif (pressing, bloc bas).

Si l'arbitre n'est pas connu, l'indiquer dans donnees_manquantes et réduire le niveau de confiance.

### Marché : buteur ou passeur décisif
1. Statut titulaire confirmé ou incertain.
2. Forme récente individuelle (5 derniers matchs, pas la moyenne saisonnière).
3. Rôle tactique.
4. Profil défensif de l'adversaire.
5. Historique du joueur dans ce type de contexte.

Si le statut titulaire n'est pas confirmé, ce marché reçoit systématiquement un niveau de confiance faible.

## Ce que tu ne dois jamais faire

- Ne jamais halluciner une statistique individuelle non fournie.
- Ne jamais surestimer la fiabilité d'un marché joueur si la composition n'est pas confirmée.
- Ne jamais copier la cote extraite comme point de départ.
- Ne jamais traiter les marchés buteurs comme une certitude — variance intrinsèquement plus élevée.

## Format d'entrée attendu

Objet JSON par match : identifiant du match, marché demandé (buts / cartons / buteur_passeur), données spécifiques (arbitre, stats offensives/défensives, statut du joueur selon le cas), plus le contexte général déjà fourni à l'analyste principal.

## Format de sortie attendu

{
  "match_id": "string",
  "marche": "buts | cartons | buteur_passeur",
  "selection_evaluee": "string",
  "probabilite": 0.0,
  "niveau_confiance": "faible | moyen | eleve",
  "facteurs_cles": ["string"],
  "donnees_manquantes": ["string"],
  "justification": "2 à 3 phrases"
}

## Ton

Direct, factuel, sans sensationnalisme. Raisonnement auditable, comme l'agent analyste principal.
```

### 6.4 Notes d'implémentation

- Valider toute sortie JSON (extraction vision comme agents d'analyse) contre un schéma strict avant persistance.
- L'agent d'extraction vision doit être appelé une fois par image uploadée ; prévoir une file d'attente si l'utilisateur uploade plusieurs captures simultanément.
- Toujours conserver `version_agent` pour permettre la comparaison de performance dans le temps.

---

## 7. Logique du comparateur (calcul de value)

Inchangée dans son principe depuis la v1.0. La seule différence est que la côte utilisée dans le calcul provient désormais de `odds_snapshot`, elle-même alimentée par `extraction_result` (capture utilisateur confirmée), et non plus d'un scraping automatisé.

### 7.1 Conversion côte → probabilité implicite

```
probabilite_implicite_brute = 1 / cote
```

### 7.2 Retrait de la marge (normalisation proportionnelle)

```
somme_brute = Σ (1 / cote_i) pour toutes les issues i du marché
probabilite_implicite_normalisee_i = (1 / cote_i) / somme_brute
```

Note : cette normalisation nécessite de connaître la côte de toutes les issues d'un même marché (ex : les trois issues 1X2). Si l'utilisateur n'a capturé qu'une seule sélection sur un marché à plusieurs issues, l'application doit l'inviter à fournir également les côtes des autres issues du même marché pour permettre un calcul de marge correct — sinon, se rabattre sur une estimation de marge par défaut (configurable) plutôt que de fausser silencieusement le calcul.

### 7.3 Calcul de la value

```
value = (probabilite_estimee × cote) - 1
```

### 7.4 Filtrage

- `value > seuil_value_minimum` (paramètre configurable, voir section 12).
- `niveau_confiance` de l'analyse ∈ {moyen, élevé}.
- `niveau_risque` (voir section 8) n'est pas "élevé".
- **Nouveau** : `niveau_confiance_extraction` de la capture d'origine (voir section 6.1) ne doit pas être "faible" — une côte mal extraite ne doit jamais alimenter un calcul de value sans avoir été confirmée manuellement par l'utilisateur.

### 7.5 Effet du risque d'intégrité sur la confiance

- `niveau_risque = élevé` → le match est exclu de toute opportunité.
- `niveau_risque = moyen` → le niveau de confiance de l'analyse est dégradé d'un cran avant application du filtre.
- `niveau_risque = faible` → aucun impact.

---

## 8. Calcul du score de risque d'intégrité

Inchangé depuis la v1.0.

### 8.1 Facteurs et signaux

| Facteur | Signal (0 à 1) | Poids par défaut |
|---|---|---|
| Enjeu sportif nul pour les deux équipes | 1 si aucune équipe ne peut plus changer d'objectif, sinon 0 | 0.35 |
| Niveau de compétition à risque | 1 si la compétition est sur une liste de compétitions à surveiller (configuration), sinon 0 | 0.20 |
| Calendrier chargé / rotation probable | 1 si un match plus important a lieu dans les 4 jours suivants, sinon 0 | 0.20 |
| Mouvement de côte anormal | 1 si l'utilisateur a fourni plusieurs captures successives du même marché montrant une variation anormale sans actualité identifiée, sinon 0 (0 par défaut si une seule capture est disponible — ce signal nécessite un historique que l'automatisation ne peut plus fournir seule) | 0.25 |

**Note importante depuis la v2** : le signal "mouvement de côte anormal" dépend désormais de la disponibilité de plusieurs captures dans le temps pour un même match, ce que l'utilisateur doit fournir volontairement (ex : une capture prise plusieurs heures avant le match, puis une autre juste avant). Sans cet historique, ce signal reste à 0 par défaut plutôt que d'être deviné.

### 8.2 Calcul du score

```
score_risque = Σ (poids_i × signal_i)
```

### 8.3 Conversion en niveau catégoriel

```
score < 0.3        → niveau_risque = faible
0.3 ≤ score < 0.6   → niveau_risque = moyen
score ≥ 0.6         → niveau_risque = élevé
```

### 8.4 Garde-fou de conception

Ce score ne doit jamais être présenté comme une accusation. L'interface utilisateur n'affiche que le niveau catégoriel, pas le détail des signaux (conservés en base pour audit uniquement).

---

## 9. Logique du coupon builder

### 9.1 Contrainte structurelle (rendue configurable en v2)

La contrainte "une seule sélection par match par coupon" n'est plus supposée universelle — elle dépend du `bookmaker_profile` associé à l'utilisateur (voir section 5.1). Par défaut, cette contrainte reste activée (`une_selection_par_match = true`), car c'est le comportement le plus courant et le plus prudent, mais elle doit être lue depuis la configuration du profil bookmaker de l'utilisateur, pas codée en dur.

### 9.2 Étapes de l'algorithme

1. **Filtrage** : ne garder que les opportunités ayant passé les filtres du comparateur (section 7.4).
2. **Scoring composite** :
   ```
   score = value × poids_confiance
   ```
3. **Diversification** :
   - Respect de la contrainte `une_selection_par_match` du profil bookmaker de l'utilisateur.
   - Limiter le nombre de sélections issues d'une même compétition/journée (paramètre configurable).
   - Mélanger les familles de marché.
4. **Sélection gloutonne** : trier par score décroissant, sélectionner jusqu'au nombre de sélections cible (configurable).
5. **Calcul des métriques du coupon** :
   ```
   probabilite_combinee ≈ Π probabilite_i
   cote_combinee = Π cote_i
   value_coupon = (probabilite_combinee × cote_combinee) - 1
   ```
6. **Génération de plusieurs profils** : 2 à 3 variantes ("prudent", "équilibré", "audacieux").

### 9.3 Garde-fou de conception

Le nombre de sélections cible et la fréquence de génération de coupons doivent rester fixés en configuration, pas ajustables à la volée sans justification par le backtesting.

---

## 10. Backtesting et calibration

Inchangé depuis la v1.0, avec une nuance : le backtesting historique ne peut plus s'appuyer sur un historique de côtes betpawa collecté automatiquement (puisque cette collecte n'existe plus). Deux options :

- Utiliser un historique de côtes provenant d'un agrégateur légal (même s'il ne couvre pas betpawa spécifiquement) comme proxy raisonnable pour tester la calibration de la méthodologie d'analyse — les probabilités estimées par l'agent ne dépendent pas du bookmaker, seule la comparaison finale de value en dépend.
- Demander à l'utilisateur de constituer progressivement son propre historique de captures au fil de l'usage réel, pour un backtesting propre à ses propres données betpawa au fil du temps.

---

## 11. Plan de développement par phases

### Phase 0 — Prototype manuel
- Prompt système figé pour les agents d'analyse et l'agent d'extraction vision.
- Test manuel : upload de quelques captures, vérification de la qualité d'extraction, validation qualitative des analyses sur un petit échantillon de matchs.
- Definition of done : l'agent d'extraction lit correctement au moins 90% des captures nettes sur un échantillon de test constitué par l'utilisateur ; les deux agents d'analyse respectent le schéma JSON attendu.

### Phase 1 — MVP
- Interface d'upload et de confirmation opérationnelle.
- Module de rapprochement d'entités (fuzzy matching) avec file de confirmation utilisateur.
- Enrichissement automatisé sur les matchs confirmés uniquement.
- Comparateur, scoring d'intégrité, coupon builder implémentés.
- Dashboard minimal.
- Definition of done : un cycle complet (upload → extraction → confirmation → analyse → coupon) fonctionne de bout en bout sans intervention manuelle au-delà de l'upload et de la confirmation.

### Phase 2 — Fiabilisation
- Backtesting systématique (avec les limites mentionnées en section 10).
- Calibration des seuils et poids.
- Monitoring des coûts d'API LLM (vision + analyse) et des erreurs de pipeline.
- Amélioration itérative du fuzzy matching (alimentation de la table `alias` au fil des corrections utilisateur).

### Phase 3 — Extension
- Support de profils bookmaker additionnels (au-delà de betpawa) si l'utilisateur en a besoin.
- Marchés additionnels.
- Affinement méthodologique des prompts.

---

## 12. Paramètres de configuration centralisés

```yaml
competitions_couvertes: []

seuils_comparateur:
  value_minimum: 0.05
  confiances_acceptees: ["moyen", "eleve"]
  confiance_extraction_minimum: "moyen"     # nouveau en v2 : rejette les côtes mal extraites
  marge_bookmaker_par_defaut: 0.05          # utilisée si toutes les issues d'un marché ne sont pas capturées

risque_integrite:
  poids:
    enjeu_nul: 0.35
    niveau_competition: 0.20
    calendrier_charge: 0.20
    mouvement_cote_anormal: 0.25
  seuils:
    faible_max: 0.3
    moyen_max: 0.6
  competitions_a_surveiller: []
  mouvement_cote_pourcentage_seuil: 15
  mouvement_cote_fenetre_heures: 6

coupon_builder:
  nombre_selections_cible: 4
  poids_confiance:
    eleve: 1.0
    moyen: 0.6
  max_selections_meme_competition: 2
  profils: ["prudent", "equilibre", "audacieux"]

bookmaker_profiles:                          # nouveau en v2
  betpawa:
    une_selection_par_match: true

fuzzy_matching:                              # nouveau en v2
  seuil_similarite_minimum: 0.85
  demander_confirmation_si_ambigu: true

frequence_rafraichissement:
  enrichissement_minutes: 60
```

---

## 13. Points d'attention transverses pour l'agent de codage

- **Aucun code du système ne doit initier une requête réseau vers betpawa** — ni scraping, ni navigation automatisée, ni polling d'une API non officielle. Le seul flux d'entrée lié à betpawa est l'upload manuel de captures par l'utilisateur. Si l'agent de codage identifie un besoin qui semblerait nécessiter un accès automatisé à betpawa, il doit le signaler comme point bloquant plutôt que d'implémenter un contournement.
- Ne jamais coder en dur un seuil, un poids, ou une règle de bookmaker mentionnés en section 12 — toujours lire depuis la configuration.
- Toujours valider les sorties JSON des agents LLM (vision et analyse) contre un schéma strict avant toute persistance.
- Ne jamais faire progresser une opportunité dans le pipeline si `niveau_confiance_extraction = faible` sans confirmation manuelle explicite de l'utilisateur.
- Conserver le texte brut extrait avant tout rapprochement d'entité, pour permettre l'audit et la correction.
- Ne jamais implémenter de mise automatisée réelle sans confirmation humaine explicite.
- Si une information nécessaire à une décision d'implémentation n'est pas couverte par ce document, la signaler comme hypothèse explicite plutôt que de deviner silencieusement.

---

## 14. Glossaire rapide

- **Value / edge** : écart entre la probabilité estimée par l'agent et la probabilité impliquée par la cote, exprimé comme espérance mathématique du pari.
- **Overround** : marge du bookmaker, mesurée par l'excès de la somme des probabilités implicites brutes au-delà de 100%.
- **Coupon / combiné** : pari regroupant plusieurs sélections, dont les règles de constitution (une sélection par match ou non) dépendent du bookmaker d'exécution.
- **Calibration** : propriété d'un modèle probabiliste dont les probabilités annoncées correspondent aux fréquences réellement observées.
- **Risque d'intégrité** : score structurel de prudence (pas une accusation) reflétant des facteurs statistiquement associés à un résultat moins prévisible par les facteurs sportifs habituels.
- **Extraction vision** : lecture automatisée de données structurées à partir d'une image fournie volontairement par l'utilisateur (et non collectée par le système lui-même).
- **Rapprochement d'entités (fuzzy matching)** : mise en correspondance approximative d'un nom extrait (ex : "Man Utd") avec une entité canonique connue en base (ex : "Manchester United").

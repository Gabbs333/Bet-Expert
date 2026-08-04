# Spécification technique — Agent IA d'analyse de paris sportifs (football)

**Version** : 5.0
**Date** : 11 juillet 2026
**Destinataire** : agent de codage IA / harness d'implémentation
**Changement majeur depuis la v1.0** : suppression de toute collecte automatisée directe sur betpawa (scraping ou capture d'écran pilotée par agent). Remplacée par un flux où l'utilisateur lui-même consulte betpawa, sélectionne les matchs/marchés qui l'intéressent, et uploade ses propres captures d'écran. Un agent de vision extrait ensuite les données structurées à partir de ces captures. Ce changement fait suite à la vérification des CGU de betpawa, qui interdisent explicitement l'accès automatisé au site (scripts, bots, IA), quelle que soit la technique utilisée et indépendamment de l'échelle (usage personnel ou multi-utilisateurs).

**Changements depuis la v2.0** :
1. Le retrait de la marge bookmaker dans le comparateur passe de la normalisation proportionnelle à la **méthode de Shin**, pour corriger le "favorite-longshot bias" (répartition non uniforme de la marge entre favoris et outsiders), un phénomène documenté dans la littérature académique — la normalisation proportionnelle suppose à tort une répartition égale.
2. Le coupon builder doit désormais **afficher explicitement la probabilité combinée réelle** de chaque coupon à l'utilisateur, avec un avertissement pédagogique : combiner des sélections à forte probabilité individuelle ne "sécurise" pas un coupon, la probabilité de succès du ticket entier diminue à chaque sélection ajoutée (produit de probabilités toutes inférieures à 1).

**Changements depuis la v3.0** :
3. Le comparateur ne se limite plus au marché 1X2 — il traite **chaque marché capturé indépendamment** (buts, cartons, buteurs/passeurs), avec une stratégie de retrait de marge adaptée à la cardinalité de chaque marché (voir section 7.1).
4. L'agent analyste multi-marchés passe d'une analyse "une sélection à la fois" à une **analyse dense par match** : en un seul appel par match, il produit un ensemble structuré d'estimations couvrant les seuils standards de buts/cartons et les principaux candidats buteurs/passeurs, pour maximiser les chances qu'une estimation soit déjà disponible quelle que soit la sélection précise que l'utilisateur capture sur betpawa (voir section 6.4).

**Changements depuis la v4.0** :
5. Nouvelle **section 6.1 — Taxonomie des marchés observés et priorisation**, à partir d'un relevé réel de l'offre betpawa sur un match (plus de 40 familles de marchés distinctes : résultat, double chance, handicaps, totaux de buts, score exact, BTTS, pair/impair, cartons, cages inviolées, marchés par équipe/période, marchés joueur, etc.). Le document classe désormais ces marchés en deux niveaux de priorité selon la plausibilité d'un edge analytique réel, plutôt que de supposer que tous les marchés méritent le même traitement.
6. La table `odds_snapshot` et `analysis` gagnent un champ `periode` explicite (fin de match / 1ère mi-temps / 2ème mi-temps / intervalle de temps), car cette dimension traverse presque toutes les familles de marché observées — la modéliser séparément évite une explosion combinatoire de valeurs dans le champ `marche`.
7. Le tableau de stratégie de retrait de marge (section 7.1, ex-section) est généralisé à toutes les familles de marché de niveau 1, pas seulement 1X2/buts/cartons/buteurs.
8. Le prompt de l'agent multi-marchés (section 6.4) devient **piloté par configuration** plutôt que par une liste de familles codées en dur, pour rester gérable face au volume réel de marchés disponibles.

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
7. **L'orchestrateur** déclenche, pour chaque match confirmé, l'agent analyste principal (estimation 1X2) et l'agent analyste multi-marchés (analyse dense couvrant les familles de marché de niveau 1 actives en configuration, voir section 6.4) — un seul appel par agent et par match, pas un appel par sélection capturée.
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
│   ├── shin_method.py
│   ├── derived_markets.py          # nouveau en v5 : calcul des marchés combinés dérivables sans appel LLM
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
- `periode` (string — nouveau en v5, voir taxonomie section 6.1)
- `cible` (string, nullable — nouveau en v5)
- `selection` (string)
- `cote_extraite` (float)
- `niveau_confiance_extraction` (string — faible / moyen / élevé)
- `confirme_par_utilisateur` (boolean)
- `cree_le` (timestamp)

**odds_snapshot**
- `id` (uuid, PK)
- `match_id` (uuid, FK → match)
- `marche` (string — famille de marché, ex : "resultat", "total_buts", "double_chance", voir taxonomie section 6.1)
- `periode` (string — nouveau en v5 : "fin_de_match", "1ere_mi_temps", "2eme_mi_temps", "intervalle_10min" — évite l'explosion combinatoire de valeurs dans `marche`)
- `cible` (string, nullable — nouveau en v5 : équipe ou joueur concerné quand le marché est spécifique à une cible, ex : "equipe_domicile" pour un total de buts par équipe, ou un nom de joueur pour buteur/passeur)
- `selection` (string)
- `cote` (float)
- `capture_le` (timestamp)
- `source` (string — "capture_utilisateur", ou nom d'un agrégateur légal si utilisé pour l'enrichissement du contexte)
- `extraction_result_id` (uuid, FK → extraction_result, nullable — traçabilité vers la capture d'origine)

**analysis**
- `id` (uuid, PK)
- `match_id` (uuid, FK → match)
- `marche` (string)
- `periode` (string — nouveau en v5, mêmes valeurs que `odds_snapshot.periode`)
- `cible` (string, nullable — nouveau en v5)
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

### 6.1 Taxonomie des marchés observés et priorisation

**Constat** : un relevé réel de l'offre betpawa sur un seul match (Norvège–Angleterre, match amical) fait apparaître plus de 40 familles de marchés distinctes. Concevoir une méthodologie et un prompt bespoke pour chacune serait ingérable et n'apporterait pas la même valeur partout — certains marchés ont un edge analytique plausible, d'autres sont structurellement proches du bruit statistique pur. Cette section classe les marchés observés pour prioriser l'effort d'analyse plutôt que de tout traiter au même niveau.

#### 6.1.1 Catalogue des familles observées

| Famille | Variantes de période observées | Cardinalité typique |
|---|---|---|
| Résultat (1X2) | Fin de match, 1ère MT, 2ème MT, intervalle de 10 min | 3 |
| Mi-temps/Fin de match (combiné) | — | 9 (3×3) |
| Double chance (1X, X2, 12) | Fin de match, 1ère MT, 2ème MT ; combinée avec BTTS | 3 (ou 6 combinée) |
| Handicap à 3 choix (européen, avec push) | Fin de match, 1ère MT, 2ème MT | 3 par ligne de handicap |
| Handicap à 2 choix / Handicap asiatique | Fin de match, 1ère MT, 2ème MT | 2 par ligne de handicap |
| Total de buts (over/under) | Fin de match, 1ère MT, 2ème MT, par équipe ; combiné avec 1X2 | 2 par seuil |
| Nombre exact de buts | Fin de match, par mi-temps | Élevée (0 à 6+) |
| Score exact | Fin de match, par mi-temps | Très élevée |
| Multiscores (groupes de scores) | Fin de match | Élevée, par groupes |
| Les deux équipes marquent (BTTS) | Fin de match, 1ère MT, 2ème MT ; combinée avec 1X2/double chance | 2 |
| Pair/impair (nombre de buts) | Fin de match, 1ère MT, 2ème MT, par équipe | 2 |
| Cartons (total, over/under) | Fin de match, 1ère MT | 2 par seuil |
| Cages inviolées (clean sheet) | Fin de match, 1ère MT, par équipe | 2 |
| Marchés par équipe/période | Remporte au moins une période, marque pendant les deux périodes, remporte les deux périodes, équipe qui marque en dernier, équipe qui marque (4 choix) | 2 à 4 |
| Remboursé si nul (draw no bet) | Fin de match, 1ère MT, 2ème MT | 2 |
| Méthode de victoire | Fin de match (90 min / prolongation / tirs au but) | Variable, propre aux matchs à élimination directe |
| Période la plus prolifique en buts | — | 3 |
| Joueur — buteur ou passeur décisif | Fin de match | Cardinalité élevée non exhaustive (un par joueur listé) |

#### 6.1.2 Priorisation par plausibilité d'edge analytique

**Marchés de niveau 1 (analysés par défaut)** — ceux où la méthodologie d'expert (forme, xG, contexte, arbitre, statut des joueurs) apporte une information distincte de ce que le marché price déjà, et où la structure du marché reste gérable (cardinalité faible à modérée) :

- Résultat (1X2), toutes périodes
- Double chance
- Handicap (3 choix et asiatique)
- Total de buts (over/under), toutes périodes et par équipe
- Les deux équipes marquent (BTTS)
- Cartons (over/under)
- Cages inviolées
- Buteur/passeur décisif

**Marchés de niveau 2 (désactivés par défaut, activables en configuration)** — ceux où la cardinalité est trop élevée pour une estimation fiable (score exact, multiscores, nombre exact de buts), ou où le résultat dépend d'une parité quasi arbitraire sans réel driver analytique identifiable (pair/impair), ou qui combinent plusieurs dimensions déjà couvertes séparément sans apporter d'information supplémentaire (mi-temps/fin de match combiné, 1X2 et buts combiné) :

- Score exact, multiscores, nombre exact de buts
- Pair/impair
- Mi-temps/fin de match combiné
- Marchés combinés redondants (1X2 + BTTS, double chance + BTTS, etc. — dérivables des estimations de marchés de niveau 1 sans nouvel appel LLM, voir 6.1.3)
- Méthode de victoire (hors périmètre v1 — concerne surtout les matchs à élimination directe, absents des compétitions de championnat couvertes en priorité)
- Marchés par équipe/période (remporte une période, marque dans les deux périodes, etc. — dérivables partiellement des estimations 1X2 par mi-temps)

**Justification de ce choix, pas juste une simplification de confort** : sur le marché du score exact par exemple, il existe plusieurs dizaines d'issues possibles ; produire une estimation fiable pour chacune demanderait soit une modélisation jointe (type distribution de Poisson bivariée pour le nombre de buts de chaque équipe) que l'agent LLM ne peut pas garantir de calculer correctement par simple raisonnement qualitatif, soit une estimation approximative peu fiable présentée avec une fausse précision. Le pair/impair, de son côté, n'a par nature aucun driver identifiable par une analyse qualitative d'expert — le rendre "analysable" reviendrait à habiller une estimation quasi aléatoire d'une justification artificielle, ce qui va à l'encontre du principe (section 6.4) de ne jamais halluciner un facteur explicatif qui n'existe pas.

#### 6.1.3 Marchés combinés dérivables (pas de nouvel appel LLM)

Certains marchés combinés observés (1X2 et BTTS, double chance et BTTS, 1X2 et plus/moins de buts) peuvent être calculés à partir des estimations déjà produites pour leurs composantes individuelles, en supposant une indépendance conditionnelle raisonnable ou en utilisant une estimation jointe simplifiée, plutôt que de solliciter l'agent LLM une deuxième fois pour la même information sous une forme combinée. Cette logique de dérivation est implémentée dans le comparateur (pas dans l'agent d'analyse) — voir `comparator/derived_markets.py` en section 4.

### 6.2 Agent d'extraction vision (nouveau en v2)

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
    "marche": "string — famille de marché, ex: resultat, double_chance, handicap_asiatique, total_buts, btts, cartons, buteur_passeur (voir taxonomie section 6.1 pour la liste des familles reconnues)",
    "periode": "string — fin_de_match | 1ere_mi_temps | 2eme_mi_temps | intervalle_10min, déduite de l'en-tête de section visible sur la capture (ex: 'Fin de Match', 'Première Mi-Temps')",
    "cible": "string ou null — équipe ou joueur concerné si le marché est spécifique à une cible (ex: nom d'équipe pour un total de buts par équipe, nom de joueur pour buteur/passeur), sinon null",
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

### 6.3 Agent analyste principal (marché 1X2)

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

### 6.4 Agent analyste multi-marchés (piloté par configuration)

**Changement de fonctionnement en v5** : face au volume réel de marchés (section 6.1), le prompt de cet agent n'encode plus une liste fixe de familles ("buts", "cartons", "buteur") — il reçoit en entrée, pour chaque match, la liste des familles de marché de **niveau 1** actives en configuration (section 12, `marches_niveau_1_actifs`) et applique une méthodologie générique par catégorie de driver, complétée par des notes spécifiques pour les familles qui le nécessitent (cartons, buteurs). Ajouter une nouvelle famille de niveau 1 à l'avenir ne doit pas nécessiter de réécrire le prompt, seulement d'ajouter une entrée de configuration et, si le marché a des drivers vraiment spécifiques, une note méthodologique courte dans le fichier de configuration des drivers (voir 6.4.3).

#### 6.4.1 Principe : drivers communs, pas un prompt par marché

La plupart des marchés de niveau 1 dérivent en réalité des **deux mêmes familles de drivers factuels** :

- **Drivers offensifs/défensifs** (forme, xG, style de jeu, enjeu) — pertinents pour : résultat, double chance, handicap, total de buts, BTTS, cages inviolées.
- **Drivers spécifiques** — pertinents seulement pour certains marchés : arbitre et intensité attendue (cartons), statut titulaire et forme individuelle (buteur/passeur).

Le prompt demande donc à l'agent d'estimer, à partir du **même socle de données factuelles par match**, une probabilité pour chaque sélection demandée dans chaque famille active, en indiquant explicitement quels drivers il a mobilisés pour chacune — plutôt que de dupliquer une méthodologie complète par famille.

#### 6.4.2 Format d'entrée généralisé

```json
{
  "match_id": "string",
  "contexte_general": { "...": "forme, xG, enjeu, arbitre, etc. — déjà utilisé par l'analyste principal" },
  "marches_a_analyser": [
    { "famille": "resultat", "periode": "fin_de_match", "selections": ["victoire_domicile", "nul", "victoire_exterieur"] },
    { "famille": "total_buts", "periode": "fin_de_match", "selections": ["plus_1.5", "plus_2.5", "plus_3.5"] },
    { "famille": "total_buts", "periode": "fin_de_match", "cible": "equipe_domicile", "selections": ["plus_0.5", "plus_1.5"] },
    { "famille": "double_chance", "periode": "fin_de_match", "selections": ["1x", "12", "x2"] },
    { "famille": "handicap_asiatique", "periode": "fin_de_match", "selections": ["domicile_-0.5", "exterieur_+0.5"] },
    { "famille": "btts", "periode": "fin_de_match", "selections": ["oui", "non"] },
    { "famille": "cartons", "periode": "fin_de_match", "selections": ["plus_3.5", "plus_4.5"] },
    { "famille": "cage_inviolee", "periode": "fin_de_match", "cible": "equipe_domicile", "selections": ["oui", "non"] },
    { "famille": "buteur_passeur", "candidats": ["nom_joueur_1", "nom_joueur_2"] }
  ]
}
```

Cette liste `marches_a_analyser` est construite par l'orchestrateur à partir de la configuration `marches_niveau_1_actifs` (section 12) — pas fournie manuellement à chaque appel.

#### 6.4.3 Notes méthodologiques par famille (courtes, pas une méthodologie complète dupliquée)

```markdown
# Prompt système — Agent analyste multi-marchés (football, piloté par configuration)

## Rôle

Tu es un analyste expert en football. Pour un match donné, tu reçois une liste de familles de marché à analyser (`marches_a_analyser`), chacune avec sa période et ses sélections. Pour chaque sélection demandée, produis une probabilité calibrée, justifiée par les données du contexte général du match qui te sont fournies — jamais une prédiction catégorique.

Tu reçois toujours le contexte général du match (forme, xG, enjeu, arbitre, statut des joueurs) déjà utilisé par l'agent analyste principal. Ne le réanalyse pas en détail, utilise-le comme source factuelle commune pour toutes tes estimations.

## Méthodologie générale (s'applique à la majorité des familles)

Pour les familles basées sur la dynamique offensive/défensive du match (resultat, double_chance, handicap_*, total_buts, btts, cage_inviolee) :
1. Forme récente et xG des deux équipes (source principale de signal).
2. Style de jeu et adéquation des matchups.
3. Enjeu et contexte (motivation, calendrier).
4. Si la famille cible une période spécifique (1ère MT, 2ème MT), ajuste ton estimation en tenant compte des tendances connues de rythme de jeu par période si les données le permettent (ex : une équipe qui démarre lentement mais accélère en 2ème période) — sinon, indique que l'estimation par période est dérivée proportionnellement du match complet, avec un niveau de confiance réduit en conséquence.

## Notes spécifiques par famille

- **cartons** : facteur déterminant = arbitre désigné (moyenne de cartons/match sur la saison), puis intensité attendue (rivalité, enjeu), historique disciplinaire, style défensif. Si l'arbitre est inconnu, confiance automatiquement réduite.
- **buteur_passeur** : facteur déterminant = statut titulaire confirmé, puis forme individuelle récente (5 derniers matchs), rôle tactique, profil défensif adverse. Si le statut titulaire n'est pas confirmé pour un candidat, confiance automatiquement faible pour ce candidat.
- **handicap_3_choix / handicap_asiatique** : dérive directement de ta propre estimation de la distribution du score (même raisonnement que pour le résultat 1X2), pas d'un facteur additionnel — assure la cohérence entre ton estimation 1X2 et tes estimations de handicap sur le même match (une équipe donnée nettement favorite au 1X2 doit avoir une probabilité de handicap -1 cohérente, ni supérieure à sa probabilité de victoire simple, ni disproportionnellement faible).

## Ce que tu ne dois jamais faire

- Ne jamais halluciner une statistique non fournie dans le contexte général.
- Ne jamais produire une estimation pour une famille dont la méthodologie ne repose sur aucun driver identifiable dans les données fournies (dans ce cas, retourne une confiance "faible" avec `donnees_manquantes` explicite plutôt qu'un chiffre non fondé).
- Ne jamais copier une cote quelconque comme point de départ — tu ne reçois aucune cote en entrée.
- Ne jamais produire une incohérence entre deux familles liées sur le même match (ex : probabilité de "plus de 2.5 buts" supérieure à celle de "plus de 1.5 buts").

## Format de sortie attendu

Réponds uniquement avec un objet JSON :

{
  "match_id": "string",
  "estimations": [
    {
      "famille": "string",
      "periode": "string",
      "cible": "string ou null",
      "selection": "string",
      "probabilite": 0.0,
      "niveau_confiance": "faible | moyen | eleve",
      "facteurs_cles": ["string"],
      "donnees_manquantes": ["string"],
      "justification": "1 à 2 phrases"
    }
  ]
}

## Ton

Direct, factuel, sans sensationnalisme. Raisonnement auditable, comme l'agent analyste principal.
```

### 6.5 Notes d'implémentation

- Valider toute sortie JSON (extraction vision comme agents d'analyse) contre un schéma strict avant persistance.
- L'agent d'extraction vision doit être appelé une fois par image uploadée ; prévoir une file d'attente si l'utilisateur uploade plusieurs captures simultanément.
- Toujours conserver `version_agent` pour permettre la comparaison de performance dans le temps.

---

## 7. Logique du comparateur (calcul de value, multi-marchés)

**Principe général (v5)** : le comparateur ne traite pas que le marché 1X2 — il s'exécute **indépendamment pour chaque marché capturé par l'utilisateur sur un match**, parmi toutes les familles de niveau 1 (section 6.1). Chaque `odds_snapshot` (une ligne = un marché + une sélection + une côte, voir section 5.1) déclenche son propre calcul de value, en le rapprochant de l'estimation correspondante produite par l'agent analyste principal (pour le 1X2) ou l'agent analyste multi-marchés (pour toutes les autres familles de niveau 1, voir section 6.4).

### 7.1 Stratégie de retrait de marge selon la cardinalité du marché

Tous les marchés ne se traitent pas de la même façon pour le retrait de marge, parce que la méthode de Shin (section 7.2) nécessite de connaître la côte de **toutes** les issues d'un même marché — réaliste pour certains marchés, pas pour d'autres. Ce tableau couvre désormais l'ensemble des familles de niveau 1 (section 6.1) :

| Famille | Cardinalité | Stratégie de retrait de marge |
|---|---|---|
| Résultat (1X2) | 3 issues | Méthode de Shin, si les 3 côtes sont capturées |
| Double chance | 3 issues (1X, X2, 12) | Méthode de Shin — noter que ces 3 issues sont mutuellement non exclusives par construction (chevauchement structurel), donc la marge affichée par le bookmaker sur ce marché n'est pas directement comparable à celle du 1X2 ; traiter comme un marché à part avec ses 3 côtes propres |
| Handicap à 3 choix / asiatique | 2 ou 3 issues selon la ligne | Méthode de Shin, par ligne de handicap capturée (chaque ligne de handicap est un marché distinct à retraiter séparément) |
| Total de buts (over/under) | 2 issues (plus / moins) | Méthode de Shin, si les 2 côtes sont capturées |
| BTTS (les deux équipes marquent) | 2 issues (oui / non) | Méthode de Shin, si les 2 côtes sont capturées |
| Cartons (over/under) | 2 issues | Méthode de Shin, si les 2 côtes sont capturées |
| Cages inviolées | 2 issues (oui / non) | Méthode de Shin, si les 2 côtes sont capturées |
| Buteur/passeur (un joueur donné) | Cardinalité élevée non exhaustive (tous les joueurs susceptibles de marquer) | Impraticable de capturer toutes les issues — utiliser une marge par défaut spécifique à ce type de marché (voir `marge_bookmaker_par_defaut_par_marche` en section 12), car l'overround des marchés buteurs est structurellement plus élevé que celui des marchés à 2-3 issues |

**Règle générale** : si l'utilisateur n'a capturé qu'une seule issue d'un marché à 2 ou 3 issues, l'application doit l'inviter à capturer également l'issue complémentaire pour permettre un retrait de marge par la méthode de Shin. Si l'utilisateur ne le fait pas, le comparateur se rabat automatiquement sur la marge par défaut du type de marché concerné, avec un indicateur clair dans le résultat que la marge n'a pas été calculée précisément (`marge_estimee: true`).

**Marchés de niveau 2** (score exact, multiscores, pair/impair, etc., voir section 6.1.2) : non traités par le comparateur par défaut, faute d'estimation de l'agent analyste pour ces familles. Si un utilisateur active ces marchés en configuration malgré l'edge structurellement faible, le comparateur applique une marge par défaut générique élevée (reflétant l'overround typiquement plus important de ces marchés) et plafonne systématiquement le niveau de confiance à "faible", quelle que soit la value calculée — pour éviter qu'une value apparente sur ces marchés à cardinalité très élevée soit interprétée comme fiable.

### 7.2 Retrait de la marge — méthode de Shin (recommandée dès le MVP)

**Pourquoi pas une normalisation proportionnelle simple** : elle suppose que la marge du bookmaker est répartie également entre toutes les issues d'un marché. Or la littérature documente un phénomène robuste, le **favorite-longshot bias** : les bookmakers chargent disproportionnellement plus de marge sur les issues peu probables (outsiders) que sur les issues favorites, parce que les parieurs récréatifs ont tendance à surestimer les chances des résultats rares et continuent d'y parier malgré une cote désavantageuse. Une normalisation proportionnelle simple sous-estime donc la probabilité réelle des favoris et surestime celle des outsiders, ce qui fausserait systématiquement le calcul de value dans les deux sens.

**Principe de la méthode de Shin** : elle modélise la marge comme provenant en partie d'une proportion d'"insiders" (parieurs disposant d'informations supérieures) dans le marché, ce qui a pour effet mathématique de redistribuer la marge de façon non uniforme, plus lourdement sur les issues à faible probabilité — reproduisant ainsi le biais observé empiriquement.

Formule (résolution itérative) : pour un marché à N issues avec cotes `cote_1 ... cote_N`, on cherche le paramètre `z` (proportion d'insiders, compris entre 0 et 1) qui satisfait :

```
Σ_i  sqrt( z² + 4(1-z) × (1/cote_i)² / Σ_j(1/cote_j) )  −  z
    ────────────────────────────────────────────────────────  =  1
                        2(1-z)
```

Cette équation n'a pas de solution analytique simple ; elle se résout numériquement (recherche par bissection sur `z` entre 0 et une borne raisonnable comme 0.2, ou via une librairie d'optimisation scalaire). Une fois `z` trouvé, la probabilité implicite corrigée de chaque issue i est :

```
probabilite_implicite_shin_i = ( sqrt( z² + 4(1-z) × (1/cote_i)² / Σ_j(1/cote_j) )  −  z )  /  ( 2(1-z) )
```

Cette formule s'applique identiquement, que N=2 (marché binaire over/under) ou N=3 (1X2) — seule la taille de la somme change.

**Implémentation** : prévoir une fonction dédiée (`comparator/shin_method.py`), générique sur le nombre d'issues, avec une résolution numérique robuste (ex : `scipy.optimize.brentq` sur l'intervalle de `z`), un test unitaire vérifiant que la somme des probabilités corrigées vaut bien 1.0 pour un marché à 2 issues et à 3 issues, et un repli automatique sur la marge par défaut du type de marché (section 7.1) si la résolution numérique échoue à converger (avec un log explicite de ce repli, pour ne jamais échouer silencieusement).

### 7.3 Rapprochement entre côte capturée et estimation de l'analyste

Pour chaque `odds_snapshot` (marché + sélection capturés par l'utilisateur), le comparateur cherche l'estimation correspondante :

1. **Correspondance exacte** : une ligne `analysis` existe déjà pour ce `match_id` + `marche` + `selection` exact (ex : l'agent multi-marchés a bien produit une estimation pour "plus_2.5_buts" et l'utilisateur a capturé "plus_2.5_buts") → utilisation directe.
2. **Absence de correspondance exacte** : la sélection capturée ne correspond à aucun seuil/candidat couvert par l'analyse dense (ex : l'utilisateur a capturé "plus_1.75_buts", un seuil non standard, ou un joueur absent de la liste de candidats analysés) → déclenchement d'un appel ciblé complémentaire à l'agent concerné (principal ou multi-marchés) sur cette sélection précise, plutôt que d'ignorer l'opportunité ou d'interpoler silencieusement une estimation non demandée à l'agent.
3. Dans les deux cas, le résultat est persisté normalement en `analysis`, avec `version_agent` renseigné, pour rester cohérent avec le reste du pipeline.

### 7.4 Calcul de la value

```
value = (probabilite_estimee × cote) - 1
```

### 7.5 Filtrage

- `value > seuil_value_minimum` (paramètre configurable, voir section 12).
- `niveau_confiance` de l'analyse ∈ {moyen, élevé}.
- `niveau_risque` (voir section 8) n'est pas "élevé".
- `niveau_confiance_extraction` de la capture d'origine (voir section 6.2) ne doit pas être "faible" — une côte mal extraite ne doit jamais alimenter un calcul de value sans avoir été confirmée manuellement par l'utilisateur.

### 7.6 Effet du risque d'intégrité sur la confiance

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

1. **Filtrage** : ne garder que les opportunités ayant passé les filtres du comparateur (section 7.5).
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

### 9.3 Garde-fou obligatoire — affichage de la probabilité combinée réelle

**Constat mathématique important** : combiner plusieurs sélections à forte probabilité individuelle ne "sécurise" pas un coupon — la probabilité de succès du ticket entier est le produit des probabilités individuelles, toutes inférieures à 1, et **diminue donc à chaque sélection ajoutée**, même si chaque sélection semble individuellement sûre. Exemple : 4 sélections à 85% de probabilité chacune donnent une probabilité combinée de gain d'environ 52%, pas 85%. Une 5ᵉ sélection à 85% fait tomber ce chiffre sous les 50%.

Pour éviter que cette mécanique ne soit mal comprise par l'utilisateur (ou par un futur contributeur du projet), l'interface et l'agent notificateur doivent respecter ces règles, non négociables :

- **Toujours afficher la probabilité combinée réelle du coupon** (`probabilite_combinee`), pas seulement la cote combinée — l'un ne doit jamais être montré sans l'autre.
- Ne jamais présenter un coupon avec un vocabulaire qui suggère une garantie ("gain assuré", "sûr à 100%", "sans risque") — utiliser systématiquement un vocabulaire probabiliste ("probabilité estimée de X%", "espérance de gain positive selon l'analyse").
- Le profil "prudent" (section 9.2) doit privilégier explicitement un **nombre de sélections plus faible** plutôt qu'un nombre de sélections identique aux autres profils mais avec des probabilités individuelles plus hautes — c'est le nombre de sélections, pas seulement leur probabilité individuelle, qui détermine la probabilité de succès du ticket entier.
- Un message d'avertissement doit accompagner tout coupon dont la probabilité combinée descend sous un seuil configurable (ex : 50%), rappelant que le ticket est plus susceptible de perdre que de gagner malgré une éventuelle value positive.

### 9.4 Garde-fou de conception (fréquence et volume)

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
marches_niveau_1_actifs:                    # nouveau en v5 — voir taxonomie section 6.1
  - { famille: "resultat", periodes: ["fin_de_match", "1ere_mi_temps", "2eme_mi_temps"] }
  - { famille: "double_chance", periodes: ["fin_de_match"] }
  - { famille: "handicap_3_choix", periodes: ["fin_de_match"] }
  - { famille: "handicap_asiatique", periodes: ["fin_de_match"] }
  - { famille: "total_buts", periodes: ["fin_de_match", "1ere_mi_temps", "2eme_mi_temps"], par_equipe: true }
  - { famille: "btts", periodes: ["fin_de_match"] }
  - { famille: "cartons", periodes: ["fin_de_match"] }
  - { famille: "cage_inviolee", periodes: ["fin_de_match"], par_equipe: true }
  - { famille: "buteur_passeur", periodes: ["fin_de_match"] }

marches_niveau_2_actifs: []                  # nouveau en v5 — vide par défaut ; score_exact, multiscores, nombre_exact_buts, pair_impair, methode_victoire disponibles mais désactivés par défaut (voir 6.1.2)

```yaml
competitions_couvertes: []

seuils_comparateur:
  value_minimum: 0.05
  confiances_acceptees: ["moyen", "eleve"]
  confiance_extraction_minimum: "moyen"     # nouveau en v2 : rejette les côtes mal extraites
  marge_bookmaker_par_defaut: 0.05          # utilisée en dernier recours si aucune marge par marché n'est définie
  methode_retrait_marge: "shin"             # nouveau en v3 : "shin" par défaut, repli automatique sur "proportionnelle" si non-convergence
  shin_z_borne_max: 0.2                     # borne supérieure raisonnable pour la recherche du paramètre z
  marge_bookmaker_par_defaut_par_marche:    # nouveau en v4 : l'overround varie structurellement selon le type de marché
    "1x2": 0.05
    buts: 0.06
    cartons: 0.07
    buteur_passeur: 0.15                    # overround typiquement plus élevé sur les marchés à forte cardinalité

marches_denses:                             # nouveau en v4 : couverture standard demandée à l'agent multi-marchés par match
  buts_seuils_standards: [1.5, 2.5, 3.5]
  cartons_seuils_standards: [3.5, 4.5, 5.5]
  nombre_candidats_buteurs: 6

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
  nombre_selections_par_profil:             # nouveau en v3 : le profil "prudent" limite le nombre de sélections plutôt que d'empiler des favoris
    prudent: 2
    equilibre: 4
    audacieux: 6
  seuil_avertissement_probabilite_combinee: 0.5   # nouveau en v3 : déclenche un message d'avertissement explicite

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
- **Favorite-longshot bias** : phénomène documenté où les bookmakers appliquent une marge disproportionnellement plus élevée sur les issues peu probables (outsiders) que sur les favoris, car les parieurs récréatifs surestiment systématiquement les chances des résultats rares.
- **Méthode de Shin** : méthode de retrait de la marge bookmaker qui corrige le favorite-longshot bias, en modélisant une proportion d'"insiders" dans le marché plutôt qu'une répartition uniforme de la marge entre toutes les issues.

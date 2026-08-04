# Règlement de Développement — Agent IA d'Analyse de Paris Sportifs

**Version** : 1.0
**Date** : 10 juillet 2026
**Document de référence** : `SPEC_TECHNIQUE_v2.md`
**Destinataire** : équipe de développement & agents de codage IA

---

## Table des matières

1. [Principes Fondamentaux](#1-principes-fondamentaux)
2. [Organisation du Projet](#2-organisation-du-projet)
3. [Standards de Code — Python](#3-standards-de-code--python)
4. [Workflow Git & Stratégie de Branches](#4-workflow-git--stratégie-de-branches)
5. [Stratégie de Tests](#5-stratégie-de-tests)
6. [Gestion des Agents LLM & Prompts](#6-gestion-des-agents-llm--prompts)
7. [Gestion de la Configuration](#7-gestion-de-la-configuration)
8. [Gestion des Erreurs & Robustesse](#8-gestion-des-erreurs--robustesse)
9. [Sécurité & Contraintes Légales](#9-sécurité--contraintes-légales)
10. [Base de Données & Migrations](#10-base-de-données--migrations)
11. [Documentation](#11-documentation)
12. [Plan de Développement par Phases](#12-plan-de-développement-par-phases)
13. [Règles Métier Non-Négociables](#13-règles-métier-non-négociables)

---

## 1. Principes Fondamentaux

### 1.1 Philosophie de développement

- **Spec-first** : toute implémentation se réfère à `SPEC_TECHNIQUE_v2.md` comme source unique de vérité. En cas de doute, relire la spec avant de coder.
- **Simplicité avant complexité** : ne pas introduire une abstraction ou une dépendance sans un besoin avéré. Le projet démarre en prototype (Phase 0) et monte en maturité progressivement.
- **Déterministe par défaut** : seuls les agents d'extraction vision et d'analyse utilisent un LLM. Tout le reste (comparateur, risque d'intégrité, coupon builder, orchestration) est du code déterministe testable.
- **Traçabilité complète** : chaque donnée doit pouvoir être reliée à sa source (capture utilisateur, appel LLM, source externe). Le champ `source_confirmation`, `extraction_result_id`, et `version_agent` sont obligatoires.
- **Fail-safe** : en cas d'erreur, le système doit échouer de manière explicite et traçable — jamais silencieusement.

### 1.2 Règle d'or pour les décisions d'implémentation

> Si une information nécessaire n'est pas couverte par la spec technique, la **signaler comme hypothèse explicite** (dans un commentaire `# HYPOTHESE:` ou une issue) plutôt que de deviner silencieusement.

### 1.3 Principes SOLID

- **S** : chaque module a une responsabilité unique (un agent = une tâche).
- **O** : les agents sont ouverts à l'extension (nouveaux marchés, nouveaux bookmakers) mais fermés à la modification de leur interface.
- **L** : les sous-classes ou variantes d'agents doivent être substituables sans casser le pipeline.
- **I** : les interfaces (classes abstraites) des agents sont minimales — ne pas forcer un agent à implémenter des méthodes inutiles.
- **D** : l'orchestrateur dépend d'abstractions (interfaces d'agents), pas d'implémentations concrètes.

---

## 2. Organisation du Projet

### 2.1 Structure des répertoires

La structure suit exactement celle définie dans la spec technique (section 4) :

```
sports-betting-agent/
├── config/
│   └── config.yaml                    # Configuration centralisée (section 12 de la spec)
├── ingestion/
│   ├── upload_handler.py              # Réception des captures uploadées
│   ├── vision_extraction.py           # Appel à l'agent de vision Claude
│   └── entity_matching.py             # Fuzzy matching équipes/compétitions
├── enrichment/
│   └── external_sources.py            # Stats, blessures, arbitre (sources légales)
├── storage/
│   ├── models.py                      # Modèles SQLAlchemy ou équivalent
│   ├── migrations/                    # Migrations Alembic
│   └── db.py                          # Connexion et session DB
├── agents/
│   ├── prompts/
│   │   ├── extraction_vision.md       # Prompt agent vision (spécifié en 6.1)
│   │   ├── analyste_principal.md      # Prompt analyste 1X2 (spécifié en 6.2)
│   │   └── analyste_multi_marches.md  # Prompt analyste multi-marchés (spécifié en 6.3)
│   ├── base.py                        # Classe abstraite Agent
│   ├── extraction_vision.py           # Implémentation agent vision
│   ├── analyste_principal.py          # Implémentation analyste 1X2
│   └── analyste_multi_marches.py      # Implémentation analyste multi-marchés
├── comparator/
│   ├── implied_probability.py         # Conversion côte → probabilité implicite
│   └── value_calculator.py            # Calcul de value + filtrage
├── integrity/
│   └── risk_scoring.py                # Score de risque d'intégrité
├── coupon_builder/
│   └── builder.py                     # Algorithme de composition de coupons
├── notifier/
│   ├── dashboard/                     # Interface web (upload, confirmation, dashboard)
│   └── telegram_bot.py               # Notifications
├── orchestrator/
│   └── scheduler.py                   # Orchestration du pipeline
├── tests/
│   ├── unit/                          # Tests unitaires
│   ├── integration/                   # Tests d'intégration
│   └── fixtures/                      # Données de test (captures, JSON)
├── pyproject.toml                     # Dépendances et configuration Python
├── alembic.ini                        # Configuration Alembic
├── REGLEMENT_DEVELOPPEMENT.md         # Ce document
└── README.md                          # Documentation utilisateur
```

### 2.2 Conventions de nommage

| Élément | Convention | Exemple |
|---------|-----------|---------|
| Fichiers Python | `snake_case` | `value_calculator.py` |
| Classes | `PascalCase` | `ValueCalculator` |
| Fonctions / méthodes | `snake_case` | `calculate_value()` |
| Variables | `snake_case` | `probabilite_estimee` |
| Constantes | `UPPER_SNAKE_CASE` | `DEFAULT_MARGIN` |
| Tables SQL | `snake_case` (singulier) | `extraction_result` |
| Colonnes SQL | `snake_case` | `equipe_domicile_texte_brut` |
| Fichiers de prompt | `snake_case` + `.md` | `analyste_principal.md` |
| Branches Git | `kebab-case` | `feat/vision-extraction` |

### 2.3 Dépendances entre modules

```
                   ┌─────────────┐
                   │ orchestrator│ (coordonne tout)
                   └──────┬──────┘
          ┌───────────────┼───────────────┐
    ┌─────┴─────┐  ┌──────┴──────┐  ┌─────┴─────┐
    │ ingestion │  │  enrichment │  │  agents   │
    └─────┬─────┘  └──────┬──────┘  └─────┬─────┘
          │               │               │
          └───────────────┼───────────────┘
                   ┌──────┴──────┐
                   │   storage   │
                   └──────┬──────┘
          ┌───────────────┼───────────────┐
    ┌─────┴─────┐  ┌──────┴──────┐  ┌─────┴──────┐
    │comparator │  │  integrity  │  │coupon_builder│
    └───────────┘  └─────────────┘  └─────┬──────┘
                                          │
                                    ┌─────┴─────┐
                                    │ notifier  │
                                    └───────────┘
```

Règle : **pas d'imports circulaires**. Les imports suivent un flux descendant : `orchestrator` → modules métier → `storage`. `storage` n'importe jamais les modules métier.

---

## 3. Standards de Code — Python

### 3.1 Style

- **Formateur** : `ruff` (remplace Black + isort + flake8). Configuration dans `pyproject.toml`.
- **Typage** : tout le code doit être typé avec les annotations Python (`def calculer(value: float, cote: float) -> float:`). Exécuter `mypy --strict` avant chaque commit.
- **Docstrings** : format Google style pour toutes les fonctions publiques.

```python
def calculate_value(probabilite_estimee: float, cote: float) -> float:
    """Calcule la value d'une opportunité de pari.

    Formule : value = (probabilite_estimee × cote) - 1

    Args:
        probabilite_estimee: Probabilité estimée par l'agent d'analyse (entre 0 et 1).
        cote: Cote décimale extraite de la capture utilisateur.

    Returns:
        La value calculée. Positive = opportunité, négative = pas d'edge.

    Raises:
        ValueError: Si probabilite_estimee n'est pas dans [0, 1] ou si cote < 1.
    """
    if not 0 <= probabilite_estimee <= 1:
        raise ValueError(f"probabilite_estimee doit être entre 0 et 1, reçu {probabilite_estimee}")
    if cote < 1:
        raise ValueError(f"cote doit être >= 1, reçu {cote}")
    return (probabilite_estimee * cote) - 1
```

### 3.2 Imports

Ordre strict :
1. Librairies standard (`os`, `json`, `datetime`)
2. Librairies tierces (`anthropic`, `sqlalchemy`, `rapidfuzz`)
3. Modules internes (`from storage.models import Match`)

Séparés par une ligne blanche.

### 3.3 Gestion des Exceptions

- **Jamais** de `except Exception: pass` ou `except: pass`.
- Toujours logger l'erreur avant de la relayer ou de la gérer.
- Les exceptions métier doivent hériter d'une classe de base `BetExpertError`.
- Utiliser `try/finally` pour les ressources (fichiers, connexions DB).

```python
class BetExpertError(Exception):
    """Classe de base pour toutes les erreurs métier du système."""

class ExtractionError(BetExpertError):
    """Erreur lors de l'extraction vision d'une capture."""

class ConfidenceTooLowError(BetExpertError):
    """Le niveau de confiance est insuffisant pour poursuivre le pipeline."""
```

### 3.4 Logging

- Utiliser le module `logging` standard, structuré avec des noms de loggers hiérarchiques.
- Format : `%(asctime)s [%(levelname)s] %(name)s: %(message)s`
- Niveaux : `DEBUG` (développement), `INFO` (opérations normales), `WARNING` (anomalies récupérables), `ERROR` (échecs).
- Logger les appels LLM avec : prompt utilisé, tokens consommés, coût estimé, durée.

### 3.5 Environnement Virtuel & Dépendances

- Utiliser `venv` ou `uv` pour la gestion des dépendances.
- Fichier `pyproject.toml` avec les dépendances versionnées de manière stricte (`==` pour la reproductibilité).
- Diviser les dépendances en groupes : `[dependencies]` (production), `[dev]` (tests, linting), `[all]`.
- Pas de dépendance non utilisée dans le projet.

---

## 4. Workflow Git & Stratégie de Branches

### 4.1 Modèle de branches

```
main          ───●──────────●──────────●────── (stable, déployable)
                  \         / \        /
develop           ●──●──●──●   ●──●──●──      (intégration)
                      \       /
feat/xxx              ●──●──●                  (feature branches)
```

- **`main`** : code en production. Merge uniquement depuis `develop` ou hotfix. Protégée.
- **`develop`** : branche d'intégration continue. Merge des features terminées.
- **`feat/<nom>`** : une branche par fonctionnalité. Part de `develop`, revient dans `develop`.
- **`fix/<nom>`** : corrections de bugs.
- **`chore/<nom>`** : tâches non-fonctionnelles (config, CI/CD, refactoring).

### 4.2 Convention de commits

Format strict **Conventional Commits** :

```
<type>(<scope>): <description>

[body optionnel]
```

Types autorisés :
- `feat` : nouvelle fonctionnalité
- `fix` : correction de bug
- `refactor` : refactoring sans changement fonctionnel
- `test` : ajout ou modification de tests
- `docs` : documentation
- `chore` : tâches de maintenance
- `perf` : optimisation de performance

Exemples :
```
feat(extraction): implementer l'agent de vision avec Claude API
fix(comparator): corriger la normalisation de marge pour les marchés à 2 issues
refactor(integrity): extraire les règles de scoring dans un fichier de config
```

### 4.3 Pull Requests

- **Toute PR doit être liée à une issue** ou une tâche documentée.
- **Taille maximale** : 400 lignes modifiées. Au-delà, découper.
- **Checklist obligatoire** avant merge :
  - [ ] Tests unitaires passent
  - [ ] `ruff` sans erreur
  - [ ] `mypy` strict sans erreur
  - [ ] Pas de régression sur les tests existants
  - [ ] La spec technique est respectée (section de référence mentionnée)
- **Revue** : au moins un relecteur (humain ou IA). Le code doit être compréhensible sans explication orale.

---

## 5. Stratégie de Tests

### 5.1 Pyramide des tests

```
        ┌──────┐
        │ E2E  │  ~5%   : un cycle complet (upload → extraction → analyse → coupon)
        ├──────┤
        │ Int. │ ~20%   : interaction entre 2-3 modules réels
        ├──────┤
        │ Unit │ ~75%   : une fonction/classe isolée
        └──────┘
```

### 5.2 Tests Unitaires

- **Framework** : `pytest`.
- Chaque fonction publique a au moins un test de succès et un test d'erreur.
- Les fonctions déterministes (comparateur, risque, coupon builder) doivent avoir une couverture > 90%.
- Mocker les appels externes (LLM, API, DB).
- Utiliser des fixtures `pytest` pour les données de test réutilisables.

```python
# tests/unit/comparator/test_value_calculator.py
import pytest
from comparator.value_calculator import calculate_value

def test_calculate_value_positive_edge():
    """Une probabilité de 0.6 sur une cote de 2.0 donne une value de 0.2."""
    assert calculate_value(0.6, 2.0) == pytest.approx(0.2)

def test_calculate_value_no_edge():
    """Une probabilité de 0.4 sur une cote de 2.0 donne une value de -0.2."""
    assert calculate_value(0.4, 2.0) == pytest.approx(-0.2)

def test_calculate_value_invalid_probability():
    """Une probabilité hors de [0,1] doit lever ValueError."""
    with pytest.raises(ValueError):
        calculate_value(1.5, 2.0)
```

### 5.3 Tests d'Intégration

- Tester les flux entre modules réels (ex : `entity_matching` → `db`).
- Utiliser une base de données de test (PostgreSQL ou SQLite en mémoire pour les tests rapides).
- Tester la validation de schéma JSON pour les sorties d'agents LLM.

### 5.4 Tests End-to-End

- Un scénario complet : upload simulé → extraction mockée → confirmation → analyse mockée → coupon.
- Utile pour valider le pipeline et l'orchestrateur.

### 5.5 Exécution des tests

```bash
# Tous les tests
pytest

# Tests unitaires uniquement
pytest tests/unit/

# Avec couverture
pytest --cov=. --cov-report=term-missing

# Avec parallélisation
pytest -n auto
```

---

## 6. Gestion des Agents LLM & Prompts

### 6.1 Architecture des agents

Tous les agents LLM implémentent une interface commune :

```python
from abc import ABC, abstractmethod
from typing import Any

class BaseAgent(ABC):
    """Interface commune pour tous les agents LLM du système."""

    @abstractmethod
    async def execute(self, input_data: dict[str, Any]) -> dict[str, Any]:
        """Exécute l'agent et retourne un résultat structuré validé."""

    @abstractmethod
    def validate_output(self, output: dict[str, Any]) -> bool:
        """Valide que la sortie respecte le schéma JSON attendu."""
```

### 6.2 Gestion des Prompts

- **Les prompts sont versionnés** avec le code. Chaque modification de prompt est un commit.
- Les prompts sont stockés dans `agents/prompts/` au format Markdown, tels que spécifiés dans la spec technique.
- Le champ `version_agent` dans la table `analysis` permet de comparer les performances entre versions de prompt.
- **Ne jamais modifier un prompt en production sans backtesting préalable** (Phase 2+).

### 6.3 Validation des Sorties LLM

- **Obligatoire** : toute sortie LLM doit être validée contre un schéma JSON strict (utiliser `pydantic`).
- En cas de non-conformité : logger l'erreur, incrémenter un compteur d'échecs, et réessayer (max 2 retries).
- Ne jamais persister une sortie LLM brute sans validation de schéma.

```python
from pydantic import BaseModel, Field

class ExtractionVisionOutput(BaseModel):
    equipe_domicile_texte_brut: str
    equipe_exterieure_texte_brut: str
    competition_texte_brut: str | None
    marche: str
    selection: str
    cote_extraite: float
    heure_coup_envoi_texte_brut: str | None
    niveau_confiance_extraction: str  # "faible" | "moyen" | "eleve"
    elements_illisibles: list[str] = Field(default_factory=list)
```

### 6.4 Gestion des Coûts

- Logger systématiquement le nombre de tokens consommés par appel LLM.
- Estimer le coût approximatif (prix par token du modèle utilisé).
- Mettre en place un budget d'alerte (ex : si le coût mensuel dépasse N euros, notifier).

### 6.5 Timeouts et Retries

- Timeout par défaut : 60s pour les appels LLM.
- Stratégie de retry : exponential backoff (1s, 2s, 4s) avec max 3 tentatives.
- Si l'appel échoue après tous les retries : marquer l'extraction/analyse comme `ECHEC` et notifier.

---

## 7. Gestion de la Configuration

### 7.1 Source unique de configuration

Tous les paramètres ajustables sont dans `config/config.yaml`. Aucun seuil, poids, ou règle n'est codé en dur.

### 7.2 Accès à la configuration

```python
# config/loader.py
import yaml
from pathlib import Path
from typing import Any

class Config:
    """Singleton de configuration chargé depuis config.yaml."""

    _instance: "Config | None" = None
    _data: dict[str, Any]

    def __new__(cls) -> "Config":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            config_path = Path(__file__).parent / "config.yaml"
            with open(config_path) as f:
                cls._instance._data = yaml.safe_load(f)
        return cls._instance

    def get(self, *keys: str, default: Any = None) -> Any:
        """Accès par chemin de clés : config.get('seuils_comparateur', 'value_minimum')."""
        value = self._data
        for key in keys:
            value = value.get(key)
            if value is None:
                return default
        return value

# Usage
config = Config()
value_min = config.get("seuils_comparateur", "value_minimum", default=0.05)
```

### 7.3 Validation de la configuration

Au démarrage, valider que toutes les clés obligatoires sont présentes et ont des valeurs dans les plages attendues. Refuser de démarrer si la configuration est invalide.

---

## 8. Gestion des Erreurs & Robustesse

### 8.1 Principe général

> Mieux vaut ne pas produire de résultat que de produire un résultat faux.

### 8.2 Pipeline et Gestion des Échecs

Chaque étape du pipeline peut échouer indépendamment. L'orchestrateur doit :

1. **Isoler** les échecs : si l'analyse d'un match échoue, les autres continuent.
2. **Tracer** : chaque étape loggue son statut (succès, échec, ignoré) avec l'ID du match.
3. **Notifier** : l'utilisateur est informé des échecs via le dashboard.
4. **Reprendre** : possibilité de relancer une étape spécifique sans recommencer tout le pipeline.

### 8.3 États des entités

| Entité | États possibles |
|--------|----------------|
| `capture_upload` | `en_attente`, `extrait`, `confirme`, `rejete` |
| `extraction_result` | lié au statut de capture |
| `match` | `en_attente_extraction`, `en_attente_confirmation`, `confirme`, `en_cours_analyse`, `analyse_termine`, `erreur` |
| `analysis` | `en_attente`, `termine`, `echec` |

### 8.4 Circuit Breaker pour les appels externes

Pour les API externes (LLM, enrichissement), implémenter un pattern Circuit Breaker :
- Si N échecs consécutifs → ouvrir le circuit (ne plus appeler pendant M minutes).
- Après M minutes → half-open (tester un appel, refermer si OK).

---

## 9. Sécurité & Contraintes Légales

### 9.1 Règle d'Or — Aucun accès automatisé à betpawa

> **AUCUN code du système ne doit initier une requête réseau vers betpawa.**

Cette règle est non-négociable. Si un développeur ou un agent identifie un besoin qui semblerait nécessiter un accès à betpawa, il doit le **signaler comme point bloquant** plutôt que d'implémenter un contournement.

### 9.2 Sources de données externes

- Toute source externe (API-Football, Sportmonks, etc.) doit avoir un accès légal explicite.
- Valider les CGU de chaque source avant intégration.
- Documenter la source et les conditions d'utilisation dans le code.

### 9.3 Données utilisateurs

- Les captures uploadées contiennent potentiellement des informations personnelles (solde de compte, etc.). Les stocker avec un TTL et les supprimer automatiquement après extraction + confirmation.
- Ne jamais logger le contenu des captures (les images) — logger uniquement les métadonnées.
- Les données extraites (équipes, côtes) ne sont pas personnelles mais doivent être protégées.

### 9.4 Mise automatisée

- **Jamais** implémenter de mise automatisée réelle sans confirmation humaine explicite.
- Le système est un outil d'aide à la décision, pas un exécuteur automatique de paris.

### 9.5 Risque d'intégrité

- Le score de risque ne doit jamais être présenté comme une accusation de match truqué.
- Dans l'interface utilisateur, n'afficher que le niveau catégoriel (faible/moyen/élevé), pas le détail des signaux.
- Le détail est conservé en base pour audit uniquement.

---

## 10. Base de Données & Migrations

### 10.1 ORM & Migrations

- **ORM** : SQLAlchemy 2.x avec async support.
- **Migrations** : Alembic, avec une migration par changement de schéma.
- **Nommage des migrations** : descriptif (`add_extraction_result_table`, `add_bookmaker_profile`).

### 10.2 Règles de modélisation

- **UUIDs** comme clés primaires (jamais d'auto-incrément exposé).
- **Timestamps** obligatoires sur toutes les tables principales : `cree_le`, `modifie_le`.
- **Pas de cascade delete** : les suppressions sont logiques (soft delete ou archivage). La traçabilité est prioritaire sur le nettoyage.
- Les champs JSON (`alias`, `facteurs_cles`, `donnees_manquantes`) sont validés à l'écriture.

### 10.3 Indexation

- Index sur `(match_id, cree_le)` pour les analyses (requêtage par match avec tri temporel).
- Index sur `(utilisateur_id, cree_le)` pour les coupons.
- Index sur `(competition_id, coup_envoi)` pour les matchs à venir.

### 10.4 Pas de contrainte SQL pour `une_selection_par_match`

Cette règle varie selon le bookmaker de l'utilisateur. Elle est implémentée en **logique applicative** dans le coupon builder, pas en contrainte SQL (cf. section 5.2 de la spec).

---

## 11. Documentation

### 11.1 Documentation du code

- Docstrings Google-style pour toutes les fonctions publiques.
- Commentaires uniquement pour le **pourquoi**, pas le **quoi** (le code dit déjà quoi).
- Les formules métier (calcul de value, score de risque) sont documentées avec la référence à la section de la spec.

### 11.2 Documentation du projet

- `README.md` : vue d'ensemble, installation, démarrage rapide.
- `SPEC_TECHNIQUE_v2.md` : spécification technique de référence.
- `REGLEMENT_DEVELOPPEMENT.md` : ce document.
- `CHANGELOG.md` : historique des versions et changements.

### 11.3 ADR (Architecture Decision Records)

Pour toute décision architecturale significative, créer un fichier dans `docs/adr/` :

```
docs/adr/
├── 001-choix-postgresql.md
├── 002-pas-d-acces-betpawa.md
└── 003-fuzzy-matching-rapidfuzz.md
```

Format :
- Titre
- Contexte
- Décision
- Conséquences
- Alternatives considérées

---

## 12. Plan de Développement par Phases

Le développement suit le plan en 4 phases défini dans la spec technique (section 11).

### Phase 0 — Prototype Manuel (actuelle)

**Objectif** : valider que les agents LLM fonctionnent correctement.

Livrables :
- [ ] Prompts figés pour les 3 agents (vision, analyste 1X2, analyste multi-marchés)
- [ ] Test manuel d'extraction sur un échantillon de captures
- [ ] Validation qualitative des analyses sur quelques matchs
- [ ] Script de test pour appeler les agents et valider le JSON de sortie

Definition of Done :
- L'agent d'extraction lit ≥ 90% des captures nettes
- Les agents d'analyse respectent le schéma JSON attendu

### Phase 1 — MVP

**Objectif** : pipeline complet fonctionnel de bout en bout.

Livrables :
- [ ] Interface d'upload et de confirmation
- [ ] Module de fuzzy matching avec file de confirmation
- [ ] Enrichissement automatisé (matchs confirmés uniquement)
- [ ] Comparateur, scoring d'intégrité, coupon builder
- [ ] Dashboard minimal
- [ ] Base de données complète avec migrations

Definition of Done :
- Un cycle complet (upload → extraction → confirmation → analyse → coupon) fonctionne sans intervention manuelle au-delà de l'upload et de la confirmation utilisateur

### Phase 2 — Fiabilisation

**Objectif** : calibrer et fiabiliser le système.

Livrables :
- [ ] Backtesting systématique
- [ ] Calibration des seuils et poids
- [ ] Monitoring des coûts API LLM
- [ ] Amélioration du fuzzy matching (table `alias`)

### Phase 3 — Extension

**Objectif** : étendre les capacités.

Livrables :
- [ ] Profils bookmaker additionnels
- [ ] Marchés additionnels
- [ ] Affinement des prompts

### Règle de progression

Ne pas commencer une phase tant que la Definition of Done de la phase précédente n'est pas atteinte.

---

## 13. Règles Métier Non-Négociables

Ces règles sont extraites de la spec technique et doivent être respectées **impérativement** dans toute implémentation.

| # | Règle | Section Spec |
|---|-------|-------------|
| R1 | Aucun code ne doit initier une requête réseau vers betpawa | 1.3, 13 |
| R2 | Toute sortie LLM doit être validée contre un schéma JSON strict avant persistance | 6.4 |
| R3 | Aucun seuil, poids, ou règle bookmaker n'est codé en dur — tout est dans `config.yaml` | 12, 13 |
| R4 | `niveau_confiance_extraction = "faible"` → pas d'avancement dans le pipeline sans confirmation manuelle | 7.4, 13 |
| R5 | Le texte brut extrait est conservé avant tout rapprochement d'entité | 5.2, 13 |
| R6 | Pas de mise automatisée réelle sans confirmation humaine explicite | 1.3, 13 |
| R7 | Le score de risque d'intégrité n'est jamais présenté comme une accusation | 8.4 |
| R8 | L'interface n'affiche que le niveau catégoriel du risque, pas le détail des signaux | 8.4 |
| R9 | Les probabilités 1X2 doivent sommer à 1.0 | 6.2 |
| R10 | Ne jamais copier la cote extraite comme point de départ d'une analyse | 6.2, 6.3 |
| R11 | Marché buteur/passeur avec statut titulaire non confirmé → confiance faible systématique | 6.3 |
| R12 | Si l'arbitre n'est pas connu → indiquer dans `donnees_manquantes`, réduire confiance | 6.3 |
| R13 | `niveau_risque = "élevé"` → match exclu de toute opportunité | 7.5 |
| R14 | `niveau_risque = "moyen"` → confiance de l'analyse dégradée d'un cran | 7.5 |
| R15 | Les captures ont un TTL — ne pas les conserver indéfiniment | 3 |

---

## Annexe A : Checklist de Démarrage d'un Nouveau Module

Avant d'implémenter un nouveau module, vérifier :

1. [ ] La section correspondante de `SPEC_TECHNIQUE_v2.md` a été relue.
2. [ ] Les interfaces (entrée/sortie) sont définies et documentées.
3. [ ] Les modèles Pydantic de validation sont créés.
4. [ ] Les tests unitaires sont écrits **avant** l'implémentation (TDD recommandé).
5. [ ] La configuration nécessaire est ajoutée à `config.yaml`.
6. [ ] Les dépendances sont ajoutées à `pyproject.toml`.
7. [ ] La règle R1 (pas d'accès à betpawa) est vérifiée.

## Annexe B : Checklist de Code Review

- [ ] Le code respecte les conventions de nommage (section 2.2).
- [ ] Le typage est complet (`mypy --strict` passe).
- [ ] `ruff` passe sans erreur.
- [ ] Les docstrings sont présents sur les fonctions publiques.
- [ ] Les cas d'erreur sont gérés explicitement.
- [ ] Les appels LLM ont une validation de schéma.
- [ ] Aucune valeur n'est codée en dur (utilise `Config`).
- [ ] Les logs sont présents aux points clés.
- [ ] Les tests couvrent les cas nominaux et les cas d'erreur.
- [ ] La règle R1 est respectée (vérifier les imports et appels réseau).

---

*Ce document est vivant — toute modification de processus ou de règle doit être discutée, documentée, et versionnée.*

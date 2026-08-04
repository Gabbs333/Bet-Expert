# Règles de Développement — Bet Expert (Agent IA d'Analyse de Paris Sportifs)

**Version** : 2.0  
**Date** : 20 juillet 2026  
**Document de référence** : `SPEC_TECHNIQUE_v5.md`  
**Destinataire** : équipe de développement & agents de codage IA

---

## Table des matières

1. [Principes Fondamentaux](#1-principes-fondamentaux)
2. [Architecture & Organisation du Projet](#2-architecture--organisation-du-projet)
3. [Standards de Code — Python](#3-standards-de-code--python)
4. [Workflow Git & Stratégie de Branches](#4-workflow-git--stratégie-de-branches)
5. [Stratégie de Tests](#5-stratégie-de-tests)
6. [Gestion des Agents LLM & Prompts](#6-gestion-des-agents-llm--prompts)
7. [Architecture LLM-Agnostique](#7-architecture-llm-agnostique)
8. [Gestion de la Configuration](#8-gestion-de-la-configuration)
9. [Gestion des Erreurs & Robustesse](#9-gestion-des-erreurs--robustesse)
10. [Sécurité & Contraintes Légales](#10-sécurité--contraintes-légales)
11. [Base de Données & Migrations](#11-base-de-données--migrations)
12. [Documentation](#12-documentation)
13. [Plan de Développement par Phases](#13-plan-de-développement-par-phases)
14. [Règles Métier Non-Négociables](#14-règles-métier-non-négociables)
15. [Annexes](#15-annexes)

---

## 1. Principes Fondamentaux

### 1.1 Philosophie de développement

- **Spec-first** : toute implémentation se réfère à `SPEC_TECHNIQUE_v5.md` comme source unique de vérité. En cas de doute, relire la spec avant de coder.
- **Simplicité avant complexité** : ne pas introduire une abstraction ou une dépendance sans un besoin avéré.
- **Déterministe par défaut** : seuls les agents d'extraction vision et d'analyse utilisent un LLM. Tout le reste (comparateur, risque d'intégrité, coupon builder, orchestration) est du code déterministe testable.
- **LLM-agnostique** : le système ne doit jamais être verrouillé sur un fournisseur unique (Anthropic, OpenAI, etc.). Tout provider est interchangeable via `config.yaml` et l'architecture `BaseLLMProvider` (voir section 7).
- **Traçabilité complète** : chaque donnée doit pouvoir être reliée à sa source (capture utilisateur, appel LLM, source externe). Les champs `source_confirmation`, `extraction_result_id`, et `version_agent` sont obligatoires.
- **Fail-safe** : en cas d'erreur, le système doit échouer de manière explicite et traçable — jamais silencieusement.

### 1.2 Règle d'or pour les décisions d'implémentation

> Si une information nécessaire n'est pas couverte par la spec technique, la **signaler comme hypothèse explicite** (dans un commentaire `# HYPOTHESE:` ou une issue) plutôt que de deviner silencieusement.

### 1.3 Principes SOLID

- **S** : chaque module a une responsabilité unique (un agent = une tâche).
- **O** : les agents sont ouverts à l'extension (nouveaux marchés, nouveaux providers LLM) mais fermés à la modification de leur interface.
- **L** : les sous-classes ou variantes d'agents doivent être substituables sans casser le pipeline.
- **I** : les interfaces (classes abstraites) des agents sont minimales.
- **D** : l'orchestrateur dépend d'abstractions (`BaseAgent`, `BaseLLMProvider`), pas d'implémentations concrètes.

---

## 2. Architecture & Organisation du Projet

### 2.1 Flux d'exécution (rappel spec v5 — section 2.3)

```
1. Utilisateur uploade captures → 2. Agent Vision extrait (NVIDIA OCR + DeepSeek classifie)
→ 3. Rapprochement par fuzzy matching → 4. Utilisateur confirme/corrige
→ 5. Enrichissement (Sofascore, FootballData, Odds-API, Kalshi, WebResearch)
→ 6. Analystes LLM (principal 1X2 + multi-marchés config-driven)
→ 7. Risque d'intégrité → 8. Comparateur (Shin + value) → 9. Coupon Builder (IA + déterministe)
→ 10. Dashboard restitution
```

### 2.2 Structure des répertoires

La structure suit exactement celle définie dans la spec technique (section 4) :

```
sports-betting-agent/
├── config/
│   ├── config.yaml                    # Configuration centralisée (spec section 12)
│   ├── llm_provider.py                # Architecture LLM-agnostique (section 7)
│   ├── hf_vision_provider.py          # Provider HuggingFace vision
│   └── loader.py                      # Singleton Config
├── ingestion/
│   ├── upload_handler.py              # Réception des captures uploadées
│   ├── vision_extraction.py           # Appel agent vision
│   └── entity_matching.py             # Fuzzy matching équipes/compétitions
├── enrichment/
│   ├── external_sources.py            # Multi-sources (Sofascore, FootballData, Odds-API...)
│   ├── kalshi_source.py               # Kalshi (marchés prédictifs)
│   ├── news_source.py                 # Actualités sportives
│   └── understat_source.py            # Understat (xG)
├── storage/
│   ├── models.py                      # Modèles SQLAlchemy
│   ├── migrations/                    # Migrations Alembic
│   └── db.py                          # Connexion et session DB
├── agents/
│   ├── prompts/                       # Prompts versionnés en Markdown
│   │   ├── extraction_vision.md
│   │   ├── analyste_principal.md
│   │   └── analyste_multi_marches.md
│   ├── base.py                        # Classe abstraite BaseAgent
│   ├── schemas.py                     # Modèles Pydantic
│   ├── extraction_vision.py           # Agent extraction (2-step: NVIDIA + DeepSeek)
│   ├── analyste_principal.py          # Agent analyste 1X2
│   ├── analyste_multi_marches.py      # Agent analyste multi-marchés (config-driven)
│   └── web_research.py                # Agent recherche web (DuckDuckGo → DeepSeek)
├── comparator/
│   ├── implied_probability.py         # Conversion côte → probabilité implicite
│   ├── shin_method.py                 # Méthode de Shin (spec section 7.2)
│   ├── derived_markets.py             # Marchés combinés dérivables (spec 6.1.3)
│   └── value_calculator.py            # Calcul de value + filtrage
├── integrity/
│   └── risk_scoring.py                # Score de risque d'intégrité
├── coupon_builder/
│   └── builder.py                     # CouponBuilder (déterministe + LLM)
├── notifier/
│   ├── dashboard/                     # Interface Streamlit (upload, confirmation, résultats)
│   └── telegram_bot.py
├── orchestrator/
│   └── scheduler.py                   # Orchestration du pipeline
├── tests/
│   ├── unit/                          # Tests unitaires
│   ├── integration/                   # Tests d'intégration
│   └── fixtures/                      # Données de test (captures, JSON)
├── scripts/                           # Utilitaires (curl tests, validation)
├── pyproject.toml                     # Dépendances et configuration Python
└── README.md
```

### 2.3 Conventions de nommage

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

### 2.4 Dépendances entre modules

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

- **Formateur** : `ruff` (configuration dans `pyproject.toml`).
- **Typage** : tout le code doit être typé avec les annotations Python 3.11+ (`X | None` au lieu de `Optional[X]`, `dict` au lieu de `Dict`). Exécuter `mypy --strict` avant chaque commit.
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
1. `from __future__ import annotations` (premier, obligatoire pour la compatibilité de typage)
2. Librairies standard (`os`, `json`, `datetime`, `logging`)
3. Librairies tierces (`httpx`, `openai`, `pydantic`, `rapidfuzz`)
4. Modules internes (`from storage.models import Match`)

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

class LLMAuthError(BetExpertError):
    """Erreur d'authentification au provider LLM."""
```

### 3.4 Logging

- Utiliser le module `logging` standard, structuré avec des noms de loggers hiérarchiques.
- Format : `%(asctime)s [%(levelname)s] %(name)s: %(message)s`
- Niveaux : `DEBUG` (développement), `INFO` (opérations normales), `WARNING` (anomalies récupérables), `ERROR` (échecs).
- Logger les appels LLM avec : provider utilisé, tokens consommés, coût estimé, durée.

### 3.5 Environnement Virtuel & Dépendances

- Python ≥ 3.11 requis.
- Utiliser `venv` pour la gestion des dépendances.
- Fichier `pyproject.toml` avec les dépendances versionnées.
- Diviser les dépendances : `[dependencies]` (production), `[dev]` (tests, linting).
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

- **`main`** : code en production. Merge uniquement depuis `develop` ou hotfix.
- **`develop`** : branche d'intégration continue.
- **`feat/<nom>`** : une branche par fonctionnalité.
- **`fix/<nom>`** : corrections de bugs.
- **`chore/<nom>`** : tâches non-fonctionnelles (config, CI/CD, refactoring).

### 4.2 Convention de commits

Format strict **Conventional Commits** :

```
<type>(<scope>): <description>

[body optionnel]
```

Types autorisés : `feat`, `fix`, `refactor`, `test`, `docs`, `chore`, `perf`

Exemples :
```
feat(extraction): implementer extraction vision 2-étapes (NVIDIA + DeepSeek)
fix(comparator): corriger méthode de Shin pour marchés à 3 issues
refactor(coupon): extraire profils de risque dans la configuration
```

### 4.3 Pull Requests

- **Toute PR doit être liée à une issue** ou une tâche documentée.
- **Taille maximale** : 400 lignes modifiées. Au-delà, découper.
- **Checklist obligatoire** avant merge :
  - [ ] Tests unitaires passent
  - [ ] `ruff` sans erreur
  - [ ] `mypy --strict` sans erreur
  - [ ] Pas de régression sur les tests existants
  - [ ] La spec technique v5 est respectée (section de référence mentionnée)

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

- **Framework** : `pytest` avec `pytest-asyncio`.
- Chaque fonction publique a au moins un test de succès et un test d'erreur.
- Les fonctions déterministes (comparateur, risque, coupon builder, Shin) doivent avoir une couverture > 90%.
- Mocker les appels externes (LLM, API, DB).
- La méthode de Shin doit avoir un test unitaire vérifiant la somme des probabilités = 1.0 pour 2 et 3 issues.

```python
# tests/unit/comparator/test_shin_method.py
from comparator.shin_method import shin_probabilities

def test_shin_two_outcomes():
    """Marché à 2 issues : les probas corrigées doivent sommer à 1.0."""
    probs, z, converged = shin_probabilities([1.8, 2.0])
    assert converged
    assert sum(probs) == pytest.approx(1.0)

def test_shin_three_outcomes():
    """Marché à 3 issues (1X2) : les probas corrigées doivent sommer à 1.0."""
    probs, z, converged = shin_probabilities([2.5, 3.2, 2.8])
    assert converged
    assert sum(probs) == pytest.approx(1.0)
```

### 5.3 Tests d'Intégration

- Tester les flux entre modules réels (ex : `entity_matching` → `db`).
- Utiliser une base de données de test (SQLite en mémoire pour les tests rapides).
- Tester la validation de schéma JSON pour les sorties d'agents LLM.

### 5.4 Tests End-to-End

- Un scénario complet : upload simulé → extraction mockée → confirmation → analyse mockée → coupon.
- Valider le pipeline et l'orchestrateur.

### 5.5 Exécution des tests

```bash
pytest                                   # Tous les tests
pytest tests/unit/                       # Unitaires uniquement
pytest --cov=. --cov-report=term-missing # Avec couverture
pytest -n auto                           # Avec parallélisation
```

---

## 6. Gestion des Agents LLM & Prompts

### 6.1 Architecture des agents

Tous les agents LLM implémentent une interface commune (`BaseAgent`) :

```python
from abc import ABC, abstractmethod
from typing import Any
from config.llm_provider import BaseLLMProvider

class BaseAgent(ABC):
    """Interface commune pour tous les agents LLM du système."""

    def __init__(self, provider: BaseLLMProvider, version: str = "0.1.0") -> None:
        self.provider = provider
        self.version = version

    @abstractmethod
    async def execute(self, input_data: dict[str, Any]) -> dict[str, Any]:
        """Exécute l'agent et retourne un résultat structuré validé."""

    def validate_output(self, output: dict[str, Any]) -> bool:
        """Valide que la sortie respecte le schéma JSON attendu."""
```

### 6.2 Gestion des Prompts

- **Les prompts sont versionnés** avec le code. Chaque modification de prompt est un commit.
- Les prompts sont stockés dans `agents/prompts/` au format Markdown.
- Le champ `version_agent` dans la table `analysis` permet de comparer les performances entre versions de prompt.
- **Ne jamais modifier un prompt en production sans backtesting préalable** (Phase 2+).

### 6.3 Validation des Sorties LLM

- **Obligatoire** : toute sortie LLM doit être validée contre un schéma Pydantic strict.
- Le modèle `ExtractionVisionOutput` (v5) contient désormais les champs `periode` et `cible` (voir spec section 6.2).
- En cas de non-conformité : logger l'erreur, incrémenter un compteur d'échecs, et réessayer (max 2 retries).
- Ne jamais persister une sortie LLM brute sans validation de schéma.

```python
from pydantic import BaseModel, Field

class ExtractionVisionItem(BaseModel):
    """Un élément extrait d'une capture d'écran (v5)."""
    equipe_domicile_texte_brut: str
    equipe_exterieure_texte_brut: str
    competition_texte_brut: str | None
    marche: str
    periode: str                              # Nouveau v5
    cible: str | None                         # Nouveau v5
    selection: str
    cote_extraite: float
    heure_coup_envoi_texte_brut: str | None
    niveau_confiance_extraction: str          # "faible" | "moyen" | "eleve"
    elements_illisibles: list[str] = Field(default_factory=list)
```

### 6.4 Gestion des Coûts

- Logger systématiquement le nombre de tokens consommés par appel LLM.
- La classe `LLMUsage` dans `llm_provider.py` suit : `input_tokens`, `output_tokens`, `model`, `duration_seconds`, `cost_estimate_usd`.
- Les providers gratuits (NVIDIA, Groq, HuggingFace) ont `pricing: {input_per_mtok: 0.0, output_per_mtok: 0.0}`.

### 6.5 Timeouts et Retries

- Timeout par défaut : 120s pour les appels LLM (configurable dans `config.yaml`).
- Stratégie de retry : exponential backoff (configurable via `retry_backoff_base`).
- Utiliser `asyncio.wait_for()` avec timeout explicite dans les appels d'agents.

---

## 7. Architecture LLM-Agnostique

### 7.1 Principe

Le système **ne doit jamais être verrouillé** sur un fournisseur LLM unique. L'architecture repose sur :

1. **Interface abstraite** `BaseLLMProvider` — définit les méthodes `generate_text()` et `generate_vision()`.
2. **Implementations concrètes** :
   - `AnthropicProvider` — SDK Anthropic natif (Claude)
   - `OpenAICompatProvider` — compatible OpenAI (DeepSeek, GLM/Zhipu, Groq, NVIDIA, OpenRouter, Gemini, Tokencnn)
   - `HuggingFaceVisionProvider` — HuggingFace Inference API
3. **Factory** `get_llm_provider(config, name)` — lit `config.yaml` → instancie le bon provider.

### 7.2 Providers supportés

| Provider | Clé d'accès | Base URL | Modèle vision | Gratuit ? |
|----------|------------|----------|---------------|-----------|
| `deepseek` | `DeepSeek API` | `api.deepseek.com/v1` | `deepseek-chat` | Non (pas cher) |
| `nvidia` | `NVIDIA NIM` | `integrate.api.nvidia.com/v1` | `nemotron-nano-12b-v2-vl` | Oui (1000 crédits) |
| `openrouter` | `OpenRouter` | `openrouter.ai/api/v1` | Configurable | Partiel |
| `gemini` | `Google AI` | `generativelanguage.googleapis.com` | `gemini-2.5-flash-lite` | Oui (1500 req/j) |
| `groq` | `Groq` | `api.groq.com/openai/v1` | `llama-3.2-11b-vision` | Oui |
| `hf` | `HuggingFace` | `api-inference.huggingface.co` | `Florence-2-large` | Oui |
| `zhipu` | `ZhipuAI` | `open.bigmodel.cn/api/paas/v4` | `glm-4v-plus` | Partiel |
| `tokencnn` | `TokenCNN` | `www.tokencnn.com/v1` | `doubao-1-5-vision-pro` | Partiel |
| `openai` | `OpenAI` | `api.openai.com/v1` | `gpt-4o` | Non |
| `anthropic` | `Anthropic` | SDK natif | `claude-sonnet-4` | Non |

### 7.3 Comment changer de provider

1. Modifier `config.yaml` → `llm.provider` et `llm.provider_vision`.
2. S'assurer que la clé API correspondante est dans `.env`.
3. Redémarrer l'application.

**Aucun changement de code n'est nécessaire** — l'architecture est entièrement pilotée par configuration.

### 7.4 Extraction Vision 2-étapes (NVIDIA + DeepSeek)

L'extraction utilise un processus en deux étapes :
1. **Étape 1 — NVIDIA** (`nvidia/nemotron-nano-12b-v2-vl`) : transcrit tout le texte brut de l'image (OCR-like).
2. **Étape 2 — DeepSeek** (`deepseek-chat`) : classifie le texte brut en JSON structuré précis.

Cette approche est plus fiable car NVIDIA excelle à « voir » et DeepSeek excelle à « comprendre ». Elle est configurée dans `config.yaml` :
```yaml
llm:
  provider: "deepseek"        # Pour l'analyse
  provider_vision: "nvidia"   # Pour l'extraction (étape 1)
```

### 7.5 Ajouter un nouveau provider

1. Ajouter une section dans `config.yaml` → `llm.providers.<nom>` avec `api_key_env`, `base_url`, `model_text`, `model_vision`, `pricing`.
2. Si compatible OpenAI : utiliser `OpenAICompatProvider`.
3. Si API propriétaire : créer une sous-classe de `BaseLLMProvider`.

```yaml
# Exemple : nouveau provider "monprovider"
llm:
  providers:
    monprovider:
      api_key_env: "MONPROVIDER_API_KEY"
      base_url: "https://api.monprovider.com/v1"
      model_text: "mon-model-text"
      model_vision: "mon-model-vision"
      pricing: { input_per_mtok: 1.00, output_per_mtok: 2.00 }
```

---

## 8. Gestion de la Configuration

### 8.1 Source unique de configuration

Tous les paramètres ajustables sont dans `config/config.yaml`. **Aucun seuil, poids, ou règle n'est codé en dur** (spec section 12, 13).

### 8.2 Accès à la configuration

```python
# config/loader.py
class Config:
    """Singleton de configuration chargé depuis config.yaml."""

    def get(self, *keys: str, default: Any = None) -> Any:
        """Accès par chemin de clés : config.get('seuils_comparateur', 'value_minimum')."""
```

### 8.3 Paramètres clés de la v5

| Section config | Rôle | Section spec |
|---------------|------|-------------|
| `marches_niveau_1_actifs` | Marchés analysés par défaut (config-driven) | 6.1.2 |
| `marches_niveau_2_actifs` | Marchés désactivés par défaut | 6.1.2 |
| `seuils_comparateur.methode_retrait_marge` | `"shin"` par défaut | 7.1, 7.2 |
| `seuils_comparateur.marge_bookmaker_par_defaut_par_marche` | Overround par type de marché | 7.1 |
| `marches_denses` | Couverture standard de l'agent multi-marchés | 6.4 |
| `coupon_builder.nombre_selections_par_profil` | Sél. par profil (prudent:2, equilibre:4, audacieux:6) | 9.2 |
| `coupon_builder.seuil_avertissement_probabilite_combinee` | Avertissement si < 50% | 9.3 |
| `bookmaker_profiles` | Règles de constitution par bookmaker | 9.1 |

### 8.4 Validation de la configuration

Au démarrage, valider que toutes les clés obligatoires sont présentes et ont des valeurs dans les plages attendues. Refuser de démarrer si la configuration est invalide.

---

## 9. Gestion des Erreurs & Robustesse

### 9.1 Principe général

> Mieux vaut ne pas produire de résultat que de produire un résultat faux.

### 9.2 Pipeline et Gestion des Échecs

Chaque étape du pipeline peut échouer indépendamment. L'orchestrateur doit :

1. **Isoler** les échecs : si l'analyse d'un match échoue, les autres continuent.
2. **Tracer** : chaque étape loggue son statut (succès, échec, ignoré) avec l'ID du match.
3. **Notifier** : l'utilisateur est informé des échecs via le dashboard.
4. **Reprendre** : possibilité de relancer une étape spécifique sans recommencer tout le pipeline.

### 9.3 États des entités

| Entité | États possibles |
|--------|----------------|
| `capture_upload` | `en_attente`, `extrait`, `confirme`, `rejete` |
| `extraction_result` | lié au statut de capture |
| `match` | `en_attente_extraction`, `en_attente_confirmation`, `confirme`, `en_cours_analyse`, `analyse_termine`, `erreur` |
| `analysis` | `en_attente`, `termine`, `echec` |

### 9.4 Circuit Breaker pour les appels externes

Pour les API externes (LLM, enrichissement), implémenter un pattern Circuit Breaker :
- Si N échecs consécutifs → ouvrir le circuit (ne plus appeler pendant M minutes).
- Après M minutes → half-open (tester un appel, refermer si OK).

---

## 10. Sécurité & Contraintes Légales

### 10.1 Règle d'Or — Aucun accès automatisé à betpawa

> **AUCUN code du système ne doit initier une requête réseau vers betpawa.**

Cette règle est non-négociable. Le seul point de contact avec betpawa est l'utilisateur humain qui consulte le site et uploade ses propres captures (spec section 1.3).

### 10.2 Sources de données externes

- Toute source externe doit avoir un accès légal explicite (API officielle ou CGU compatibles).
- Sources actuellement intégrées : Sofascore, FootballData.org, Odds-API, Kalshi, OddsPapi, Sportmonks, API-Football.
- Valider les CGU de chaque source avant intégration.
- Les clés API sont stockées dans `.env` et référencées dans `config.yaml` via `api_key_env`.

### 10.3 Données utilisateurs

- Les captures uploadées sont stockées avec un TTL configurable (`capture_ttl_jours: 7`).
- Ne jamais logger le contenu des captures (les images) — logger uniquement les métadonnées.

### 10.4 Mise automatisée

- **Jamais** implémenter de mise automatisée réelle sans confirmation humaine explicite.
- Le système est un outil d'aide à la décision, pas un exécuteur automatique de paris.

### 10.5 Risque d'intégrité

- Le score de risque ne doit jamais être présenté comme une accusation de match truqué.
- Dans l'interface utilisateur, n'afficher que le niveau catégoriel (faible/moyen/élevé), pas le détail des signaux.
- Le détail est conservé en base pour audit uniquement (spec section 8.4).

---

## 11. Base de Données & Migrations

### 11.1 ORM & Migrations

- **ORM** : SQLAlchemy 2.x avec async support.
- **Migrations** : Alembic, avec une migration par changement de schéma.
- **Nommage des migrations** : descriptif (`add_extraction_result_table`, `add_periode_and_cible`).

### 11.2 Règles de modélisation

- **UUIDs** comme clés primaires (jamais d'auto-incrément exposé).
- **Timestamps** obligatoires sur toutes les tables principales : `cree_le`, `modifie_le`.
- **Pas de cascade delete** : les suppressions sont logiques (soft delete ou archivage).
- Les champs JSON (`alias`, `facteurs_cles`, `donnees_manquantes`) sont validés à l'écriture.
- Les nouveaux champs v5 (`periode`, `cible`) sont présents dans `extraction_result`, `odds_snapshot`, et `analysis`.

### 11.3 Indexation

- Index sur `(match_id, cree_le)` pour les analyses.
- Index sur `(utilisateur_id, cree_le)` pour les coupons.
- Index sur `(competition_id, coup_envoi)` pour les matchs à venir.

### 11.4 Pas de contrainte SQL pour `une_selection_par_match`

Cette règle varie selon le bookmaker. Elle est implémentée en **logique applicative** dans le coupon builder (spec section 5.2).

---

## 12. Documentation

### 12.1 Documentation du code

- Docstrings Google-style pour toutes les fonctions publiques.
- Commentaires uniquement pour le **pourquoi**, pas le **quoi**.
- Les formules métier sont documentées avec la référence à la section de la spec (ex : `# Référence : SPEC_TECHNIQUE_v5.md, section 7.2`).

### 12.2 Documentation du projet

- `README.md` : vue d'ensemble, installation, démarrage rapide.
- `SPEC_TECHNIQUE_v5.md` : spécification technique de référence.
- `DEVELOPMENT_RULES.md` : ce document.
- `CHANGELOG.md` : historique des versions et changements.

### 12.3 ADR (Architecture Decision Records)

Pour toute décision architecturale significative, créer un fichier dans `docs/adr/` :

```
docs/adr/
├── 001-architecture-llm-agnostique.md
├── 002-extraction-vision-2-etapes.md
├── 003-shin-vs-proportionnelle.md
└── 004-coupon-builder-ia.md
```

---

## 13. Plan de Développement par Phases

Le développement suit le plan en 4 phases défini dans la spec technique (section 11).

### Phase 0 — Prototype Manuel ✅ (terminée)

- Prompts figés pour les agents (vision, analyste 1X2, analyste multi-marchés).
- Test manuel d'extraction sur échantillon de captures.
- Validation qualitative des analyses.

### Phase 1 — MVP ✅ (en cours)

**État actuel** : pipeline complet fonctionnel.

Implémenté :
- [x] Interface d'upload et de confirmation (Streamlit)
- [x] Module de fuzzy matching avec file de confirmation
- [x] Enrichissement automatisé multi-sources (Sofascore, FootballData, Odds-API, Kalshi)
- [x] Agent WebResearch (DuckDuckGo → DeepSeek)
- [x] Extraction vision 2-étapes (NVIDIA + DeepSeek)
- [x] Analyste principal 1X2
- [x] Analyste multi-marchés config-driven (DeepSeek)
- [x] Comparateur avec méthode de Shin
- [x] Scoring d'intégrité
- [x] Coupon builder IA + déterministe (DeepSeek)
- [x] Dashboard 3-onglets (Upload, Confirmation, Résultats)

### Phase 2 — Fiabilisation 🔜

- [ ] Backtesting systématique
- [ ] Calibration des seuils et poids
- [ ] Monitoring des coûts API LLM
- [ ] Amélioration du fuzzy matching (table `alias`)

### Phase 3 — Extension 🔜

- [ ] Profils bookmaker additionnels
- [ ] Marchés additionnels (basket, hockey, tennis)
- [ ] Affinement des prompts

### Règle de progression

Ne pas commencer une phase tant que la Definition of Done de la phase précédente n'est pas atteinte.

---

## 14. Règles Métier Non-Négociables

Ces règles sont extraites de la spec technique v5 et doivent être respectées **impérativement**.

| # | Règle | Section Spec v5 |
|---|-------|-----------------|
| R1 | Aucun code ne doit initier une requête réseau vers betpawa | 1.3, 13 |
| R2 | Toute sortie LLM doit être validée contre un schéma JSON strict avant persistance | 6.5 |
| R3 | Aucun seuil, poids, ou règle bookmaker n'est codé en dur — tout est dans `config.yaml` | 12, 13 |
| R4 | `niveau_confiance_extraction = "faible"` → pas d'avancement sans confirmation manuelle | 7.5, 13 |
| R5 | Le texte brut extrait est conservé avant tout rapprochement d'entité | 5.2, 13 |
| R6 | Pas de mise automatisée réelle sans confirmation humaine explicite | 1.3, 13 |
| R7 | Le score de risque d'intégrité n'est jamais présenté comme une accusation | 8.4 |
| R8 | L'interface n'affiche que le niveau catégoriel du risque, pas le détail des signaux | 8.4 |
| R9 | Les probabilités 1X2 doivent sommer à 1.0 | 6.3 |
| R10 | Ne jamais copier la cote extraite comme point de départ d'une analyse | 6.3, 6.4 |
| R11 | Marché buteur/passeur avec statut titulaire non confirmé → confiance faible systématique | 6.4.3 |
| R12 | Si l'arbitre n'est pas connu → indiquer dans `donnees_manquantes`, réduire confiance | 6.4.3 |
| R13 | `niveau_risque = "élevé"` → match exclu de toute opportunité | 7.5 |
| R14 | `niveau_risque = "moyen"` → confiance de l'analyse dégradée d'un cran | 7.5 |
| R15 | Les captures ont un TTL — ne pas les conserver indéfiniment | 3 |
| R16 | **Nouveau v5** : méthode de Shin pour le retrait de marge (pas proportionnelle) | 7.2 |
| R17 | **Nouveau v5** : probabilité combinée réelle affichée avec chaque coupon | 9.3 |
| R18 | **Nouveau v5** : profil "prudent" = moins de sélections (pas juste probas plus hautes) | 9.3 |
| R19 | **Nouveau v5** : marchés niveau 2 désactivés par défaut, activables en config | 6.1.2 |
| R20 | **Nouveau v5** : agent multi-marchés piloté par `marches_niveau_1_actifs` (config-driven) | 6.4 |
| R21 | Le système doit rester LLM-agnostique — tout provider interchangeable via config | 7 |
| R22 | L'extraction vision utilise le pattern 2-étapes (NVIDIA OCR + DeepSeek classification) | 6.2 |

---

## 15. Annexes

### Annexe A : Checklist de Démarrage d'un Nouveau Module

Avant d'implémenter un nouveau module :

1. [ ] La section correspondante de `SPEC_TECHNIQUE_v5.md` a été relue.
2. [ ] Les interfaces (entrée/sortie) sont définies et documentées.
3. [ ] Les modèles Pydantic de validation sont créés.
4. [ ] Les tests unitaires sont écrits **avant** l'implémentation (TDD recommandé).
5. [ ] La configuration nécessaire est ajoutée à `config.yaml`.
6. [ ] Les dépendances sont ajoutées à `pyproject.toml`.
7. [ ] La règle R1 (pas d'accès à betpawa) est vérifiée.
8. [ ] L'architecture LLM-agnostique est respectée (pas de dépendance directe à un provider).

### Annexe B : Checklist de Code Review

- [ ] Le code respecte les conventions de nommage (section 2.3).
- [ ] Le typage est complet (`mypy --strict` passe).
- [ ] `ruff` passe sans erreur.
- [ ] Les docstrings sont présents sur les fonctions publiques.
- [ ] Les cas d'erreur sont gérés explicitement.
- [ ] Les appels LLM ont une validation de schéma Pydantic.
- [ ] Aucune valeur n'est codée en dur (utilise `Config`).
- [ ] Les logs sont présents aux points clés.
- [ ] Les tests couvrent les cas nominaux et les cas d'erreur.
- [ ] La règle R1 est respectée (vérifier les imports et appels réseau).
- [ ] L'architecture LLM-agnostique est respectée (pas de `import anthropic` direct hors du provider).

### Annexe C : Variables d'Environnement Requises (.env)

```bash
# Provider LLM principal (analyse)
DEEPSEEK_API_KEY=sk-xxxxx

# Provider Vision (extraction 2-étapes)
NVIDIA_API_KEY=nvapi-xxxxx

# Enrichissement
FOOTBALLDATA_API_KEY=xxxxx
ODDSAPI_KEY=xxxxx
SPORTMONKS_API_TOKEN=xxxxx
ENRICHMENT_API_KEY=xxxxx       # API-Football

# Providers optionnels
OPENROUTER_API_KEY=sk-or-v1-xxxxx
GEMINI_API_KEY=xxxxx
GROQ_API_KEY=xxxxx
HF_API_KEY=xxxxx
TOKENCNN_API_KEY=xxxxx
```

### Annexe D : Commandes Courantes

```bash
# Lancer le dashboard Streamlit
cd sports-betting-agent
source .venv/bin/activate
streamlit run notifier/dashboard/app.py

# Linting
ruff check .
ruff format .

# Typage
mypy .

# Tests
pytest
pytest tests/unit/comparator/test_shin_method.py -v
pytest --cov=. --cov-report=term-missing
```

---

*Ce document est vivant — toute modification de processus ou de règle doit être discutée, documentée, et versionnée. Il prime sur tout autre document de règles antérieur.*

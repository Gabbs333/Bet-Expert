# sports-betting-agent

Agent IA multi-agents d'analyse de paris sportifs (football).

## Architecture

```
Capture utilisateur → Extraction vision → Confirmation → Enrichissement → Analyse LLM → Comparaison → Scoring risque → Coupon Builder → Dashboard
```

## Prérequis

- Python 3.11+
- PostgreSQL 15+
- Compte API Anthropic (Claude)

## Installation

```bash
# Cloner le projet
git clone <repo-url>
cd sports-betting-agent

# Créer l'environnement virtuel
python -m venv .venv
source .venv/bin/activate

# Installer les dépendances
pip install -e ".[dev]"

# Configurer la base de données
createdb bet_expert
cp .env.example .env
# Éditer .env avec vos clés API

# Lancer les migrations
alembic upgrade head

# Lancer l'application
python -m notifier.dashboard.app
```

## Structure du projet

```
sports-betting-agent/
├── config/            # Configuration centralisée
├── ingestion/         # Upload des captures + extraction vision + fuzzy matching
├── enrichment/        # Sources externes légales (stats, blessures)
├── storage/           # Modèles DB, migrations
├── agents/            # Agents LLM (vision, analyste 1X2, multi-marchés)
├── comparator/        # Calcul de value
├── integrity/         # Score de risque d'intégrité
├── coupon_builder/    # Composition de coupons
├── notifier/          # Dashboard + notifications
├── orchestrator/      # Orchestration du pipeline
└── tests/             # Tests unitaires, intégration, fixtures
```

## Documentation

- [Spécification technique](SPEC_TECHNIQUE_v2.md)
- [Règlement de développement](REGLEMENT_DEVELOPPEMENT.md)

## Licence

MIT

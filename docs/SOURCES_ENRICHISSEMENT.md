# Sources de données externes pour l'enrichissement

## Sources gratuites par sport

### ⚽ Football

| Source | URL | Gratuit | Données | Clé |
|--------|-----|---------|---------|-----|
| **API-Football** | [api-football.com](https://www.api-football.com/) | 100 req/jour | Fixtures, stats, xG, H2H, classement, joueurs, coaches | `ENRICHMENT_API_KEY` |
| **Sportmonks** | [sportmonks.com](https://www.sportmonks.com/) | ~50 req/jour | Fixtures, lineups, stats, xG, odds, joueurs, arbitres | `SPORTMONKS_API_TOKEN` |
| **Football-Data.org** | [football-data.org](https://www.football-data.org/) | 10 req/min | Matchs, classements, équipes (ligues majeures) | `FOOTBALL_DATA_API_KEY` |
| **OpenLigaDB** | [openligadb.de](https://www.openligadb.de/) | Gratuit illimité | Bundesliga 1/2/3 (Allemagne uniquement) | Aucune |

### 🏀 Basketball

| Source | URL | Gratuit | Données | Clé |
|--------|-----|---------|---------|-----|
| **API-Basketball** | [api-basketball.com](https://www.api-basketball.com/) | 100 req/jour | NBA, Euroleague, ligues majeures — stats, joueurs | `BASKETBALL_API_KEY` |
| **BallDontLie** | [balldontlie.io](https://www.balldontlie.io/) | 60 req/min | NBA — joueurs, équipes, stats, matchs | `BALLDONTLIE_API_KEY` |
| **TheSportsDB** | [thesportsdb.com](https://www.thesportsdb.com/) | Gratuit (Patreon) | Multi-sport dont basket — équipes, joueurs, calendrier | `THESPORTSDB_API_KEY` |

### 🏒 Hockey sur glace

| Source | URL | Gratuit | Données | Clé |
|--------|-----|---------|---------|-----|
| **NHL Stats API** | [statsapi.web.nhl.com](https://statsapi.web.nhl.com/api/v1/) | Gratuit illimité | NHL — calendrier, stats, joueurs, équipes (officiel) | Aucune |
| **NHL Records API** | [records.nhl.com](https://records.nhl.com/) | Gratuit illimité | NHL — records historiques, franchises | Aucune |
| **TheSportsDB** | [thesportsdb.com](https://www.thesportsdb.com/) | Gratuit (Patreon) | NHL + ligues européennes | `THESPORTSDB_API_KEY` |

### 🎾 Tennis

| Source | URL | Gratuit | Données | Clé |
|--------|-----|---------|---------|-----|
| **TheSportsDB** | [thesportsdb.com](https://www.thesportsdb.com/) | Gratuit (Patreon) | ATP/WTA — joueurs, tournois, calendrier | `THESPORTSDB_API_KEY` |
| **Tennis API (RapidAPI)** | [rapidapi.com](https://rapidapi.com/) | ~100 req/jour | ATP/WTA — classements, matchs, stats (varie par API) | `RAPIDAPI_KEY` |
| **Sportmonks** | [sportmonks.com](https://www.sportmonks.com/) | ~50 req/jour | Tennis — fixtures, joueurs, rankings (selon plan) | `SPORTMONKS_API_TOKEN` |

---

## Sources déjà implémentées dans le projet

### 1. `APIFootballSource` ✅
```python
from enrichment.external_sources import APIFootballSource

source = APIFootballSource()  # lit ENRICHMENT_API_KEY
```
- **Endpoints** : `/teams`, `/teams/statistics`, `/fixtures/headtohead`, `/standings`, `/players`
- **Données** : forme récente (8 matchs), buts/xG, H2H, classement, joueurs
- **Plan gratuit** : 100 requêtes/jour — suffisant pour ~10 matchs/jour
- **Clé** : s'inscrire sur [api-football.com](https://www.api-football.com/pricing)

### 2. `SportmonksSource` ✅ (fraîchement implémenté)
```python
from enrichment.external_sources import SportmonksSource

source = SportmonksSource()  # lit SPORTMONKS_API_TOKEN
```
- **Endpoints** : `/football/teams/search`, `/football/fixtures/between`, `/football/fixtures/head-to-head`, `/football/standings`, `/football/players/search`
- **Données** : 8 derniers matchs, H2H complet, classement, arbitre, joueurs
- **Plan gratuit** : ~50 requêtes/jour
- **Clé** : s'inscrire sur [sportmonks.com](https://www.sportmonks.com/)

### 3. `MockDataSource` ✅ (fallback automatique)
- Données réalistes générées aléatoirement pour le développement
- Activé automatiquement quand aucune clé API n'est configurée

---

## À implémenter (priorité)

| Source | Priorité | Effort | Sport |
|--------|----------|--------|-------|
| **NHL Stats API** | Haute | ~2h | 🏒 Hockey |
| **API-Basketball** | Haute | ~1h | 🏀 Basket |
| **BallDontLie** | Moyenne | ~1h | 🏀 Basket |
| **TheSportsDB** | Moyenne | ~2h | Multi-sports |
| **Football-Data.org** | Basse | ~1h | ⚽ Football |

---

## Utilisation multi-source

```python
from enrichment.external_sources import (
    EnrichmentAgent, APIFootballSource, SportmonksSource, MockDataSource
)

# Priorité : Sportmonks → API-Football → Mock (fallback)
agent = EnrichmentAgent(sources=[
    SportmonksSource(),       # Essayer Sportmonks d'abord
    APIFootballSource(),      # Puis API-Football
    MockDataSource(),         # Fallback si aucune source dispo
])

data = await agent.enrich_match_full("OM", "Rennes", "Ligue 1")
```

---

## Variables d'environnement nécessaires

```bash
# .env
ENRICHMENT_API_KEY=...        # API-Football (v3.football.api-sports.io)
SPORTMONKS_API_TOKEN=...      # Sportmonks (api.sportmonks.com/v3)
BASKETBALL_API_KEY=...        # API-Basketball (v1.basketball.api-sports.io)
NHL_STATS_API_URL=...         # NHL (statsapi.web.nhl.com — pas de clé)
THESPORTSDB_API_KEY=...       # TheSportsDB (thesportsdb.com)
```

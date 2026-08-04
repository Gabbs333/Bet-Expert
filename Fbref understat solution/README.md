# football_data_module

Extracteurs légers pour Understat et FBref, pensés pour une phase
d'enrichissement de données en pipeline (pas de Selenium, pas de
Playwright, pas de framework qui casse à chaque changement de DOM).

## Installation

```bash
pip install -r requirements.txt --break-system-packages
```

## Understat — `understat_light.py`

```python
from understat_light import (
    get_league_matches,
    get_league_teams,
    get_team_matches_by_name,
    get_match_shots,
    league_matches_to_dataframe,
)

# Tous les matchs Ligue 1 saison 2025-26, avec xG home/away
matches = get_league_matches("ligue_1", 2025)

# Version DataFrame directe
df = league_matches_to_dataframe("ligue_1", 2025)

# Forme d'une équipe (matchs + xG dans l'ordre chronologique)
psg = get_team_matches_by_name("Paris_Saint_Germain", 2025)

# Détail tir par tir d'un match précis
shots = get_match_shots(match_id=25000)
```

Ligues disponibles : `epl`, `la_liga`, `bundesliga`, `serie_a`, `ligue_1`, `rfpl`.

## FBref — `fbref_light.py`

```python
from fbref_light import (
    get_table,
    get_league_squad_stats,
    get_team_match_logs,
    compute_rolling_form,
)

# Stats d'équipes Ligue 1 (xG, xAG, etc.)
squads = get_league_squad_stats(
    "https://fbref.com/en/comps/13/Ligue-1-Stats", stat_type="standard"
)

# Journal de matchs d'une équipe (pour calcul de forme)
logs = get_team_match_logs(
    "https://fbref.com/en/squads/e2d8892c/2025-2026/matchlogs/all_comps/schedule/"
)
form = compute_rolling_form(logs, xg_col="xG", xga_col="xGA", window=5)

# Accès générique à n'importe quelle table par son id
df = get_table("https://fbref.com/en/comps/13/Ligue-1-Stats", "stats_squads_shooting_for")
```

## Mises à jour de juillet 2026

**Understat** : le site a migré son chargement de données vers un vrai
endpoint JSON (`/getLeagueData/{league}/{season}`), abandonnant l'ancien
système de `JSON.parse('...')` injecté dans le HTML. `understat_light.py`
utilise désormais cet endpoint en priorité, avec repli automatique et
transparent sur l'ancienne méthode de parsing HTML si l'endpoint échoue.
Aucun changement d'API côté fonctions publiques — rien à modifier dans
ton code appelant.

**FBref** : Cloudflare bloque désormais `requests` au niveau de l'empreinte
TLS (JA3/JA4), indépendamment des headers envoyés. `fbref_light.py` utilise
maintenant `curl_cffi` (impersonation TLS Chrome) au lieu de `requests`
brut. Installe la dépendance :
```bash
pip install curl_cffi --break-system-packages
```
Si tu obtiens quand même un blocage (403 ou page "Just a moment..."),
c'est que la protection Cloudflare a une couche JavaScript active
(Turnstile) sur ce chemin précis — dans ce cas `curl_cffi` seul ne suffit
plus, il faut alors soit passer à Playwright avec des patchs stealth (plus
lourd), soit utiliser un service managé (Scrapfly, Bright Data Web
Unlocker) qui gère cette couche pour toi. Le module lève une `FBrefError`
explicite dans ce cas, pour que ta phase d'enrichissement échoue
proprement plutôt que de recevoir une page HTML de challenge à la place
des données.

## Points d'attention pour l'intégration pipeline

- **FBref impose un délai de 3s entre requêtes** (respecté automatiquement
  par `fbref_light.py` via `_throttled_get`). Ne pas paralléliser les appels
  vers FBref sans gérer ce throttling globalement, sinon blocage d'IP.
- **Les deux sites peuvent changer de structure sans préavis.** Les
  exceptions `UnderstatError` et `FBrefError` sont volontairement
  explicites pour que ta phase d'enrichissement échoue proprement (avec
  un message clair) plutôt que de planter en silence ou de renvoyer des
  données corrompues à tes analystes IA.
- **Mets en cache les résultats** (fichier local, Redis, etc.) — surtout
  côté FBref où le débit est volontairement limité. Pas besoin de
  re-scraper une saison passée qui ne change plus.
- **Usage commercial** : vérifie les conditions d'utilisation de FBref
  (Sports Reference) et Understat avant un déploiement en production
  commerciale. Ces modules sont fournis à titre technique, pas comme
  validation légale d'usage.

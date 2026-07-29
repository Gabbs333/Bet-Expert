"""
understat_light.py

Extracteur minimaliste pour Understat.com — sans Selenium, sans Playwright,
sans framework de scraping lourd.

MISE A JOUR (juillet 2026) : Understat a migré son chargement de données
d'un JSON injecté dans le HTML (via `JSON.parse('...')` dans une balise
<script>) vers un vrai endpoint JSON : /getLeagueData/{league}/{season}.
Ce module utilise désormais cet endpoint directement — plus simple, plus
rapide, et plus robuste qu'un parsing HTML. Un fallback vers l'ancienne
méthode (parsing HTML) est conservé au cas où l'endpoint venait à changer
à nouveau ou pour les pages qui n'ont pas migré (page match, par ex.).

Dépendances : requests
(pandas est optionnel, seulement si tu veux du DataFrame en sortie)
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import requests

BASE_URL = "https://understat.com"

# Ligues disponibles sur Understat (nom exact attendu dans l'URL)
LEAGUES = {
    "epl": "Premier League",
    "la_liga": "La Liga",
    "bundesliga": "Bundesliga",
    "serie_a": "Serie A",
    "ligue_1": "Ligue 1",
    "rfpl": "Russian Premier League",
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}

_session = requests.Session()
_session.headers.update(HEADERS)


class UnderstatError(Exception):
    pass


def _get_html(url: str, retries: int = 3, delay: float = 1.5) -> str:
    """Requête simple avec retry léger. Pas de dépendance externe."""
    last_exc = None
    for attempt in range(retries):
        try:
            resp = _session.get(url, timeout=15)
            resp.raise_for_status()
            return resp.text
        except requests.RequestException as exc:
            last_exc = exc
            time.sleep(delay * (attempt + 1))
    raise UnderstatError(f"Échec de récupération de {url}: {last_exc}")


def _extract_json_var(html: str, var_name: str) -> Any:
    """
    [FALLBACK — ancienne méthode] Extrait une variable JS du type :
        var teamsData = JSON.parse('...');
    et la retourne comme objet Python.

    Understat encode la chaîne en échappant les caractères unicode
    (ex: \\x7B pour '{'), d'où le décodage 'unicode_escape'.

    Cette fonction n'est plus le chemin principal (voir _fetch_league_json
    qui utilise le nouvel endpoint JSON), mais reste utile en secours si
    l'endpoint venait à disparaître, et pour les pages qui n'exposent
    encore leurs données que via le HTML (ex: page /match/{id}).
    """
    pattern = rf"var\s+{re.escape(var_name)}\s*=\s*JSON\.parse\('(.+?)'\);"
    match = re.search(pattern, html)
    if not match:
        raise UnderstatError(
            f"Variable '{var_name}' introuvable dans la page. "
            "La structure de la page a peut-être changé, ou les données "
            "demandées n'existent pas pour ces paramètres."
        )
    raw = match.group(1)
    decoded = raw.encode("utf-8").decode("unicode_escape").encode("latin1").decode("utf-8")
    return json.loads(decoded)


def _fetch_league_json(league_slug: str, season: int) -> dict:
    """
    Chemin principal (2026+) : appelle directement l'endpoint JSON exposé
    par Understat, qui remplace l'ancien système de variables JS injectées
    dans le HTML.

    Retourne un dict avec les clés 'dates' (liste de matchs), 'teams'
    (dict par id d'équipe), 'players' (liste de joueurs).

    Si l'endpoint échoue (changement futur, maintenance...), lève
    UnderstatError — à toi de retomber sur le fallback HTML si besoin
    (voir get_league_matches ci-dessous, qui gère ce basculement).
    """
    url = f"{BASE_URL}/getLeagueData/{league_slug}/{season}"
    try:
        resp = _session.get(
            url,
            headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"},
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        if not data:
            raise UnderstatError("Réponse vide de l'endpoint JSON.")
        return data
    except (requests.RequestException, ValueError) as exc:
        raise UnderstatError(f"Échec de l'endpoint JSON ({exc}).")


# --------------------------------------------------------------------------
# Fonctions publiques
# --------------------------------------------------------------------------

def _get_league_bundle(league: str, season: int) -> dict:
    """
    Récupère dates/teams/players d'un coup. Essaie le nouvel endpoint JSON
    en priorité, retombe sur l'ancien parsing HTML si ça échoue (site
    changé à nouveau, endpoint temporairement down, etc.).
    """
    # Le slug utilisé par l'endpoint JSON diffère légèrement de celui de
    # l'URL /league/ classique pour certaines ligues (ex: "la_liga" -> "La_liga")
    slug_map = {
        "epl": "EPL", "la_liga": "La_liga", "bundesliga": "Bundesliga",
        "serie_a": "Serie_A", "ligue_1": "Ligue_1", "rfpl": "RFPL",
    }
    league_slug = slug_map.get(league, league)

    try:
        data = _fetch_league_json(league_slug, season)
        return {
            "dates": data.get("dates", []),
            "teams": data.get("teams", {}),
            "players": data.get("players", []),
        }
    except UnderstatError:
        # Fallback legacy : parsing HTML
        url = f"{BASE_URL}/league/{league_slug}/{season}"
        html = _get_html(url)
        return {
            "dates": _extract_json_var(html, "datesData"),
            "teams": _extract_json_var(html, "teamsData"),
            "players": _extract_json_var(html, "playersData"),
        }


def get_league_matches(league: str, season: int) -> list[dict]:
    """
    Tous les matchs d'une ligue pour une saison, avec xG home/away,
    scores, dates. Idéal pour calculer la 'forme' xG d'une équipe.

    league: une clé de LEAGUES (ex: 'epl', 'ligue_1', 'la_liga')
    season: année de début de saison (ex: 2025 pour la saison 2025-26)
    """
    return _get_league_bundle(league, season)["dates"]


def get_league_teams(league: str, season: int) -> dict:
    """
    Données agrégées par équipe pour la saison : xG, xGA, résultats match
    par match dans l'ordre chronologique (pratique pour calculer une forme
    glissante sur N matchs).
    """
    return _get_league_bundle(league, season)["teams"]


def get_league_players(league: str, season: int) -> list[dict]:
    """Stats joueurs de la ligue : xG, xA, buts, passes déc., minutes."""
    return _get_league_bundle(league, season)["players"]


def get_team_matches(team_id: int, season: int) -> dict:
    """
    Détail d'une équipe : xG par match sur la saison, avec adversaire,
    domicile/extérieur, résultat.

    team_id: identifiant numérique Understat de l'équipe (visible dans
    l'URL de la page équipe, ex: /team/Arsenal/86 -> team_id=86)
    """
    url = f"{BASE_URL}/team/_/{season}"  # nom d'équipe ignoré par Understat, seul l'id compte réellement via une autre route
    # Understat route réelle : /team/{TeamName}/{season} — le nom doit correspondre
    # On utilise donc plutôt get_team_matches_by_name ci-dessous.
    raise NotImplementedError(
        "Utilise get_team_matches_by_name(team_name, season) — "
        "Understat route par nom d'équipe, pas par id, dans l'URL."
    )


def get_team_matches_by_name(team_name: str, season: int) -> dict:
    """
    team_name: nom exact tel qu'utilisé par Understat dans l'URL
    (ex: 'Paris_Saint_Germain', 'Manchester_City'). Utilise des underscores
    à la place des espaces.
    """
    url = f"{BASE_URL}/team/{team_name}/{season}"
    html = _get_html(url)
    return {
        "matches": _extract_json_var(html, "datesData"),
        "players": _extract_json_var(html, "playersData"),
    }


def get_match_shots(match_id: int) -> dict:
    """
    Détail tir par tir d'un match : position (x, y), xG du tir, joueur,
    minute, résultat. Utile pour une analyse fine par les analystes IA.
    """
    url = f"{BASE_URL}/match/{match_id}"
    html = _get_html(url)
    return _extract_json_var(html, "shotsData")


def league_matches_to_dataframe(league: str, season: int):
    """Version pandas, si tu préfères un DataFrame direct."""
    import pandas as pd

    data = get_league_matches(league, season)
    # Le nouvel endpoint peut renvoyer un dict {id: match} plutôt qu'une
    # liste — on normalise pour couvrir les deux cas.
    matches = list(data.values()) if isinstance(data, dict) else data
    rows = []
    for m in matches:
        rows.append({
            "match_id": m.get("id"),
            "date": m.get("datetime"),
            "home_team": m["h"]["title"],
            "away_team": m["a"]["title"],
            "home_goals": m["goals"]["h"],
            "away_goals": m["goals"]["a"],
            "home_xg": float(m["xG"]["h"]),
            "away_xg": float(m["xG"]["a"]),
            "is_finished": m.get("isResult", False),
        })
    return pd.DataFrame(rows)


if __name__ == "__main__":
    # Exemple rapide
    df = league_matches_to_dataframe("ligue_1", 2025)
    print(df.head(10))

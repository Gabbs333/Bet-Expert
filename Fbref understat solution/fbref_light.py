"""
fbref_light.py

Extracteur minimaliste pour FBref.com — sans Selenium, sans framework
type soccerdata. FBref cache ses tables "avancées" (xG, xAG, pressions...)
dans des commentaires HTML pour éviter qu'elles s'affichent dans leur propre
rendu JS par défaut. On extrait ces commentaires puis on parse la table
avec pandas.read_html().

MISE A JOUR (juillet 2026) — Cloudflare :
`requests` est désormais bloqué par FBref car sa signature TLS/JA3 est
identifiable comme non-navigateur (indépendamment des headers envoyés).
Ce module utilise `curl_cffi`, qui reproduit l'empreinte TLS exacte de
Chrome, ce qui suffit à passer ce type de blocage sans navigateur headless.

Dépendances : curl_cffi, beautifulsoup4, pandas, lxml (ou html5lib)
Installation : pip install curl_cffi beautifulsoup4 pandas lxml --break-system-packages

Si malgré curl_cffi tu obtiens toujours un 403 ou une page de challenge
Cloudflare (Turnstile), c'est le signe que la protection est montée d'un
cran (JS challenge actif) — dans ce cas il faut passer à un navigateur
réel avec patchs stealth (Playwright + camoufox) ou un service managé
(ex: Scrapfly, Bright Data Web Unlocker). curl_cffi seul ne suffit plus
dans ce cas.

IMPORTANT — Politique de FBref (Sports Reference) :
FBref demande explicitement un espacement minimum de 3 secondes entre
requêtes automatisées (voir leur robots.txt / conditions d'usage). Ce
module respecte ce délai par défaut. Ne le réduis pas si tu tournes en
pipeline automatisé régulier, sous peine de blocage d'IP en plus du
blocage Cloudflare.
"""

from __future__ import annotations

import re
import time
from io import StringIO
from typing import Optional

import pandas as pd
from bs4 import BeautifulSoup, Comment

try:
    from curl_cffi import requests as cf_requests
    _HAS_CURL_CFFI = True
except ImportError:
    import requests as cf_requests  # fallback si curl_cffi non installé
    _HAS_CURL_CFFI = False

BASE_URL = "https://fbref.com"

MIN_DELAY_SECONDS = 3.0  # respecte la politique de crawl de FBref

# Profil d'impersonation Chrome. curl_cffi maintient une liste de profils
# à jour (chrome99 à chrome124+) — utiliser un profil récent, un profil
# trop ancien est lui-même un signal de détection en 2026.
IMPERSONATE_PROFILE = "chrome124"

_last_request_time = 0.0


class FBrefError(Exception):
    pass


def _throttled_get(url: str) -> str:
    """GET avec impersonation TLS Chrome + respect du délai minimum FBref."""
    global _last_request_time
    elapsed = time.time() - _last_request_time
    if elapsed < MIN_DELAY_SECONDS:
        time.sleep(MIN_DELAY_SECONDS - elapsed)

    if _HAS_CURL_CFFI:
        resp = cf_requests.get(url, impersonate=IMPERSONATE_PROFILE, timeout=20)
    else:
        # Fallback requests classique — a de bonnes chances d'être bloqué
        # par Cloudflare. Installe curl_cffi pour un résultat fiable.
        resp = cf_requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            timeout=20,
        )

    _last_request_time = time.time()

    if resp.status_code == 403 or "Just a moment" in resp.text[:2000]:
        raise FBrefError(
            "Bloqué par Cloudflare (403 ou page de challenge). "
            + ("curl_cffi seul ne suffit plus ici — la protection a "
               "probablement une couche JS active (Turnstile). Il faut "
               "passer à Playwright+stealth ou un service managé."
               if _HAS_CURL_CFFI else
               "curl_cffi n'est pas installé : `pip install curl_cffi` "
               "et réessaie avant d'envisager une solution plus lourde.")
        )
    resp.raise_for_status()
    return resp.text


def _find_table_html(html: str, table_id: str) -> str:
    """
    Cherche une table par son id, d'abord dans le DOM visible, puis
    dans les commentaires HTML (c'est là que sont la plupart des tables
    de stats avancées sur FBref).
    """
    soup = BeautifulSoup(html, "lxml")

    table = soup.find("table", id=table_id)
    if table is not None:
        return str(table)

    # Chercher dans les commentaires
    comments = soup.find_all(string=lambda text: isinstance(text, Comment))
    for comment in comments:
        if table_id in comment:
            comment_soup = BeautifulSoup(comment, "lxml")
            table = comment_soup.find("table", id=table_id)
            if table is not None:
                return str(table)

    raise FBrefError(
        f"Table '{table_id}' introuvable sur cette page. "
        "Vérifie l'id exact (inspecte le HTML de la page FBref concernée) "
        "ou l'URL fournie."
    )


def get_table(url: str, table_id: str) -> pd.DataFrame:
    """
    Fonction générique : récupère n'importe quelle table FBref par son id,
    depuis n'importe quelle URL FBref (équipe, joueur, compétition, saison).

    Exemple d'id de tables courantes :
    - 'stats_squads_standard_for'   -> stats standard équipes (xG, xAG...)
    - 'stats_squads_shooting_for'   -> tirs, xG par équipe
    - 'stats_standard'              -> stats standard joueurs (page équipe)
    - 'results2025-202691_overall'  -> classement d'une compétition (id varie)

    Astuce pour trouver l'id exact : Ctrl+F "id=\"stats" dans le code
    source HTML de la page FBref cible.
    """
    html = _throttled_get(url)
    table_html = _find_table_html(html, table_id)
    dfs = pd.read_html(StringIO(table_html))
    if not dfs:
        raise FBrefError(f"Table '{table_id}' trouvée mais illisible par pandas.")
    df = dfs[0]

    # FBref utilise souvent des en-têtes multi-niveaux (MultiIndex) :
    # on les aplatit pour faciliter l'usage en aval.
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [
            "_".join([lvl for lvl in col if "Unnamed" not in str(lvl)]).strip("_")
            for col in df.columns
        ]

    # Supprime les lignes d'en-tête répétées que FBref insère parfois
    # au milieu du tableau
    if "Rk" in df.columns:
        df = df[df["Rk"] != "Rk"]

    return df.reset_index(drop=True)


def get_league_squad_stats(comp_url: str, stat_type: str = "standard") -> pd.DataFrame:
    """
    Stats d'équipes pour une compétition/saison entière (xG, xAG, buts,
    forme agrégée...).

    comp_url: URL de la page "stats" de la compétition sur FBref,
    ex: https://fbref.com/en/comps/13/Ligue-1-Stats

    stat_type: 'standard', 'shooting', 'passing', 'defense', 'possession', 'gca'
    """
    table_id = f"stats_squads_{stat_type}_for"
    return get_table(comp_url, table_id)


def get_team_match_logs(team_url: str) -> pd.DataFrame:
    """
    Journal match par match d'une équipe (résultats, xG, xGA) — la base
    pour calculer une métrique de forme récente.

    team_url: page "Scores & Fixtures" de l'équipe sur FBref, ex:
    https://fbref.com/en/squads/e2d8892c/2025-2026/matchlogs/all_comps/schedule/
    """
    return get_table(team_url, "matchlogs_for")


def compute_rolling_form(match_logs: pd.DataFrame, xg_col: str, xga_col: str, window: int = 5) -> pd.DataFrame:
    """
    Calcule une forme glissante simple (xG et xGA moyens sur les N
    derniers matchs) à partir d'un DataFrame de journal de matchs.
    Utilitaire pratique pour la phase d'enrichissement avant analyse IA.
    """
    df = match_logs.copy()
    df[xg_col] = pd.to_numeric(df[xg_col], errors="coerce")
    df[xga_col] = pd.to_numeric(df[xga_col], errors="coerce")
    df[f"{xg_col}_rolling{window}"] = df[xg_col].rolling(window, min_periods=1).mean()
    df[f"{xga_col}_rolling{window}"] = df[xga_col].rolling(window, min_periods=1).mean()
    return df


if __name__ == "__main__":
    # Exemple : stats d'équipes Ligue 1
    df = get_league_squad_stats(
        "https://fbref.com/en/comps/13/Ligue-1-Stats", stat_type="standard"
    )
    print(df.head(10))

"""Sources d'enrichissement via Understat (endpoint JSON 2026+) et FBref (tables HTML + curl_cffi).

Extraction EXHAUSTIVE de toutes les donnees disponibles :
- Understat : matches, equipes, joueurs (xG, xA, buts, passes)
- FBref : standard, shooting, passing, possession, defense, GCA

IMPORTANT : Les appels reseau sont executes dans un thread separe via
run_in_executor pour ne pas bloquer l'event loop asyncio.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .external_sources import (
    DataSource,
    EnrichedMatchData,
    MatchRecord,
    TeamForm,
    H2HRecord,
)
from .understat_light import (
    get_league_matches,
    get_league_teams,
    get_league_players,
    UnderstatError,
)
from .fbref_light import (
    get_league_squad_stats,
    FBrefError,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

COMPETITION_TO_UNDERSTAT: dict[str, str] = {
    "ligue 1": "ligue_1",
    "premier league": "epl",
    "la liga": "la_liga",
    "bundesliga": "bundesliga",
    "serie a": "serie_a",
    "russian premier league": "rfpl",
}

COMPETITION_TO_FBREF: dict[str, str] = {
    "ligue 1": "https://fbref.com/en/comps/13/Ligue-1-Stats",
    "premier league": "https://fbref.com/en/comps/9/Premier-League-Stats",
    "la liga": "https://fbref.com/en/comps/12/La-Liga-Stats",
    "bundesliga": "https://fbref.com/en/comps/20/Bundesliga-Stats",
    "serie a": "https://fbref.com/en/comps/11/Serie-A-Stats",
}

# Tables FBref a extraire (au-dela du standard deja extrait)
FBREF_EXTRA_TABLES = ["shooting", "passing", "possession", "defense", "gca"]

# Colonnes pertinentes par table FBref (evite de tout prendre)
FBREF_COLUMNS = {
    "shooting": ["SoT", "SoT/90", "Sh/90", "G/Sh", "G/SoT", "Dist", "FK", "PK", "PKatt"],
    "passing": ["Cmp%", "TotDist", "PrgDist", "Ast", "xA", "A-xA", "KP", "1/3", "PPA", "CrsPA", "PrgP"],
    "possession": ["Poss", "Touches", "Def Pen", "Def 3rd", "Mid 3rd", "Att 3rd", "Att Pen", "Live"],
    "defense": ["Tkl", "TklW", "Blocks", "Int", "Clr", "Err"],
    "gca": ["SCA", "SCA90", "GCA", "GCA90"],
}

_fbref_cache: dict[str, Any] = {}


def _find_team_in_understat_data(team_name: str, teams_data: dict) -> dict | None:
    name_lower = team_name.lower().strip()
    for tid, tdata in teams_data.items():
        title = (tdata.get("title") or "").lower()
        if not title:
            continue
        if name_lower == title:
            return {"id": tid, "title": tdata["title"], "data": tdata}
        if len(name_lower) > 4 and name_lower in title:
            return {"id": tid, "title": tdata["title"], "data": tdata}
        if len(name_lower) >= 3 and len(title) > len(name_lower):
            words = name_lower.split()
            if all(w in title for w in words if len(w) >= 3):
                return {"id": tid, "title": tdata["title"], "data": tdata}
    return None


def _normalize_matches(raw) -> list[dict]:
    """Le nouvel endpoint Understat renvoie parfois un dict {id: match} au lieu d'une liste."""
    if isinstance(raw, dict):
        return list(raw.values())
    return raw if isinstance(raw, list) else []


def _safe_float(val, default=0.0) -> float:
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


# =============================================================================
# UnderstatLightSource
# =============================================================================


class UnderstatLightSource(DataSource):
    """Source xG, forme, H2H, joueurs via Understat (endpoint JSON)."""

    def __init__(self) -> None:
        self._connected = True
        self._league_cache: dict[str, list[dict]] = {}
        self._teams_cache: dict[str, dict] = {}
        self._players_cache: dict[str, list[dict]] = {}

    @property
    def source_name(self) -> str:
        return "understat-light"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        import uuid

        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile,
            equipe_exterieur=equipe_exterieur,
            competition=competition or "Inconnue",
            source="understat-light",
        )

        league_key = None
        comp_lower = competition.lower()
        for key, uk in COMPETITION_TO_UNDERSTAT.items():
            if key in comp_lower or comp_lower in key:
                league_key = uk
                break
        if not league_key:
            data.donnees_manquantes.append("Understat: competition non reconnue")
            return data

        try:
            season = 2025
            cache_key = f"{league_key}_{season}"
            loop = asyncio.get_event_loop()

            # 1. Matchs de la ligue
            if cache_key not in self._league_cache:
                raw = await loop.run_in_executor(None, get_league_matches, league_key, season)
                self._league_cache[cache_key] = _normalize_matches(raw)
            league_matches = self._league_cache[cache_key]

            # 2. Donnees equipes
            if cache_key not in self._teams_cache:
                self._teams_cache[cache_key] = await loop.run_in_executor(
                    None, get_league_teams, league_key, season
                )
            teams_data = self._teams_cache[cache_key]

            # 3. Joueurs de la ligue (top scorers, createurs)
            if cache_key not in self._players_cache:
                raw_players = await loop.run_in_executor(
                    None, get_league_players, league_key, season
                )
                self._players_cache[cache_key] = (
                    list(raw_players.values()) if isinstance(raw_players, dict)
                    else raw_players if isinstance(raw_players, list) else []
                )
            all_players = self._players_cache[cache_key]

            dom = _find_team_in_understat_data(equipe_domicile, teams_data)
            ext = _find_team_in_understat_data(equipe_exterieur, teams_data)

            # ----- Forme recente (8 derniers matchs avec xG) -----
            if dom:
                dm = self._extract_team_matches(league_matches, dom["id"])
                data.forme_domicile = self._build_team_form(dm[-8:])
            if ext:
                em = self._extract_team_matches(league_matches, ext["id"])
                data.forme_exterieur = self._build_team_form(em[-8:])

            # ----- H2H -----
            if dom and ext:
                data.h2h = self._extract_h2h(league_matches, dom["id"], ext["id"])

            # ----- Classement et stats equipe -----
            if dom:
                history = dom["data"].get("history", [])
                if history:
                    data.classement_domicile = history[-1].get("position", 0)
                self._pack_team_stats(data.stats_domicile, dom["data"], "understat")
            if ext:
                history = ext["data"].get("history", [])
                if history:
                    data.classement_exterieur = history[-1].get("position", 0)
                self._pack_team_stats(data.stats_exterieur, ext["data"], "understat")

            # ----- Joueurs cles -----
            if dom:
                dom_players = self._filter_team_players(all_players, dom["title"])
                self._pack_player_stats(data.stats_domicile, dom_players, "joueurs_domicile")
            if ext:
                ext_players = self._filter_team_players(all_players, ext["title"])
                self._pack_player_stats(data.stats_exterieur, ext_players, "joueurs_exterieur")

            data.complete = bool(dom and ext)
            if data.complete:
                logger.info("Understat: %s vs %s OK (%d dom, %d ext, %d H2H, %d+%d joueurs)",
                           equipe_domicile, equipe_exterieur,
                           len(data.forme_domicile.derniers_matchs),
                           len(data.forme_exterieur.derniers_matchs),
                           len(data.h2h),
                           len(dom_players) if dom else 0,
                           len(ext_players) if ext else 0)

        except UnderstatError as e:
            logger.warning("Understat: %s", e)
        except Exception as e:
            logger.warning("Understat: %s", e)

        return data

    # ------------------------------------------------------------------
    # Extraction matchs
    # ------------------------------------------------------------------

    def _extract_team_matches(self, league_matches, team_id):
        records = []
        for m in league_matches:
            h_id = str(m.get("h", {}).get("id", ""))
            a_id = str(m.get("a", {}).get("id", ""))
            is_home = h_id == str(team_id)
            is_away = a_id == str(team_id)
            if not (is_home or is_away):
                continue
            goals = m.get("goals", {})
            xg = m.get("xG", {})
            gf = int(goals.get("h" if is_home else "a", 0) or 0)
            ga = int(goals.get("a" if is_home else "h", 0) or 0)
            xg_for = float(xg.get("h" if is_home else "a", 0) or 0)
            xg_against = float(xg.get("a" if is_home else "h", 0) or 0)
            resultat = "V" if gf > ga else ("N" if gf == ga else "D")
            opp = m["a"]["title"] if is_home else m["h"]["title"]
            records.append(MatchRecord(
                date=m.get("datetime", "")[:10] if m.get("datetime") else "",
                adversaire=opp, resultat=resultat, score=f"{gf}-{ga}",
                domicile=is_home, buts_marques=gf, buts_encaisses=ga,
                xG=round(xg_for, 2), xG_adverse=round(xg_against, 2),
                competition=m.get("league", {}).get("name", ""),
            ))
        return records

    def _extract_h2h(self, league_matches, team1_id, team2_id):
        h2h_list = []
        for m in league_matches:
            ids = {str(m.get("h", {}).get("id", "")), str(m.get("a", {}).get("id", ""))}
            if ids != {str(team1_id), str(team2_id)}:
                continue
            goals = m.get("goals", {})
            xg = m.get("xG", {})
            h2h_list.append(H2HRecord(
                date=m.get("datetime", "")[:10] if m.get("datetime") else "",
                competition=m.get("league", {}).get("name", ""),
                score=f"{goals.get('h', 0)}-{goals.get('a', 0)}",
                domicile=m["h"]["title"],
                buts_domicile=int(goals.get("h", 0) or 0),
                buts_exterieur=int(goals.get("a", 0) or 0),
                xG_domicile=round(float(xg.get("h", 0) or 0), 2),
                xG_exterieur=round(float(xg.get("a", 0) or 0), 2),
            ))
        return h2h_list[-6:]

    def _build_team_form(self, matches):
        if not matches:
            return TeamForm()
        return TeamForm(
            derniers_matchs=matches,
            derniers_resultats=[m.resultat for m in matches],
            xG_moyen=round(sum(m.xG for m in matches) / len(matches), 2),
            buts_marques_moyen=round(sum(m.buts_marques for m in matches) / len(matches), 2),
            buts_encaisses_moyen=round(sum(m.buts_encaisses for m in matches) / len(matches), 2),
            nb_victoires=sum(1 for m in matches if m.resultat == "V"),
            nb_nuls=sum(1 for m in matches if m.resultat == "N"),
            nb_defaites=sum(1 for m in matches if m.resultat == "D"),
        )

    # ------------------------------------------------------------------
    # Stats equipe (Understat)
    # ------------------------------------------------------------------

    def _pack_team_stats(self, stats: dict, team_data: dict, prefix: str):
        """Empaquette les stats agregees d'une equipe Understat."""
        history = team_data.get("history", [])
        if not history:
            return
        last = history[-1]
        stats[f"{prefix}_xG_total"] = _safe_float(last.get("xG"))
        stats[f"{prefix}_xGA_total"] = _safe_float(last.get("xGA"))
        stats[f"{prefix}_buts_marques_total"] = int(last.get("scored", 0) or 0)
        stats[f"{prefix}_buts_encaisses_total"] = int(last.get("missed", 0) or 0)
        stats[f"{prefix}_victoires"] = int(last.get("wins", 0) or 0)
        stats[f"{prefix}_nuls"] = int(last.get("draws", 0) or 0)
        stats[f"{prefix}_defaites"] = int(last.get("loses", 0) or 0)
        stats[f"{prefix}_matchs_joues"] = int(last.get("played", 0) or 0)
        # Deep stats
        stats[f"{prefix}_npxG"] = _safe_float(last.get("npxG"))
        stats[f"{prefix}_npxGA"] = _safe_float(last.get("npxGA"))
        stats[f"{prefix}_deep"] = int(last.get("deep", 0) or 0)
        stats[f"{prefix}_deep_allowed"] = int(last.get("deep_allowed", 0) or 0)
        stats[f"{prefix}_ppda"] = _safe_float(last.get("ppda"))
        stats[f"{prefix}_ppda_allowed"] = _safe_float(last.get("ppda_allowed"))

    # ------------------------------------------------------------------
    # Joueurs (Understat)
    # ------------------------------------------------------------------

    def _filter_team_players(self, all_players: list[dict], team_title: str) -> list[dict]:
        """Filtre les joueurs appartenant a une equipe (fuzzy match)."""
        team_lower = team_title.lower().strip()
        result = []
        for p in all_players:
            player_team = (p.get("team_title") or "").lower()
            if not player_team:
                continue
            if team_lower in player_team or player_team in team_lower:
                result.append(p)
            elif len(team_lower) > 4:
                words = team_lower.split()
                if all(w in player_team for w in words if len(w) >= 3):
                    result.append(p)
        return result

    def _pack_player_stats(self, stats: dict, players: list[dict], key: str):
        """Empaquette les stats des joueurs cles (top 5 buteurs, top 3 createurs)."""
        if not players:
            return

        # Trier par buts
        scorers = sorted(players, key=lambda p: int(p.get("goals", 0) or 0), reverse=True)[:5]
        stats[f"{key}_buteurs"] = [
            {
                "nom": p.get("player_name", "?"),
                "buts": int(p.get("goals", 0) or 0),
                "xG": _safe_float(p.get("xG")),
                "minutes": int(p.get("time", 0) or 0),
                "matchs": int(p.get("games", 0) or 0),
            }
            for p in scorers if int(p.get("goals", 0) or 0) > 0
        ]

        # Trier par passes decisives (xA = expected assists)
        creators = sorted(players, key=lambda p: _safe_float(p.get("xA")), reverse=True)[:3]
        stats[f"{key}_createurs"] = [
            {
                "nom": p.get("player_name", "?"),
                "passes_d": int(p.get("assists", 0) or 0),
                "xA": _safe_float(p.get("xA")),
                "passes_cles": int(p.get("key_passes", 0) or 0),
                "minutes": int(p.get("time", 0) or 0),
            }
            for p in creators if _safe_float(p.get("xA")) > 0
        ]

        # Stats collectives joueurs
        total_minutes = sum(int(p.get("time", 0) or 0) for p in players)
        stats[f"{key}_nb_joueurs"] = len(players)
        stats[f"{key}_profondeur_effectif"] = (
            "large" if len(players) >= 25 else "standard" if len(players) >= 20 else "reduite"
        )

    async def fetch_player_stats(self, player_name, team_name):
        return None


# =============================================================================
# FBrefLightSource
# =============================================================================


class FBrefLightSource(DataSource):
    """Source exhaustive FBref : standard + shooting + passing + possession + defense + GCA."""

    def __init__(self) -> None:
        self._connected = True

    @property
    def source_name(self) -> str:
        return "fbref-light"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        import uuid

        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile,
            equipe_exterieur=equipe_exterieur,
            competition=competition or "Inconnue",
            source="fbref-light",
        )

        comp_lower = competition.lower()
        comp_url = None
        for key, url in COMPETITION_TO_FBREF.items():
            if key in comp_lower or comp_lower in key:
                comp_url = url
                break
        if not comp_url:
            data.donnees_manquantes.append("FBref: competition non reconnue")
            return data

        loop = asyncio.get_event_loop()

        # ----- Table standard (deja extraite) -----
        try:
            cache_std = f"league_std_{comp_url}"
            if cache_std not in _fbref_cache:
                _fbref_cache[cache_std] = await loop.run_in_executor(
                    None, get_league_squad_stats, comp_url, "standard"
                )
            std = _fbref_cache[cache_std]

            dom_row = self._find_team_row(std, equipe_domicile)
            ext_row = self._find_team_row(std, equipe_exterieur)

            if dom_row is not None:
                row = std.iloc[dom_row]
                data.classement_domicile = int(row.get("Rk", 0)) if "Rk" in row else 0
                data.stats_domicile.update({
                    "fbref_xG": _safe_float(row.get("xG")),
                    "fbref_xGA": _safe_float(row.get("xGA")),
                    "fbref_buts_marques": _safe_float(row.get("GF")),
                    "fbref_buts_encaisses": _safe_float(row.get("GA")),
                    "fbref_matchs_joues": int(row.get("MP", 0)) if "MP" in row else 0,
                    "fbref_points": int(row.get("Pts", 0)) if "Pts" in row else 0,
                    "fbref_victoires": int(row.get("W", 0)) if "W" in row else 0,
                    "fbref_nuls": int(row.get("D", 0)) if "D" in row else 0,
                    "fbref_defaites": int(row.get("L", 0)) if "L" in row else 0,
                    "fbref_difference_buts": int(row.get("GD", 0)) if "GD" in row else 0,
                    "fbref_xG_difference": _safe_float(row.get("xGD") if "xGD" in row else
                                                     _safe_float(row.get("xG", 0)) - _safe_float(row.get("xGA", 0))),
                })

            if ext_row is not None:
                row = std.iloc[ext_row]
                data.classement_exterieur = int(row.get("Rk", 0)) if "Rk" in row else 0
                data.stats_exterieur.update({
                    "fbref_xG": _safe_float(row.get("xG")),
                    "fbref_xGA": _safe_float(row.get("xGA")),
                    "fbref_buts_marques": _safe_float(row.get("GF")),
                    "fbref_buts_encaisses": _safe_float(row.get("GA")),
                    "fbref_matchs_joues": int(row.get("MP", 0)) if "MP" in row else 0,
                    "fbref_points": int(row.get("Pts", 0)) if "Pts" in row else 0,
                    "fbref_victoires": int(row.get("W", 0)) if "W" in row else 0,
                    "fbref_nuls": int(row.get("D", 0)) if "D" in row else 0,
                    "fbref_defaites": int(row.get("L", 0)) if "L" in row else 0,
                    "fbref_difference_buts": int(row.get("GD", 0)) if "GD" in row else 0,
                    "fbref_xG_difference": _safe_float(row.get("xGD") if "xGD" in row else
                                                       _safe_float(row.get("xG", 0)) - _safe_float(row.get("xGA", 0))),
                })

            data.complete = dom_row is not None and ext_row is not None

        except FBrefError as e:
            logger.warning("FBref standard: %s", e)
            return data
        except Exception as e:
            logger.warning("FBref standard: %s", e)
            return data

        # ----- Tables avancees (shooting, passing, possession, defense, GCA) -----
        for stat_type in FBREF_EXTRA_TABLES:
            try:
                cache_key = f"league_{stat_type}_{comp_url}"
                if cache_key not in _fbref_cache:
                    _fbref_cache[cache_key] = await loop.run_in_executor(
                        None, get_league_squad_stats, comp_url, stat_type
                    )
                df = _fbref_cache[cache_key]

                wanted_cols = FBREF_COLUMNS.get(stat_type, [])
                # Prefixe pour eviter les collisions entre tables
                prefix = f"fbref_{stat_type}"

                if dom_row is not None and dom_row < len(df):
                    for col in wanted_cols:
                        if col in df.columns:
                            data.stats_domicile[f"{prefix}_{col}"] = _safe_float(
                                df.iloc[dom_row][col]
                            )

                if ext_row is not None and ext_row < len(df):
                    for col in wanted_cols:
                        if col in df.columns:
                            data.stats_exterieur[f"{prefix}_{col}"] = _safe_float(
                                df.iloc[ext_row][col]
                            )

            except FBrefError as e:
                logger.debug("FBref %s: %s", stat_type, e)
            except Exception as e:
                logger.debug("FBref %s: %s", stat_type, e)

        if data.complete:
            nb_extra = sum(
                1 for k in data.stats_domicile if k.startswith("fbref_")
            )
            logger.info("FBref: %s vs %s OK (%d champs avances)",
                       equipe_domicile, equipe_exterieur, nb_extra)

        return data

    def _find_team_row(self, df, team_name: str) -> int | None:
        name_lower = team_name.lower().strip()
        squad_col = None
        for col in ["Squad", "Team", "team", "squad"]:
            if col in df.columns:
                squad_col = col
                break
        if not squad_col:
            return None
        for idx, row in df.iterrows():
            squad = str(row[squad_col]).lower()
            if name_lower in squad or squad in name_lower:
                return idx
            words = name_lower.split()
            if len(words) >= 2 and all(w in squad for w in words if len(w) >= 3):
                return idx
        return None

    async def fetch_player_stats(self, player_name, team_name):
        return None

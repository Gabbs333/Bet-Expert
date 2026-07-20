"""Source Understat — xG réel via API interne (gratuit, pas de clé)."""

from __future__ import annotations

import asyncio, logging, re, json
from typing import Any, Dict, List, Optional, Tuple
import httpx

from enrichment.external_sources import (
    DataSource, EnrichedMatchData, MatchRecord, TeamForm, H2HRecord,
    PlayerContext, MockDataSource,
)

logger = logging.getLogger(__name__)

# Mapping noms d'équipe -> slug Understat
_TEAM_SLUGS: Dict[str, str] = {
    "marseille": "Marseille", "olympique de marseille": "Marseille", "om": "Marseille",
    "paris saint-germain": "Paris_Saint_Germain", "psg": "Paris_Saint_Germain",
    "rennes": "Rennes", "stade rennais": "Rennes",
    "monaco": "Monaco", "lille": "Lille", "lyon": "Lyon", "nice": "Nice",
    "lens": "Lens", "nantes": "Nantes", "strasbourg": "Strasbourg",
    "montpellier": "Montpellier", "reims": "Reims", "toulouse": "Toulouse",
    "brest": "Brest", "auxerre": "Auxerre", "angers": "Angers",
    "saint-etienne": "Saint_Etienne", "metz": "Metz", "le havre": "Le_Havre",
}


class UnderstatSource(DataSource):
    """Source xG via Understat (gratuit)."""

    BASE = "https://understat.com"

    def __init__(self):
        self._client = httpx.AsyncClient(timeout=30, follow_redirects=True)

    @property
    def source_name(self) -> str:
        return "understat"

    async def fetch_match_data(self, equipe_domicile: str, equipe_exterieur: str, competition: str = "") -> EnrichedMatchData:
        import uuid
        dom_slug = _TEAM_SLUGS.get(equipe_domicile.lower(), equipe_domicile.replace(" ", "_"))
        ext_slug = _TEAM_SLUGS.get(equipe_exterieur.lower(), equipe_exterieur.replace(" ", "_"))

        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile, equipe_exterieur=equipe_exterieur,
            competition=competition or "Inconnue", source="understat",
        )

        try:
            # Récupérer les données des deux équipes en parallèle
            dom_data, ext_data = await asyncio.gather(
                self._fetch_team_data(dom_slug), self._fetch_team_data(ext_slug),
                return_exceptions=True,
            )
            if not isinstance(dom_data, Exception) and dom_data:
                data.forme_domicile = self._to_team_form(dom_data)
            if not isinstance(ext_data, Exception) and ext_data:
                data.forme_exterieur = self._to_team_form(ext_data)

            # H2H
            if not isinstance(dom_data, Exception) and dom_data:
                h2h = self._extract_h2h(dom_data, ext_slug)
                if h2h:
                    data.h2h = h2h

            data.complete = len(data.forme_domicile.derniers_matchs) > 0
            logger.info("Understat: %s vs %s — %d+%d matchs xG, %d H2H",
                         equipe_domicile, equipe_exterieur,
                         len(data.forme_domicile.derniers_matchs),
                         len(data.forme_exterieur.derniers_matchs),
                         len(data.h2h))
        except Exception as e:
            logger.warning("Understat erreur: %s", e)

        return data

    async def fetch_player_stats(self, player_name: str, team_name: str) -> Optional[PlayerContext]:
        return None

    # ------------------------------------------------------------------
    # API
    # ------------------------------------------------------------------

    async def _fetch_team_data(self, team_slug: str) -> Optional[List[Dict]]:
        """Récupère les matchs d'une équipe via l'API interne Understat."""
        for year in ["2024", "2025"]:
            try:
                resp = await self._client.get(f"{self.BASE}/team/{team_slug}/{year}")
                if resp.status_code != 200:
                    continue
                # Chercher les données dans la page
                matches = self._parse_html_matches(resp.text)
                if matches:
                    logger.info("Understat: %s/%s -> %d matchs", team_slug, year, len(matches))
                    return matches
            except Exception as e:
                logger.debug("Understat team %s/%s: %s", team_slug, year, e)
        return None

    @staticmethod
    def _parse_html_matches(html: str) -> List[Dict]:
        """Parse les attributs data-* du tableau HTML Understat."""
        matches = []
        pattern = (
            r"data-match-id=['\"](\d+)['\"]"
            r".*?data-home-team=['\"]([^'\"]+)['\"]"
            r".*?data-away-team=['\"]([^'\"]+)['\"]"
            r".*?data-home-goals=['\"]([^'\"]*)['\"]"
            r".*?data-away-goals=['\"]([^'\"]*)['\"]"
            r".*?data-home-xg=['\"]([^'\"]*)['\"]"
            r".*?data-away-xg=['\"]([^'\"]*)['\"]"
            r".*?data-datetime=['\"]([^'\"]+)['\"]"
        )
        for m in re.finditer(pattern, html, re.DOTALL):
            matches.append(dict(
                id=m.group(1), home_team=m.group(2), away_team=m.group(3),
                home_goals=m.group(4), away_goals=m.group(5),
                home_xg=m.group(6), away_xg=m.group(7), datetime=m.group(8),
            ))
        return matches

    # ------------------------------------------------------------------
    # Conversion
    # ------------------------------------------------------------------

    @staticmethod
    def _to_team_form(matches: List[Dict]) -> TeamForm:
        records = []
        for m in matches[-8:]:
            hg = int(m.get("home_goals", 0) or 0)
            ag = int(m.get("away_goals", 0) or 0)
            resultat = "V" if hg > ag else ("N" if hg == ag else "D")
            records.append(MatchRecord(
                date=m.get("datetime", "")[:10],
                adversaire=m.get("away_team", "?"),
                resultat=resultat, score=f"{hg}-{ag}",
                domicile=True, buts_marques=hg, buts_encaisses=ag,
                xG=float(m.get("home_xg", 0) or 0),
                xG_adverse=float(m.get("away_xg", 0) or 0),
            ))
        form = TeamForm(
            derniers_matchs=records,
            derniers_resultats=[r.resultat for r in records],
            nb_victoires=sum(1 for r in records if r.resultat == "V"),
            nb_nuls=sum(1 for r in records if r.resultat == "N"),
            nb_defaites=sum(1 for r in records if r.resultat == "D"),
        )
        if records:
            form.buts_marques_moyen = round(sum(r.buts_marques for r in records)/len(records), 1)
            form.buts_encaisses_moyen = round(sum(r.buts_encaisses for r in records)/len(records), 1)
            form.xG_moyen = round(sum(r.xG for r in records)/len(records), 2)
        return form

    @staticmethod
    def _extract_h2h(matches: List[Dict], opponent_slug: str) -> List[H2HRecord]:
        h2h = []
        for m in matches:
            if opponent_slug.lower() not in m.get("away_team", "").lower():
                continue
            hg = int(m.get("home_goals", 0) or 0)
            ag = int(m.get("away_goals", 0) or 0)
            h2h.append(H2HRecord(
                date=m.get("datetime", "")[:10],
                score=f"{hg}-{ag}",
                domicile=m.get("home_team", ""),
                buts_domicile=hg, buts_exterieur=ag,
                xG_domicile=float(m.get("home_xg", 0) or 0),
                xG_exterieur=float(m.get("away_xg", 0) or 0),
            ))
        return h2h[-6:]

    async def close(self):
        await self._client.aclose()

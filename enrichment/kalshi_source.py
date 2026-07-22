"""Source Kalshi — marchés prédictifs régulés (probabilités implicites du marché).

Kalshi est une plateforme de marchés prédictifs régulée aux US.
Les prix des contrats "yes" reflètent la probabilité implicite
selon le marché (crowd-sourced, différente des cotes bookmaker).

Endpoint public : https://api.elections.kalshi.com/trade-api/v2/

Données extraites :
  - Probabilités implicites pour résultats de matchs
  - Marchés buteurs, corners, over/under
  - Volume d'échange (fiabilité du signal)

Utile pour :
  - Comparer l'estimation de l'analyste avec le consensus du marché
  - Détecter des écarts entre marché prédictif et cotes bookmaker
"""

from __future__ import annotations

import asyncio, logging, re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

import httpx

from enrichment.external_sources import (
    DataSource, EnrichedMatchData, PlayerContext,
)

logger = logging.getLogger(__name__)


class KalshiSource(DataSource):
    """Source de probabilités implicites via Kalshi (marchés prédictifs)."""

    BASE_URL = "https://api.elections.kalshi.com/trade-api/v2"

    def __init__(self) -> None:
        self._client = httpx.AsyncClient(timeout=20)

    @property
    def source_name(self) -> str:
        return "kalshi"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        """Récupère les probabilités Kalshi pour un match."""
        import uuid

        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile,
            equipe_exterieur=equipe_exterieur,
            competition=competition or "",
            source="kalshi",
        )

        try:
            markets = await self._search_match_markets(equipe_domicile, equipe_exterieur)
            if markets:
                # Stocker dans kalshi_predictions pour l'analyste
                for m in markets:
                    prob = m.get("probability", 0)
                    title = m.get("title", "").lower()
                    if ("win" in title or "victory" in title or "gagne" in title):
                        if equipe_domicile.lower() in title:
                            data.kalshi_predictions["victoire_domicile"] = round(prob, 3)
                        elif equipe_exterieur.lower() in title:
                            data.kalshi_predictions["victoire_exterieur"] = round(prob, 3)
                    elif "draw" in title or "nul" in title:
                        data.kalshi_predictions["nul"] = round(prob, 3)
                    elif "over" in title:
                        data.kalshi_predictions[f"over_{m['ticker']}"] = round(prob, 3)
                    elif "under" in title:
                        data.kalshi_predictions[f"under_{m['ticker']}"] = round(prob, 3)
                    data.kalshi_volume += m.get("volume", 0)
                logger.info(
                    "Kalshi: %s vs %s — %d marchés trouvés",
                    equipe_domicile, equipe_exterieur, len(markets),
                )
            data.complete = len(markets) > 0

        except Exception as e:
            logger.warning("Kalshi erreur: %s", e)

        return data

    async def fetch_player_stats(self, player_name: str, team_name: str) -> Optional[PlayerContext]:
        return None

    # ------------------------------------------------------------------
    # Recherche de marchés
    # ------------------------------------------------------------------

    async def _search_match_markets(
        self, team1: str, team2: str
    ) -> List[Dict[str, Any]]:
        """Recherche les marchés Kalshi pour un match spécifique."""
        try:
            # Récupérer les marchés récents et filtrer par nom d'équipe
            all_markets = await self._fetch_markets(limit=100)
            if not all_markets:
                return []

            team1_lower = team1.lower()
            team2_lower = team2.lower()
            matched = []

            for m in all_markets:
                title = m.get("title", "").lower()
                subtitle = m.get("yes_sub_title", "").lower()

                # Vérifier si le marché concerne nos équipes
                if team1_lower in title or team2_lower in title:
                    prob = self._extract_probability(m)
                    if prob is not None:
                        matched.append({
                            "title": m.get("title", ""),
                            "subtitle": m.get("yes_sub_title", ""),
                            "probability": prob,
                            "volume": float(m.get("volume_24h_fp", 0) or 0),
                            "ticker": m.get("ticker", ""),
                        })

            return matched

        except Exception as e:
            logger.debug("Kalshi search: %s", e)
            return []

    async def _fetch_markets(self, limit: int = 100) -> List[Dict]:
        """Récupère les marchés ouverts depuis Kalshi."""
        try:
            resp = await self._client.get(
                f"{self.BASE_URL}/markets",
                params={"limit": limit, "status": "open"},
            )
            if resp.status_code == 200:
                return resp.json().get("markets", [])
        except Exception as e:
            logger.debug("Kalshi fetch: %s", e)
        return []

    @staticmethod
    def _extract_probability(market: Dict) -> Optional[float]:
        """Extrait la probabilité implicite d'un marché Kalshi.

        Utilise le mid-price entre bid et ask comme estimation.
        """
        yes_bid = float(market.get("yes_bid_dollars", 0) or 0)
        yes_ask = float(market.get("yes_ask_dollars", 0) or 0)
        last = float(market.get("last_price_dollars", 0) or 0)

        if yes_bid > 0 and yes_ask > 0:
            return round((yes_bid + yes_ask) / 2, 4)
        elif last > 0:
            return round(last, 4)
        elif yes_ask > 0:
            return round(yes_ask, 4)
        return None

    async def close(self) -> None:
        await self._client.aclose()

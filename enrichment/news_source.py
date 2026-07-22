"""Source d'enrichissement par scraping de news (Google News, médias sportifs).

Récupère les dernières actualités sur les équipes pour enrichir
le contexte d'analyse avec des données factuelles réelles :
  - Blessures, suspensions, retours
  - Forme récente commentée par les médias
  - Enjeu du match, déclarations d'entraîneurs
  - Arbitre désigné

Sources scrapées :
  - Google News (agrégateur — couvre tous les sites)
  - FootMercato, L'Équipe, Le Parisien, Eurosport, etc.

Fonctionnement :
  1. Recherche Google News pour "Équipe1 Équipe2 avant-match"
  2. Récupère les snippets des 5-10 premiers articles
  3. DeepSeek synthétise en données structurées (blessures, enjeu, forme)
  4. Injecte dans l'analyse
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

import httpx

from enrichment.external_sources import (
    DataSource, EnrichedMatchData, SquadContext, RefereeInfo,
    MatchRecord, TeamForm, PlayerContext,
)

logger = logging.getLogger(__name__)


class NewsEnrichmentSource(DataSource):
    """Source d'enrichissement via actualités sportives (Google News)."""

    BASE_URL = "https://news.google.com"

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None  # Créé à la demande

    def _get_client(self) -> httpx.AsyncClient:
        """Retourne le client HTTP (création lazy, évite de binder au mauvais event loop)."""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=20, follow_redirects=True)
        return self._client

    @property
    def source_name(self) -> str:
        return "news"

    # ------------------------------------------------------------------
    # Interface DataSource
    # ------------------------------------------------------------------

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        """Récupère les news et les synthétise en données structurées."""
        import uuid

        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile,
            equipe_exterieur=equipe_exterieur,
            competition=competition or "",
            source="news",
        )

        try:
            # 1. Récupérer les news
            news_text = await self._fetch_team_news(equipe_domicile, equipe_exterieur, competition)

            # 2. Synthétiser avec DeepSeek
            if news_text:
                enriched = await self._summarize_with_llm(news_text, equipe_domicile, equipe_exterieur)
                if enriched:
                    data.effectif_domicile = enriched.get("effectif_domicile", SquadContext())
                    data.effectif_exterieur = enriched.get("effectif_exterieur", SquadContext())
                    data.enjeu = enriched.get("enjeu", "")
                    if enriched.get("arbitre"):
                        data.arbitre = enriched["arbitre"]
                    data.donnees_manquantes = []

            data.complete = bool(news_text)
            logger.info(
                "News: %s vs %s — %d chars d'actualités",
                equipe_domicile, equipe_exterieur, len(news_text),
            )

        except Exception as e:
            logger.warning("News erreur: %s", e)

        return data

    async def fetch_player_stats(self, player_name: str, team_name: str) -> Optional[PlayerContext]:
        return None

    # ------------------------------------------------------------------
    # Scraping Google News
    # ------------------------------------------------------------------

    async def _fetch_team_news(
        self, team1: str, team2: str, competition: str = ""
    ) -> str:
        """Recherche les actualités pour un match sur Google News."""
        queries = [
            f"{team1} {team2} match {competition}",
            f"{team1} blessure effectif composition",
            f"{team2} blessure effectif composition",
            f"{team1} {team2} arbitre enjeu",
        ]

        all_snippets: List[str] = []

        for query in queries[:2]:  # Limiter à 2 requêtes pour la rapidité
            try:
                snippets = await self._search_google_news(query)
                all_snippets.extend(snippets)
            except Exception as e:
                logger.debug("Google News query '%s': %s", query[:30], e)

        # Dédupliquer
        seen = set()
        unique = []
        for s in all_snippets:
            if s not in seen:
                seen.add(s)
                unique.append(s)

        return "\n---\n".join(unique[:15])

    async def _search_google_news(self, query: str) -> List[str]:
        """Recherche Google News et extrait les snippets."""
        try:
            url = f"{self.BASE_URL}/search?q={quote_plus(query)}&hl=fr&gl=FR&ceid=FR:fr"
            resp = await self._get_client().get(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
                },
            )
            if resp.status_code != 200:
                return []

            # Extraire les titres et snippets du HTML
            # Google News structure: <article> contenant <a> pour le titre et des snippets
            snippets = []
            # Pattern simplifié: extraire le texte entre balises <article>
            articles = re.findall(r'<article[^>]*>(.*?)</article>', resp.text, re.DOTALL)

            for article_html in articles[:10]:
                # Nettoyer les balises HTML
                text = re.sub(r'<[^>]+>', ' ', article_html)
                text = re.sub(r'\s+', ' ', text).strip()
                if len(text) > 50:
                    snippets.append(text[:500])

            if snippets:
                logger.info("Google News: %d snippets pour '%s'", len(snippets), query[:40])

            return snippets

        except Exception as e:
            logger.debug("Google News error: %s", e)
            return []

    # ------------------------------------------------------------------
    # Synthèse LLM
    # ------------------------------------------------------------------

    async def _summarize_with_llm(
        self, news_text: str, team1: str, team2: str
    ) -> Optional[Dict[str, Any]]:
        """Utilise DeepSeek pour extraire les infos clés des news."""
        try:
            import openai

            api_key = os.getenv("DEEPSEEK_API_KEY", "")
            if not api_key:
                return None

            client = openai.AsyncOpenAI(api_key=api_key, base_url="https://api.deepseek.com/v1")

            prompt = f"""Analyse les actualités sportives suivantes pour le match {team1} vs {team2}.
Extrais UNIQUEMENT les informations factuelles mentionnées dans les articles.

Actualités :
{news_text[:4000]}

Retourne UNIQUEMENT un objet JSON avec ces champs (laisse vide si non mentionné) :
{{
  "effectif_domicile": {{ "blessures": ["nom - description"], "suspensions": ["nom - raison"], "retours_cles": ["nom"] }},
  "effectif_exterieur": {{ "blessures": ["..."], "suspensions": ["..."], "retours_cles": ["..."] }},
  "enjeu": "description de l'enjeu du match si mentionné",
  "arbitre": {{ "nom": "..." }} si mentionné
}}"""

            resp = await client.chat.completions.create(
                model="deepseek-chat",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=500,
                temperature=0.0,
            )

            import json
            result = json.loads(resp.choices[0].message.content or "{}")

            # Convertir en objets
            effectif_dom = SquadContext(
                blessures=result.get("effectif_domicile", {}).get("blessures", []),
                suspensions=result.get("effectif_domicile", {}).get("suspensions", []),
                retours_cles=result.get("effectif_domicile", {}).get("retours_cles", []),
            )
            effectif_ext = SquadContext(
                blessures=result.get("effectif_exterieur", {}).get("blessures", []),
                suspensions=result.get("effectif_exterieur", {}).get("suspensions", []),
                retours_cles=result.get("effectif_exterieur", {}).get("retours_cles", []),
            )
            arbitre = None
            if result.get("arbitre", {}).get("nom"):
                arbitre = RefereeInfo(nom=result["arbitre"]["nom"])

            return {
                "effectif_domicile": effectif_dom,
                "effectif_exterieur": effectif_ext,
                "enjeu": result.get("enjeu", ""),
                "arbitre": arbitre,
            }

        except Exception as e:
            logger.warning("News LLM summary: %s", e)
            return None

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

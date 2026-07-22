"""Agent de recherche web — enrichissement dynamique pour tout championnat.

Fouille le web en temps réel pour trouver des informations sur un match,
sans être limité à des APIs prédéfinies. Idéal pour les championnats
obscurs ou non couverts par les sources traditionnelles.

Sources consultées :
  - DuckDuckGo (gratuit, sans clé) — recherche web générale
  - Sites d'analyse de paris : SportyTrader, Flashscore, WhoScored, FootMercato
  - Actualités sportives (Google News)
  - Marchés prédictifs (Kalshi) et cotes (Odds-API) via les sources existantes

Fonctionnement :
  1. Recherche web multi-requêtes sur le match
  2. DeepSeek V4 Pro synthétise les résultats en données structurées
  3. Injecte dans l'enrichissement
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import quote_plus

import httpx

logger = logging.getLogger(__name__)


class WebResearchAgent:
    """Agent qui recherche des informations sur le web pour un match.

    Usage :
        agent = WebResearchAgent(provider)
        context = await agent.research_match("Arsenal", "Chelsea", "Premier League")
    """

    # Requêtes de recherche ciblées par catégorie
    SEARCH_QUERIES = {
        "forme": [
            "{dom} forme récente derniers matchs résultats",
            "{ext} forme récente derniers matchs résultats",
            "{dom} last matches results form",
        ],
        "confrontations": [
            "{dom} vs {ext} historique confrontations directes",
            "{dom} {ext} head to head H2H results",
        ],
        "blessures": [
            "{dom} blessures absents effectif composition probable",
            "{ext} blessures absents effectif composition probable",
        ],
        "enjeu": [
            "{dom} vs {ext} enjeu classement {competition}",
            "{dom} {ext} match preview analysis prediction",
        ],
        "pronostics": [
            "{dom} vs {ext} pronostic analyse pari sportif",
            "{dom} {ext} betting tips prediction odds",
        ],
    }

    def __init__(self, provider=None) -> None:
        """Initialise l'agent de recherche.

        Args:
            provider: Provider LLM pour la synthèse (DeepSeek recommandé).
        """
        self._provider = provider
        self._http = None  # Créé à la demande

    def _get_client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                timeout=20,
                follow_redirects=True,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                    ),
                    "Accept": "text/html,application/xhtml+xml",
                    "Accept-Language": "fr,en;q=0.9",
                },
            )
        return self._http

    # ------------------------------------------------------------------
    # Interface publique
    # ------------------------------------------------------------------

    async def research_match(
        self,
        equipe_domicile: str,
        equipe_exterieur: str,
        competition: str = "",
    ) -> dict[str, Any]:
        """Recherche toutes les infos disponibles pour un match.

        Returns:
            Dict avec forme, blessures, enjeu, pronostics, et resume.
        """
        dom = equipe_domicile
        ext = equipe_exterieur

        # 1. Lancer toutes les recherches en parallèle
        search_tasks = []
        for category, queries in self.SEARCH_QUERIES.items():
            for q in queries:
                query = q.format(dom=dom, ext=ext, competition=competition)
                search_tasks.append(self._search_and_extract(category, query))

        results = await asyncio.gather(*search_tasks, return_exceptions=True)

        # 2. Agréger les résultats par catégorie
        aggregated: dict[str, list[str]] = {}
        for item in results:
            if isinstance(item, Exception):
                continue
            if isinstance(item, tuple) and len(item) == 2:
                cat, text = item
                if text and len(text) > 20:
                    if cat not in aggregated:
                        aggregated[cat] = []
                    aggregated[cat].append(text[:1500])

        # 3. Synthétiser avec DeepSeek si disponible
        if self._provider:
            return await self._synthesize(dom, ext, competition, aggregated)
        else:
            return self._build_raw_result(dom, ext, aggregated)

    async def close(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    # ------------------------------------------------------------------
    # Recherche web
    # ------------------------------------------------------------------

    async def _search_and_extract(self, category: str, query: str):
        """Recherche DuckDuckGo et extrait les snippets pertinents."""
        client = self._get_client()
        snippets = []

        try:
            # DuckDuckGo HTML search (gratuit, pas de clé)
            url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
            resp = await client.get(url)
            if resp.status_code != 200:
                return (category, "")

            html = resp.text
            # Extraire les résultats (liens + snippets)
            # Pattern DuckDuckGo HTML: <a class="result__a" href="...">titre</a>
            # suivi de <a class="result__snippet">description</a>
            links = re.findall(
                r'<a[^>]*class="result__a"[^>]*href="([^"]*)"[^>]*>(.*?)</a>',
                html, re.DOTALL,
            )
            snippets_raw = re.findall(
                r'<a[^>]*class="result__snippet"[^>]*>(.*?)</a>',
                html, re.DOTALL,
            )

            # Extraire aussi les extraits de type "instant answer"
            instant = re.findall(
                r'<div[^>]*class="[^"]*module--carousel[^"]*"[^>]*>(.*?)</div>',
                html, re.DOTALL,
            )

            # Nettoyer les balises HTML
            for s in snippets_raw[:5]:
                clean = re.sub(r"<[^>]+>", " ", s).strip()
                clean = re.sub(r"\s+", " ", clean)
                if len(clean) > 30:
                    snippets.append(clean)

            # Ajouter les titres de liens
            for href, title in links[:5]:
                clean_title = re.sub(r"<[^>]+>", " ", title).strip()
                clean_title = re.sub(r"\s+", " ", clean_title)
                if len(clean_title) > 10:
                    snippets.append(f"[{clean_title}]")

        except Exception as e:
            logger.debug("Web search error for '%s': %s", query[:50], e)

        return (category, "\n".join(snippets[:10]))

    # ------------------------------------------------------------------
    # Synthèse par DeepSeek
    # ------------------------------------------------------------------

    async def _synthesize(
        self, dom: str, ext: str, competition: str,
        aggregated: dict[str, list[str]],
    ) -> dict[str, Any]:
        """DeepSeek synthétise les résultats de recherche en JSON structuré."""
        # Construire l'entrée pour le LLM
        sections = []
        for cat, texts in aggregated.items():
            sections.append(f"=== {cat.upper()} ===\n" + "\n---\n".join(texts[:3]))

        raw_text = "\n\n".join(sections)
        if not raw_text.strip():
            return self._build_raw_result(dom, ext, aggregated)

        prompt = (
            "Tu es un analyste de football expert. Tu reçois les résultats "
            "d'une recherche web sur un match. Synthétise ces informations "
            "en données structurées pour un autre analyste IA.\n\n"
            "RÈGLES :\n"
            "- Si une information n'est pas trouvée, mets null ou liste vide\n"
            "- Sois factuel, n'invente rien\n"
            "- Retourne UNIQUEMENT le JSON, pas de texte avant/après\n"
        )

        user_msg = (
            f"MATCH : {dom} vs {ext} ({competition})\n\n"
            f"RÉSULTATS DE RECHERCHE :\n{raw_text[:4000]}\n\n"
            "SYNTHÉTISE en JSON avec ces champs :\n"
            "{\n"
            '  "forme_domicile": "résumé forme récente domicile (1 phrase)",\n'
            '  "forme_exterieur": "résumé forme récente extérieur (1 phrase)",\n'
            '  "blessures_absents": ["joueur1", "joueur2"],\n'
            '  "enjeu_match": "description enjeu (1 phrase)",\n'
            '  "tendance_pronostics": "ce que disent les pronostiqueurs (1 phrase)",\n'
            '  "facteurs_cles": ["facteur1", "facteur2"],\n'
            '  "confiance_recherche": "eleve|moyen|faible"\n'
            "}"
        )

        try:
            response = await asyncio.wait_for(
                self._provider.generate_text(
                    system_prompt=prompt,
                    user_message=user_msg,
                    max_tokens=1000,
                    temperature=0.0,
                ),
                timeout=30,
            )

            content = response.content.strip()
            if content.startswith("```"):
                lines = content.split("\n")
                content = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

            result = json.loads(content)
            result["_source"] = "web-research-agent"
            result["_raw_snippets"] = sum(len(v) for v in aggregated.values())
            return result

        except asyncio.TimeoutError:
            logger.warning("Synthèse recherche timeout")
        except json.JSONDecodeError as e:
            logger.warning("Synthèse recherche: JSON invalide — %s", str(e)[:80])
        except Exception as e:
            logger.warning("Synthèse recherche: %s", e)

        return self._build_raw_result(dom, ext, aggregated)

    def _build_raw_result(self, dom: str, ext: str, aggregated: dict) -> dict:
        """Fallback sans LLM : retourne les snippets bruts."""
        return {
            "forme_domicile": aggregated.get("forme", ["Non trouvé"])[0] if aggregated.get("forme") else None,
            "forme_exterieur": None,
            "blessures_absents": [],
            "enjeu_match": aggregated.get("enjeu", ["Non trouvé"])[0] if aggregated.get("enjeu") else None,
            "tendance_pronostics": aggregated.get("pronostics", ["Non trouvé"])[0] if aggregated.get("pronostics") else None,
            "facteurs_cles": [],
            "confiance_recherche": "faible",
            "_source": "web-research-raw",
        }

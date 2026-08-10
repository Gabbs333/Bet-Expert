"""Web Research Agent v4 — Multi-API avec fallback automatique.

Utilise les APIs de recherche professionnelles (pas de scraping fragile):
1. Tavily (primary) — conçue pour les agents IA, résultats enrichis
2. Brave Search (fallback 1) — 2000 requêtes gratuites/mois
3. Serper.dev (fallback 2) — Google Search API, $0.30/1000 requêtes

Toutes ont un tier GRATUIT. L'agent essaie dans l'ordre jusqu'à succès.

En complément: scraping direct de sites foot accessibles sans JS.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


# =============================================================================
# Modèles
# =============================================================================

@dataclass
class WebResearchResultV3:
    """Résultat complet de recherche web enrichie."""
    match_name: str = ""
    competition: str = ""

    odds_1x2: dict[str, float] = field(default_factory=dict)
    odds_over_under: list[dict] = field(default_factory=list)
    odds_btts: dict[str, float] = field(default_factory=dict)

    xg_home: float = 0.0
    xg_away: float = 0.0
    recent_form_home: str = ""
    recent_form_away: str = ""

    injuries_home: list[str] = field(default_factory=list)
    injuries_away: list[str] = field(default_factory=list)
    h2h_summary: str = ""
    context_notes: str = ""

    team_analysis_home: str = ""
    team_analysis_away: str = ""
    match_dynamics: str = ""

    findings: list[Any] = field(default_factory=list)
    sources_visitees: list[str] = field(default_factory=list)
    iterations: int = 0
    web_snippets_count: int = 0
    note_resume: str = ""


# =============================================================================
# Agent principal v4 — Multi-API
# =============================================================================

# Prompt système pour l'extraction de données à partir des résultats web
EXTRACTION_PROMPT = """Tu es un extracteur de données football. À partir des résultats de recherche web ci-dessous, extrais les données structurées pour un match de football.

## FORMAT DE SORTIE (JSON UNIQUEMENT)

{
  "odds_1x2": {"1": 1.85, "X": 3.40, "2": 4.20},
  "odds_over_under": [{"cible": "Over 1.5", "cote": 1.30}, {"cible": "Over 2.5", "cote": 1.80}],
  "odds_btts": {"oui": 1.75, "non": 1.95},
  "form_home": "V-V-N-D-V",
  "form_away": "D-V-N-V-D",
  "xg_home": 1.8,
  "xg_away": 0.9,
  "injuries_home": ["Joueur1 (blessure)"],
  "injuries_away": [],
  "h2h": "5 derniers: 3V Domicile, 1N, 1V Extérieur",
  "context": "Contexte du match et enjeu",
  "match_dynamics": "Analyse de la dynamique probable",
  "confidence": "eleve|moyen|faible",
  "summary": "Résumé pour les analystes"
}

## RÈGLES
- N'inclus QUE les données trouvées dans les résultats. Pas d'invention.
- Si une donnée est absente, laisse vide (0, "", []).
- Pour les cotes: extrais uniquement si clairement mentionnées avec des chiffres.
- Pour la forme: V=Victoire, N=Nul, D=Défaite."""


class WebResearchAgentV3:
    """Agent de recherche web v4 — APIs professionnelles + fallback.

    Usage:
        agent = WebResearchAgentV3(llm_provider)
        result = await agent.research("PSG", "Marseille", "Ligue 1")
    """

    # APIs configurées via variables d'environnement
    AVAILABLE_APIS = []

    def __init__(self, llm_provider):
        self._provider = llm_provider
        self._discover_apis()

    def _discover_apis(self):
        """Détecte quelles APIs sont disponibles."""
        apis = []
        if os.getenv("TAVILY_API_KEY"):
            apis.append("tavily")
        if os.getenv("BRAVE_SEARCH_API_KEY"):
            apis.append("brave")
        if os.getenv("SERPER_API_KEY"):
            apis.append("serper")
        self.AVAILABLE_APIS = apis
        if apis:
            logger.info("WebResearch APIs disponibles: %s", ", ".join(apis))
        else:
            logger.warning("WebResearch: Aucune API configurée. "
                          "Définir TAVILY_API_KEY, BRAVE_SEARCH_API_KEY ou SERPER_API_KEY. "
                          "Utilisation du LLM en fallback.")

    # ------------------------------------------------------------------
    # Point d'entrée principal
    # ------------------------------------------------------------------

    async def research(
        self,
        equipe_domicile: str,
        equipe_exterieur: str,
        competition: str = "",
        existing_data: dict | None = None,
    ) -> WebResearchResultV3:
        """Lance la recherche web multi-source."""
        match_name = f"{equipe_domicile} vs {equipe_exterieur}"
        result = WebResearchResultV3(match_name=match_name, competition=competition)
        start_time = time.monotonic()

        dom = equipe_domicile.strip()
        ext = equipe_exterieur.strip()
        comp = (competition or "").strip()

        # Générer les requêtes de recherche ciblées
        search_queries = self._build_search_queries(dom, ext, comp)

        # === Essayer chaque API dans l'ordre ===
        all_snippets = []
        api_used = None

        # 1. Essayer les APIs configurées
        if self.AVAILABLE_APIS:
            snippets, api_used = await self._try_all_apis(search_queries)
            all_snippets.extend(snippets)

        # 2. Fallback: scraping direct de sites accessibles
        if not all_snippets:
            try:
                direct_snippets = await asyncio.wait_for(
                    self._scrape_direct_sources(dom, ext, comp),
                    timeout=15.0
                )
                all_snippets.extend(direct_snippets)
                if direct_snippets:
                    api_used = "direct_scrape"
            except asyncio.TimeoutError:
                pass

        # 3. Fallback ultime: LLM knowledge synthesis
        if not all_snippets:
            logger.info("WebResearch: fallback LLM pour %s", match_name)
            llm_data = await self._llm_knowledge_synthesis(dom, ext, comp)
            self._apply_llm_fallback(result, llm_data)
            result.sources_visitees = ["llm_knowledge"]
            result.note_resume = "Données du LLM (aucune API web disponible)"
            return result

        # === Extraction + Analyse en UN SEUL appel LLM (optimisé) ===
        result.sources_visitees = [f"api:{api_used}" if api_used else "multi"]
        result.web_snippets_count = len(all_snippets)

        try:
            # Un seul appel LLM qui extrait ET analyse
            merged = await self._extract_and_analyze(dom, ext, comp, all_snippets)
            self._apply_extracted(result, merged)
            result.team_analysis_home = merged.get("analyse_domicile", "")
            result.team_analysis_away = merged.get("analyse_exterieur", "")
            result.match_dynamics = merged.get("dynamique_match", "")
            if merged.get("contexte") and not result.context_notes:
                result.context_notes = merged["contexte"]
        except Exception as e:
            logger.warning("WebResearch extraction+analyse failed: %s", str(e)[:80])

        elapsed = time.monotonic() - start_time
        result.note_resume = (
            f"API={api_used or 'llm'}, {len(all_snippets)} snippets, "
            f"cotes={'oui' if result.odds_1x2 else 'non'}, "
            f"forme={'oui' if result.recent_form_home else 'non'} "
            f"en {elapsed:.1f}s"
        )
        return result

    def _build_search_queries(self, dom: str, ext: str, comp: str) -> list[str]:
        """Construit les requêtes de recherche ciblées."""
        return [
            f"{dom} {ext} odds 1X2 betting tips prediction",
            f"{dom} {ext} head to head H2H statistics",
            f"{dom} recent form last 5 matches results 2026",
            f"{ext} recent form last 5 matches results 2026", 
            f"{dom} {ext} injuries lineup news",
            f"{dom} {ext} xG expected goals stats",
            f"{dom} {ext} match preview analysis {comp}",
        ]

    # ==================================================================
    # APIs de recherche
    # ==================================================================

    async def _try_all_apis(self, queries: list[str]) -> tuple[list[str], str]:
        """Essaie toutes les APIs configurées."""
        for api_name in self.AVAILABLE_APIS:
            try:
                if api_name == "tavily":
                    snippets = await self._search_tavily(queries[:4])
                elif api_name == "brave":
                    snippets = await self._search_brave(queries[:4])
                elif api_name == "serper":
                    snippets = await self._search_serper(queries[:4])
                else:
                    continue

                if snippets:
                    logger.info("WebResearch: %s → %d snippets", api_name, len(snippets))
                    return snippets, api_name
            except Exception as e:
                logger.debug("WebResearch %s: %s", api_name, str(e)[:60])

        return [], "none"

    async def _search_tavily(self, queries: list[str]) -> list[str]:
        """Recherche via Tavily API (https://tavily.com)."""
        import aiohttp
        
        api_key = os.getenv("TAVILY_API_KEY")
        if not api_key:
            return []

        all_results = []
        async with aiohttp.ClientSession() as session:
            for query in queries[:3]:
                try:
                    async with session.post(
                        "https://api.tavily.com/search",
                        json={
                            "api_key": api_key,
                            "query": query,
                            "search_depth": "basic",
                            "max_results": 5,
                            "include_answer": False,
                        },
                        timeout=aiohttp.ClientTimeout(total=8),
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            for r in data.get("results", [])[:5]:
                                content = r.get("content", "")
                                title = r.get("title", "")
                                if content:
                                    all_results.append(f"[{title[:60]}]: {content[:300]}")
                except Exception:
                    pass
        return all_results

    async def _search_brave(self, queries: list[str]) -> list[str]:
        """Recherche via Brave Search API (https://brave.com/search/api/)."""
        import aiohttp
        
        api_key = os.getenv("BRAVE_SEARCH_API_KEY")
        if not api_key:
            return []

        all_results = []
        async with aiohttp.ClientSession() as session:
            for query in queries[:3]:
                try:
                    async with session.get(
                        "https://api.search.brave.com/res/v1/web/search",
                        params={"q": query, "count": 5},
                        headers={
                            "Accept": "application/json",
                            "X-Subscription-Token": api_key,
                        },
                        timeout=aiohttp.ClientTimeout(total=8),
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            for r in data.get("web", {}).get("results", [])[:5]:
                                title = r.get("title", "")
                                desc = r.get("description", "")
                                if desc:
                                    all_results.append(f"[{title[:60]}]: {desc[:300]}")
                except Exception:
                    pass
        return all_results

    async def _search_serper(self, queries: list[str]) -> list[str]:
        """Recherche via Serper.dev API (Google Search)."""
        import aiohttp
        
        api_key = os.getenv("SERPER_API_KEY")
        if not api_key:
            return []

        all_results = []
        async with aiohttp.ClientSession() as session:
            for query in queries[:3]:
                try:
                    async with session.post(
                        "https://google.serper.dev/search",
                        json={"q": query, "gl": "fr", "hl": "fr", "num": 5},
                        headers={"X-API-KEY": api_key},
                        timeout=aiohttp.ClientTimeout(total=8),
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            for r in data.get("organic", [])[:5]:
                                title = r.get("title", "")
                                snippet = r.get("snippet", "")
                                if snippet:
                                    all_results.append(f"[{title[:60]}]: {snippet[:300]}")
                except Exception:
                    pass
        return all_results

    # ==================================================================
    # Fallback: Scraping direct de sites foot
    # ==================================================================

    async def _scrape_direct_sources(self, dom: str, ext: str, comp: str) -> list[str]:
        """Scrape direct de sites foot accessibles (sans JS rendering)."""
        snippets = []
        
        # Tenter Forebet (parfois accessible)
        try:
            from curl_cffi import requests
            from bs4 import BeautifulSoup
            
            loop = asyncio.get_event_loop()
            resp = await loop.run_in_executor(
                None,
                lambda: requests.get(
                    "https://www.forebet.com/en/football-tips-and-predictions-for-today",
                    impersonate="chrome131", timeout=12
                )
            )
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, "html.parser")
                # Extraire le texte visible
                for tag in soup.find_all(["div", "span", "td", "a"]):
                    text = tag.get_text(strip=True)
                    if dom.lower() in text.lower() or ext.lower() in text.lower():
                        if len(text) > 30 and len(text) < 500:
                            snippets.append(f"[forebet]: {text[:300]}")
        except Exception:
            pass

        return snippets[:10]

    # ==================================================================
    # Fallback ultime: Synthèse connaissances LLM
    # ==================================================================

    async def _llm_knowledge_synthesis(self, dom: str, ext: str, comp: str) -> dict:
        """Le LLM synthétise ses connaissances sur les équipes."""
        prompt = f"""Match: {dom} vs {ext} ({comp})

Synthétise TOUT ce que tu sais sur ces équipes:
- Style de jeu, forces, faiblesses
- Joueurs clés
- Historique des confrontations
- Contexte du match, enjeu
- Toute info pertinente pour un pari sportif

Sois HONNÊTE: si tu connais peu ces équipes, dis-le clairement.
Réponds en JSON avec: analyse_domicile, analyse_exterieur, h2h, contexte, confiance (eleve/moyen/faible)."""

        try:
            response = await self._provider.generate_text(
                system_prompt="Tu es un expert du football mondial. Sois concis, factuel, précis.",
                user_message=prompt,
                max_tokens=2048,
                temperature=0.2,
                model="deepseek-v4-pro",
                reasoning_effort="high",
            )
            content = response.content.strip()
            if content.startswith("```"):
                content = content.split("\n", 1)[-1].rsplit("```", 1)[0]
            if not content.startswith("{"):
                match = re.search(r'\{.*\}', content, re.DOTALL)
                if match:
                    content = match.group(0)
            return json.loads(content)
        except Exception as e:
            logger.debug("LLM synthesis failed: %s", str(e)[:80])
            return {"confiance": "faible", "note": str(e)[:100]}

    def _apply_llm_fallback(self, result: WebResearchResultV3, data: dict) -> None:
        """Applique les données du fallback LLM."""
        result.context_notes = data.get("contexte", "")
        result.h2h_summary = data.get("h2h", "")
        result.team_analysis_home = data.get("analyse_domicile", "")
        result.team_analysis_away = data.get("analyse_exterieur", "")

    # ==================================================================
    # Extraction + Analyse fusionnées (1 seul appel LLM au lieu de 2)
    # ==================================================================

    async def _extract_and_analyze(
        self, dom: str, ext: str, comp: str, snippets: list[str]
    ) -> dict:
        """Extrait les données ET l'analyse qualitative en UN SEUL appel LLM."""
        snippets_text = "\n\n".join(snippets[:20])[:10000]

        prompt = f"""Match: {dom} vs {ext} ({comp})

## RÉSULTATS DE RECHERCHE WEB
{snippets_text}

## TÂCHE
Extrais les données structurées ET analyse le match.

Réponds en JSON:
{{
  "odds_1x2": {{"1": 1.85, "X": 3.40, "2": 4.20}},
  "odds_over_under": [{{"line": 1.5, "over": 1.30, "under": 3.20}}, {{"line": 2.5, "over": 1.75, "under": 1.95}}],
  "odds_btts": {{"yes": 1.80, "no": 1.90}},
  "form_home": "V-V-N-D-V",
  "form_away": "D-V-N-V-D",
  "xg_home": 1.55,
  "xg_away": 1.43,
  "injuries_home": ["Joueur1 (blessure)"],
  "injuries_away": [],
  "h2h": "Historique des confrontations",
  "classement_home": "4e / 22 matchs",
  "classement_away": "18e / 22 matchs",
  "contexte": "Contexte, enjeu, phase de saison",
  "analyse_domicile": "Analyse: style de jeu, forces, faiblesses en 2 phrases",
  "analyse_exterieur": "Analyse: style de jeu, forces, faiblesses en 2 phrases",
  "dynamique_match": "Comment le match devrait se dérouler",
  "confiance_donnees": "eleve|moyen|faible"
}}

## RÈGLES
- Extrais UNIQUEMENT les données trouvées. Pas d'invention.
- odds_over_under: liste des lignes avec over/under. Cherche 0.5, 1.5, 2.5, 3.5.
- odds_btts: yes/no pour Both Teams To Score.
- Forme: V=Victoire, N=Nul, D=Défaite.
- Blessures: chaque joueur avec la raison.
- Si absent: 0, "", [].
- Sois RAPIDE et CONCIS."""

        try:
            response = await self._provider.generate_text(
                system_prompt="Expert football: extrais les données ET analyse le match. Concis, factuel, un seul JSON.",
                user_message=prompt,
                max_tokens=3072,
                temperature=0.1,
                model="deepseek-chat",  # Pas besoin de v4-pro pour l'extraction
            )
            content = response.content.strip()
            if content.startswith("```"):
                content = content.split("\n", 1)[-1].rsplit("```", 1)[0]
            if not content.startswith("{"):
                match = re.search(r'\{.*\}', content, re.DOTALL)
                if match:
                    content = match.group(0)
            return json.loads(content)
        except Exception as e:
            logger.debug("Extract+Analyze failed: %s", str(e)[:80])
            return {}

    def _apply_extracted(self, result: WebResearchResultV3, data: dict) -> None:
        """Applique les données extraites."""
        result.odds_1x2 = data.get("odds_1x2", {})
        result.odds_over_under = data.get("odds_over_under", [])
        result.odds_btts = data.get("odds_btts", {})
        result.recent_form_home = data.get("form_home", "")
        result.recent_form_away = data.get("form_away", "")
        result.xg_home = float(data.get("xg_home", 0) or data.get("xg_home_recent", 0) or 0)
        result.xg_away = float(data.get("xg_away", 0) or data.get("xg_away_recent", 0) or 0)
        result.injuries_home = data.get("injuries_home", [])
        result.injuries_away = data.get("injuries_away", [])
        result.h2h_summary = data.get("h2h", "")
        result.context_notes = ""
        # Contexte enrichi
        parts = []
        if data.get("classement_home"):
            parts.append(f"Classement domicile: {data['classement_home']}")
        if data.get("classement_away"):
            parts.append(f"Classement extérieur: {data['classement_away']}")
        if data.get("contexte"):
            parts.append(data["contexte"])
        if data.get("analyse_resume"):
            parts.append(data["analyse_resume"])
        if data.get("goals_home_avg") or data.get("goals_away_avg"):
            parts.append(f"Moy buts: dom={data.get('goals_home_avg','?')}, ext={data.get('goals_away_avg','?')}")
        if data.get("over_15_pct"):
            parts.append(f"Over 1.5: {data['over_15_pct']}%, Over 2.5: {data.get('over_25_pct','?')}%, BTTS: {data.get('btts_pct','?')}%")
        result.context_notes = " | ".join(parts)
        # H2H détaillé
        h2h_detail = data.get("h2h_detail", [])
        if h2h_detail and not result.h2h_summary:
            result.h2h_summary = "; ".join(h2h_detail[:5])

    # ==================================================================
    # Analyse qualitative (utilisée uniquement en fallback)
    # ==================================================================

    async def _llm_analyze_match(
        self, dom: str, ext: str, comp: str,
        result: WebResearchResultV3, snippets: list[str],
    ) -> dict:
        """Analyse qualitative du match."""
        snippets_text = "\n".join(snippets[:10])[:3000]

        prompt = f"""Match: {dom} vs {ext} ({comp})

## DONNÉES COLLECTÉES
- Cotes: {json.dumps(result.odds_1x2) if result.odds_1x2 else 'N/A'}
- Forme domicile: {result.recent_form_home or '?'}
- Forme extérieur: {result.recent_form_away or '?'}  
- H2H: {result.h2h_summary or '?'}
- Blessures: {json.dumps(result.injuries_home + result.injuries_away) if result.injuries_home or result.injuries_away else 'Aucune'}

## RÉSULTATS WEB
{snippets_text}

Analyse ce match en 2-3 phrases par aspect. Format JSON:
{{"analyse_domicile":"...", "analyse_exterieur":"...", "dynamique_match":"...", "contexte":"...", "facteurs_cles":["..."]}}"""

        response = await self._provider.generate_text(
            system_prompt="Expert football. Concis, factuel. Pas d'invention.",
            user_message=prompt,
            max_tokens=2048,
            temperature=0.2,
            model="deepseek-v4-pro",
            reasoning_effort="high",
        )
        content = response.content.strip()
        if content.startswith("```"):
            content = content.split("\n", 1)[-1].rsplit("```", 1)[0]
        if not content.startswith("{"):
            match = re.search(r'\{.*\}', content, re.DOTALL)
            if match:
                content = match.group(0)
        return json.loads(content)

    # ==================================================================
    # Conversion pour les analystes
    # ==================================================================

    def to_analyst_context(self, result: WebResearchResultV3) -> dict:
        """Convertit le résultat en contexte pour les analystes.
        
        Les noms de champs sont alignés avec le prompt analyste_principal.md section 2.0c.
        """
        ctx = {}

        # --- Cotes (section 2.4 du prompt) ---
        if result.odds_1x2:
            ctx["odds_web"] = result.odds_1x2
        if result.odds_over_under:
            ctx["odds_over_under"] = result.odds_over_under
        if result.odds_btts:
            ctx["odds_btts"] = result.odds_btts

        # --- Forme récente (section 2.1) ---
        if result.recent_form_home or result.recent_form_away:
            ctx["forme_recente_web"] = {
                "domicile": result.recent_form_home,
                "exterieur": result.recent_form_away,
            }

        # --- xG (section 2.0d) ---
        if result.xg_home or result.xg_away:
            ctx["xg_web"] = {
                "domicile": result.xg_home,
                "exterieur": result.xg_away,
            }

        # --- Blessures / Lineups (section 2.0c + 2.2) ---
        if result.injuries_home or result.injuries_away:
            ctx["lineup_domicile"] = {
                "absents": result.injuries_home,
                "note": "Données web — absences confirmées" if result.injuries_home else "Aucune absence signalée",
            }
            ctx["lineup_exterieur"] = {
                "absents": result.injuries_away,
                "note": "Données web — absences confirmées" if result.injuries_away else "Aucune absence signalée",
            }

        # --- H2H (section 2.3) ---
        if result.h2h_summary:
            ctx["h2h_web"] = result.h2h_summary

        # --- Enjeu / Contexte (section 2.0c `enjeu`) ---
        if result.context_notes:
            ctx["enjeu"] = result.context_notes

        # --- Contexte élargi ---
        if result.match_dynamics:
            ctx["dynamique_match"] = result.match_dynamics

        # --- Analyses qualitatives ---
        if result.team_analysis_home:
            ctx["analyse_domicile_web"] = result.team_analysis_home
        if result.team_analysis_away:
            ctx["analyse_exterieur_web"] = result.team_analysis_away

        # --- Actualités (section 2.0c `actualites`) ---
        # Synthétiser les données dispo en une liste d'actualités
        actualites = []
        if result.injuries_home:
            actualites.append(f"Absents domicile: {', '.join(result.injuries_home[:5])}")
        if result.injuries_away:
            actualites.append(f"Absents extérieur: {', '.join(result.injuries_away[:5])}")
        if result.recent_form_home:
            actualites.append(f"Forme domicile: {result.recent_form_home}")
        if result.recent_form_away:
            actualites.append(f"Forme extérieur: {result.recent_form_away}")
        if result.h2h_summary:
            actualites.append(f"H2H: {result.h2h_summary[:200]}")
        if result.odds_1x2:
            actualites.append(f"Cotes: 1={result.odds_1x2.get('1','?')}, X={result.odds_1x2.get('X','?')}, 2={result.odds_1x2.get('2','?')}")
        if result.context_notes:
            actualites.append(f"Contexte: {result.context_notes[:200]}")
        if actualites:
            ctx["actualites"] = actualites

        # --- Note de synthèse (section 2.0c `note_resume`) ---
        ctx["note_resume"] = result.note_resume

        # --- Risque de rotation (section 2.0c `risque_rotation`) ---
        if result.injuries_home or result.injuries_away:
            n_absents = len(result.injuries_home) + len(result.injuries_away)
            if n_absents >= 5:
                ctx["risque_rotation"] = "élevé"
            elif n_absents >= 2:
                ctx["risque_rotation"] = "modéré"
            else:
                ctx["risque_rotation"] = "faible"

        # --- Sources visitées ---
        ctx["sources_visitees"] = result.sources_visitees

        return ctx

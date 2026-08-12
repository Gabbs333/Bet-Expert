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

    # Stats avancées
    goals_home_avg: float = 0.0
    goals_away_avg: float = 0.0
    over_15_pct: float = 0.0
    over_25_pct: float = 0.0
    btts_pct: float = 0.0
    possession_home_pct: float = 0.0
    xga_home: float = 0.0
    xga_away: float = 0.0

    # Granularité attaque/défense (pour les analystes)
    attaque_home: dict = field(default_factory=dict)
    defense_home: dict = field(default_factory=dict)
    attaque_away: dict = field(default_factory=dict)
    defense_away: dict = field(default_factory=dict)
    infos_insolites: str = ""

    # Granularité contextuelle (terrain, voyage, incidents)
    stade: dict = field(default_factory=dict)
    voyage_exterieur: dict = field(default_factory=dict)
    incidents_contexte: dict = field(default_factory=dict)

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
        """Construit des requêtes CIBLÉES pour chaque type de donnée.

        Stratégie : chercher directement sur les sites de stats connus
        (Soccerway, Flashscore, FBref, Understat) plutôt que des sites
        de paris génériques.
        """
        league = comp or ""
        return [
            # 1. Cotes 1X2 — comparateur de bookmakers
            f"{dom} {ext} betting odds 1X2 {league}",
            # 2. xG et stats avancées
            f"{dom} {ext} xG expected goals statistics {league}",
            # 3. Forme récente domicile
            f"{dom} last 5 matches results form {league} 2026",
            # 4. Forme récente extérieur
            f"{ext} last 5 matches results form {league} 2026",
            # 5. H2H confrontations directes
            f"{dom} vs {ext} head to head H2H history results",
            # 6. Blessures et compos
            f"{dom} {ext} injuries squad lineup news 2026",
            # 7. ATTAQUE domicile
            f"{dom} attack style stats goals scored xG {league} 2026",
            # 8. DÉFENSE extérieur
            f"{ext} defense record goals conceded xGA {league} 2026",
            # 9. Croisement attaque/défense
            f"{dom} defense {ext} attack stats {league} 2026",
            # 10. Contexte — enjeu, classement
            f"{dom} {ext} match preview standings context {league}",
            # 11. Stade et pelouse
            f"{dom} stadium pitch condition turf quality 2026",
            # 12. Voyage équipe extérieure
            f"{ext} travel distance away trip {dom} away",
            # 13. Incidents, crise, contexte social
            f"{dom} OR {ext} team news crisis incident unrest strike 2026",
            # 14. Pronostics et analyse
            f"{dom} {ext} prediction analysis expert {league}",
        ]

    # ==================================================================
    # APIs de recherche
    # ==================================================================

    async def _try_all_apis(self, queries: list[str]) -> tuple[list[str], str]:
        """Essaie toutes les APIs configurées."""
        for api_name in self.AVAILABLE_APIS:
            try:
                if api_name == "tavily":
                    snippets = await self._search_tavily(queries)  # Toutes les requêtes
                elif api_name == "brave":
                    snippets = await self._search_brave(queries)
                elif api_name == "serper":
                    snippets = await self._search_serper(queries)
                else:
                    continue

                if snippets:
                    logger.info("WebResearch: %s → %d snippets", api_name, len(snippets))
                    return snippets, api_name
            except Exception as e:
                logger.debug("WebResearch %s: %s", api_name, str(e)[:60])

        return [], "none"

    async def _search_tavily(self, queries: list[str]) -> list[str]:
        """Recherche via Tavily API — mode AVANCÉ, contenu complet."""
        import aiohttp
        
        api_key = os.getenv("TAVILY_API_KEY")
        if not api_key:
            return []

        all_results = []
        seen_urls = set()
        async with aiohttp.ClientSession() as session:
            for query in queries[:6]:  # 6 requêtes (équilibre vitesse/couverture)
                try:
                    async with session.post(
                        "https://api.tavily.com/search",
                        json={
                            "api_key": api_key,
                            "query": query,
                            "search_depth": "advanced",  # Deep search
                            "max_results": 8,  # Plus de résultats
                            "include_answer": True,  # Inclure le résumé Tavily
                            "include_raw_content": False,
                        },
                        timeout=aiohttp.ClientTimeout(total=12),
                    ) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            # Résumé Tavily (synthèse intelligente)
                            answer = data.get("answer", "")
                            if answer and len(answer) > 50:
                                all_results.append(f"[TAVILY SUMMARY]: {answer[:800]}")
                            # Résultats individuels
                            for r in data.get("results", []):
                                url = r.get("url", "")
                                if url in seen_urls:
                                    continue
                                seen_urls.add(url)
                                content = r.get("content", "")
                                title = r.get("title", "")
                                if content and len(content) > 30:
                                    # Contenu COMPLET (pas tronqué à 300 chars!)
                                    all_results.append(
                                        f"[{title[:80]} | {url[:60]}]: {content[:1000]}"
                                    )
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
        """Extrait les données ET l'analyse qualitative avec données riches."""
        # Utiliser PLUS de snippets (jusqu'à 30 au lieu de 20)
        snippets_text = "\n\n".join(snippets[:30])[:18000]

        prompt = f"""Match: {dom} vs {ext} ({comp})

## RÉSULTATS DE RECHERCHE WEB ({len(snippets[:30])} sources)
{snippets_text}

## TÂCHE — Extraction COMPLÈTE AVEC GRANULARITÉ ATTAQUE/DÉFENSE

Réponds en JSON avec TOUS les champs. La granularité attaque/défense est CRITIQUE
pour les analystes qui en ont besoin pour les marchés de buts.
{{
  "odds_1x2": {{"1": 1.85, "X": 3.40, "2": 4.20}},
  "odds_over_under": [{{"line": 1.5, "over": 1.30, "under": 3.20}}, {{"line": 2.5, "over": 1.75, "under": 1.95}}],
  "odds_btts": {{"yes": 1.80, "no": 1.90}},
  "form_home": "V-V-N-D-V",
  "form_away": "D-V-N-V-D",
  "xg_home": 1.55,
  "xg_away": 1.43,
  "xga_home": 1.10,
  "xga_away": 1.65,
  "goals_home_avg": 1.8,
  "goals_away_avg": 1.1,
  "over_15_pct": 75,
  "over_25_pct": 52,
  "btts_pct": 48,
  "possession_home_pct": 55,

  "attaque_home": {{
    "style": "Pressing haut, jeu sur les ailes, transitions rapides",
    "creation": "Beaucoup d'occasions (xG élevé, beaucoup de tirs cadrés)",
    "conversion": "Clinique devant le but OU gaspilleuse",
    "danger_principal": "Ailier gauche rapide, buteur en forme, coups de pied arrêtés",
    "faiblesse_offensive": "Dépend d'un seul joueur, peu créatif contre bloc bas"
  }},
  "defense_home": {{
    "style": "Bloc haut agressif OU bloc bas compact",
    "permeabilite": "Solide (peu de xGA) OU poreuse",
    "erreurs": "Erreurs individuelles fréquentes, penalties concédés",
    "vulnerabilite": "Lente derrière, mauvaise sur coups de pied arrêtés, couloirs exposés",
    "maillon_faible": "Latéral lent, gardien fébrile, charnière inexpérimentée"
  }},
  "attaque_exterieur": {{
    "style": "Contre-attaque, jeu direct, possession patiente",
    "creation": "Peu d'occasions mais efficaces OU stérile",
    "conversion": "Clinique OU gaspilleuse",
    "danger_principal": "Buteur de contres, jeu aérien, coups de pied arrêtés",
    "faiblesse_offensive": "Incapable de tenir le ballon, dépendant des contres"
  }},
  "defense_exterieur": {{
    "style": "Bloc bas à 10, pressing par séquences",
    "permeabilite": "Solide OU poreuse",
    "erreurs": "Erreurs individuelles fréquentes",
    "vulnerabilite": "Joueurs lents, mauvais marquage sur centres",
    "maillon_faible": "Garde trop court, milieu défensif absent"
  }},

  "injuries_home": ["Joueur1 (blessure, date retour)"],
  "injuries_away": ["Joueur2 (suspendu)"],
  "h2h": "Sur 10 derniers matchs: 4V domicile, 3N, 3V extérieur. Dernier: 2-1.",
  "h2h_detail": ["2025-03-15: Dom 2-1 Ext", "2024-11-02: Ext 1-0 Dom"],
  "classement_home": "2e / 20 équipes",
  "classement_away": "16e / 20 équipes",
  "contexte": "Enjeu, phase de saison, motivations",
  "analyse_domicile": "Style de jeu, forces, faiblesses, dynamique en 2-3 phrases",
  "analyse_exterieur": "Style de jeu, forces, faiblesses, dynamique en 2-3 phrases",
  "dynamique_match": "Comment le match devrait se dérouler — pressing, possession, rythme",
  "meteo": "Conditions météo si pertinentes (pluie, vent, chaleur)",
  "stade": {
    "nom": "Nom du stade si trouvé",
    "pelouse": "État de la pelouse (bonne, mauvaise, synthétique, détrempée)",
    "affluence": "Ambiance attendue, guichets fermés, stade hostile",
    "altitude": "Altitude inhabituelle si pertinente (ex: La Paz 3600m)"
  },
  "voyage_exterieur": {
    "distance_km": 800,
    "duree": "12h de bus OU vol direct",
    "fatigue": "Déplacement lourd OU confortable",
    "depaysement": "Changement climatique/horaire important ou non"
  },
  "incidents_contexte": {
    "greve": "Grève des transports/supporters si mentionnée",
    "crise_interne": "Conflit vestiaire, joueur écarté, tension coach-dirigeants",
    "changement_entraineur": "Nouveau coach récent et effet potentiel",
    "sanctions": "Huis clos, retrait de points, interdiction de stade",
    "evenement_local": "Fête locale, contexte social, instabilité"
  },
  "infos_insolites": "Tout élément que les stats ignorent et qui peut influencer le match",
  "confiance_donnees": "eleve|moyen|faible"
}}

## RÈGLES D'EXTRACTION
- CHERCHE ACTIVEMENT dans les snippets. Beaucoup de données sont présentes.
- odds: cherche les cotes chez les bookmakers (Bet365, 1xBet, Betway, etc.)
- xG/xGA: cherche les expected goals créés ET concédés — understat, fbref, xgscore
- ATTAQUE/DÉFENSE: c'est la partie la PLUS IMPORTANTE. Extrais tout ce qui concerne
  le style, la création, la conversion, la perméabilité, les vulnérabilités.
- STADE: pelouse, ambiance, altitude — tout ce qui rend le match atypique.
- VOYAGE: la distance et la fatigue du déplacement de l'équipe extérieure.
- INCIDENTS: grèves, crises internes, changements d'entraîneur, sanctions, contexte social.
- Forme: V=Victoire, N=Nul, D=Défaite. Donne les 5 derniers si possible.
- Blessures: liste les joueurs absents avec la raison ET la date de retour si dispo.
- H2H: donne un résumé + quelques résultats détaillés.
- Stats: buts moyens, % over 1.5/2.5, BTTS%, possession si trouvés.
- Contexte: enjeu (titre, maintien, qualification), phase de saison.
- Si une donnée est ABSENTE des snippets: mets 0, "", ou [] — N'INVENTE PAS.
- Sois EXHAUSTIF. Mieux vaut un champ vide qu'une hallucination."""

        try:
            response = await self._provider.generate_text(
                system_prompt="Expert football data analyst: extrais TOUTES les données disponibles. Exhaustif, factuel. N'invente rien.",
                user_message=prompt,
                max_tokens=12000,  # Granularité attaque/défense exige plus d'espace
                temperature=0.1,
                model="deepseek-chat",  # deepseek-chat > flash pour extraction JSON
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
            logger.warning("Extract+Analyze failed: %s", str(e)[:120])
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
        result.goals_home_avg = float(data.get("goals_home_avg", 0) or 0)
        result.goals_away_avg = float(data.get("goals_away_avg", 0) or 0)
        result.over_15_pct = float(data.get("over_15_pct", 0) or 0)
        result.over_25_pct = float(data.get("over_25_pct", 0) or 0)
        result.btts_pct = float(data.get("btts_pct", 0) or 0)
        result.possession_home_pct = float(data.get("possession_home_pct", 0) or 0)
        result.xga_home = float(data.get("xga_home", 0) or 0)
        result.xga_away = float(data.get("xga_away", 0) or 0)
        # Granularité attaque/défense
        result.attaque_home = data.get("attaque_home", {}) or {}
        result.defense_home = data.get("defense_home", {}) or {}
        result.attaque_away = data.get("attaque_exterieur", {}) or {}
        result.defense_away = data.get("defense_exterieur", {}) or {}
        result.infos_insolites = data.get("infos_insolites", "") or ""
        result.stade = data.get("stade", {}) or {}
        result.voyage_exterieur = data.get("voyage_exterieur", {}) or {}
        result.incidents_contexte = data.get("incidents_contexte", {}) or {}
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
        if result.xg_home or result.xg_away or result.xga_home or result.xga_away:
            ctx["xg_web"] = {
                "domicile": result.xg_home,
                "exterieur": result.xg_away,
                "xga_domicile": result.xga_home,
                "xga_exterieur": result.xga_away,
            }

        # --- Granularité attaque/défense (CRITIQUE pour les analystes) ---
        if result.attaque_home:
            ctx["attaque_domicile_web"] = result.attaque_home
        if result.defense_home:
            ctx["defense_domicile_web"] = result.defense_home
        if result.attaque_away:
            ctx["attaque_exterieur_web"] = result.attaque_away
        if result.defense_away:
            ctx["defense_exterieur_web"] = result.defense_away
        if result.infos_insolites:
            ctx["infos_insolites"] = result.infos_insolites

        # --- Granularité contextuelle (stade, voyage, incidents) ---
        if result.stade:
            ctx["stade_web"] = result.stade
        if result.voyage_exterieur:
            ctx["voyage_exterieur_web"] = result.voyage_exterieur
        if result.incidents_contexte:
            ctx["incidents_contexte_web"] = result.incidents_contexte

        # --- Stats avancées ---
        stats_web = {}
        if result.goals_home_avg:
            stats_web["buts_moyens_domicile"] = result.goals_home_avg
        if result.goals_away_avg:
            stats_web["buts_moyens_exterieur"] = result.goals_away_avg
        if result.over_15_pct:
            stats_web["over_15_pct"] = result.over_15_pct
        if result.over_25_pct:
            stats_web["over_25_pct"] = result.over_25_pct
        if result.btts_pct:
            stats_web["btts_pct"] = result.btts_pct
        if result.possession_home_pct:
            stats_web["possession_domicile_pct"] = result.possession_home_pct
        if stats_web:
            ctx["stats_avancees_web"] = stats_web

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

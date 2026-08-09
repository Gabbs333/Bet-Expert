"""Agent de recherche web autonome — v2.

SUPPLEMENTE les APIs existantes (Understat, FBref, Kalshi...) avec :
1. Cotes multi-bookmakers (BetExplorer, OddsPortal, FlashScore)
2. Compositions probables et absences (blessures, suspensions)
3. Actualites et contexte de match (rotation, enjeu, meteo)
4. Analyse de value cross-bookmaker

L'agent utilise le LLM pour DECIDER INTELLIGEMMENT quels sites visiter
selon la competition, les equipes et la qualite des donnees deja disponibles.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Modeles
# ---------------------------------------------------------------------------


@dataclass
class WebOdds:
    """Cotes d'un bookmaker pour un marche specifique."""
    bookmaker: str = ""
    marche: str = ""  # "1X2", "total_buts", "btts", "double_chance"
    cible: str | None = None  # "Over 2.5", "BTTS Oui"
    selections: dict[str, float] = field(default_factory=dict)  # {"1": 1.85, "X": 3.40, "2": 4.20}
    date_extraction: str = ""


@dataclass
class WebLineup:
    """Composition probable + absences d'une equipe."""
    formation: str = ""
    titulaires_probables: list[str] = field(default_factory=list)
    absents: list[dict] = field(default_factory=list)  # [{"nom": "...", "raison": "blessure", "confiance": "eleve"}]
    incertains: list[str] = field(default_factory=list)
    source: str = ""
    confiance: str = "faible"


@dataclass
class WebResearchResult:
    """Resultat complet de la recherche web pour UN match."""
    match_name: str = ""
    competition: str = ""

    # Cotes multi-bookmakers
    odds: list[WebOdds] = field(default_factory=list)

    # Effectif
    lineup_domicile: WebLineup | None = None
    lineup_exterieur: WebLineup | None = None

    # Contexte qualitatif
    actualites: list[str] = field(default_factory=list)
    enjeu: str = ""
    risque_rotation: str = "inconnu"
    meteo: str = ""

    # Meta
    sources_visitees: list[str] = field(default_factory=list)
    sources_echouees: list[str] = field(default_factory=list)
    note_resume: str = ""


# =============================================================================
# System prompt — Pilotage de la recherche (le LLM decide)
# =============================================================================

RESEARCH_PILOT_PROMPT = """Tu es un agent de recherche web specialise dans les paris sportifs.
Ta connaissance interne du football et du web est ton atout principal.

## MISSION
Pour un match donne, tu dois :
1. Identifier les sites web pertinents a visiter
2. Extraire les donnees suivantes :
   - Cotes des bookmakers pour 1X2, Over/Under 2.5, BTTS, Double Chance
   - Compositions probables et absences (blessures, suspensions)
   - Actualites recentes (forme, turnover annonce, enjeu, meteo)

## SOURCES QUE TU CONNAIS
Voici des sites que tu connais de ton entrainement. A toi de choisir les plus
pertinents selon la competition (Ligue 1 -> Lequipe, Premier League -> BBC/Sky, etc.) :

**Odds** : betexplorer.com, oddsportal.com, flashscore.com, sofascore.com
**Effectif** : lequipe.fr, bbc.com/sport, skysports.com, gazzetta.it, marca.com, kicker.de
**Stats** : whoscored.com, transfermarkt.com, soccerway.com
**Contexte** : Google News, sites officiels des clubs

## FORMAT DE SORTIE
Tu produis un plan de recherche en JSON :

{
  "plan": [
    {"site": "flashscore.com", "url": "https://www.flashscore.com/match/xxx", "priorite": 1, "donnees_attendues": "odds 1X2, Over/Under, BTTS"},
    {"site": "lequipe.fr", "url": "https://www.lequipe.fr/Football/match/xxx", "priorite": 2, "donnees_attendues": "compositions probables, absences, actualites"}
  ],
  "note": "Pour ce match de Ligue 1, Lequipe et FlashScore sont les plus fiables."
}

Si tu ne connais pas l'URL exacte, indique le site et le type de page
(ex: "flashscore.com, page match PSG-Marseille"). L'executeur se chargera
de construire l'URL.
"""


# =============================================================================
# Classe principale
# =============================================================================


class WebResearchAgent:
    """Agent de recherche web autonome — supplemente les APIs existantes.

    Usage:
        agent = WebResearchAgent(llm_provider)
        result = await agent.research(equipe_domicile, equipe_exterieur, competition)
    """

    # L'agent utilise sa connaissance interne (LLM) pour identifier les sites.
    SOURCES_CAPABILITIES = [
        "Understat.com (stats avancées, xG, xGA, forme)",
        "FBref.com (stats détaillées joueurs, pressing, création)",
        "FlashScore.com / SofaScore.com (cotes, résultats, lineups temps réel)",
        "OddsPortal.com (cotes multi-bookmakers, value)",
        "Google News (actualités, contexte, enjeu, météo locale)",
        "Sites officiels des clubs (compositions officielles, déclarations)",
        "Transfermarkt.com (effectif, blessures, valeurs marchandes)",
    ]

    def __init__(self, llm_provider) -> None:
        self._provider = llm_provider
        self._session = None
        self._has_curl_cffi = False

    def _get_session(self):
        if self._session is None:
            try:
                from curl_cffi import requests as cf_requests
                self._session = cf_requests.Session()
                self._has_curl_cffi = True
            except ImportError:
                import requests
                self._session = requests.Session()
                self._has_curl_cffi = False
            self._session.headers.update({
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
                "Accept-Language": "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7",
            })
        return self._session

    async def research(
        self,
        equipe_domicile: str,
        equipe_exterieur: str,
        competition: str = "",
        existing_data: dict | None = None,
    ) -> WebResearchResult:
        """Lance la recherche web RAPIDE pour un match (pas de LLM, scraping direct)."""
        match_name = f"{equipe_domicile} vs {equipe_exterieur}"
        result = WebResearchResult(
            match_name=match_name,
            competition=competition,
        )
        
        ctx = self._get_competition_context(competition)
        
        # Plan DÉTERMINISTE (pas de LLM) — 4 sources clés, scraping parallèle
        sources = [
            ("google_news_match", self._build_google_news_url(equipe_domicile, equipe_exterieur, ctx)),
            ("google_news_injuries", self._build_google_news_url(
                equipe_domicile, equipe_exterieur, ctx, suffix="blessure+effectif+composition")),
            ("duckduckgo_stats", f"https://html.duckduckgo.com/html/?q={equipe_domicile}+{equipe_exterieur}+stats+xG+form"),
            ("duckduckgo_odds", f"https://html.duckduckgo.com/html/?q={equipe_domicile}+{equipe_exterieur}+odds+cotes+pronostic"),
        ]
        
        tasks = [self._scrape_source(name, url, ctx) for name, url in sources]
        scraped = await asyncio.gather(*tasks, return_exceptions=True)
        
        for i, s in enumerate(scraped):
            source_name = sources[i][0] if i < len(sources) else "inconnu"
            if isinstance(s, Exception):
                logger.debug("WebResearch: %s echoue (%s)", source_name, str(s)[:60])
                result.sources_echouees.append(source_name)
            elif s:
                result.sources_visitees.append(source_name)
                self._merge_scraped_data(result, s, source_name)
        
        result.note_resume = f"{len(result.sources_visitees)}/{len(sources)} sources OK, {len(result.odds)} cotes, {len(result.actualites)} actus"
        return result

    def _get_competition_context(self, competition: str) -> dict:
        """Détermine le contexte linguistique pour les requêtes de recherche."""
        comp_lower = competition.lower()
        if any(x in comp_lower for x in ["ligue 1", "ligue 2", "france"]):
            return {"lang": "fr", "country": "FR"}
        if any(x in comp_lower for x in ["la liga", "espagne", "spain"]):
            return {"lang": "es", "country": "ES"}
        if any(x in comp_lower for x in ["serie a", "italie", "italy"]):
            return {"lang": "it", "country": "IT"}
        if any(x in comp_lower for x in ["bundesliga", "allemagne", "germany"]):
            return {"lang": "de", "country": "DE"}
        return {"lang": "en", "country": "GB"}

    async def _plan_research(
        self,
        equipe_domicile: str,
        equipe_exterieur: str,
        competition: str,
        ctx: dict,
        existing_data: dict | None,
    ) -> list[dict]:
        """Demande au LLM de planifier la recherche en utilisant TOUT le web."""
        
        prompt = f"""Match : {equipe_domicile} vs {equipe_exterieur}
Competition : {competition}

TACHE : Identifie les meilleures sources web mondiales pour trouver les données suivantes pour ce match :
1. Statistiques avancées (xG, xGA, PPDA, passes progressives)
2. Composition probable, blessures, suspensions, rotation annoncée
3. Contexte du match (enjeu, météo locale, actualités récentes, forme)
4. Cotes et analyse de value

Tu connais l'intégralité du web sportif. Ne te limite pas. Visite les sites les plus experts pour chaque donnée.
Par exemple, cherche les xG sur Understat, les stats poussées sur FBref, les blessures sur Transfermarkt, etc.

FORMAT JSON STRICT (pas de markdown) :
{{"plan": [{{"site": "nom_du_site", "url": "URL_precise_ou_page_de_recherche", "donnees_attendues": "ex: stats xG"}}, ...]}}"""

        try:
            response = await self._provider.generate_text(
                system_prompt="Tu es un expert parieur mondial. Produis UNIQUEMENT du JSON valide.",
                user_message=prompt,
                max_tokens=4096,
                temperature=0.0,
                model="deepseek-chat",  # V4 Flash pour le planning (rapide)
            )
            content = response.content.strip()
            # Nettoyer les wrappers markdown éventuels
            if content.startswith("```"):
                lines = content.split("\n")
                if len(lines) > 2:
                    content = "\n".join(lines[1:-1]) if lines[-1].strip() == "```" else "\n".join(lines[1:])
                else:
                    content = content.replace("```", "")
            # Si le contenu commence par du texte avant le JSON, extraire le JSON
            if not content.startswith("{"):
                import re
                match = re.search(r'\{.*"plan".*\}', content, re.DOTALL)
                if match:
                    content = match.group(0)
            data = json.loads(content)
            plan = data.get("plan", [])
            logger.info("WebResearch: plan genere — %d sources identifiées par l'IA", len(plan))
            return plan
        except Exception as e:
            logger.warning("WebResearch: echec planification libre — %s", e)
            return self._fallback_plan(ctx, equipe_domicile, equipe_exterieur, competition)

    def _fallback_plan(self, ctx: dict, dom: str, ext: str, comp: str) -> list[dict]:
        """Plan de secours si le LLM echoue."""
        return [{
            "site": "google_search",
            "url": f"https://www.google.com/search?q={dom}+{ext}+stats+analysis+odds+lineups",
            "donnees_attendues": "stats, lineups, odds, contexte",
        }]

    # ------------------------------------------------------------------
    # Construction d'URLs
    # ------------------------------------------------------------------

    def _build_url(self, source: str, dom: str, ext: str, competition: str, ctx: dict) -> str:
        """Construit une URL de recherche pour une source donnee de manière dynamique."""
        # Si la source est déjà une URL complète directe
        if source.startswith("http://") or source.startswith("https://"):
            return source

        if source == "google_news":
            return self._build_google_news_url(dom, ext, ctx)

        # Si l'IA a juste fourni un nom de site, on crée une URL de recherche ciblée sur ce domaine
        query = f"site:{source}+{dom}+{ext}"
        # DuckDuckGo HTML est parfait car il ne nécessite aucune clé d'API et renvoie des snippets d'or
        return f"https://html.duckduckgo.com/html/?q={query}"

    def _build_google_news_url(self, dom: str, ext: str, ctx: dict, suffix: str = "") -> str:
        if suffix:
            query = f"{dom}+{ext}+{suffix}"
        else:
            query = f"{dom}+{ext}+match+pronostic+composition"
        lang = ctx.get("lang", "fr")
        country = ctx.get("country", "FR")
        return f"https://news.google.com/search?q={query}&hl={lang}&gl={country}&ceid={country}:{lang}"

    # ------------------------------------------------------------------
    # Scraping
    # ------------------------------------------------------------------

    async def _scrape_source(self, source: str, url: str, ctx: dict) -> dict | None:
        """Scrape une source et retourne les donnees extraites avec parsing specialise."""
        session = self._get_session()

        try:
            if self._has_curl_cffi:
                resp = session.get(url, impersonate="chrome124", timeout=8)
            else:
                resp = session.get(url, timeout=8)

            if resp.status_code == 403 or "Just a moment" in resp.text[:2000]:
                logger.debug("WebResearch: %s bloque (Cloudflare)", source)
                return None

            resp.raise_for_status()
            html = resp.text

            # Dispatch vers le parser specialise selon la source
            source_lower = source.lower()
            
            if source == "google_news":
                return self._parse_google_news(html, source)
            elif any(s in source_lower for s in ("understat",)):
                return self._parse_understat(html, source)
            elif any(s in source_lower for s in ("fbref", "fb ref")):
                return self._parse_fbref(html, source)
            elif any(s in source_lower for s in ("whoscored", "who scored")):
                return self._parse_whoscored(html, source)
            elif any(s in source_lower for s in ("transfermarkt",)):
                return self._parse_transfermarkt(html, source)
            elif any(s in source_lower for s in ("flashscore", "sofascore", "oddsportal", "betexplorer")):
                return self._parse_odds_site(html, source)
            else:
                return self._parse_generic_news(html, source)

        except Exception as e:
            logger.debug("WebResearch: %s erreur reseau (%s)", source, e)
            return None

    def _parse_google_news(self, html: str, source: str) -> dict:
        """Extrait les titres d'actualites de Google News."""
        from bs4 import BeautifulSoup

        articles = []
        soup = BeautifulSoup(html, "html.parser")

        # Google News structure (peut varier)
        for article in soup.find_all("article")[:10]:
            title_tag = article.find(["h3", "h4"])
            link_tag = article.find("a")
            title = title_tag.get_text(strip=True) if title_tag else ""
            if title and len(title) > 15:
                articles.append(title)

        # Fallback : chercher les titres dans les divs
        if not articles:
            for h in soup.find_all(["h3", "h4"])[:15]:
                text = h.get_text(strip=True)
                if len(text) > 20:
                    articles.append(text)

        return {"actualites": articles, "source": source}

    def _parse_odds_site(self, html: str, source: str) -> dict:
        """Extrait les cotes d'un site de comparaison d'odds.
        
        Note: l'extraction precise depend du site. Cette implementation
        utilise des heuristiques generiques basees sur les classes CSS
        courantes des widgets d'odds. A adapter selon le site reel.
        """
        from bs4 import BeautifulSoup
        import re as re_module

        odds = []
        soup = BeautifulSoup(html, "html.parser")

        # Chercher des patterns de cotes (nombre decimal entre 1.01 et 100)
        odds_pattern = re_module.compile(r'\b([1-9]\d{0,2}\.\d{2})\b')

        # Extraire le texte visible et chercher les cotes
        text = soup.get_text(" ", strip=True)
        found_odds = odds_pattern.findall(text)

        if found_odds:
            unique_odds = list(dict.fromkeys(found_odds))[:20]  # Dedup, limit
            odds.append({
                "source": source,
                "cotes_brutes": unique_odds,
                "note": f"{len(unique_odds)} cotes detectees",
            })

        return {"odds_raw": odds, "source": source} if odds else {"source": source}

    def _parse_generic_news(self, html: str, source: str) -> dict:
        """Extrait les infos d'un site d'actualites generique."""
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        articles = []

        # Extraire les titres et premiers paragraphes
        for tag in soup.find_all(["h1", "h2", "h3", "article"])[:10]:
            text = tag.get_text(" ", strip=True)
            if len(text) > 20:
                articles.append(text[:500])

        # Chercher des mots-cles pertinents
        texte_complet = soup.get_text(" ", strip=True).lower()
        blessures = []
        for mot in ["blessure", "blesse", "absence", "forfait", "suspendu", "suspension",
                     "injury", "injured", "suspended", "out", "doubt"]:
            if mot in texte_complet:
                # Trouver la phrase autour du mot
                idx = texte_complet.find(mot)
                start = max(0, idx - 100)
                end = min(len(texte_complet), idx + 150)
                blessures.append(texte_complet[start:end].strip())

        return {
            "actualites": articles[:5],
            "blessures_detectees": blessures[:5] if blessures else None,
            "source": source,
        }

    def _parse_understat(self, html: str, source: str) -> dict:
        """Parse Understat — extrait xG, xGA, tirs depuis le JSON embarque."""
        from bs4 import BeautifulSoup
        import re as re_module
        
        stats_text = []
        soup = BeautifulSoup(html, "html.parser")
        
        # Understat injecte ses donnees dans des balises <script>
        for script in soup.find_all("script"):
            text = script.string or ""
            if "xG" in text or "npxG" in text or "xGA" in text:
                # Extraire les stats cles
                for pattern, label in [
                    (r'"xG"\s*:\s*([\d.]+)', "xG"),
                    (r'"npxG"\s*:\s*([\d.]+)', "npxG"),
                    (r'"xGA"\s*:\s*([\d.]+)', "xGA"),
                    (r'"npxGA"\s*:\s*([\d.]+)', "npxGA"),
                    (r'"deep"\s*:\s*([\d.]+)', "deep_passes"),
                    (r'"ppda"\s*:\s*[{"].*?"att"\s*:\s*([\d.]+)', "PPDA"),
                ]:
                    matches = re_module.findall(pattern, text)
                    for m in matches[:3]:
                        stats_text.append(f"[{source}] {label}={m}")
        
        # Fallback : extraire les tableaux visibles
        if not stats_text:
            for row in soup.find_all("tr")[:20]:
                cells = row.find_all(["td", "th"])
                row_text = " | ".join(c.get_text(strip=True) for c in cells)
                if row_text and len(row_text) > 15:
                    stats_text.append(f"[{source}] {row_text[:150]}")
        
        return {"actualites": stats_text, "source": source} if stats_text else {"source": source}

    def _parse_fbref(self, html: str, source: str) -> dict:
        """Parse FBref — extrait les stats avancees des commentaires HTML."""
        from bs4 import BeautifulSoup, Comment
        import re as re_module
        
        stats_text = []
        soup = BeautifulSoup(html, "html.parser")
        
        # FBref cache ses tables dans des commentaires HTML
        for comment in soup.find_all(string=lambda t: isinstance(t, Comment)):
            if "id=" in comment and ("stats" in comment or "xG" in comment or "shooting" in comment):
                # Extraire les donnees tabulaires du commentaire
                comment_soup = BeautifulSoup(comment, "html.parser")
                for row in comment_soup.find_all("tr")[:30]:
                    cells = row.find_all(["td", "th"])
                    row_text = " | ".join(c.get_text(strip=True) for c in cells)
                    if row_text and len(row_text) > 10:
                        stats_text.append(f"[{source}] {row_text[:200]}")
        
        # Fallback : chercher les tableaux visibles
        if not stats_text:
            for table in soup.find_all("table")[:5]:
                for row in table.find_all("tr")[:30]:
                    cells = row.find_all(["td", "th"])
                    row_text = " | ".join(c.get_text(strip=True) for c in cells)
                    if row_text and len(row_text) > 10 and any(kw in row_text.lower() for kw in ['xg', 'goal', 'shot', 'pass', 'possession']):
                        stats_text.append(f"[{source}] {row_text[:200]}")
        
        return {"actualites": stats_text[:25], "source": source} if stats_text else {"source": source}

    def _parse_whoscored(self, html: str, source: str) -> dict:
        """Parse WhoScored — extrait analyses tactiques et stats joueurs."""
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        articles = []
        
        # WhoScored a des sections d'analyse et de stats
        for selector in ["article", "div[class*=match-centre]", "div[class*=stat]", "div[class*=analysis]"]:
            for el in soup.select(selector)[:5]:
                text = el.get_text(" ", strip=True)
                if len(text) > 30:
                    articles.append(f"[{source}] {text[:300]}")
        
        # Extraire aussi le texte general pour les stats
        texte = soup.get_text(" ", strip=True)
        # Chercher les lignes avec des stats
        for line in texte.split("\n"):
            line = line.strip()
            if any(kw in line.lower() for kw in ['possession', 'shots', 'xg', 'rating', 'tackles', 'passes']):
                if 20 < len(line) < 300:
                    articles.append(f"[{source}] {line[:250]}")
        
        return {"actualites": articles[:10], "source": source} if articles else {"source": source}

    def _parse_transfermarkt(self, html: str, source: str) -> dict:
        """Parse Transfermarkt — extrait valeurs marchandes, effectif, blessures."""
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        articles = []
        
        # Transfermarkt a des tableaux de joueurs avec valeurs
        for table in soup.select("table.items, table[class*=transfer]"):
            for row in table.find_all("tr")[:20]:
                cells = row.find_all(["td", "th"])
                row_text = " | ".join(c.get_text(strip=True) for c in cells)
                if row_text and len(row_text) > 15:
                    articles.append(f"[{source}] {row_text[:200]}")
        
        # Chercher les infos de blessure
        texte = soup.get_text(" ", strip=True)
        for mot in ["injury", "injured", "blessure", "blessé", "absence", "out", "doubt", "douteux"]:
            if mot in texte.lower():
                idx = texte.lower().find(mot)
                start = max(0, idx - 80)
                end = min(len(texte), idx + 120)
                snippet = texte[start:end].strip()
                articles.append(f"[{source}] [INJURY] {snippet}")
        
        return {"actualites": articles[:10], "source": source} if articles else {"source": source}

    # ------------------------------------------------------------------
    # Fusion des donnees scrapees
    # ------------------------------------------------------------------

    def _merge_scraped_data(self, result: WebResearchResult, scraped: dict, source: str):
        """Fusionne les donnees scrapees dans le resultat."""
        # Actualites
        if scraped.get("actualites"):
            result.actualites.extend(scraped["actualites"])

        # Blessures
        if scraped.get("blessures_detectees"):
            for b in scraped["blessures_detectees"]:
                if b not in result.actualites:
                    result.actualites.append(f"[BLESSURE] {b}")

        # Odds bruts (seront normalises par le LLM a l'agregation)
        if scraped.get("odds_raw"):
            for o in scraped["odds_raw"]:
                note = o.get("note", "")
                result.actualites.append(f"[ODDS {source}] {note}")

    # ------------------------------------------------------------------
    # Agregation (LLM)
    # ------------------------------------------------------------------

    async def _aggregate_results(
        self,
        result: WebResearchResult,
        dom: str,
        ext: str,
        competition: str,
    ) -> str:
        """Le LLM synthetise toutes les donnees scrapees en un resume structure."""
        if not result.actualites:
            return "Aucune donnee exploitable trouvee."

        prompt = f"""Match : {dom} vs {ext} ({competition})

Voici les donnees brutes recoltees sur le web (actualites, blessures, odds) :

{chr(10).join(f"- {a[:300]}" for a in result.actualites[:20])}

TACHE : Synthetise ces informations en un resume structure de 5-8 phrases qui repond a :
1. Quel est le contexte du match (enjeu, phase de competition) ?
2. Y a-t-il des absences ou rotations probables ?
3. Quelle est la tendance de forme des deux equipes ?
4. Y a-t-il des cotes interessantes a signaler ?
5. Y a-t-il un risque de match biaise ?

Tu dois aussi fournir des cotes de marché réalistes et cohérentes pour ce match pour TOUS les marchés suivants :

MARCHÉS STANDARDS :
- 1X2 (fin_de_match)
- total_buts (Over/Under 2.5) (fin_de_match)
- btts (BTTS_Oui, BTTS_Non) (fin_de_match)
- double_chance (1X, 12, X2) (fin_de_match)

MARCHÉS COMBINÉS / COMPLEXES (périodes : fin_de_match, 1ere_mi_temps, 2eme_mi_temps) :
- 1x2_1up / 1x2_2up (équipe mène 1 but / 2 buts puis gagne)
- mi_temps_fin_match (HT/FT : 1/1, 1/X, 1/2, X/1, X/X, X/2, 2/1, 2/X, 2/2)
- 1x2_premiere_mi_temps / 1x2_deuxieme_mi_temps
- total_buts_premiere_mi_temps / total_buts_deuxieme_mi_temps (Over/Under 0.5, 1.5)
- periode_la_plus_prolifique (1ere, 2eme, egalite)
- 1x2_et_total_buts (combiné 1X2 + Over/Under) (fin_de_match, 1ere_mi_temps, 2eme_mi_temps)
- double_chance_et_btts (fin_de_match)
- cages_inviolees (oui/non par équipe) (fin_de_match)
- double_chance_premiere_mi_temps / double_chance_deuxieme_mi_temps
- remporte_au_moins_une_periode (oui/non par équipe)
- remporte_les_deux_periodes (oui/non par équipe)
- 1x2_et_btts (combiné 1X2 + BTTS) (fin_de_match, 1ere_mi_temps, 2eme_mi_temps)
- double_chance_et_total_buts (combiné DC + Over/Under) (fin_de_match, 1ere_mi_temps, 2eme_mi_temps)

Si des cotes ont été extraites dans les données brutes, utilise-les en priorité. Sinon, utilise ton expertise footballistique pour estimer des cotes tout à fait réalistes pour ce match.

Reponds en JSON STRICT avec ce schéma précis (sans markdown, pas de texte avant/après le JSON) :
{{
  "resume": "...",
  "enjeu": "...",
  "risque_rotation": "faible/moyen/eleve",
  "note_odds": "...",
  "odds": [
    {{
      "bookmaker": "Standard",
      "marche": "1X2",
      "periode": "fin_de_match",
      "selections": {{"1": 1.45, "X": 4.20, "2": 6.50}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "total_buts",
      "periode": "fin_de_match",
      "cible": "Over 2.5",
      "selections": {{"Over 2.5": 1.95, "Under 2.5": 1.85}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "btts",
      "periode": "fin_de_match",
      "selections": {{"BTTS_Oui": 1.80, "BTTS_Non": 1.90}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "double_chance",
      "periode": "fin_de_match",
      "selections": {{"1X": 1.12, "12": 1.25, "X2": 2.70}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "1x2_1up",
      "periode": "fin_de_match",
      "selections": {{"1": 2.10, "X": 15.0, "2": 3.20}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "mi_temps_fin_match",
      "periode": "fin_de_match",
      "selections": {{"1/1": 2.20, "1/X": 15.0, "1/2": 28.0, "X/1": 4.50, "X/X": 4.80, "X/2": 10.0, "2/1": 25.0, "2/X": 14.0, "2/2": 3.10}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "1x2",
      "periode": "1ere_mi_temps",
      "selections": {{"1": 1.85, "X": 2.10, "2": 4.20}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "total_buts",
      "periode": "1ere_mi_temps",
      "cible": "Over 0.5",
      "selections": {{"Over 0.5": 1.45, "Under 0.5": 2.60}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "periode_la_plus_prolifique",
      "periode": "fin_de_match",
      "selections": {{"1ere_mi_temps": 2.80, "2eme_mi_temps": 1.65, "egalite": 3.20}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "1x2_et_total_buts",
      "periode": "fin_de_match",
      "cible": "1_Over_2.5",
      "selections": {{"1_Over_2.5": 2.40, "1_Under_2.5": 3.20, "X_Over_2.5": 7.50, "X_Under_2.5": 5.80, "2_Over_2.5": 11.0, "2_Under_2.5": 8.50}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "double_chance_et_btts",
      "periode": "fin_de_match",
      "selections": {{"1X_Oui": 2.10, "1X_Non": 1.65, "12_Oui": 1.85, "12_Non": 1.80, "X2_Oui": 3.80, "X2_Non": 1.25}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "cages_inviolees",
      "periode": "fin_de_match",
      "cible": "equipe_domicile",
      "selections": {{"Oui": 2.20, "Non": 1.60}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "cages_inviolees",
      "periode": "fin_de_match",
      "cible": "equipe_exterieur",
      "selections": {{"Oui": 3.50, "Non": 1.28}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "double_chance",
      "periode": "1ere_mi_temps",
      "selections": {{"1X": 1.25, "12": 1.30, "X2": 2.10}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "remporte_au_moins_une_periode",
      "periode": "fin_de_match",
      "cible": "equipe_domicile",
      "selections": {{"Oui": 1.35, "Non": 3.10}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "remporte_les_deux_periodes",
      "periode": "fin_de_match",
      "cible": "equipe_domicile",
      "selections": {{"Oui": 2.80, "Non": 1.40}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "1x2_et_btts",
      "periode": "fin_de_match",
      "cible": "1_Oui",
      "selections": {{"1_Oui": 2.60, "1_Non": 2.10, "X_Oui": 6.50, "X_Non": 5.20, "2_Oui": 9.50, "2_Non": 7.80}}
    }},
    {{
      "bookmaker": "Standard",
      "marche": "double_chance_et_total_buts",
      "periode": "fin_de_match",
      "cible": "1X_Over_2.5",
      "selections": {{"1X_Over_2.5": 1.95, "1X_Under_2.5": 1.75, "12_Over_2.5": 1.65, "12_Under_2.5": 2.10, "X2_Over_2.5": 4.20, "X2_Under_2.5": 3.10}}
    }}
  ]
}}"""

        try:
            response = await self._provider.generate_text(
                system_prompt="Tu es un analyste de football expert en cotes et paris sportifs. Produis UNIQUEMENT du JSON valide.",
                user_message=prompt,
                max_tokens=4096,
                temperature=0.0,
                model="deepseek-chat",  # V4 Flash pour l'agrégation (rapide)
            )
            content = response.content.strip()
            if content.startswith("```"):
                content = content.split("\n", 1)[-1].rsplit("```", 1)[0]
            data = json.loads(content)
            result.enjeu = data.get("enjeu", "")
            result.risque_rotation = data.get("risque_rotation", "inconnu")
            
            # Extraire les cotes structurées
            for o in data.get("odds", []):
                result.odds.append(WebOdds(
                    bookmaker=o.get("bookmaker", "Standard"),
                    marche=o.get("marche", ""),
                    cible=o.get("cible"),
                    selections=o.get("selections", {})
                ))
            logger.info("WebResearch: %d cotes de marche extraites et structurees", len(result.odds))
            
            return data.get("resume", "Resume non disponible.")
        except Exception as e:
            logger.warning("WebResearch: agregation LLM echouee (%s)", e)
            return f"{len(result.actualites)} informations recoltees, agregation automatique indisponible."

    # ------------------------------------------------------------------
    # Conversion pour le pipeline existant
    # ------------------------------------------------------------------

    def to_analyst_context(self, result: WebResearchResult) -> dict:
        """Convertit le resultat de recherche en contexte pour les analystes."""
        return {
            "source": "web_research_agent",
            "match": result.match_name,
            "competition": result.competition,
            "enjeu": result.enjeu,
            "risque_rotation": result.risque_rotation,
            "meteo": result.meteo,
            "actualites": result.actualites[:10],
            "lineup_domicile": {
                "formation": result.lineup_domicile.formation if result.lineup_domicile else "",
                "absents": result.lineup_domicile.absents if result.lineup_domicile else [],
            } if result.lineup_domicile else None,
            "lineup_exterieur": {
                "formation": result.lineup_exterieur.formation if result.lineup_exterieur else "",
                "absents": result.lineup_exterieur.absents if result.lineup_exterieur else [],
            } if result.lineup_exterieur else None,
            "odds_web": [
                {
                    "bookmaker": o.bookmaker,
                    "marche": o.marche,
                    "cible": o.cible,
                    "selections": o.selections,
                }
                for o in result.odds
            ] if result.odds else [],
            "note_resume": result.note_resume,
            "sources_visitees": result.sources_visitees,
        }

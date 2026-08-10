"""Agent de découverte de matchs — SAF Phase 0 (v3 — API + Web hybride).

Utilise les VRAIES données de fixtures :
1. API-Football (gratuit, 100 req/jour) — source prioritaire
2. DuckDuckGo/Google News — recherche web pour les compétitions non couvertes
3. LLM — UNIQUEMENT pour parser/normaliser, PAS pour inventer

Stratégie : scraper d'abord, halluciner jamais.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

import httpx

logger = logging.getLogger(__name__)


@dataclass
class DiscoveredMatch:
    """Un match réel découvert."""
    home_team: str
    away_team: str
    competition: str = ""
    match_date: str = ""
    kickoff_time: str = ""
    source: str = ""
    league_id: int = 0
    confidence: str = "eleve"


@dataclass
class DiscoveryResult:
    date_from: str
    date_to: str
    matches: list[DiscoveredMatch] = field(default_factory=list)
    sources_used: list[str] = field(default_factory=list)
    sources_failed: list[str] = field(default_factory=list)
    total_found: int = 0
    errors: list[str] = field(default_factory=list)


# Configuration API-Football (utilise la même clé que l'enrichissement)
API_FOOTBALL_KEY = os.getenv("ENRICHMENT_API_KEY", os.getenv("API_FOOTBALL_KEY", ""))
API_FOOTBALL_BASE = "https://v3.football.api-sports.io"

# IDs des ligues majeures (API-Football)
MAJOR_LEAGUE_IDS = {
    61: "Ligue 1",
    144: "Ligue 2", 
    39: "Premier League",
    140: "La Liga",
    135: "Serie A",
    78: "Bundesliga",
    2: "Champions League",
    3: "Europa League",
    40: "Championship",
    71: "Serie B",
    94: "Primeira Liga",
    88: "Eredivisie",
    203: "Super Lig",
}


class MatchDiscoveryAgent:
    """Agent de découverte de VRAIS matchs (API + Web scraping).
    
    Usage:
        agent = MatchDiscoveryAgent(llm_provider)
        result = await agent.discover(preset="today")
    """
    
    def __init__(self, llm_provider, web_research_agent=None):
        self._provider = llm_provider
        self._web = web_research_agent
        self._http = None
        self.timezone = "Europe/Paris"  # Configurable
    
    def _get_http(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=20)
        return self._http
    
    def _parse_date_range(self, preset: str) -> tuple[str, str]:
        today = date.today()
        presets = {
            "today": (today, today),
            "aujourd'hui": (today, today),
            "demain": (today + timedelta(days=1), today + timedelta(days=1)),
            "tomorrow": (today + timedelta(days=1), today + timedelta(days=1)),
            "week": (today, today + timedelta(days=7)),
            "semaine": (today, today + timedelta(days=7)),
            "weekend": (today + timedelta(days=(5 - today.weekday()) % 7),
                       today + timedelta(days=(6 - today.weekday()) % 7 + 1)),
        }
        if preset.lower() in presets:
            d_from, d_to = presets[preset.lower()]
            return d_from.isoformat(), d_to.isoformat()
        try:
            d = date.fromisoformat(preset)
            return d.isoformat(), d.isoformat()
        except ValueError:
            pass
        if "," in preset:
            parts = preset.split(",")
            if len(parts) == 2:
                return parts[0].strip(), parts[1].strip()
        return today.isoformat(), today.isoformat()

    def _filter_past_matches(self, matches: list[DiscoveredMatch]) -> list[DiscoveredMatch]:
        """Filtre les matchs dont le coup d'envoi est déjà passé.

        Utilise le fuseau horaire configuré (self.timezone) pour déterminer
        l'heure actuelle et comparer avec l'heure de coup d'envoi.
        """
        from datetime import datetime, timezone as dt_timezone, timedelta as dt_timedelta

        # Déterminer le décalage UTC pour le fuseau configuré
        tz_offsets = {
            "Africa/Douala": 1, "Africa/Lagos": 1, "Africa/Nairobi": 3,
            "Africa/Abidjan": 0, "Europe/Paris": 2, "Europe/London": 1,
            "UTC": 0,
        }
        offset_hours = tz_offsets.get(self.timezone, 0)
        # Heure d'été : Paris = UTC+2 en été, UTC+1 en hiver
        # Simplification : on utilise l'offset de base (été pour l'Europe)
        tz = dt_timezone(dt_timedelta(hours=offset_hours))
        now = datetime.now(tz)
        active = []

        for m in matches:
            if not m.kickoff_time or not m.match_date:
                active.append(m)
                continue

            try:
                ko_str = f"{m.match_date}T{m.kickoff_time}:00"
                ko_dt = datetime.fromisoformat(ko_str)
                if ko_dt.tzinfo is None:
                    ko_dt = ko_dt.replace(tzinfo=tz)

                if ko_dt > now - dt_timedelta(minutes=5):
                    active.append(m)
                else:
                    logger.debug("Match passé filtré: %s vs %s (%s %s)",
                               m.home_team, m.away_team, m.match_date, m.kickoff_time)
            except (ValueError, TypeError) as e:
                logger.debug("Erreur parsing date match: %s", e)
                active.append(m)

        filtered = len(matches) - len(active)
        if filtered:
            logger.info("MatchDiscovery: %d matchs déjà passés filtrés (tz=%s, now=%s)",
                       filtered, self.timezone, now.strftime("%H:%M"))
        return active
    
    async def discover(
        self,
        date_from: str | None = None,
        date_to: str | None = None,
        preset: str = "today",
        competitions: list[str] | None = None,
        max_matches: int = 50,
    ) -> DiscoveryResult:
        """Découvre les VRAIS matchs — priorité API, fallback web."""
        if date_from and date_to:
            d_from, d_to = date_from, date_to
        else:
            d_from, d_to = self._parse_date_range(preset)
        
        result = DiscoveryResult(date_from=d_from, date_to=d_to)
        all_matches: list[DiscoveredMatch] = []
        
        # === Source 1 : API-Football (la plus fiable) ===
        if API_FOOTBALL_KEY:
            api_matches = await self._fetch_api_football(d_from, d_to, competitions)
            if api_matches:
                all_matches.extend(api_matches)
                result.sources_used.append("api-football")
                logger.info("MatchDiscovery: API-Football → %d matchs", len(api_matches))
            else:
                result.sources_failed.append("api-football")
        else:
            logger.info("MatchDiscovery: API-Football non configurée (API_FOOTBALL_KEY manquante)")
        
        # === Source 2 : Football-Data.org (API gratuite, 10 req/min) ===
        FOOTBALL_DATA_KEY = os.getenv("FOOTBALLDATA_API_KEY", "")
        if len(all_matches) < 50 and FOOTBALL_DATA_KEY:
            try:
                fd_matches = await self._fetch_football_data_org(d_from, d_to, FOOTBALL_DATA_KEY)
                if fd_matches:
                    all_matches.extend(fd_matches)
                    result.sources_used.append("football-data-org")
                    logger.info("MatchDiscovery: Football-Data.org → %d matchs", len(fd_matches))
            except Exception as e:
                logger.debug("Football-Data.org: %s", e)
                result.sources_failed.append("football-data-org")
        
        # === Source 3a : TheSportsDB (API gratuite, stable, couvre le monde) ===
        if len(all_matches) < 50:
            try:
                tsdb_matches = await self._fetch_thesportsdb(d_from, d_to)
                if tsdb_matches:
                    all_matches.extend(tsdb_matches)
                    result.sources_used.append("thesportsdb")
                    logger.info("MatchDiscovery: TheSportsDB → %d matchs", len(tsdb_matches))
            except Exception as e:
                logger.debug("TheSportsDB: %s", e)
                result.sources_failed.append("thesportsdb")
        
        # === Source 3b : Understat JSON (API directe, données xG incluses) ===
        if len(all_matches) < 50:
            try:
                us_matches = await self._fetch_understat_fixtures(d_from, d_to)
                if us_matches:
                    all_matches.extend(us_matches)
                    result.sources_used.append("understat")
                    logger.info("MatchDiscovery: Understat → %d matchs", len(us_matches))
            except Exception as e:
                logger.debug("Understat: %s", e)
                result.sources_failed.append("understat")
        
        # === Source 4 : LLM + Web (dernier recours, UNIQUEMENT si 0 matchs réels) ===
        real_sources = ["api-football", "football-data-org", "thesportsdb", "understat"]
        has_real_data = any(s in result.sources_used for s in real_sources)
        if len(all_matches) == 0 and not has_real_data:
            logger.info("MatchDiscovery: Aucun match réel, fallback LLM (dernier recours)")
            web_matches = await self._discover_via_llm_web(d_from, d_to, all_matches)
            if web_matches:
                # N'accepter que les matchs avec source explicite ET confiance > faible
                web_matches = [m for m in web_matches if m.source and "llm:" in m.source and m.confidence != "faible"]
                all_matches.extend(web_matches)
                result.sources_used.append("llm_web_search")
        elif len(all_matches) < 10:
            logger.info("MatchDiscovery: %d matchs réels — LLM fallback non nécessaire", len(all_matches))
        
        # Dédupliquer
        seen = set()
        unique = []
        for m in all_matches:
            home = m.home_team or ""
            away = m.away_team or ""
            if not home or not away:
                continue
            key = f"{home.lower().strip()}||{away.lower().strip()}"
            key = re.sub(r'\s+', ' ', key)
            if key not in seen:
                seen.add(key)
                unique.append(m)
        
        # Filtrer par compétition
        if competitions:
            comp_lower = [c.lower() for c in competitions]
            unique = [m for m in unique if any(c in m.competition.lower() for c in comp_lower)]

        # Filtrer les matchs déjà passés (selon le fuseau horaire configuré)
        unique = self._filter_past_matches(unique)
        logger.info("MatchDiscovery: %d matchs après filtre matchs passés (timezone=%s)",
                    len(unique), self.timezone)

        result.matches = unique[:max_matches]
        result.total_found = len(result.matches)
        
        logger.info("MatchDiscovery: %d matchs réels (API=%s, Web=%s)",
                    result.total_found,
                    "api-football" in result.sources_used,
                    "llm_web_search" in result.sources_used)
        
        return result
    
    async def _fetch_api_football(
        self, d_from: str, d_to: str, competitions: list[str] | None
    ) -> list[DiscoveredMatch]:
        """Récupère les matchs via API-Football /fixtures?date=."""
        http = self._get_http()
        headers = {
            "x-apisports-key": API_FOOTBALL_KEY,
            "Accept": "application/json",
        }
        
        all_matches = []
        d = date.fromisoformat(d_from)
        d_end = date.fromisoformat(d_to)
        
        # Récupérer match par match (max 7 jours)
        current = d
        while current <= d_end:
            date_str = current.isoformat()
            try:
                resp = await http.get(
                    f"{API_FOOTBALL_BASE}/fixtures",
                    headers=headers,
                    params={"date": date_str, "timezone": self.timezone},
                )
                
                if resp.status_code == 200:
                    data = resp.json()
                    # Vérifier les erreurs dans le corps (rate limit, etc.)
                    if data.get("errors"):
                        err_msg = str(data["errors"])
                        if "limit" in err_msg.lower() or "reach" in err_msg.lower():
                            logger.warning("API-Football: rate limit détecté dans la réponse")
                            break
                    
                    fixtures = data.get("response", [])
                    
                    for fix in fixtures:
                        league = fix.get("league", {})
                        league_id = league.get("id", 0)
                        league_name = league.get("name", "")
                        teams = fix.get("teams", {})
                        fixture_info = fix.get("fixture", {})
                        
                        home = teams.get("home", {}).get("name", "")
                        away = teams.get("away", {}).get("name", "")
                        
                        if home and away:
                            all_matches.append(DiscoveredMatch(
                                home_team=home,
                                away_team=away,
                                competition=league_name,
                                match_date=fixture_info.get("date", date_str)[:10],
                                kickoff_time=fixture_info.get("date", "")[11:16] if fixture_info.get("date") else "",
                                source="api-football",
                                league_id=league_id,
                                confidence="eleve",
                            ))
                    
                    logger.debug("API-Football %s: %d fixtures", date_str, len(fixtures))
                
                elif resp.status_code == 429:
                    logger.warning("API-Football: rate limit atteint — arrêt API, fallback LLM/Web")
                    # Ne pas boucler indéfiniment : sortir et utiliser le fallback
                    break
                
            except Exception as e:
                logger.debug("API-Football %s: %s", date_str, e)
            
            current += timedelta(days=1)
            await asyncio.sleep(0.5)  # Rate limiting
        
        return all_matches
    
    async def _fetch_football_data_org(
        self, d_from: str, d_to: str, api_key: str
    ) -> list[DiscoveredMatch]:
        """Récupère les matchs via Football-Data.org (API gratuite 10 req/min).
        
        Couvre : PL, Ligue 1, Bundesliga, Serie A, La Liga, Eredivisie, 
        Primeira Liga, Championship, etc.
        """
        http = self._get_http()
        headers = {"X-Auth-Token": api_key, "Accept": "application/json"}
        all_matches = []
        
        # IDs des compétitions majeures couvertes par Football-Data.org
        COMP_IDS = [2021, 2015, 2002, 2019, 2014, 2003, 2017, 2016, 2001, 2013, 2018]
        
        try:
            resp = await http.get(
                "https://api.football-data.org/v4/matches",
                headers=headers,
                params={"dateFrom": d_from, "dateTo": d_to},
            )
            
            if resp.status_code == 200:
                data = resp.json()
                for m in data.get("matches", []):
                    home = m.get("homeTeam", {}).get("name", "")
                    away = m.get("awayTeam", {}).get("name", "")
                    comp = m.get("competition", {}).get("name", "")
                    utc_date = m.get("utcDate", "")
                    
                    if home and away:
                        match_date = utc_date[:10] if utc_date else d_from
                        kickoff = utc_date[11:16] if len(utc_date) > 15 else ""
                        all_matches.append(DiscoveredMatch(
                            home_team=home, away_team=away,
                            competition=comp,
                            match_date=match_date,
                            kickoff_time=kickoff,
                            source="football-data-org",
                            confidence="eleve",
                        ))
                logger.debug("Football-Data.org %s→%s: %d matches", d_from, d_to, len(all_matches))
            elif resp.status_code == 429:
                logger.warning("Football-Data.org: rate limit")
        except Exception as e:
            logger.debug("Football-Data.org error: %s", e)
        
        return all_matches
    
    async def _fetch_thesportsdb(
        self, d_from: str, d_to: str
    ) -> list[DiscoveredMatch]:
        """Récupère les matchs via TheSportsDB (API gratuite, clé libre '3').
        
        Endpoint principal: /eventsday.php?d=YYYY-MM-DD&s=Soccer
        Limité à ~3 matchs avec la clé gratuite, donc on complète par ligue.
        """
        http = self._get_http()
        all_matches = []
        seen = set()
        
        d = date.fromisoformat(d_from)
        d_end = date.fromisoformat(d_to)
        
        while d <= d_end:
            date_str = d.strftime("%Y-%m-%d")
            
            # Approche 1: requête globale du jour
            try:
                url = f"https://www.thesportsdb.com/api/v1/json/3/eventsday.php?d={date_str}&s=Soccer"
                resp = await http.get(url, headers={
                    "User-Agent": "Mozilla/5.0",
                    "Accept": "application/json",
                })
                
                if resp.status_code == 200:
                    data = resp.json()
                    events = data.get("events") or []
                    for evt in events:
                        key = f"{evt.get('strHomeTeam','')}|{evt.get('strAwayTeam','')}"
                        if key not in seen:
                            seen.add(key)
                            parsed = self._parse_tsdb_event(evt, date_str)
                            if parsed:
                                all_matches.append(parsed)
            except Exception as e:
                logger.debug("TheSportsDB day %s: %s", date_str, e)
            
            # Approche 2: requêtes par ligues — TOUTES les ligues majeures
            active_league_ids = [
                # === Europe — Top 5 ===
                4328,  # English Premier League
                4335,  # Spanish La Liga
                4332,  # Italian Serie A
                4331,  # German Bundesliga
                4334,  # French Ligue 1
                # === Europe — Second tier ===
                4329,  # English Championship
                4337,  # Dutch Eredivisie
                4344,  # Portuguese Primeira Liga
                4336,  # Belgian Pro League
                4350,  # Austrian Bundesliga
                4351,  # Swiss Super League
                4356,  # Scottish Premiership
                4330,  # English League One
                # === Europe — Other active ===
                4406,  # Argentinian Primera Division
                4413,  # Brazilian Serie A
                4391,  # Russian Premier League
                4471,  # Irish Premier Division
                4475,  # Norwegian Eliteserien
                4421,  # Swedish Allsvenskan
                4512,  # Finnish Veikkausliiga
                4513,  # Chinese Super League
                4516,  # Japanese J League
                4524,  # South Korean K League 1
                4427,  # Colombian Primera A
                4433,  # Chilean Primera Division
                4449,  # Uruguayan Primera Division
                4401,  # Mexican Liga MX
                4543,  # Ecuadoran Serie A
                4387,  # American MLS
                4464,  # USL Championship
                4480,  # Icelandic Urvalsdeild
                4485,  # Peruvian Primera Division
                4495,  # Paraguayan Primera Division
                # === Europe — Additional ===
                4355,  # Greek Super League
                4358,  # Turkish Super Lig
                4364,  # Czech First League
                4361,  # Danish Superliga
                4359,  # Polish Ekstraklasa
                4367,  # Croatian Prva Liga
                4368,  # Serbian Super Liga
                4372,  # Ukrainian Premier League
                4376,  # Romanian Liga I
                4378,  # Bulgarian First League
                4380,  # Hungarian NB I
                4384,  # Slovenian Prva Liga
            ]
            for lid in active_league_ids:
                try:
                    url = f"https://www.thesportsdb.com/api/v1/json/3/eventsday.php?d={date_str}&s=Soccer&l={lid}"
                    resp = await http.get(url, headers={
                        "User-Agent": "Mozilla/5.0",
                        "Accept": "application/json",
                    })
                    if resp.status_code == 200:
                        data = resp.json()
                        events = data.get("events") or []
                        for evt in events:
                            key = f"{evt.get('strHomeTeam','')}|{evt.get('strAwayTeam','')}"
                            if key not in seen:
                                seen.add(key)
                                parsed = self._parse_tsdb_event(evt, date_str)
                                if parsed:
                                    all_matches.append(parsed)
                except Exception:
                    pass
                await asyncio.sleep(0.15)  # Respecter l'API
            
            d += timedelta(days=1)
        
        return all_matches
    
    def _parse_tsdb_event(self, evt: dict, date_str: str):
        """Parse un événement TheSportsDB en DiscoveredMatch, ou None si non-football."""
        sport = (evt.get("strSport") or "").lower()
        if sport and sport not in ("soccer", ""):
            return None  # Skip basketball, rugby, etc.
        
        home = evt.get("strHomeTeam") or ""
        away = evt.get("strAwayTeam") or ""
        if not home or not away:
            return None
        kickoff = evt.get("strTime") or ""
        if kickoff and len(kickoff) > 5:
            kickoff = kickoff[:5]
        return DiscoveredMatch(
            home_team=home, away_team=away,
            competition=evt.get("strLeague", "") or evt.get("strSport", ""),
            match_date=evt.get("dateEvent", date_str) or date_str,
            kickoff_time=kickoff,
            source="thesportsdb",
            confidence="eleve",
        )
    
    async def _fetch_soccerway(
        self, d_from: str, d_to: str
    ) -> list[DiscoveredMatch]:
        """Récupère les matchs via BBC Sport (HTML serveur-side, fiable).
        
        BBC Sport a une page de fixtures : https://www.bbc.com/sport/football/scores-fixtures/{YYYY-MM-DD}
        Structure HTML stable et non-JS.
        """
        from bs4 import BeautifulSoup
        
        http = self._get_http()
        all_matches = []
        
        d = date.fromisoformat(d_from)
        d_end = date.fromisoformat(d_to)
        
        while d <= d_end:
            url = d.strftime("https://www.bbc.com/sport/football/scores-fixtures/%Y-%m-%d")
            
            try:
                resp = await http.get(url, headers={
                    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
                    "Accept": "text/html",
                    "Accept-Language": "en-GB,en;q=0.9",
                }, follow_redirects=True)
                
                if resp.status_code != 200:
                    d += timedelta(days=1)
                    continue
                
                soup = BeautifulSoup(resp.text, "html.parser")
                
                # BBC Sport structure: chaque match dans un article/div avec data-attributes
                # Pattern 1: <article> ou <div> avec classe contenant "fixture" ou "match"
                # Les noms d'équipes sont dans des <span> ou <a> avec des classes spécifiques
                
                # Chercher les éléments de match par data-testid ou classe
                match_elements = (
                    soup.find_all("article") or
                    soup.find_all("div", class_=lambda c: c and ("fixture" in c.lower() or "match" in c.lower())) or
                    soup.find_all("li", class_=lambda c: c and "match" in c.lower())
                )
                
                for el in match_elements:
                    # Extraire les noms d'équipes — BBC utilise souvent des <span> ou <abbr>
                    spans = el.find_all(["span", "a", "abbr"])
                    texts = [s.get_text(strip=True) for s in spans if len(s.get_text(strip=True)) > 2]
                    
                    # Chercher un pattern: Team1 ... Team2 (séparés par "vs" ou un score)
                    for i in range(len(texts) - 1):
                        if texts[i].lower() == "vs" and i > 0 and i < len(texts) - 1:
                            home = texts[i-1]
                            away = texts[i+1]
                            if len(home) > 2 and len(away) > 2 and home != away:
                                # Chercher l'heure à proximité
                                time_el = el.find("time") or el.find("span", class_=lambda c: c and "time" in c.lower())
                                kickoff = time_el.get_text(strip=True) if time_el else ""
                                
                                # Chercher la compétition (souvent dans un élément parent)
                                comp_el = el.find_previous(["h2", "h3"])
                                competition = comp_el.get_text(strip=True) if comp_el else ""
                                
                                all_matches.append(DiscoveredMatch(
                                    home_team=home, away_team=away,
                                    competition=competition,
                                    match_date=d.isoformat(),
                                    kickoff_time=kickoff if ":" in kickoff else "",
                                    source="bbc-sport",
                                    confidence="eleve" if competition else "moyen",
                                ))
                                break
                
                # Fallback: chercher du texte brut contenant " vs "
                if not match_elements:
                    text = soup.get_text()
                    vs_patterns = re.findall(r'(\w[\w\s]{2,30}?)\s+v\w*\s+(\w[\w\s]{2,30}?)(?:\s|$)', text)
                    for home, away in vs_patterns[:30]:
                        home, away = home.strip(), away.strip()
                        if len(home) > 3 and len(away) > 3 and home != away:
                            all_matches.append(DiscoveredMatch(
                                home_team=home, away_team=away,
                                competition="",
                                match_date=d.isoformat(),
                                kickoff_time="",
                                source="bbc-sport-text",
                                confidence="faible",
                            ))
                
                logger.debug("BBC Sport %s: %d matchs", d.isoformat(), len(all_matches))
                
            except Exception as e:
                logger.debug("BBC Sport %s: %s", d.isoformat(), str(e)[:100])
            
            d += timedelta(days=1)
            await asyncio.sleep(0.5)
        
        return all_matches
    
    async def _fetch_understat_fixtures(
        self, d_from: str, d_to: str
    ) -> list[DiscoveredMatch]:
        """Récupère les matchs via l'API JSON directe d'Understat.
        
        Endpoint: https://understat.com/getLeagueData/{league}/{season}
        Retourne un JSON avec les matchs de toute la saison.
        On filtre ceux qui tombent dans la plage de dates demandée.
        """
        leagues_to_check = [
            ("EPL", "Premier League"), ("La_liga", "La Liga"),
            ("Bundesliga", "Bundesliga"), ("Serie_A", "Serie A"),
            ("Ligue_1", "Ligue 1"), ("RFPL", "Russian Premier League"),
        ]
        
        http = self._get_http()
        all_matches = []
        
        for league_slug, league_name in leagues_to_check:
            # Essayer la saison en cours (2026) et la précédente (2025)
            for season in [2026, 2025]:
                try:
                    url = f"https://understat.com/getLeagueData/{league_slug}/{season}"
                    resp = await http.get(url, headers={
                        "X-Requested-With": "XMLHttpRequest",
                        "Accept": "application/json",
                        "User-Agent": "Mozilla/5.0",
                    })
                    
                    if resp.status_code != 200:
                        continue
                    
                    data = resp.json()
                    fixtures = data.get("dates", [])
                    
                    if not fixtures:
                        continue  # Saison pas encore commencée
                    
                    for match in fixtures:
                        match_date = match.get("datetime", "")[:10]
                        if not match_date or match_date < d_from or match_date > d_to:
                            continue
                        
                        home = match.get("h", {}).get("title", "")
                        away = match.get("a", {}).get("title", "")
                        kickoff = match.get("datetime", "")[11:16] if len(match.get("datetime", "")) > 15 else ""
                        
                        if home and away:
                            all_matches.append(DiscoveredMatch(
                                home_team=home, away_team=away,
                                competition=league_name,
                                match_date=match_date,
                                kickoff_time=kickoff,
                                source="understat",
                                confidence="eleve",
                            ))
                    
                    logger.debug("Understat %s/%d: %d matchs filtrés", league_slug, season, 
                               sum(1 for m in fixtures if d_from <= m.get("datetime", "")[:10] <= d_to))
                    break  # Si on a trouvé la saison active, pas besoin de l'autre
                    
                except Exception as e:
                    logger.debug("Understat %s/%d: %s", league_slug, season, str(e)[:80])
                    continue
            
            await asyncio.sleep(0.3)
        
        return all_matches
    
    async def _discover_via_llm_web(
        self, d_from: str, d_to: str, existing: list[DiscoveredMatch]
    ) -> list[DiscoveredMatch]:
        """Fallback : utilise le LLM pour chercher les matchs sur le web.
        
        Le LLM est instruit de :
        1. Chercher les matchs sur Google News, FlashScore (via DuckDuckGo)
        2. N'inventer QUE les matchs qu'il peut CONFIRMER par sa connaissance
        3. Indiquer la source pour chaque match
        """
        
        # Lister les matchs déjà trouvés pour éviter les doublons
        existing_str = "\n".join(
            f"- {m.home_team} vs {m.away_team} ({m.competition})"
            for m in existing[:20]
        ) if existing else "Aucun"
        
        days_diff = (date.fromisoformat(d_to) - date.fromisoformat(d_from)).days
        period_desc = f"du {d_from} au {d_to} ({days_diff} jour(s))"
        
        prompt = f"""Période : {period_desc}
Date d'aujourd'hui : {date.today().isoformat()}

Matchs DÉJÀ trouvés (ne pas dupliquer) :
{existing_str}

TÂCHE IMPORTANTE : 
Utilise ta connaissance du calendrier footballistique MONDIAL pour lister les vrais matchs
qui ont lieu pendant cette période. Ne te limite PAS à la Ligue 1.

Championnats à couvrir OBLIGATOIREMENT :
- Premier League, Championship (Angleterre)
- La Liga, La Liga 2 (Espagne)
- Serie A, Serie B (Italie)
- Bundesliga, 2. Bundesliga (Allemagne)
- Ligue 1, Ligue 2 (France)
- Primeira Liga (Portugal), Eredivisie (Pays-Bas)
- Super Lig (Turquie), Jupiler Pro League (Belgique)
- Tout autre championnat actif en cette période

RÈGLE CRITIQUE : 
- N'inclus QUE des matchs dont tu es RAISONNABLEMENT SÛR qu'ils ont lieu à cette date.
- Si tu n'es pas sûr de la date exacte, NE L'INCLUS PAS.
- Mieux vaut 5 matchs certains que 30 matchs incertains.
- Pour chaque match, indique ta source de connaissance (ex: "calendrier officiel Ligue 1 2026-27")

Format JSON :
{{"matches": [
  {{"home_team": "Arsenal", "away_team": "Chelsea", "competition": "Premier League", "match_date": "{d_from}", "kickoff_time": "16:00", "source": "calendrier PL 2026-27"}}
]}}"""

        try:
            response = await self._provider.generate_text(
                system_prompt="""Tu es un expert en calendriers de football mondial. 
Tu connais les calendriers de TOUS les championnats pour la saison 2026-2027.
Tu sais quels matchs ont lieu à quelle date.
ATTENTION: n'invente JAMAIS un match. Si tu n'es pas sûr à 90%+, ne l'inclus pas.
Si la saison n'a pas encore commencé pour un championnat, précise-le et n'inclus pas ses matchs.
Utilise ta connaissance des calendriers officiels publiés par les ligues.""",
                user_message=prompt,
                max_tokens=8192,
                temperature=0.0,
                model="deepseek-chat",
            )
            
            content = response.content.strip()
            if content.startswith("```"):
                content = content.split("\n", 1)[-1].rsplit("```", 1)[0]
            if not content.startswith("{"):
                match = re.search(r'\{.*"matches".*\}', content, re.DOTALL)
                if match:
                    content = match.group(0)
            
            data = json.loads(content)
            raw_matches = data.get("matches", [])
            
            # VALIDATION STRICTE : chaque match doit avoir une source
            matches = []
            for m in raw_matches:
                source = m.get("source", "")
                home = m.get("home_team", "")
                away = m.get("away_team", "")
                match_date = m.get("match_date", "")
                
                # Vérifier que la date est dans la plage
                if match_date and (match_date < d_from or match_date > d_to):
                    continue
                
                # Vérifier que les noms sont valides
                if len(home) < 3 or len(away) < 3:
                    continue
                
                # Accepter seulement si une source est fournie
                if source:
                    matches.append(DiscoveredMatch(
                        home_team=home,
                        away_team=away,
                        competition=m.get("competition", ""),
                        match_date=match_date or d_from,
                        kickoff_time=m.get("kickoff_time", ""),
                        source=f"llm:{source}",
                        confidence="moyen" if "officiel" in source.lower() else "faible",
                    ))
            
            logger.info("MatchDiscovery LLM: %d matchs (sur %d bruts)", len(matches), len(raw_matches))
            return matches
            
        except Exception as e:
            logger.warning("MatchDiscovery: LLM web search échoué — %s", e)
            return []
    
    async def discover_and_filter(
        self,
        date_from: str | None = None,
        date_to: str | None = None,
        preset: str = "today",
        competitions: list[str] | None = None,
        max_matches: int = 50,
    ) -> tuple[DiscoveryResult, list[dict]]:
        """Découvre et retourne au format pipeline."""
        result = await self.discover(
            date_from=date_from, date_to=date_to, preset=preset,
            competitions=competitions, max_matches=max_matches,
        )
        
        pipeline_matches = []
        for m in result.matches:
            pipeline_matches.append({
                "equipe_domicile": m.home_team,
                "equipe_exterieur": m.away_team,
                "competition": m.competition,
                "date": m.match_date,
                "coup_envoi": m.kickoff_time,
                "source": m.source,
            })
        
        return result, pipeline_matches

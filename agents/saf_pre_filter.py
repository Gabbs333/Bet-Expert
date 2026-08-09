"""Agent de pré-filtrage SAF — Phase 1 (v2 — parallèle + combiné).

Optimisé : combine Red Flags + Context Score + VSI en UN SEUL appel LLM par match,
et exécute tous les matchs en parallèle (semaphore=5).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from saf.models import (
    ContextScore, RedFlag, RedFlagReport, VarianceScreeningIndex,
    CompetitionType, SAFMatchCandidate,
)

logger = logging.getLogger(__name__)

# Mapping des valeurs LLM courantes → CompetitionType valide
_COMPETITION_TYPE_ALIASES = {
    "championnat": CompetitionType.CHAMPIONSHIP,
    "ligue": CompetitionType.CHAMPIONSHIP,
    "league": CompetitionType.CHAMPIONSHIP,
    "coupe": CompetitionType.CUP,
    "coupe_nationale": CompetitionType.CUP,
    "cup": CompetitionType.CUP,
    "national_cup": CompetitionType.CUP,
    "coupe de la ligue": CompetitionType.CUP,
    "euro_aller": CompetitionType.EURO_QUALIF_1ST_LEG,
    "euro_retour": CompetitionType.EURO_QUALIF_2ND_LEG,
    "europe_aller": CompetitionType.EURO_QUALIF_1ST_LEG,
    "europe_retour": CompetitionType.EURO_QUALIF_2ND_LEG,
    "finale": CompetitionType.FINAL,
    "final": CompetitionType.FINAL,
    "amical": CompetitionType.FRIENDLY,
    "friendly": CompetitionType.FRIENDLY,
    "autre": CompetitionType.OTHER,
    "other": CompetitionType.OTHER,
    "automatique": CompetitionType.OTHER,
}


def _safe_competition_type(raw: str) -> CompetitionType:
    """Parse une chaîne brute en CompetitionType avec fallback robuste."""
    if not raw or not isinstance(raw, str):
        return CompetitionType.OTHER
    key = raw.strip().lower()
    # Chercher correspondance exacte dans les alias
    if key in _COMPETITION_TYPE_ALIASES:
        return _COMPETITION_TYPE_ALIASES[key]
    # Chercher par sous-chaîne (ex: "coupe de france" → CUP)
    for alias, comp_type in _COMPETITION_TYPE_ALIASES.items():
        if alias in key or key in alias:
            return comp_type
    # Essayer directement l'enum
    try:
        return CompetitionType(key)
    except ValueError:
        return CompetitionType.OTHER


# Prompt combiné : UN seul appel LLM pour les 3 scores
COMBINED_PRE_FILTER_PROMPT = """Tu es un analyste SAF (Sportsbet Analytics Framework).
Pour ce match, calcule les TROIS scores suivants en UNE SEULE réponse JSON.

## 1. RED FLAGS
Catégories : rotation (1-8), motivation (1-9), météo (1-7), composition (1-9), calendrier (1-7).
- Sévérité ≥ 9 → exclusion automatique
- 3+ flags ≥ 7 → exclusion automatique

## 2. CONTEXT SCORE (/100)
- Nature compétition : championnat=25, coupe=12, finale=8, amical=3
- Enjeu : titre/maintien=20, Europe=16, sans enjeu=4
- Motivation : les deux veulent gagner=20, une seule=12, aucune=4
- Calendrier : repos 5j+=15, 2e match/4j=7, 3e/7j=3
- Rotation : aucune=10, légère=6, probable=2
- Conditions : normales=10, défavorables=5, dégradées=4

## 3. VSI — Variance Screening Index (/100, BAS = meilleur)
- Score variance : faible=5, moyen=15, élevé=25
- Market volatility : stable=5, léger=12, fort=20
- Lineup uncertainty : connue=5, 1-2 incertains=10, 3+=18
- Scenario dispersion : 1-2=3, 3-4=8, 5+=13
- External factors : aucun=2, météo incertaine=5, extrême=8

## FORMAT JSON STRICT (pas de markdown) :
{
  "red_flags": {"flags": [], "total_severity": 0, "automatic_exclusion": false},
  "context": {"competition_type_score": 25, "stakes_score": 16, "motivation_score": 20, "calendar_score": 12, "rotation_score": 8, "special_conditions_score": 10, "total_raw": 91, "competition_type": "championnat", "weather_impact": ""},
  "vsi": {"score_variance": 10, "market_volatility": 8, "lineup_uncertainty": 6, "scenario_dispersion": 5, "external_factors": 3, "total": 32, "is_low_variance": false, "is_high_variance": false}
}"""


class SAFPreFilterAgent:
    """Agent de pré-filtrage SAF optimisé (1 appel LLM par match, parallèle)."""
    
    def __init__(self, llm_provider):
        self._provider = llm_provider
    
    async def pre_filter(self, matches: list[dict], existing_data: dict | None = None) -> list[SAFMatchCandidate]:
        """Applique les 3 filtres SAF en parallèle (max 10 matchs)."""
        matches = matches[:50]  # LIMITE : max 50 matchs en pré-filtre
        
        semaphore = asyncio.Semaphore(5)  # 5 appels LLM en parallèle
        
        async def filter_one(match: dict) -> SAFMatchCandidate | None:
            async with semaphore:
                return await self._filter_single(match)
        
        tasks = [filter_one(m) for m in matches]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        candidates = []
        for r in results:
            if isinstance(r, SAFMatchCandidate) and r.passed_pre_filter:
                candidates.append(r)
            elif isinstance(r, Exception):
                logger.warning("SAF Pre-Filter: erreur — %s", r)
        
        logger.info("SAF Pre-Filter: %d/%d matchs retenus", len(candidates), len(matches))
        return candidates
    
    async def _filter_single(self, match: dict) -> SAFMatchCandidate | None:
        """Filtre un match en un seul appel LLM."""
        dom = match.get("equipe_domicile", "")
        ext = match.get("equipe_exterieur", "")
        comp = match.get("competition", "")
        
        if not dom or not ext:
            return None
        
        match_name = f"{dom} vs {ext}"
        
        try:
            response = await asyncio.wait_for(
                self._provider.generate_text(
                    system_prompt=COMBINED_PRE_FILTER_PROMPT,
                    user_message=f"Match : {dom} vs {ext}\nCompétition : {comp}",
                    max_tokens=1024,
                    temperature=0.0,
                    model="deepseek-chat",
                ),
                timeout=20.0,
            )
            
            content = response.content.strip()
            if content.startswith("```"):
                content = content.split("\n", 1)[-1].rsplit("```", 1)[0]
            if not content.startswith("{"):
                match = re.search(r'\{.*\}', content, re.DOTALL)
                if match:
                    content = match.group(0)
            
            data = json.loads(content)
            
            # Red Flags
            rf_data = data.get("red_flags", {})
            flags = [RedFlag(
                category=f.get("category", ""),
                severity=f.get("severity", 1),
                description=f.get("description", ""),
            ) for f in rf_data.get("flags", [])]
            
            red_flags = RedFlagReport(
                flags=flags,
                total_severity=rf_data.get("total_severity", sum(f.severity for f in flags)),
                automatic_exclusion=rf_data.get("automatic_exclusion", False),
            )
            
            if red_flags.automatic_exclusion:
                logger.info("  EXCLU (Red Flag): %s", match_name)
                return None
            
            # Context Score
            ctx = data.get("context", {})
            raw_total = ctx.get("total_raw", 50)
            if raw_total < 40:
                logger.info("  EXCLU (Context=%.0f): %s", raw_total, match_name)
                return None
            
            context = ContextScore(
                competition_type_score=ctx.get("competition_type_score", 0),
                stakes_score=ctx.get("stakes_score", 0),
                motivation_score=ctx.get("motivation_score", 0),
                calendar_score=ctx.get("calendar_score", 0),
                rotation_score=ctx.get("rotation_score", 0),
                special_conditions_score=ctx.get("special_conditions_score", 0),
                total=raw_total * 0.2,
                raw_total=raw_total,
                competition_type=_safe_competition_type(ctx.get("competition_type", "autre")),
                competition_name=comp,
                weather_impact=ctx.get("weather_impact", ""),
            )
            
            # VSI
            vsi_data = data.get("vsi", {})
            vsi_total = vsi_data.get("total", 50)
            vsi = VarianceScreeningIndex(
                score_variance=vsi_data.get("score_variance", 0),
                market_volatility=vsi_data.get("market_volatility", 0),
                lineup_uncertainty=vsi_data.get("lineup_uncertainty", 0),
                scenario_dispersion=vsi_data.get("scenario_dispersion", 0),
                external_factors=vsi_data.get("external_factors", 0),
                total=vsi_total,
                is_low_variance=vsi_data.get("is_low_variance", vsi_total < 30),
                is_high_variance=vsi_data.get("is_high_variance", vsi_total > 70),
            )
            
            if vsi.is_high_variance:
                logger.info("  EXCLU (VSI=%.0f): %s", vsi_total, match_name)
                return None
            
            candidate = SAFMatchCandidate(
                home_team=dom, away_team=ext, competition=comp,
                match_date=match.get("date", ""),
            )
            candidate.red_flags = red_flags
            candidate.context_score = context
            candidate.vsi = vsi
            candidate.passed_pre_filter = True
            
            logger.info("  ✓ %s | Context=%.0f VSI=%.0f RF=%d",
                       match_name, raw_total, vsi_total, len(flags))
            return candidate
            
        except asyncio.TimeoutError:
            logger.warning("  Timeout: %s", match_name)
            return None
        except Exception as e:
            logger.warning("  Échec %s: %s", match_name, str(e)[:80])
            return None

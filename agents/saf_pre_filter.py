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


# Prompt combiné : UN seul appel LLM pour QS complet (SAF v2.0 §6, 8 dimensions)
COMBINED_PRE_FILTER_PROMPT = """Tu es un analyste QS (Qualification Score) du SAF v2.0.
Pour ce match, calcule TOUS les scores de présélection en UNE SEULE réponse JSON.

Le QS évalue si ce match MÉRITE une analyse SAF approfondie (pas s'il est bon à parier).

## DIMENSIONS DU QS (SAF v2.0 §6)

### A. QUALITÉ DU RAPPORT DE FORCES (/20)
- Différence de niveau entre les équipes (classement, qualité intrinsèque)
- Profondeur d'effectif
- Capacité offensive (buts marqués, occasions créées)
- Solidité défensive (buts encaissés, clean sheets)

### B. FORME RÉCENTE (/15)
- Résultats récents (V/N/D) — pas juste la série brute, mais la DYNAMIQUE
- Buts marqués et encaissés sur les 5-8 derniers matchs
- Qualité des adversaires récents (une série de victoires contre des faibles ≠ domination)
- Distinction domicile vs extérieur dans la forme

### C. DOMICILE / EXTÉRIEUR (/10)
- Performance à domicile de l'équipe A
- Performance à l'extérieur de l'équipe B
- Avantage du terrain, voyage, environnement
- Une erreur domicile/extérieur invalide potentiellement toute l'analyse

### D. CONTEXTE DE COMPÉTITION (/15)
- Championnat régulier > coupe > amical
- Phase de la saison (début/milieu/fin)
- Rotations potentielles, calendrier surchargé
- Format particulier (aller/retour, prolongation possible)

### E. MOTIVATION (/10)
- Enjeu classement, qualification, maintien, titre
- Derby, revanche
- Calendrier futur (match plus important à venir?)
- Nécessité de gagner ou possibilité de gérer

### F. MARCHÉ (/10)
- Le favori du marché est-il cohérent avec les stats?
- Écart des cotes entre 1X2
- Évolution récente des cotes
- Anomalie éventuelle (cote qui s'effondre ou explose)

### G. PROFIL BUTS (/10)
- Buts marqués/encaissés moyens
- xG, xGA si disponibles
- BTTS fréquence
- Over/Under 2.5 fréquence
- Distribution des scores (beaucoup de 1-0 ou de 3-2?)

### H. VARIANCE (/10)
- Un match peut avoir un favori clair mais rester très volatil
- Facteurs de variance : coupe, rotations, équipes proches, derby, contexte inhabituel
- Plus les scénarios sont dispersés, plus la variance est élevée

### RED FLAGS
Catégories : rotation (1-8), motivation (1-9), météo (1-7), composition (1-9), calendrier (1-7), marché (1-7).
- Sévérité ≥ 9 → exclusion automatique
- 3+ flags ≥ 7 → exclusion automatique

## FORMAT JSON STRICT (pas de markdown) :
{
  "rapport_forces": {"score": 14, "detail": "écart de niveau modéré, domicile mieux classé"},
  "forme_recente": {"score": 10, "domicile": "V-V-N-D-V", "exterieur": "D-N-V-D-D", "detail": "domicile en forme, extérieur en crise"},
  "domicile_exterieur": {"score": 8, "detail": "fort avantage domicile, long déplacement pour extérieur"},
  "contexte_competition": {"score": 12, "type": "championnat", "detail": "milieu de saison, enjeu modéré"},
  "motivation": {"score": 7, "detail": "les deux équipes jouent le milieu de tableau"},
  "marche": {"score": 6, "favori": "domicile", "ecart_cotes": "moyen", "detail": "cotes cohérentes avec le rapport de forces"},
  "profil_buts": {"score": 7, "buts_moyens": 2.3, "btts_pct": 55, "over25_pct": 48, "detail": "match plutôt ouvert"},
  "variance": {"score": 5, "niveau": "faible", "detail": "championnat régulier, peu de facteurs de variance"},
  "red_flags": {"flags": [], "total_severity": 0, "automatic_exclusion": false},
  "qs_total": 69,
  "verdict": "À ANALYSER"
}

Seuils QS : ≥70 = PRIORITAIRE, 60-69 = À ANALYSER, 50-59 = SURVEILLANCE, <50 = NO GO"""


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
        """Filtre un match avec le QS complet (8 dimensions SAF v2.0)."""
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
                    max_tokens=1536,
                    temperature=0.0,
                    model="deepseek-chat",
                ),
                timeout=25.0,
            )
            
            content = response.content.strip()
            if content.startswith("```"):
                content = content.split("\n", 1)[-1].rsplit("```", 1)[0]
            if not content.startswith("{"):
                match_re = re.search(r'\{.*\}', content, re.DOTALL)
                if match_re:
                    content = match_re.group(0)
            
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
            
            # QS Total (8 dimensions)
            qs_total = data.get("qs_total", 50)
            verdict = data.get("verdict", "?")
            
            if qs_total < 50:
                logger.info("  EXCLU (QS=%.0f): %s", qs_total, match_name)
                return None
            
            # Construire le Context Score à partir du QS
            ctx_data = data.get("contexte_competition", {})
            comp_type_raw = ctx_data.get("type", "autre")
            context = ContextScore(
                competition_type_score=ctx_data.get("score", 12),
                stakes_score=data.get("motivation", {}).get("score", 10),
                motivation_score=data.get("motivation", {}).get("score", 10),
                calendar_score=8,
                rotation_score=8,
                special_conditions_score=8,
                total=ctx_data.get("score", 12) * 0.2,
                raw_total=qs_total,
                competition_type=_safe_competition_type(comp_type_raw),
                competition_name=comp,
                weather_impact="",
            )
            
            # VSI depuis la dimension variance du QS
            var_data = data.get("variance", {})
            vsi_total = var_data.get("score", 5) * 10  # /10 → /100
            vsi = VarianceScreeningIndex(
                score_variance=vsi_total * 0.3,
                market_volatility=vsi_total * 0.2,
                lineup_uncertainty=vsi_total * 0.15,
                scenario_dispersion=vsi_total * 0.2,
                external_factors=vsi_total * 0.15,
                total=vsi_total,
                is_low_variance=vsi_total < 30,
                is_high_variance=vsi_total > 70,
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
            # Stocker les scores QS détaillés pour usage ultérieur
            candidate._qs_detail = {
                "rapport_forces": data.get("rapport_forces", {}).get("score", 8),
                "forme_recente": data.get("forme_recente", {}).get("score", 8),
                "domicile_exterieur": data.get("domicile_exterieur", {}).get("score", 5),
                "contexte_competition": ctx_data.get("score", 10),
                "motivation": data.get("motivation", {}).get("score", 5),
                "marche": data.get("marche", {}).get("score", 5),
                "profil_buts": data.get("profil_buts", {}).get("score", 5),
                "variance": var_data.get("score", 5),
                "total": qs_total,
                "verdict": verdict,
            }
            
            logger.info("  ✓ %s | QS=%.0f (%s)", match_name, qs_total, verdict)
            return candidate
            
        except asyncio.TimeoutError:
            logger.warning("  Timeout: %s", match_name)
            return None
        except Exception as e:
            logger.warning("  Échec %s: %s", match_name, str(e)[:80])
            return None

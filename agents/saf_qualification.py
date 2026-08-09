"""Agent de qualification SAF — Phase 2.

Implémente le CSI (Clarity Selection Index) et le SAF Score® complet
pour qualifier les matchs AVANT l'analyse profonde.

Le CSI détermine si un match est suffisamment "clair" pour être analysé :
- CSI > 79 → Prudent Premium (qualité maximale)
- CSI 60-79 → Équilibré / Audacieux
- CSI < 60 → Exclu (trop d'incertitude)
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from saf.models import (
    ClaritySelectionIndex, SAFScore, SAFMatchCandidate,
    SAFDecision, SAFConfidenceIndex,
)

logger = logging.getLogger(__name__)


# =============================================================================
# Prompt CSI — Clarity Selection Index
# =============================================================================

CSI_PROMPT = """Tu es un analyste SAF (Sportsbet Analytics Framework).
Calcule le CSI (Clarity Selection Index) pour ce match — il mesure la CLARTÉ
du match pour l'analyse. Plus le score est élevé, plus le match est prévisible.

## COMPOSANTES DU CSI (/85)

### 1. Écart de niveau entre les équipes (/15)
Évalue la différence de niveau réel entre les deux équipes (pas juste le classement).
- Écart très net (top 3 vs bas de tableau) → 13-15
- Écart net (top 5 vs milieu) → 10-12
- Écart modéré → 7-9
- Écart faible (équipes proches) → 3-6
- Aucun écart (niveau égal) → 0-2

### 2. Consensus des modèles prédictifs (/10)
Les différents modèles (marché, Kalshi, xG, analysts) convergent-ils ?
- Consensus fort (tous les modèles alignés) → 9-10
- Consensus partiel (majorité alignée) → 6-8
- Désaccord modéré → 3-5
- Désaccord fort (modèles contradictoires) → 0-2

### 3. Nombre de scénarios crédibles (/10)
Combien de scénarios de match différents sont réellement probables ?
- 1-2 scénarios dominants → 9-10
- 3 scénarios plausibles → 6-8
- 4-5 scénarios → 3-5
- 6+ scénarios (match très ouvert) → 0-2

### 4. CoC — Coût d'Opportunité du Capital (/10)
Si on ne parie PAS sur ce match, rate-t-on une opportunité rare ?
- Opportunité exceptionnelle (déséquilibre temporaire du marché) → 9-10
- Bonne opportunité → 6-8
- Opportunité standard → 3-5
- Opportunité médiocre (mieux vaut attendre) → 0-2

### 5. Dominance statistique (/10)
Les stats avancées (xG, xGA, tirs, possession) montrent-elles une domination claire ?
- Domination nette sur tous les indicateurs → 9-10
- Domination sur la majorité des indicateurs → 6-8
- Indicateurs mitigés → 3-5
- Pas de domination claire → 0-2

### 6. Fiabilité du marché choisi (/10)
Le marché de pari envisagé est-il fiable et bien documenté ?
- Marché très fiable (Over 1.5, Double Chance) → 9-10
- Marché fiable (1X2 avec bonnes données) → 6-8
- Marché moyen (BTTS, handicap) → 3-5
- Marché peu fiable (score exact, buteur) → 0-2

### 7. Red Flag résiduel (/10, inversé)
Note inversée : 10 = aucun Red Flag, 0 = beaucoup de Red Flags.
- 0-1 Red Flag mineur → 9-10
- 2-3 Red Flags modérés → 6-8
- 4-5 Red Flags → 3-5
- 6+ Red Flags → 0-2

### 8. Motivation asymétrique (/5)
Une équipe a-t-elle BEAUCOUP plus à jouer que l'autre ?
- Asymétrie totale (maintien vs rien à jouer) → 5
- Asymétrie forte → 4
- Asymétrie modérée → 2-3
- Motivations équilibrées → 0-1

### 9. Variance historique (/5, inversé)
Les confrontations passées sont-elles stables ou chaotiques ?
- H2H très stable (même vainqueur régulier) → 4-5
- H2H plutôt stable → 3
- H2H variable → 1-2
- H2H très instable → 0

### 10. Value réelle (/5)
La value détectée est-elle confirmée par plusieurs sources indépendantes ?
- Value confirmée par 3+ sources → 4-5
- Value confirmée par 2 sources → 3
- Value basée sur 1 source → 1-2
- Value non confirmée → 0

### 11. Cohérence tactique (/5)
Le style de jeu des équipes est-il cohérent avec le marché choisi ?
- Cohérence parfaite (ex: deux équipes offensives → Over 2.5) → 5
- Bonne cohérence → 3-4
- Cohérence partielle → 1-2
- Incohérence (style contredit le marché) → 0

## SEUILS CRITIQUES
- CSI > 79 → match EXCELLENT (Prudent Premium)
- CSI 60-79 → match BON (Équilibré/Audacieux)
- CSI < 60 → INSUFFISANT (exclure)

## FORMAT JSON
{
  "csi": {
    "level_gap": 12,
    "model_consensus": 7,
    "credible_scenarios": 8,
    "coc_score": 6,
    "statistical_dominance": 7,
    "market_reliability": 8,
    "residual_red_flags": 7,
    "asymmetric_motivation": 3,
    "historical_variance": 4,
    "real_value": 3,
    "tactical_coherence": 4,
    "total": 69,
    "normalized": 81.2,
    "qualification": "bon"
  },
  "justification": "Explication en 2-3 phrases de pourquoi ce score"
}"""


# =============================================================================
# Agent de qualification SAF
# =============================================================================


class SAFQualificationAgent:
    """Agent qui calcule le CSI et le SAF Score® complet pour qualifier les matchs.
    
    Usage:
        agent = SAFQualificationAgent(llm_provider)
        qualified = await agent.qualify(candidates)
    """
    
    def __init__(self, llm_provider):
        self._provider = llm_provider
    
    # Seuils de qualification
    CSI_PREMIUM_THRESHOLD = 79.0   # Prudent Premium
    CSI_GOOD_THRESHOLD = 60.0      # Équilibré / Audacieux
    
    async def qualify(
        self,
        candidates: list[SAFMatchCandidate],
        risk_profile: str = "equilibre",
    ) -> list[SAFMatchCandidate]:
        """Qualifie les candidats avec le CSI en PARALLÈLE."""
        semaphore = asyncio.Semaphore(5)
        
        async def qualify_one(c: SAFMatchCandidate) -> SAFMatchCandidate | None:
            async with semaphore:
                return await self._qualify_single(c, risk_profile)
        
        tasks = [qualify_one(c) for c in candidates]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        qualified = []
        for r in results:
            if isinstance(r, SAFMatchCandidate):
                qualified.append(r)
        
        qualified.sort(key=lambda c: c.csi.total if c.csi else 0, reverse=True)
        logger.info("SAF Qualification: %d/%d qualifiés (profil=%s)", len(qualified), len(candidates), risk_profile)
        return qualified
    
    async def _qualify_single(self, candidate: SAFMatchCandidate, risk_profile: str) -> SAFMatchCandidate | None:
        match_name = f"{candidate.home_team} vs {candidate.away_team}"
        
        try:
            csi = await asyncio.wait_for(
                self._compute_csi(candidate),
                timeout=25.0
            )
            candidate.csi = csi
            
            # Déterminer le seuil selon le profil
            if risk_profile == "prudent":
                threshold = self.CSI_PREMIUM_THRESHOLD  # 79 — Premium
            elif risk_profile == "audacieux":
                threshold = 50.0  # Plus permissif
            else:
                threshold = self.CSI_GOOD_THRESHOLD  # 60 — Standard
            
            if csi.total >= threshold:
                candidate.passed_qualification = True
                logger.info("  ✓ %s | CSI=%.0f (%s)", match_name, csi.total, csi.qualification)
                return candidate
            elif risk_profile == "prudent" and csi.total >= self.CSI_GOOD_THRESHOLD:
                # Fallback prudent→equilibre
                logger.info("  ⚠ %s | CSI=%.0f → equilibre (Premium %.0f non atteint)",
                           match_name, csi.total, self.CSI_PREMIUM_THRESHOLD)
                candidate.passed_qualification = True
                candidate._fallback_profile = "equilibre"
                return candidate
            else:
                logger.info("  ✗ %s | CSI=%.0f < %.0f", match_name, csi.total, threshold)
                return None
        except asyncio.TimeoutError:
            logger.warning("  Timeout CSI: %s", match_name)
            return None
        except Exception as e:
            logger.warning("  CSI échec %s: %s", match_name, str(e)[:80])
            return None
    
    async def _compute_csi(self, candidate: SAFMatchCandidate) -> ClaritySelectionIndex:
        """Calcule le CSI pour un candidat via LLM."""
        dom = candidate.home_team
        ext = candidate.away_team
        comp = candidate.competition
        
        rf_count = len(candidate.red_flags.flags)
        rf_severity = candidate.red_flags.total_severity
        ctx_score = candidate.context_score.raw_total if candidate.context_score else 50
        vsi = candidate.vsi.total if candidate.vsi else 50
        
        context_info = f"""
Contexte SAF déjà calculé :
- Context Score : {ctx_score:.0f}/100
- VSI : {vsi:.0f}/100
- Red Flags : {rf_count} (sévérité totale: {rf_severity})
"""
        
        prompt = f"Match : {dom} vs {ext}\nCompétition : {comp}{context_info}\n\nCalcule le CSI selon la grille SAF."
        
        response = await self._provider.generate_text(
            system_prompt=CSI_PROMPT,
            user_message=prompt,
            max_tokens=2048,
            temperature=0.0,
            model="deepseek-chat",
        )
        
        content = response.content.strip()
        if content.startswith("```"):
            content = content.split("\n", 1)[-1].rsplit("```", 1)[0]
        if not content.startswith("{"):
            match = re.search(r'\{.*"csi".*\}', content, re.DOTALL)
            if match:
                content = match.group(0)
        
        data = json.loads(content)
        csi_data = data.get("csi", {})
        
        return ClaritySelectionIndex(
            level_gap=csi_data.get("level_gap", 0),
            model_consensus=csi_data.get("model_consensus", 0),
            credible_scenarios=csi_data.get("credible_scenarios", 0),
            coc_score=csi_data.get("coc_score", 0),
            statistical_dominance=csi_data.get("statistical_dominance", 0),
            market_reliability=csi_data.get("market_reliability", 0),
            residual_red_flags=csi_data.get("residual_red_flags", 0),
            asymmetric_motivation=csi_data.get("asymmetric_motivation", 0),
            historical_variance=csi_data.get("historical_variance", 0),
            real_value=csi_data.get("real_value", 0),
            tactical_coherence=csi_data.get("tactical_coherence", 0),
            total=csi_data.get("total", 0),
            normalized=csi_data.get("normalized", 0),
            qualification=csi_data.get("qualification", "acceptable"),
        )
    
    def get_premium_matches(self, candidates: list[SAFMatchCandidate]) -> list[SAFMatchCandidate]:
        """Retourne uniquement les matchs éligibles au Prudent Premium (CSI > 79)."""
        return [
            c for c in candidates
            if c.csi and c.csi.total >= self.CSI_PREMIUM_THRESHOLD
        ]
    
    def get_standard_matches(self, candidates: list[SAFMatchCandidate]) -> list[SAFMatchCandidate]:
        """Retourne les matchs éligibles pour Équilibré/Audacieux (CSI 60-79)."""
        return [
            c for c in candidates
            if c.csi and self.CSI_GOOD_THRESHOLD <= c.csi.total < self.CSI_PREMIUM_THRESHOLD
        ]

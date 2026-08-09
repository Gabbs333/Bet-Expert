"""Calculateur de scores SAF® — Algorithmes déterministes + LLM.

Implémente le calcul des 8 piliers du SAF Score® (Chapitres 12-15),
le SCI (Chapitre 16), et le Data Quality Score (Chapitre 23).

Combine :
- Calculs déterministes (quand les données sont disponibles)
- Estimation LLM (quand les données manquent)
- Règles d'interaction (Chapitre 17)
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from saf.models import (
    SAFScore, SAFConfidenceIndex, DataQualityScore,
    SAFDecision, ConfidenceLevel, ClaritySelectionIndex,
    ContextScore, VarianceScreeningIndex,
)
from saf.knowledge_graph import KnowledgeGraph, INTERACTION_RULES

logger = logging.getLogger(__name__)


@dataclass
class ScoreBreakdown:
    """Détail du calcul d'un score."""
    component: str
    raw_value: float
    max_value: float
    normalized: float  # 0-1
    confidence: float  # 0-1
    source: str  # "api", "llm", "calculated", "estimated"
    details: str = ""


class SAFScoreCalculator:
    """Calculateur principal des scores SAF.
    
    Usage:
        calc = SAFScoreCalculator(llm_provider)
        saf = await calc.compute_full(match_data, candidate)
    """
    
    def __init__(self, llm_provider):
        self._provider = llm_provider
    
    # Pondérations des 8 piliers (Chapitre 12)
    PILLAR_WEIGHTS = {
        "context": 20,
        "form": 15,
        "advanced_stats": 15,
        "squad": 10,
        "home_away": 10,
        "h2h": 5,
        "value_market": 15,
        "risk_factor": 10,
    }
    
    async def compute_full(
        self,
        match_data: dict,
        candidate: Any,  # SAFMatchCandidate
        analyst_1x2: dict | None = None,
        analyst_multi: list[dict] | None = None,
    ) -> tuple[SAFScore, SAFConfidenceIndex, DataQualityScore]:
        """Calcule tous les scores SAF pour un match.
        
        Args:
            match_data: Données d'enrichissement (analyst_input)
            candidate: Candidat SAF avec Context Score et VSI
            analyst_1x2: Résultat de l'analyse 1X2
            analyst_multi: Résultats de l'analyse multi-marchés
            
        Returns:
            (SAFScore, SAFConfidenceIndex, DataQualityScore)
        """
        breakdowns = []
        
        # 1. Context Score (depuis le pré-filtre)
        ctx_score = candidate.context_score.raw_total if candidate.context_score else 50
        breakdowns.append(ScoreBreakdown(
            "context", ctx_score, 100, ctx_score / 100, 0.9,
            "calculated", "Pré-filtre SAF"
        ))
        
        # 2. Forme récente
        form_score = self._compute_form_score(match_data)
        breakdowns.append(ScoreBreakdown(
            "form", form_score, 100, form_score / 100, 0.7,
            "calculated" if match_data.get("forme_recente") else "estimated",
            self._describe_form(match_data)
        ))
        
        # 3. Statistiques avancées
        stats_score = self._compute_advanced_stats(match_data)
        breakdowns.append(ScoreBreakdown(
            "advanced_stats", stats_score, 100, stats_score / 100, 0.6,
            "api" if match_data.get("stats_domicile_exterieur") else "estimated",
            self._describe_stats(match_data)
        ))
        
        # 4. Effectif
        squad_score = self._compute_squad_score(match_data, candidate)
        breakdowns.append(ScoreBreakdown(
            "squad", squad_score, 100, squad_score / 100, 0.7,
            "calculated",
            f"Red Flags: {len(candidate.red_flags.flags) if candidate.red_flags else 0}"
        ))
        
        # 5. Domicile/Extérieur
        home_away_score = self._compute_home_away(match_data)
        breakdowns.append(ScoreBreakdown(
            "home_away", home_away_score, 100, home_away_score / 100, 0.8,
            "calculated" if match_data.get("forme_reciente") else "estimated",
            ""
        ))
        
        # 6. H2H
        h2h_score = self._compute_h2h(match_data)
        breakdowns.append(ScoreBreakdown(
            "h2h", h2h_score, 100, h2h_score / 100, 0.6,
            "api" if match_data.get("h2h") else "estimated",
            self._describe_h2h(match_data)
        ))
        
        # 7. Value & Marché
        value_score = self._compute_value_market(match_data, candidate, analyst_1x2, analyst_multi)
        breakdowns.append(ScoreBreakdown(
            "value_market", value_score, 100, value_score / 100, 0.7,
            "calculated",
            ""
        ))
        
        # 8. Facteur de risque
        risk_score = self._compute_risk_factor(candidate)
        breakdowns.append(ScoreBreakdown(
            "risk_factor", risk_score, 100, risk_score / 100, 0.9,
            "calculated",
            f"VSI: {candidate.vsi.total if candidate.vsi else 50:.0f}"
        ))
        
        # === Calcul du SAF Score pondéré ===
        total = 0.0
        for bd in breakdowns:
            weight = self.PILLAR_WEIGHTS.get(bd.component, 10) / 100
            total += bd.normalized * 100 * weight
        
        # Appliquer les règles d'interaction (Chapitre 17)
        kg = KnowledgeGraph()
        interaction_data = {
            "red_flags": len(candidate.red_flags.flags) if candidate.red_flags else 0,
            "competition_type": candidate.context_score.competition_type.value if candidate.context_score else "autre",
        }
        applied_rules = kg.apply_interaction_rules(interaction_data)
        
        # Bonus/Malus d'interaction
        interaction_bonus = 0.0
        interaction_malus = 0.0
        for rule in applied_rules:
            impact = (1.0 - rule["multiplier"]) * 5  # Max 5 points par règle
            interaction_malus += impact
        
        # Pénalité données insuffisantes
        data_penalty = 0.0
        low_confidence_breakdowns = [b for b in breakdowns if b.confidence < 0.5]
        if low_confidence_breakdowns:
            data_penalty = len(low_confidence_breakdowns) * 2
        
        adjusted_total = total - interaction_malus - data_penalty
        
        # Déterminer la décision
        if adjusted_total >= 80:
            decision = SAFDecision.STRONG_SELECT
        elif adjusted_total >= 65:
            decision = SAFDecision.SELECT
        elif adjusted_total >= 50:
            decision = SAFDecision.WATCH
        else:
            decision = SAFDecision.SKIP
        
        saf_score = SAFScore(
            context_score=ctx_score * 0.2,  # /20
            form_score=form_score * 0.15,    # /15
            advanced_stats_score=stats_score * 0.15,
            squad_score=squad_score * 0.10,
            home_away_score=home_away_score * 0.10,
            h2h_score=h2h_score * 0.05,
            value_market_score=value_score * 0.15,
            risk_factor_score=risk_score * 0.10,
            total=total,
            bonus_interaction=interaction_bonus,
            malus_red_flags=interaction_malus,
            malus_data_quality=data_penalty,
            adjusted_total=adjusted_total,
            decision=decision,
            justification=self._build_justification(breakdowns, applied_rules),
            missing_data=[b.component for b in breakdowns if b.source == "estimated"],
        )
        
        # === SCI (SAF Confidence Index) ===
        sci = self._compute_sci(breakdowns, applied_rules, candidate)
        
        # === Data Quality Score ===
        dq = self._compute_data_quality(match_data, candidate)
        
        return saf_score, sci, dq
    
    # ------------------------------------------------------------------
    # Calculs par pilier
    # ------------------------------------------------------------------
    
    def _compute_form_score(self, data: dict) -> float:
        """Calcule le score de forme récente (/100).
        Utilise les données d'enrichissement OU l'analyse IA en fallback."""
        forme = data.get("forme_recente") or {}
        if forme and isinstance(forme, dict):
            score = 50.0
            for side in ["domicile", "exterieur"]:
                side_data = forme.get(side, {})
                results = side_data.get("resume", [])
                wins = sum(1 for r in results if str(r).upper() == "V")
                score += wins * 5
                xg = side_data.get("xG_moyen_8_derniers", 0)
                if xg > 0:
                    score += min(xg * 10, 20)
                losses = sum(1 for r in results if str(r).upper() in ("D", "L"))
                score -= losses * 5
            return max(10.0, min(95.0, score))
        
        # Fallback: utiliser les probabilités 1X2 pour estimer la forme
        prob_1x2 = data.get("probabilites_1x2", {})
        if prob_1x2:
            dom = prob_1x2.get("domicile", 0.33)
            ext = prob_1x2.get("exterieur", 0.33)
            # Plus l'écart est grand, plus une équipe est en forme
            gap = abs(dom - ext)
            return 50.0 + gap * 60  # 0.0 gap → 50, 0.5 gap → 80
        
        return 40.0  # Données insuffisantes → score pénalisé
    
    def _compute_advanced_stats(self, data: dict) -> float:
        """Calcule le score de statistiques avancées (/100).
        Utilise les stats réelles OU les probas 1X2 en fallback."""
        stats = data.get("stats_domicile_exterieur") or {}
        if stats and isinstance(stats, dict):
            score = 50.0
            for side_key in ["domicile", "exterieur"]:
                side = stats.get(side_key, {}) if isinstance(stats, dict) else {}
                if side:
                    score += 15
                    if any(k in str(side).lower() for k in ["xg", "xga", "ppda", "deep", "sot"]):
                        score += 10
            return min(95.0, score)
        
        # Fallback: utiliser la confiance de l'analyste 1X2
        confiance = data.get("confiance_1x2", "")
        if confiance == "eleve":
            return 70.0  # L'analyste est confiant → stats implicites solides
        elif confiance == "moyen":
            return 55.0
        return 35.0  # Données insuffisantes → score pénalisé
    
    def _compute_squad_score(self, data: dict, candidate: Any) -> float:
        """Calcule le score d'effectif (/100)."""
        rf = candidate.red_flags if candidate.red_flags else None
        if not rf or not rf.flags:
            return 80.0
        
        # Chaque Red Flag réduit le score
        score = 90.0
        for flag in rf.flags:
            score -= flag.severity * 2
        
        return max(10.0, score)
    
    def _compute_home_away(self, data: dict) -> float:
        """Calcule le score domicile/extérieur (/100).
        Utilise l'avantage domicile implicite des probas 1X2."""
        prob_1x2 = data.get("probabilites_1x2", {})
        if prob_1x2:
            dom = prob_1x2.get("domicile", 0.33)
            ext = prob_1x2.get("exterieur", 0.33)
            # Bonus si l'équipe à domicile est nettement favorite
            return 50.0 + (dom - ext) * 80  # 0.0 → 50, 0.5 → 90
        return 35.0  # Pas d'info → pénalisé
    
    def _compute_h2h(self, data: dict) -> float:
        """Calcule le score H2H (/100)."""
        h2h = data.get("h2h") or []
        if h2h and len(h2h) > 0:
            return min(85.0, 50.0 + len(h2h) * 5)
        
        # Fallback: la confiance de l'analyste indique une bonne connaissance H2H implicite
        confiance = data.get("confiance_1x2", "")
        if confiance == "eleve":
            return 60.0
        return 30.0  # Pas d'H2H → pénalisé
    
    def _compute_value_market(
        self, data: dict, candidate: Any, analyst_1x2: dict | None, analyst_multi: list | None
    ) -> float:
        """Calcule le score Value & Marché (/100)."""
        score = 50.0
        
        # Bonus si des odds web sont disponibles
        web_ctx = data.get("recherche_web") or {}
        if web_ctx.get("odds_web"):
            score += 15
        
        # Bonus si l'analyse 1X2 a une confiance élevée
        if analyst_1x2 and analyst_1x2.get("confiance") == "eleve":
            score += 10
        
        # Bonus si analyse multi-marchés disponible
        if analyst_multi:
            score += min(len(analyst_multi) * 2, 15)
        
        return min(95.0, score)
    
    def _compute_risk_factor(self, candidate: Any) -> float:
        """Calcule le facteur de risque (/100, inversé)."""
        vsi = candidate.vsi.total if candidate.vsi else 50
        
        # VSI bas = risque bas = score élevé
        if vsi < 30:
            return 90.0
        elif vsi < 50:
            return 75.0
        elif vsi < 70:
            return 50.0
        else:
            return 20.0
    
    # ------------------------------------------------------------------
    # SCI (SAF Confidence Index)
    # ------------------------------------------------------------------
    
    def _compute_sci(
        self, breakdowns: list[ScoreBreakdown], rules: list[dict], candidate: Any
    ) -> SAFConfidenceIndex:
        """Calcule le SCI (0-100%)."""
        # Qualité des données
        data_quality = sum(b.confidence for b in breakdowns) / len(breakdowns) * 100
        
        # Stabilité des compos
        rf_count = len(candidate.red_flags.flags) if candidate.red_flags else 0
        lineup_stability = max(0, 100 - rf_count * 10)
        
        # Cohérence des indicateurs
        values = [b.normalized for b in breakdowns]
        if values:
            mean_val = sum(values) / len(values)
            variance = sum((v - mean_val) ** 2 for v in values) / len(values)
            coherence = max(0, 100 - variance * 200)  # Variance faible = cohérence élevée
        else:
            coherence = 50
        
        # Pénalité Red Flags
        rf_penalty = min(50, rf_count * 8)
        
        total = max(0, min(100,
            data_quality * 0.40 +
            lineup_stability * 0.25 +
            coherence * 0.25 -
            rf_penalty * 0.10
        ))
        
        if total >= 85:
            level = ConfidenceLevel.HIGH
        elif total >= 60:
            level = ConfidenceLevel.MEDIUM
        elif total >= 30:
            level = ConfidenceLevel.LOW
        else:
            level = ConfidenceLevel.UNKNOWN
        
        return SAFConfidenceIndex(
            data_quality_pct=data_quality,
            lineup_stability_pct=lineup_stability,
            indicator_coherence_pct=coherence,
            red_flag_penalty_pct=rf_penalty,
            total=total,
            level=level,
        )
    
    # ------------------------------------------------------------------
    # Data Quality Score (Chapitre 23)
    # ------------------------------------------------------------------
    
    def _compute_data_quality(self, data: dict, candidate: Any) -> DataQualityScore:
        """Évalue la qualité des données disponibles (/100)."""
        # Disponibilité des stats
        has_stats = bool(data.get("stats_domicile_exterieur") or data.get("forme_recente"))
        has_xg = bool(data.get("stats_domicile_exterieur"))
        stats_score = 30.0 if has_xg else (15.0 if has_stats else 5.0)
        
        # Certitude sur les compos
        rf = candidate.red_flags if candidate.red_flags else None
        lineup_certainty = 25.0
        if rf:
            rotation_flags = [f for f in rf.flags if "rotation" in f.category.lower()]
            lineup_certainty = max(5, 25 - len(rotation_flags) * 8)
        
        # Fraîcheur des cotes
        web_ctx = data.get("recherche_web") or {}
        odds_freshness = 15.0 if web_ctx.get("odds_web") else 5.0
        
        # Récence des actualités
        news_count = len(web_ctx.get("actualites") or [])
        news_recency = min(15.0, news_count * 1.5)
        
        # Diversité des sources
        sources = len(web_ctx.get("sources_visitees") or [])
        source_diversity = min(15.0, sources * 3)
        
        total = stats_score + lineup_certainty + odds_freshness + news_recency + source_diversity
        
        if total >= 80:
            level = "excellent"
        elif total >= 60:
            level = "bon"
        elif total >= 40:
            level = "acceptable"
        else:
            level = "insuffisant"
        
        return DataQualityScore(
            stats_availability=stats_score,
            lineup_certainty=lineup_certainty,
            odds_freshness=odds_freshness,
            news_recency=news_recency,
            source_diversity=source_diversity,
            total=total,
            level=level,
        )
    
    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    
    def _describe_form(self, data: dict) -> str:
        forme = data.get("forme_recente", {})
        if not forme:
            return "Aucune donnée de forme"
        dom = forme.get("domicile", {})
        ext = forme.get("exterieur", {})
        dom_results = "".join(dom.get("resume", [])[:5])
        ext_results = "".join(ext.get("resume", [])[:5])
        return f"Domicile: {dom_results or '?'} | Extérieur: {ext_results or '?'}"
    
    def _describe_stats(self, data: dict) -> str:
        stats = data.get("stats_domicile_exterieur", {})
        if not stats:
            return "Aucune statistique avancée"
        return "xG/xGA disponibles" if stats else "Stats basiques uniquement"
    
    def _describe_h2h(self, data: dict) -> str:
        h2h = data.get("h2h", [])
        return f"{len(h2h)} confrontations directes" if h2h else "Aucun H2H"
    
    def _build_justification(self, breakdowns: list[ScoreBreakdown], rules: list[dict]) -> str:
        """Construit une justification textuelle du SAF Score."""
        parts = []
        
        # Top 3 forces
        sorted_bd = sorted(breakdowns, key=lambda b: b.normalized, reverse=True)
        strengths = [b for b in sorted_bd[:3] if b.normalized > 0.5]
        if strengths:
            parts.append(f"Forces: {', '.join(f'{b.component} ({b.normalized:.0%})' for b in strengths)}")
        
        # Top faiblesses
        weaknesses = [b for b in sorted_bd[-3:] if b.normalized < 0.5]
        if weaknesses:
            parts.append(f"Faiblesses: {', '.join(f'{b.component} ({b.normalized:.0%})' for b in weaknesses)}")
        
        # Règles d'interaction activées
        if rules:
            parts.append(f"{len(rules)} règle(s) d'interaction activée(s)")
        
        return ". ".join(parts) if parts else "Analyse SAF standard"

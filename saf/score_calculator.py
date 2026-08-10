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
    
    # Pondérations CSI SAF v2.0 (Section 29) — 12 facteurs
    # Remplace les 8 piliers originaux par la grille CSI v2.0
    PILLAR_WEIGHTS = {
        "rapport_forces": 15,
        "forme": 10,
        "domicile_exterieur": 10,
        "contexte": 10,
        "marche_consensus": 10,
        "scenarios_faibles": 10,
        "marches_prudents": 10,
        "variance": 5,
        "motivation": 5,
        "qualite_donnees": 5,
        "coherence_tactique": 5,
        "red_flags": 5,
    }
    
    async def compute_full(
        self,
        match_data: dict,
        candidate: Any,
        analyst_1x2: dict | None = None,
        analyst_multi: list[dict] | None = None,
    ) -> tuple[SAFScore, SAFConfidenceIndex, DataQualityScore]:
        """Calcule le CSI SAF v2.0 (12 facteurs, Section 29).
        
        Le CSI est la SYNTHÈSE de l'analyse profonde, pas son substitut.
        """
        breakdowns = []
        qs = getattr(candidate, '_qs_detail', {})
        
        # 1. Rapport de forces (15) — depuis QS + analyste 1X2
        rf_score = self._compute_rapport_forces(match_data, candidate, analyst_1x2, qs)
        breakdowns.append(ScoreBreakdown("rapport_forces", rf_score, 100, rf_score/100, 0.8, "qs+analyst", ""))
        
        # 2. Forme récente (10)
        form_score = self._compute_form_score(match_data)
        breakdowns.append(ScoreBreakdown("forme", form_score, 100, form_score/100, 0.7, "qs+api", self._describe_form(match_data)))
        
        # 3. Domicile/Extérieur (10)
        he_score = self._compute_home_away(match_data)
        breakdowns.append(ScoreBreakdown("domicile_exterieur", he_score, 100, he_score/100, 0.8, "qs", ""))
        
        # 4. Contexte (10) — depuis Context Score
        ctx_score = candidate.context_score.raw_total if candidate.context_score else 50
        breakdowns.append(ScoreBreakdown("contexte", ctx_score, 100, ctx_score/100, 0.9, "prefilter", ""))
        
        # 5. Marché / Consensus (10)
        market_score = self._compute_market_consensus(match_data, analyst_1x2, qs)
        breakdowns.append(ScoreBreakdown("marche_consensus", market_score, 100, market_score/100, 0.7, "qs+web", ""))
        
        # 6. Scénarios faibles (10) — test 0-0, 1-0, 0-1, 1-1
        scenario_score = self._compute_weak_scenarios(match_data, analyst_1x2, analyst_multi)
        breakdowns.append(ScoreBreakdown("scenarios_faibles", scenario_score, 100, scenario_score/100, 0.6, "analyst", ""))
        
        # 7. Marchés prudents disponibles (10) — MRI + Double Chance/Under
        prudent_score = self._compute_prudent_markets(match_data, analyst_multi)
        breakdowns.append(ScoreBreakdown("marches_prudents", prudent_score, 100, prudent_score/100, 0.7, "analyst", ""))
        
        # 8. Variance (5) — depuis VSI
        vsi = candidate.vsi.total if candidate.vsi else 50
        var_score = max(0, 100 - vsi)  # VSI bas = bon score
        breakdowns.append(ScoreBreakdown("variance", var_score, 100, var_score/100, 0.9, "prefilter", f"VSI={vsi:.0f}"))
        
        # 9. Motivation (5) — depuis QS
        mot_score = qs.get("motivation", 5) * 10 if qs else 50
        breakdowns.append(ScoreBreakdown("motivation", mot_score, 100, mot_score/100, 0.7, "qs", ""))
        
        # 10. Qualité des données (5)
        dq_score = self._compute_data_quality_score(match_data, candidate)
        breakdowns.append(ScoreBreakdown("qualite_donnees", dq_score, 100, dq_score/100, 0.8, "calculated", ""))
        
        # 11. Cohérence tactique (5)
        tact_score = self._compute_tactical_coherence(match_data, analyst_1x2, analyst_multi)
        breakdowns.append(ScoreBreakdown("coherence_tactique", tact_score, 100, tact_score/100, 0.5, "estimated", ""))
        
        # 12. Red Flags (5) — pénalité
        rf_count = len(candidate.red_flags.flags) if candidate.red_flags else 0
        rf_score = max(0, 100 - rf_count * 15)
        breakdowns.append(ScoreBreakdown("red_flags", rf_score, 100, rf_score/100, 0.9, "prefilter", f"{rf_count} flags"))
        
        # === Calcul du CSI pondéré ===
        total = 0.0
        for bd in breakdowns:
            weight = self.PILLAR_WEIGHTS.get(bd.component, 10) / 100
            total += bd.normalized * 100 * weight
        
        # Bonus/Malus interactions
        interaction_malus = 0.0
        if rf_count >= 4:
            interaction_malus += 5
        if vsi > 60:
            interaction_malus += 3
        
        # Pénalité données insuffisantes — réduite si données web présentes
        low_conf = [b for b in breakdowns if b.confidence < 0.5]
        has_web_data = bool(match_data.get("recherche_web") or match_data.get("cotes_web"))
        data_penalty = len(low_conf) * (0.8 if has_web_data else 1.5)
        
        adjusted_total = max(5, total - interaction_malus - data_penalty)
        
        # Décision SAF v2.0 §30
        if adjusted_total >= 85:
            decision = SAFDecision.STRONG_SELECT
        elif adjusted_total >= 80:
            decision = SAFDecision.STRONG_SELECT
        elif adjusted_total >= 75:
            decision = SAFDecision.SELECT
        elif adjusted_total >= 70:
            decision = SAFDecision.WATCH
        else:
            decision = SAFDecision.SKIP
        
        saf_score = SAFScore(
            context_score=ctx_score * 0.10,
            form_score=form_score * 0.10,
            advanced_stats_score=rf_score * 0.15,
            squad_score=0,
            home_away_score=he_score * 0.10,
            h2h_score=0,
            value_market_score=market_score * 0.10,
            risk_factor_score=rf_score * 0.05,
            total=total,
            bonus_interaction=0,
            malus_red_flags=interaction_malus,
            malus_data_quality=data_penalty,
            adjusted_total=adjusted_total,
            decision=decision,
            justification=self._build_justification(breakdowns, []),
            missing_data=[b.component for b in breakdowns if b.source == "estimated"],
        )
        
        sci = self._compute_sci(breakdowns, [], candidate)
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
    # Nouvelles méthodes CSI v2.0 (12 facteurs)
    # ------------------------------------------------------------------

    def _compute_rapport_forces(self, data: dict, candidate: Any, analyst_1x2: dict | None, qs: dict) -> float:
        """Rapport de forces (/100) — SAF v2.0 §6A."""
        score = 50.0
        if qs:
            score += qs.get("rapport_forces", 8) * 3
        if analyst_1x2:
            dom = analyst_1x2.get("victoire_domicile", analyst_1x2.get("probabilites", {}).get("victoire_domicile", 0.33))
            ext = analyst_1x2.get("victoire_exterieur", analyst_1x2.get("probabilites", {}).get("victoire_exterieur", 0.33))
            score += abs(dom - ext) * 40
        return max(10.0, min(95.0, score))

    def _compute_market_consensus(self, data: dict, analyst_1x2: dict | None, qs: dict) -> float:
        """Marché / Consensus (/100) — SAF v2.0 §6F."""
        score = 40.0
        web_odds = data.get("cotes_web") or data.get("recherche_web", {}).get("odds_web", {})
        if web_odds and len(web_odds) >= 3:
            score += 20
        m_val = qs.get("marche", 5) if qs else 5
        if isinstance(m_val, dict):
            m_val = m_val.get("score", 5)
        score += m_val * 2
        return min(95.0, score)

    def _compute_weak_scenarios(self, data: dict, analyst_1x2: dict | None, analyst_multi: list | None) -> float:
        """Scénarios faibles (/100) — SAF v2.0 §10-11."""
        if not analyst_multi:
            return 40.0
        justifs = " ".join([a.get("justification", "") for a in analyst_multi[:10]])
        tested = sum(1 for s in ["0-0", "1-0", "0-1", "1-1"] if s in justifs)
        return min(95.0, 50.0 + tested * 10)

    def _compute_prudent_markets(self, data: dict, analyst_multi: list | None) -> float:
        """Marchés prudents disponibles (/100) — SAF v2.0 §17."""
        if not analyst_multi:
            return 30.0
        high_mri = ["double_chance", "under", "over_05", "over_15", "draw_no_bet",
                    "equipe_marque", "double_chance_et_buts", "gagne_sans_encaisser"]
        count = sum(1 for a in analyst_multi
                   if any(m in a.get("famille", "").lower() for m in high_mri))
        return min(95.0, 40.0 + count * 8)

    def _compute_data_quality_score(self, data: dict, candidate: Any) -> float:
        """Qualité des données (/100) — SAF v2.0 §25."""
        score = 30.0
        if data.get("recherche_web"): score += 25
        if data.get("cotes_web"): score += 15
        if data.get("forme_recente"): score += 15
        if data.get("h2h"): score += 10
        return min(95.0, score)

    def _compute_tactical_coherence(self, data: dict, analyst_1x2: dict | None, analyst_multi: list | None) -> float:
        """Cohérence tactique (/100) — SAF v2.0 §29."""
        score = 50.0
        if analyst_1x2 and analyst_multi:
            dom = analyst_1x2.get("victoire_domicile", analyst_1x2.get("probabilites", {}).get("victoire_domicile", 0.33))
            if dom > 0.5:
                over_probas = [a.get("probabilite", 0) for a in analyst_multi
                              if "over" in a.get("famille", "").lower() and "2.5" in str(a.get("cible", ""))]
                if over_probas and over_probas[0] > 0.4:
                    score += 20
            score += 10
        return min(90.0, score)
    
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
    # CSI — ClaritySelectionIndex (11 facteurs, /85)
    # ------------------------------------------------------------------

    def compute_clarity_index(
        self,
        match_data: dict,
        candidate: Any,
        analyst_1x2: dict | None = None,
        analyst_multi: list[dict] | None = None,
    ) -> ClaritySelectionIndex:
        """Calcule le CSI (ClaritySelectionIndex) — 11 facteurs distincts, /85.

        CES 11 FACTEURS SONT INDÉPENDANTS du SAF Score (§29).
        Ils mesurent la CLARTÉ du match pour la sélection, pas sa robustesse.
        """
        dom = (analyst_1x2 or {}).get("victoire_domicile") or (
            (analyst_1x2 or {}).get("probabilites", {}).get("victoire_domicile", 0.33)
        )
        ext = (analyst_1x2 or {}).get("victoire_exterieur") or (
            (analyst_1x2 or {}).get("probabilites", {}).get("victoire_exterieur", 0.33)
        )
        gap = abs(dom - ext)
        web = match_data.get("recherche_web") or {}
        web_odds = match_data.get("cotes_web") or web.get("odds_web") or {}
        qs = getattr(candidate, '_qs_detail', {}) or {}

        # 1. level_gap (/15) — écart de niveau entre les deux équipes
        level_gap = min(15.0, gap * 20.0)  # gap 0.75 → 15

        # 2. model_consensus (/10) — convergence entre analyste 1X2 et marché web
        consensus = 5.0
        if web_odds and len(web_odds) >= 3:
            try:
                w1 = float(web_odds.get("1", 3.0))
                w2 = float(web_odds.get("2", 3.0))
                web_dom = 1.0 / w1 if w1 > 0 else 0.33
                web_ext = 1.0 / w2 if w2 > 0 else 0.33
                web_gap = abs(web_dom - web_ext)
                if (dom > ext and web_dom > web_ext) or (ext > dom and web_ext > web_dom):
                    consensus += 3.0  # Accord sur le favori
                if abs(web_gap - gap) < 0.15:
                    consensus += 2.0  # Écart similaire
            except (ValueError, TypeError):
                pass
        model_consensus = min(10.0, consensus)

        # 3. credible_scenarios (/10) — moins de scénarios crédibles = plus de clarté
        scenarios_tested = ["0-0", "1-0", "0-1", "1-1"]
        credible_count = 0
        if analyst_multi:
            justifs = " ".join([a.get("justification", "") for a in analyst_multi[:15]])
            credible_count = sum(1 for s in scenarios_tested if s in justifs)
        credible_scenarios = max(2.0, 10.0 - credible_count * 2.0)

        # 4. coc_score (/10) — Coût d'Opportunité du Capital (LIÉ AU CONTEXTE)
        # Le COC mesure si le CONTEXTE du match justifie d'y allouer du capital.
        # Contexte favorable (championnat, enjeu clair, pas de rotation) → COC élevé.
        # Contexte défavorable (amical, coupe, rotation, fatigue) → COC bas.
        ctx = candidate.context_score
        coc_score = 5.0  # Base neutre
        if ctx:
            comp_type = ctx.competition_type.value if hasattr(ctx, 'competition_type') and ctx.competition_type else ""
            # Bonus/Malus selon le type de compétition
            if comp_type == "championnat":
                coc_score += 2.5  # Championnat = contexte stable, capital bien placé
            elif comp_type in ("coupe_nationale", "qualification"):
                coc_score += 0.0  # Coupe = surprises possibles, neutre
            elif comp_type == "finale":
                coc_score -= 1.0  # Finale = pression extrême
            elif comp_type == "amical":
                coc_score -= 3.0  # Amical = capital presque gaspillé
            # Bonus/Malus selon la rotation probable
            rotation = getattr(ctx, 'rotation_score', 0) or 0
            coc_score -= rotation * 0.3  # Rotation élevée → COC réduit
            # Bonus selon l'enjeu (stakes)
            stakes = getattr(ctx, 'stakes_score', 0) or 0
            coc_score += stakes * 0.2  # Enjeu élevé → COC augmenté
            # Bonus selon la motivation
            motivation = getattr(ctx, 'motivation_score', 0) or 0
            coc_score += motivation * 0.2
            # Malus selon la fatigue/calendrier
            calendar = getattr(ctx, 'calendar_score', 0) or 0
            coc_score += (calendar - 2) * 0.3  # Calendrier chargé → COC réduit
        coc_score = min(10.0, max(1.0, coc_score))

        # 5. statistical_dominance (/10) — domination statistique GLOBALE
        # xG, xGA, possession, tirs cadrés, PPDA — pas seulement l'écart xG
        xg_web = web.get("xg_web") or {}
        xg_dom = float(xg_web.get("domicile", 0) or 0)
        xg_ext = float(xg_web.get("exterieur", 0) or 0)
        xg_gap = abs(xg_dom - xg_ext) if (xg_dom or xg_ext) else gap * 0.5
        # Bonus pour données riches (possession, tirs, etc. via web)
        has_rich_stats = bool(
            web.get("goals_home_avg") or web.get("over_15_pct") or
            web.get("possession") or web.get("shots")
        )
        domination_base = 4.0 + xg_gap * 4.0  # xG gap
        domination_rich = 2.0 if has_rich_stats else 0.0  # Bonus données riches
        # Bonus si l'analyste confirme une domination claire
        if analyst_1x2:
            conf = (analyst_1x2 or {}).get("confiance", "")
            if conf == "eleve":
                domination_rich += 1.5
        statistical_dominance = min(10.0, domination_base + domination_rich)

        # 6. market_reliability (/10) — fiabilité du marché via MRI
        mri_vals = []
        if analyst_multi:
            for a in analyst_multi[:5]:
                famille = (a.get("famille") or "").lower()
                mri = self._get_mri_for_csi(famille)
                mri_vals.append(mri)
        market_reliability = (sum(mri_vals) / max(1, len(mri_vals))) / 10.0 if mri_vals else 5.0
        market_reliability = min(10.0, market_reliability)

        # 7. residual_red_flags (/10, inversé) — Red Flags résiduels
        rf_count = len(candidate.red_flags.flags) if candidate.red_flags else 0
        residual_red_flags = max(0.0, 10.0 - rf_count * 2.0)

        # 8. asymmetric_motivation (/5) — motivation asymétrique + facteurs psycho
        # L'asymétrie : une équipe a BEAUCOUP plus à jouer que l'autre
        # Facteurs psycho : derby, revanche, pression, peur relégation, public hostile
        mot_score = 1.5  # Base neutre
        mot_raw = qs.get("motivation", 5) if isinstance(qs, dict) else 5
        if isinstance(mot_raw, dict):
            mot_raw = mot_raw.get("score", 5)
        mot_score += float(mot_raw) * 0.2  # Jusqu'à +1.0 depuis QS

        # Bonus facteurs psychologiques depuis le contexte web
        contexte_web = (web.get("contexte_notes") or web.get("enjeu") or "").lower()
        psycho_keywords = [
            "derby", "rivalité", "revanche", "vengeance",
            "pression", "maintien", "relégation", "descente",
            "titre", "champion", "qualification", "élimination",
            "public", "foule", "supporters", "hostile",
            "dernier match", "adieu", "retraite",
        ]
        psycho_hits = sum(1 for kw in psycho_keywords if kw in contexte_web)
        mot_score += psycho_hits * 0.3  # Jusqu'à +3.0 si beaucoup de facteurs psycho

        # Bonus si le web research mentionne un enjeu fort
        if any(kw in contexte_web for kw in ["titre", "maintien", "relégation"]):
            mot_score += 0.5
        if any(kw in contexte_web for kw in ["derby", "rivalité"]):
            mot_score += 1.0  # Les derbys sont imprévisibles mais la motivation est maximale

        asymmetric_motivation = min(5.0, max(0.5, mot_score))

        # 9. historical_variance (/5, inversé) — variance historique via VSI
        vsi = candidate.vsi.total if candidate.vsi else 50
        historical_variance = max(0.0, 5.0 - vsi / 20.0)

        # 10. real_value (/5) — value réelle détectée
        # Value = (proba estimée × cote implicite) - 1
        # Une value positive signifie que le marché sous-estime la probabilité réelle
        best_val = -0.5
        if analyst_multi:
            for a in analyst_multi:
                proba = max(a.get("probabilite", 0.5), 0.05)
                cote = 1.0 / proba
                val = proba * cote - 1.0
                best_val = max(best_val, val)
        # value 0 → 2.5, value 0.5 → 5.0
        real_value = min(5.0, max(0.0, best_val * 5.0 + 2.5))

        # 11. tactical_coherence (/5) — cohérence du MATCHUP TACTIQUE
        # Le style de l'équipe A exploite-t-il les faiblesses de l'équipe B ?
        # Analyse : pressing haut vs relance faible, attaque rapide vs défense lente, etc.
        tac_score = 2.5  # Base neutre
        analyse_dom = (web.get("analyse_domicile_web") or "").lower()
        analyse_ext = (web.get("analyse_exterieur_web") or "").lower()
        dynamique = (web.get("dynamique_match") or "").lower()

        # Bonus si les analyses web fournissent des détails tactiques
        tactical_terms = [
            "pressing", "contre-attaque", "contre", "possession",
            "ailes", "couloirs", "axe", "défense", "attaque",
            "rapide", "lente", "physique", "technique",
            "coup de pied arrêté", "corner", "centre",
            "bloc bas", "bloc haut", "transition",
        ]
        tac_details = sum(1 for t in tactical_terms if t in analyse_dom or t in analyse_ext or t in dynamique)
        tac_score += tac_details * 0.4  # Jusqu'à +2.0

        # Bonus si l'analyste 1X2 mentionne des éléments tactiques dans sa justification
        justif_1x2 = ((analyst_1x2 or {}).get("justification") or "").lower()
        if any(t in justif_1x2 for t in ["style", "tactique", "pressing", "contre", "possession"]):
            tac_score += 0.5

        tactical_coherence = min(5.0, tac_score)

        # === Total /85 ===
        total = (
            level_gap + model_consensus + credible_scenarios + coc_score +
            statistical_dominance + market_reliability + residual_red_flags +
            asymmetric_motivation + historical_variance + real_value + tactical_coherence
        )
        normalized = round(total / 85.0 * 100.0, 1)

        if total >= 72:
            qual = "excellent"
        elif total >= 60:
            qual = "bon"
        elif total >= 45:
            qual = "acceptable"
        else:
            qual = "insuffisant"

        return ClaritySelectionIndex(
            level_gap=round(level_gap, 1),
            model_consensus=round(model_consensus, 1),
            credible_scenarios=round(credible_scenarios, 1),
            coc_score=round(coc_score, 1),
            statistical_dominance=round(statistical_dominance, 1),
            market_reliability=round(market_reliability, 1),
            residual_red_flags=round(residual_red_flags, 1),
            asymmetric_motivation=round(asymmetric_motivation, 1),
            historical_variance=round(historical_variance, 1),
            real_value=round(real_value, 1),
            tactical_coherence=round(tactical_coherence, 1),
            total=round(total, 1),
            normalized=normalized,
            qualification=qual,
        )

    def _get_mri_for_csi(self, famille: str) -> float:
        """Retourne le MRI (/100) pour une famille de marché."""
        mri_map = {
            "double_chance": 97, "under_45": 95, "over_05": 93,
            "over_15": 91, "handicap_asiatique": 91, "equipe_marque": 88,
            "1x2": 85, "total_buts": 82, "over_25": 82,
            "btts": 77, "over_35": 63, "handicap_3_choix": 55,
            "victoire_btts": 58, "score_exact": 21, "cartons": 45,
            "double_chance_et_buts": 88, "resultat_et_buts": 78,
            "resultat_et_btts": 72, "handicap_1up_2up": 68,
            "gagne_sans_encaisser": 74, "mi_temps_resultat": 65,
            "equipe_marque_buts": 85,
        }
        f = famille.lower().replace(" ", "_").replace("-", "_")
        for k, v in mri_map.items():
            if k in f:
                return float(v)
        return 50.0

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

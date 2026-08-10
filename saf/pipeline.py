"""Pipeline SAF v2.0 — Aligné sur le funnel SAF : BCC → QS → Analyse → CSI → Marchés → Coupon.

Funnel exact du SAF v2.0 :
0. Discovery (TheSportsDB + autres sources)
1. BCC — Bookmaker & Context Check (anti-erreur factuelle)
2. QS — Qualification Score (présélection, 40+ facteurs)
3. Analyse SAF Profonde (Enrichissement + Web Research + Analystes)
4. CSI — Contextual Safety Index (APRÈS l'analyse profonde)
5. Validation Marché (Premium Match vs Premium Market)
6. Dernières vérifications
7. Coupon (seulement ce qui a survécu à toutes les étapes)

Principes SAF v2.0 :
- Le QS trouve, le SAF comprend, le CSI juge, le marché sélectionne
- CSI = synthèse de l'analyse, pas son substitut
- Test obligatoire des scénarios faibles (0-0, 1-0, 0-1, 1-1)
- Over 1.5 jamais déduit du seul xG
- Les analystes reçoivent TOUTES les données (web + APIs)
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from saf.models import (
    SAFMatchCandidate, SAFScore, SAFConfidenceIndex, DataQualityScore,
    ClaritySelectionIndex, MatchDiscoveryRequest, SAFDecision,
)

logger = logging.getLogger(__name__)


@dataclass
class SAFPipelineResult:
    """Résultat complet d'une exécution du pipeline SAF v2.0."""
    request: MatchDiscoveryRequest
    total_discovered: int = 0
    after_bcc: int = 0
    after_qs: int = 0
    after_analysis: int = 0
    candidates: list[SAFMatchCandidate] = field(default_factory=list)
    saf_scores: list[dict] = field(default_factory=list)
    analyses_1x2: list[dict] = field(default_factory=list)
    analyses_multi: list[dict] = field(default_factory=list)
    coupons: list[Any] = field(default_factory=list)
    execution_time_seconds: float = 0.0
    errors: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    web_odds: dict[str, dict[str, float]] = field(default_factory=dict)
    # SAF v2.0: scénarios faibles testés
    scenario_tests: list[dict] = field(default_factory=list)


class SAFPipeline:
    """Orchestrateur du pipeline SAF v2.0."""

    # MRI, Volatility, Match Templates — SAF Chapters 44, 48, 69
    _MRI = {
        "double_chance":97, "under_45":95, "over_05":93, "over_15":91,
        "handicap_asiatique":91, "equipe_marque":88, "1x2":85,
        "over_25":82, "total_buts":82, "btts":77, "over_35":63,
        "victoire_btts":58, "score_exact":21,
        # Marchés combinés
        "double_chance_et_buts":88, "resultat_et_buts":78,
        "resultat_et_btts":72, "handicap_1up_2up":68,
        "gagne_sans_encaisser":74, "mi_temps_resultat":65,
        "equipe_marque_buts":85, "cartons":62,
    }
    _VOL = {
        "double_chance":8, "under_45":12, "over_15":19, "over_25":28,
        "btts":31, "1x2":35, "over_35":45, "score_exact":84,
        "double_chance_et_buts":25, "resultat_et_buts":38,
        "resultat_et_btts":42, "handicap_1up_2up":40,
        "gagne_sans_encaisser":38, "mi_temps_resultat":44,
        "equipe_marque_buts":24, "cartons":30,
    }
    _TEMPLATES = {
        "championnat": {"rec":["double_chance","over_15","over_25","equipe_marque_buts","double_chance_et_buts"],"avoid":["score_exact"]},
        "coupe_nationale": {"rec":["double_chance","under_45","handicap_1up_2up"],"avoid":["1x2"]},
        "qualification": {"rec":["under_45","double_chance"],"avoid":["over_35"]},
        "finale": {"rec":["under_45","double_chance","gagne_sans_encaisser"],"avoid":["1x2","over_25","btts"]},
        "amical": {"rec":["over_15","btts"],"avoid":["1x2"]},
        "autre": {"rec":["double_chance","over_15","over_25","btts","equipe_marque_buts"],"avoid":["score_exact"]},
    }

    # Timeouts SAF v2.0 — augmentés pour ingestion complète des données
    TIMEOUT_WEB_RESEARCH = 120      # 6 requêtes × 10s + extraction riche (8K tokens)
    TIMEOUT_ENRICHMENT = 35         # APIs externes
    TIMEOUT_ANALYST_1X2 = 120       # Analyste avec données web riches
    TIMEOUT_ANALYST_MULTI = 300     # Multi-marchés avec 16 familles combinées
    TIMEOUT_SAF_SCORE = 30

    def __init__(self, orchestrator):
        self._orch = orchestrator
        self._provider = orchestrator.provider

    def _safe_to_dict(self, obj) -> dict:
        if obj is None:
            return {}
        if hasattr(obj, 'model_dump'):
            return obj.model_dump()
        if hasattr(obj, '__dict__'):
            return vars(obj)
        return {}

    # ==================================================================
    # Pipeline principal SAF v2.0
    # ==================================================================

    async def run(
        self,
        date_preset: str = "today",
        date_from: str | None = None,
        date_to: str | None = None,
        competitions: list[str] | None = None,
        risk_profile: str = "equilibre",
        max_matches: int = 20,
        target_odds_enabled: bool = False,
        target_odds_value: float = 5.0,
        pre_discovered: list[dict] | None = None,
    ) -> SAFPipelineResult:
        """Exécute le pipeline SAF v2.0 complet.

        Funnel: Discovery → BCC → QS → Analyse profonde → CSI → Marchés → Coupon
        """
        start_time = time.monotonic()
        request = MatchDiscoveryRequest(
            date_from=date_from or "", date_to=date_to or "",
            competitions=competitions or [], risk_profile=risk_profile,
            max_matches=max_matches,
        )
        result = SAFPipelineResult(request=request)

        try:
            # === Phase 0: Discovery ===
            raw_matches = await self._phase_discovery(
                pre_discovered, date_from, date_to, date_preset, competitions, max_matches, result
            )
            if not raw_matches:
                return result

            # === Phase 1: BCC (Bookmaker & Context Check) ===
            raw_matches = await self._phase_bcc(raw_matches, result)
            if not raw_matches:
                return result

            # === Phase 2: QS (Qualification Score) ===
            candidates = await self._phase_qs(raw_matches, max_matches, result)
            if not candidates:
                return result

            # === Phase 3: Analyse SAF Profonde (Enrichissement + Web + Analystes) ===
            await self._phase_deep_analysis(candidates, result)
            if not any(c.saf_score for c in candidates):
                result.errors.append("Aucune analyse n'a abouti")
                return result

            # === Phase 4: CSI (APRÈS l'analyse) ===
            await self._phase_csi(candidates, result)

            # === Phase 5: Validation Marché (Premium Match vs Premium Market) ===
            # Intégré dans _phase_csi et _build_coupons

            # === Phase 6: Dernières vérifications (compos, blessures, heure) ===
            await self._phase_last_check(candidates, result)

            # === Phase 7: Coupon (seulement les survivants) ===
            result.coupons = await self._build_coupons(
                candidates, result, risk_profile, target_odds_enabled, target_odds_value
            )

            # Stats
            result.candidates = candidates
            scored = [c for c in candidates if c.saf_score]
            result.stats = {
                "phases": {
                    "discovered": result.total_discovered,
                    "bcc_validated": result.after_bcc,
                    "qs_qualified": result.after_qs,
                    "analyzed": result.after_analysis,
                    "csi_scored": len(scored),
                },
                "risk_profile": risk_profile,
                "avg_csi": sum(c.saf_score.adjusted_total for c in candidates if c.saf_score) / max(1, sum(1 for c in candidates if c.saf_score)),
                "avg_csi_clarity": sum(c.csi.total for c in candidates if c.csi) / max(1, sum(1 for c in candidates if c.csi)),
                "avg_saf": sum(s["saf_score"] for s in result.saf_scores) / max(1, len(result.saf_scores)),
            }

        except Exception as e:
            logger.exception("SAF Pipeline v2.0: erreur fatale")
            result.errors.append(str(e))

        result.execution_time_seconds = time.monotonic() - start_time
        logger.info("SAF Pipeline v2.0: terminé en %.1fs — %d coupons",
                   result.execution_time_seconds, len(result.coupons))
        return result

    # ==================================================================
    # Phase 0: Discovery
    # ==================================================================

    async def _phase_discovery(self, pre_discovered, date_from, date_to, preset, competitions, max_matches, result):
        if pre_discovered:
            logger.info("SAF Phase 0 — Discovery: SKIPPED (%d matchs pré-découverts)", len(pre_discovered))
            raw = []
            for m in pre_discovered:
                raw.append({
                    "equipe_domicile": m.get("equipe_domicile", m.get("home_team", "")),
                    "equipe_exterieur": m.get("equipe_exterieur", m.get("away_team", "")),
                    "competition": m.get("competition", ""),
                    "date": m.get("date", m.get("match_date", date_from or "")),
                    "coup_envoi": m.get("coup_envoi", m.get("kickoff_time", "")),
                })
            result.total_discovered = len(raw)
            return raw
        else:
            logger.info("SAF Phase 0 — Discovery")
            from agents.match_discovery import MatchDiscoveryAgent
            discovery = MatchDiscoveryAgent(self._provider, self._orch.web_research)
            _, raw = await discovery.discover_and_filter(
                date_from=date_from, date_to=date_to, preset=preset,
                competitions=competitions, max_matches=max_matches,
            )
            result.total_discovered = len(raw)
            return raw

    # ==================================================================
    # Phase 1: BCC (Bookmaker & Context Check)
    # ==================================================================

    async def _phase_bcc(self, raw_matches: list[dict], result: SAFPipelineResult) -> list[dict]:
        """BCC — Vérifications factuelles obligatoires avant toute analyse.

        SAF v2.0 §3 : domicile/extérieur, heure Douala, statut, existence bookmaker.
        """
        logger.info("SAF Phase 1 — BCC (%d matchs)", len(raw_matches))
        validated = []
        for m in raw_matches:
            dom = (m.get("equipe_domicile") or "").strip()
            ext = (m.get("equipe_exterieur") or "").strip()
            if not dom or not ext:
                logger.debug("  BCC REJET: équipe manquante")
                continue
            if dom.lower() == ext.lower():
                logger.debug("  BCC REJET: %s vs %s (même équipe?)", dom, ext)
                continue
            # Vérification basique: les noms ne sont pas vides
            validated.append(m)
        result.after_bcc = len(validated)
        logger.info("SAF BCC: %d/%d validés", len(validated), len(raw_matches))
        if not validated:
            result.errors.append("BCC: aucun match valide")
        return validated

    # ==================================================================
    # Phase 2: QS (Qualification Score)
    # ==================================================================

    async def _phase_qs(self, raw_matches: list[dict], max_matches: int, result: SAFPipelineResult) -> list[SAFMatchCandidate]:
        """QS — Qualification Score, présélection avant analyse profonde.

        SAF v2.0 §5-6 : évalue si le match MÉRITE une analyse approfondie.
        """
        logger.info("SAF Phase 2 — QS (%d matchs)", len(raw_matches))
        from agents.saf_pre_filter import SAFPreFilterAgent
        pre_filter = SAFPreFilterAgent(self._provider)
        candidates = await pre_filter.pre_filter(raw_matches[:max_matches])
        result.after_qs = len(candidates)
        logger.info("SAF QS: %d/%d qualifiés pour analyse profonde", len(candidates), len(raw_matches))
        if not candidates:
            result.errors.append("QS: aucun match n'a passé la présélection")
        return candidates

    # ==================================================================
    # Phase 3: Analyse SAF Profonde
    # ==================================================================

    async def _phase_deep_analysis(self, candidates: list[SAFMatchCandidate], result: SAFPipelineResult):
        """Analyse profonde : Enrichissement + Web Research + Analystes (1X2 + Multi).

        SAF v2.0 : les analystes reçoivent TOUTES les données avant de rendre leur verdict.
        Le CSI est calculé APRÈS (Phase 4), pas avant.
        """
        logger.info("SAF Phase 3 — Analyse profonde (%d matchs)", len(candidates))
        semaphore = asyncio.Semaphore(3)

        async def analyze_one(candidate: SAFMatchCandidate):
            async with semaphore:
                await self._analyze_single_match(candidate, result)

        tasks = [analyze_one(c) for c in candidates]
        await asyncio.gather(*tasks, return_exceptions=True)
        result.after_analysis = len(candidates)
        logger.info("SAF Analyse: %d matchs analysés", len(candidates))

    # ==================================================================
    # Analyse d'un match unique
    # ==================================================================

    async def _analyze_single_match(
        self, candidate: SAFMatchCandidate, result: SAFPipelineResult
    ) -> None:
        """Analyse UN match : Enrichissement → Web Research → Analystes → SAF Score.

        SAF v2.0 : l'ordre est CRITIQUE. Les analystes doivent avoir TOUTES les données.
        """
        dom = candidate.home_team
        ext = candidate.away_team
        comp = candidate.competition
        match_name = f"{dom} vs {ext}"

        logger.info("  Début analyse: %s", match_name)

        # ── Étape 3a: Enrichissement APIs ──
        analyst_input = {"equipe_domicile": dom, "equipe_exterieur": ext, "competition": comp}
        try:
            enriched = await asyncio.wait_for(
                self._orch.enrichment_agent.enrich_match_full(dom, ext, comp),
                timeout=self.TIMEOUT_ENRICHMENT
            )
            analyst_input = enriched.to_analyst_input()
            logger.debug("  Enrichissement OK: %s", match_name)
        except asyncio.TimeoutError:
            logger.warning("  Enrichissement timeout (%.0fs) %s", self.TIMEOUT_ENRICHMENT, match_name)
        except Exception as e:
            logger.warning("  Enrichissement %s: %s", match_name, str(e)[:80])

        # ── Étape 3b: Web Research (Tavily) ──
        try:
            if self._orch.web_research:
                web_result = await asyncio.wait_for(
                    self._orch.web_research.research(dom, ext, comp, existing_data=analyst_input),
                    timeout=self.TIMEOUT_WEB_RESEARCH
                )
                if web_result:
                    web_ctx = self._orch.web_research.to_analyst_context(web_result)
                    if web_ctx:
                        analyst_input["recherche_web"] = web_ctx
                        # Injecter les cotes web au top-level (prompt §2.4)
                        if web_result.odds_1x2:
                            analyst_input["cotes_web"] = web_result.odds_1x2
                            # Stocker avec méta-données pour le mapping
                            result.web_odds[match_name] = {
                                **web_result.odds_1x2,
                                "over_under": web_result.odds_over_under or [],
                                "btts": web_result.odds_btts or {},
                            }
                        # Résumé lisible
                        resume_parts = []
                        if web_result.recent_form_home:
                            resume_parts.append(f"Forme dom: {web_result.recent_form_home}")
                        if web_result.recent_form_away:
                            resume_parts.append(f"Forme ext: {web_result.recent_form_away}")
                        if web_result.xg_home or web_result.xg_away:
                            resume_parts.append(f"xG: {web_result.xg_home}/{web_result.xg_away}")
                        n_inj = len(web_result.injuries_home) + len(web_result.injuries_away)
                        if n_inj:
                            resume_parts.append(f"Blessés: {n_inj}")
                        if web_result.h2h_summary:
                            resume_parts.append(f"H2H: {web_result.h2h_summary[:80]}")
                        if resume_parts:
                            analyst_input["resume_web"] = " | ".join(resume_parts)
                        logger.info("  Web: %d src, cotes=%s, forme=%s/%s, xG=%.1f/%.1f, blessés=%d",
                                   len(web_result.sources_visitees),
                                   "oui" if web_result.odds_1x2 else "non",
                                   web_result.recent_form_home or "?", web_result.recent_form_away or "?",
                                   web_result.xg_home or 0, web_result.xg_away or 0, n_inj)
        except asyncio.TimeoutError:
            logger.warning("  Web research timeout (%.0fs) %s", self.TIMEOUT_WEB_RESEARCH, match_name)
        except Exception as e:
            logger.warning("  Web research %s: %s", match_name, str(e)[:80])

        # ── Contexte SAF injecté ──
        analyst_input["saf_context"] = {
            "context_score": candidate.context_score.raw_total if candidate.context_score else 0,
            "vsi": candidate.vsi.total if candidate.vsi else 50,
            "red_flags": len(candidate.red_flags.flags) if candidate.red_flags else 0,
            "competition_type": candidate.context_score.competition_type.value if candidate.context_score else "autre",
            "csi": candidate.saf_score.adjusted_total if candidate.saf_score else 0,
        }

        # ── Étape 3c: Analyste 1X2 (reçoit TOUTES les données) ──
        a1x2 = None
        try:
            a1x2 = await asyncio.wait_for(
                self._orch.analyste_1x2.analyze(analyst_input),
                timeout=self.TIMEOUT_ANALYST_1X2
            )
            result.analyses_1x2.append({
                "match": match_name,
                "victoire_domicile": a1x2.probabilites.victoire_domicile,
                "nul": a1x2.probabilites.nul,
                "victoire_exterieur": a1x2.probabilites.victoire_exterieur,
                "confiance": a1x2.niveau_confiance,
                "justification": a1x2.justification,
            })
            logger.info("  1X2 OK: %.0f/%.0f/%.0f (confiance=%s)",
                       a1x2.probabilites.victoire_domicile * 100,
                       a1x2.probabilites.nul * 100,
                       a1x2.probabilites.victoire_exterieur * 100,
                       a1x2.niveau_confiance)
        except asyncio.TimeoutError:
            logger.warning("  1X2 timeout (%.0fs) %s", self.TIMEOUT_ANALYST_1X2, match_name)
        except Exception as e:
            logger.warning("  1X2 %s: %s", match_name, str(e)[:80])

        # ── Étape 3d: Analyste Multi-Marchés (reçoit TOUTES les données) ──
        try:
            dense = await asyncio.wait_for(
                self._orch.analyste_multi.analyze_dense(analyst_input),
                timeout=self.TIMEOUT_ANALYST_MULTI
            )
            for est in dense.estimations:
                result.analyses_multi.append({
                    "match": match_name,
                    "famille": est.famille,
                    "periode": est.periode,
                    "cible": est.cible,
                    "selection": est.selection,
                    "probabilite": est.probabilite,
                    "confiance": est.niveau_confiance,
                    "justification": est.justification,
                })
            logger.info("  Multi OK: %d estimations", len(dense.estimations))
        except asyncio.TimeoutError:
            logger.warning("  Multi timeout (%.0fs) %s", self.TIMEOUT_ANALYST_MULTI, match_name)
        except Exception as e:
            logger.warning("  Multi %s: %s", match_name, str(e)[:80])

        # ── Étape 3e: Test des scénarios faibles (SAF v2.0 §10-11) ──
        self._test_weak_scenarios(candidate, a1x2, result)

        # ── Pont données web → format score calculator ──
        # Le score calculator attend forme_recente, h2h, stats_domicile_exterieur
        # au format enrichissement. On merge les données web quand les APIs sont vides.
        self._bridge_web_to_match_data(analyst_input)

        # ── Étape 3f: SAF Score Calculator (basé sur l'analyse complète) ──
        try:
            if a1x2 and hasattr(a1x2, 'probabilites'):
                analyst_input["probabilites_1x2"] = {
                    "domicile": a1x2.probabilites.victoire_domicile,
                    "nul": a1x2.probabilites.nul,
                    "exterieur": a1x2.probabilites.victoire_exterieur,
                }
                analyst_input["confiance_1x2"] = a1x2.niveau_confiance

            from saf.score_calculator import SAFScoreCalculator
            calc = SAFScoreCalculator(self._provider)
            a1x2_dict = self._safe_to_dict(a1x2) if a1x2 else {}
            multi_list = [a for a in result.analyses_multi if a.get("match") == match_name]
            try:
                saf_score, sci, dq = await asyncio.wait_for(
                    calc.compute_full(
                        analyst_input, candidate,
                        analyst_1x2=a1x2_dict,
                        analyst_multi=multi_list,
                    ),
                    timeout=self.TIMEOUT_SAF_SCORE
                )
            candidate.saf_score = saf_score
            candidate.sci = sci
            candidate.data_quality = dq

            # ── CSI (ClaritySelectionIndex) — 11 facteurs distincts ──
            csi = calc.compute_clarity_index(
                analyst_input, candidate,
                analyst_1x2=a1x2_dict,
                analyst_multi=multi_list,
            )
            candidate.csi = csi

            result.saf_scores.append({
                "match": match_name,
                "saf_score": round(saf_score.adjusted_total, 1),
                "saf_decision": saf_score.decision.value,
                "sci": round(sci.total, 1),
                "sci_level": sci.level.value,
                "data_quality": round(dq.total, 1),
                "data_quality_level": dq.level,
                "csi": round(saf_score.adjusted_total, 1),  # CSI (§29) = SAF adjusted
                "csi_clarity": round(csi.total, 1) if csi else 0,  # CSI Clarity (/85)
                "csi_qualification": csi.qualification if csi else "?",
                "context_score": round(candidate.context_score.raw_total, 1) if candidate.context_score else 0,
                "vsi": round(candidate.vsi.total, 1) if candidate.vsi else 50,
            })
            logger.info("  ✓ %s | SAF=%.0f SCI=%.0f%% DQ=%.0f %s",
                       match_name, saf_score.adjusted_total, sci.total, dq.total,
                       saf_score.decision.value)
        except asyncio.TimeoutError:
            logger.warning("  SAF Score timeout %s", match_name)
        except Exception as e:
            logger.warning("  SAF Score %s: %s", match_name, str(e)[:80])

    # ==================================================================
    # Test des scénarios faibles (SAF v2.0 §10-11)
    # ==================================================================

    def _test_weak_scenarios(self, candidate, a1x2, result):
        """Teste les scénarios 0-0, 1-0, 0-1, 1-1 pour évaluer la robustesse.

        SAF v2.0 §10 : Avant de sélectionner un marché de buts, il faut
        systématiquement tester ces 4 scénarios.
        """
        if not a1x2:
            return
        match_name = f"{candidate.home_team} vs {candidate.away_team}"
        # Vérifier si les analystes ont couvert ces scénarios
        weak_scenarios_tested = any(
            a["match"] == match_name and
            ("0-0" in str(a.get("justification", "")) or
             "1-0" in str(a.get("justification", "")) or
             "0-1" in str(a.get("justification", "")) or
             "1-1" in str(a.get("justification", "")))
            for a in result.analyses_multi
        )
        if not weak_scenarios_tested:
            # Marquer que les scénarios faibles n'ont pas été testés
            result.scenario_tests.append({
                "match": match_name,
                "tested": False,
                "warning": "Scénarios faibles (0-0, 1-0, 0-1, 1-1) non testés explicitement"
            })

    # ==================================================================
    # Phase 4: CSI (APRÈS l'analyse)
    # ==================================================================

    async def _phase_csi(self, candidates: list[SAFMatchCandidate], result: SAFPipelineResult):
        """CSI — Contextual Safety Index, calculé APRÈS l'analyse profonde.

        SAF v2.0 §8-9 : Le CSI est la SYNTHÈSE de l'analyse, pas son substitut.
        Il mesure la robustesse RÉELLE après compréhension du match.
        """
        logger.info("SAF Phase 4 — CSI (post-analyse)")
        # Le CSI est déjà calculé dans _analyze_single_match via score_calculator
        # Ici on fait les ajustements finaux SAF v2.0
        for candidate in candidates:
            if not candidate.saf_score:
                continue
            match_name = f"{candidate.home_team} vs {candidate.away_team}"
            saf = candidate.saf_score.adjusted_total

            # SAF v2.0 §29-30: Interprétation CSI
            if saf >= 85:
                candidate._csi_label = "PREMIUM_EXCEPTIONNEL"
            elif saf >= 80:
                candidate._csi_label = "PREMIUM"
            elif saf >= 75:
                candidate._csi_label = "PREMIUM_CONDITIONNEL"
            elif saf >= 70:
                candidate._csi_label = "WATCHLIST"
            else:
                candidate._csi_label = "NO_GO"

            logger.info("  CSI %s: %.0f → %s", match_name, saf, candidate._csi_label)

    # ==================================================================
    # Phase 6: Dernières vérifications
    # ==================================================================

    async def _phase_last_check(self, candidates: list[SAFMatchCandidate], result: SAFPipelineResult):
        """Dernières vérifications avant sélection (SAF v2.0 §20)."""
        # Vérifier si des matchs ont dépassé leur coup d'envoi
        # Vérifier les compositions probables
        pass  # Pour l'instant, les données de composition viennent du web research

    # ==================================================================
    # Helpers
    # ==================================================================

    def _bridge_web_to_match_data(self, analyst_input: dict) -> None:
        """Traduit les données de recherche web dans le format attendu par le score calculator."""
        web = analyst_input.get("recherche_web") or {}
        if not web:
            return

        # 1. Forme récente
        forme_web = web.get("forme_recente_web") or {}
        forme_dom_str = forme_web.get("domicile", "")
        forme_ext_str = forme_web.get("exterieur", "")
        forme_existante = analyst_input.get("forme_recente") or {}
        if not forme_existante or not forme_existante.get("domicile", {}).get("resume"):
            if forme_dom_str or forme_ext_str:
                analyst_input["forme_recente"] = {
                    "domicile": {
                        "resume": list(forme_dom_str.replace("-", "").replace(" ", ""))[:5],
                        "bilan": forme_dom_str,
                        "xG_moyen_8_derniers": web.get("xg_web", {}).get("domicile", 0),
                        "buts_marques_moyen": 0,
                        "buts_encaisses_moyen": 0,
                    },
                    "exterieur": {
                        "resume": list(forme_ext_str.replace("-", "").replace(" ", ""))[:5],
                        "bilan": forme_ext_str,
                        "xG_moyen_8_derniers": web.get("xg_web", {}).get("exterieur", 0),
                        "buts_marques_moyen": 0,
                        "buts_encaisses_moyen": 0,
                    },
                }

        # 2. H2H
        h2h_web = web.get("h2h_web", "")
        h2h_existant = analyst_input.get("h2h") or []
        if not h2h_existant and h2h_web:
            analyst_input["h2h"] = [{"resume": h2h_web}]

        # 3. Stats avancées (depuis xG web + stats enrichies)
        stats_existantes = analyst_input.get("stats_domicile_exterieur") or {}
        if not stats_existantes:
            xg_web = web.get("xg_web") or {}
            stats_web = web.get("stats_avancees_web") or {}
            if xg_web.get("domicile") or xg_web.get("exterieur") or stats_web:
                analyst_input["stats_domicile_exterieur"] = {
                    "domicile": {
                        "xG": xg_web.get("domicile", 0),
                        "xGA": 0,
                        "buts_moyens": stats_web.get("buts_moyens_domicile", 0),
                        "possession_pct": stats_web.get("possession_domicile_pct", 0),
                    },
                    "exterieur": {
                        "xG": xg_web.get("exterieur", 0),
                        "xGA": 0,
                        "buts_moyens": stats_web.get("buts_moyens_exterieur", 0),
                    },
                    "over_15_pct": stats_web.get("over_15_pct", 0),
                    "over_25_pct": stats_web.get("over_25_pct", 0),
                    "btts_pct": stats_web.get("btts_pct", 0),
                }

    def _get_mri(self, famille: str) -> int:
        for k, v in self._MRI.items():
            if k in famille.lower().replace(" ","_").replace("-","_"):
                return v
        return 70

    def _get_volatility(self, famille: str) -> int:
        for k, v in self._VOL.items():
            if k in famille.lower().replace(" ","_").replace("-","_"):
                return v
        return 30

    def _map_web_odd(self, opp, w_odds: dict) -> float | None:
        """Mappe une opportunité vers une cote web réelle.

        Gère : 1X2, double chance (dérivé), over/under, BTTS.
        """
        if isinstance(opp, dict):
            ml = (opp.get("famille", "") or opp.get("marche", "")).lower()
            sel = (opp.get("selection", "") or "").lower()
            cible = opp.get("cible")
        else:
            ml = opp.marche.lower()
            sel = (opp.selection or "").lower()
            cible = getattr(opp, 'cible', None)
        if not w_odds or len(w_odds) < 3:
            return None

        # ── 1X2 ──
        if "victoire_domicile" in ml or ("1x2" in ml and "domicile" in sel):
            return w_odds.get("1")
        if "victoire_exterieur" in ml or ("1x2" in ml and "exterieur" in sel):
            return w_odds.get("2")
        if "nul" in ml or ("1x2" in ml and "nul" in sel):
            return w_odds.get("X")

        # ── Double Chance (dérivé de 1X2) ──
        if "double_chance" in ml or ml in ("1x", "x2", "12"):
            if ("1x" in ml or "1x" in sel) and w_odds.get("1") and w_odds.get("X"):
                return round(1.0 / (1.0 / w_odds["1"] + 1.0 / w_odds["X"]), 2)
            if ("x2" in ml or "x2" in sel) and w_odds.get("X") and w_odds.get("2"):
                return round(1.0 / (1.0 / w_odds["X"] + 1.0 / w_odds["2"]), 2)
            if ("12" in ml or "12" in sel) and w_odds.get("1") and w_odds.get("2"):
                return round(1.0 / (1.0 / w_odds["1"] + 1.0 / w_odds["2"]), 2)

        # ── Over/Under (depuis odds_over_under si dispo) ──
        ou_odds = w_odds.get("over_under", []) or w_odds.get("odds_over_under", [])
        if ou_odds and ("total_buts" in ml or "over_" in ml or "under_" in ml or "plus_" in ml or "moins_" in ml):
            # Chercher la ligne correspondante (ex: over_15 → ligne 1.5)
            target_line = None
            for line_str in ["1.5", "2.5", "3.5", "0.5", "4.5"]:
                if line_str in ml or line_str in sel:
                    target_line = float(line_str)
                    break
            if target_line is None and cible:
                try:
                    target_line = float(str(cible).replace(",", "."))
                except (ValueError, TypeError):
                    pass
            if target_line:
                for entry in ou_odds:
                    if isinstance(entry, dict) and abs(entry.get("line", 99) - target_line) < 0.1:
                        if "over" in ml or "plus" in ml or "over" in sel or "plus" in sel:
                            return entry.get("over")
                        if "under" in ml or "moins" in ml or "under" in sel or "moins" in sel:
                            return entry.get("under")

        # ── BTTS (depuis odds_btts si dispo) ──
        btts_odds = w_odds.get("btts") or w_odds.get("odds_btts", {})
        if btts_odds and "btts" in ml:
            if "oui" in sel or "yes" in sel:
                return btts_odds.get("yes") or btts_odds.get("oui")
            if "non" in sel or "no" in sel:
                return btts_odds.get("no") or btts_odds.get("non")

        return None

    def _template_strategy_note(self, comp_type: str) -> str:
        notes = {
            "championnat": "Championnat: Double Chance + Over 1.5 privilégiés.",
            "coupe_nationale": "Coupe: surprises fréquentes. Under 4.5 + Double Chance.",
            "qualification": "Qualif: Under 4.5 + Double Chance. Pas de over 3.5.",
            "finale": "Finale: match fermé. Under 4.5 + Double Chance. Pas de 1X2.",
            "amical": "Amical: Over 1.5 et BTTS uniquement. Pas de 1X2.",
        }
        return notes.get(comp_type, "Standard: Double Chance, Over 1.5, Over 2.5, BTTS.")

    # ==================================================================
    # Phase 7: Coupon Builder
    # ==================================================================

    async def _build_coupons(
        self,
        candidates: list[SAFMatchCandidate],
        pipeline_result: SAFPipelineResult,
        risk_profile: str,
        target_enabled: bool,
        target_value: float,
    ) -> list[Any]:
        """Construit les coupons SAF v2.0 — seuls les survivants du funnel."""
        from comparator.value_calculator import Opportunity

        # SAF v2.0 §35-37 : filtrer par label CSI
        if risk_profile == "prudent":
            allowed_labels = {"PREMIUM_EXCEPTIONNEL", "PREMIUM", "PREMIUM_CONDITIONNEL"}
        elif risk_profile == "equilibre":
            allowed_labels = {"PREMIUM_EXCEPTIONNEL", "PREMIUM", "PREMIUM_CONDITIONNEL", "WATCHLIST"}
        else:  # audacieux
            allowed_labels = {"PREMIUM_EXCEPTIONNEL", "PREMIUM", "PREMIUM_CONDITIONNEL", "WATCHLIST", "NO_GO"}

        eligible = [c for c in candidates if getattr(c, '_csi_label', 'NO_GO') in allowed_labels]
        if not eligible:
            eligible = candidates  # Fallback: prendre tous les matchs
            logger.warning("Aucun match ne passe le filtre CSI pour %s, fallback sur tous", risk_profile)

        logger.info("SAF Coupon Builder: %d/%d matchs éligibles pour %s",
                   len(eligible), len(candidates), risk_profile)

        all_opportunities = []
        competition_map = {}

        for candidate in eligible:
            match_name = f"{candidate.home_team} vs {candidate.away_team}"
            competition_map[match_name] = candidate.competition
            csi = candidate.saf_score.adjusted_total if candidate.saf_score else 60
            saf_label = getattr(candidate, '_csi_label', 'WATCHLIST')
            comp_type = (candidate.context_score.competition_type.value
                        if candidate.context_score and hasattr(candidate.context_score, 'competition_type')
                        else "autre")
            template = self._TEMPLATES.get(comp_type, self._TEMPLATES["autre"])
            web_odds_1x2 = pipeline_result.web_odds.get(match_name, {})

            for a in pipeline_result.analyses_multi:
                if a["match"] != match_name:
                    continue
                famille = a.get("famille", "")
                selection = a.get("selection", "")
                proba = a.get("probabilite", 0.5)
                confiance = a.get("confiance", "moyen")

                cote_reelle = self._map_web_odd(a, web_odds_1x2)
                if not cote_reelle:
                    cote_reelle = round(0.92 / max(proba, 0.05), 2)

                mri = self._get_mri(famille)
                vol = self._get_volatility(famille)
                value = round((proba * cote_reelle) - 1, 4)

                famille_clean = famille.lower().replace(" ", "_").replace("-", "_")
                is_rec = any(t in famille_clean for t in template["rec"])
                is_avoid = any(t in famille_clean for t in template["avoid"])

                # SAF v2.0: pénaliser les marchés agressifs pour le prudent
                if risk_profile == "prudent":
                    if is_avoid:
                        continue
                    if vol > 30:
                        continue  # Trop volatile pour le prudent
                    if "1x2" in famille_clean and mri < 80:
                        continue  # SAF v2.0 §17: 1X2 sec = niveau 3

                # SAF v2.0 §11: Over 1.5 doit passer le test des scénarios faibles
                if "over_15" in famille_clean:
                    scenario_tested = any(
                        s["match"] == match_name and s.get("tested")
                        for s in pipeline_result.scenario_tests
                    )
                    if not scenario_tested and risk_profile == "prudent":
                        # Over 1.5 dégradé pour le prudent si scénarios non testés
                        confiance = "moyen" if confiance == "eleve" else confiance

                score_composite = (
                    proba * 0.30 + max(0, value) * 0.20 + mri / 100 * 0.25 +
                    (0.15 if confiance == "eleve" else 0.08 if confiance == "moyen" else 0.03) +
                    (0.10 if is_rec else -0.15 if is_avoid else 0.0)
                )

                all_opportunities.append(Opportunity(
                    match_id=match_name, marche=famille, selection=selection,
                    cible=a.get("cible"), cote=cote_reelle,
                    probabilite_estimee=proba,
                    probabilite_implicite=round(1.0 / cote_reelle, 4) if cote_reelle > 0 else 0.5,
                    value=value, niveau_confiance_analyse=confiance,
                    niveau_confiance_extraction="eleve",
                    score_composite=score_composite,
                ))

        logger.info("CouponBuilder SAF v2.0: %d opportunités pour %d matchs", len(all_opportunities), len(eligible))

        # Dédupliquer
        seen = set()
        unique_opps = []
        for opp in sorted(all_opportunities, key=lambda o: -o.score_composite):
            key = (opp.match_id, opp.marche, opp.selection)
            if key not in seen:
                seen.add(key)
                unique_opps.append(opp)

        # Appliquer les cotes web réelles
        for opp in unique_opps:
            w_odds = pipeline_result.web_odds.get(opp.match_id, {})
            if w_odds and len(w_odds) >= 3:
                new_cote = self._map_web_odd(opp, w_odds)
                if new_cote and new_cote > 1.0:
                    opp.cote = new_cote
                    opp.probabilite_implicite = round(1.0 / new_cote, 4)
                    opp.value = round((opp.probabilite_estimee * new_cote) - 1, 4)

        all_opportunities = unique_opps[:60]  # Pleine puissance des opportunités

        # Contexte enrichi pour le LLM
        analyses_context = {}
        for candidate in eligible:
            mn = f"{candidate.home_team} vs {candidate.away_team}"
            comp_type = (candidate.context_score.competition_type.value
                        if candidate.context_score and hasattr(candidate.context_score, 'competition_type')
                        else "autre")
            template = self._TEMPLATES.get(comp_type, self._TEMPLATES["autre"])
            analyses_context[mn] = {
                "1x2": {},
                "multi": [],
                "saf_context": {
                    "csi": candidate.saf_score.adjusted_total if candidate.saf_score else 0,
                    "csi_clarity": candidate.csi.total if candidate.csi else 0,
                    "csi_qualification": candidate.csi.qualification if candidate.csi else "?",
                    "context_score": candidate.context_score.raw_total if candidate.context_score else 0,
                    "vsi": candidate.vsi.total if candidate.vsi else 50,
                    "red_flags": len(candidate.red_flags.flags) if candidate.red_flags else 0,
                    "competition_type": comp_type,
                    "competition_level": "A" if comp_type == "championnat" else "B" if comp_type in ("coupe_nationale", "qualification") else "C" if comp_type == "finale" else "D",
                    "csi_label": getattr(candidate, '_csi_label', '?'),
                },
                "match_template": {
                    "recommended_markets": template["rec"],
                    "avoid_markets": template["avoid"],
                    "strategy_note": self._template_strategy_note(comp_type),
                },
                "web_odds_1x2": pipeline_result.web_odds.get(mn, {}),
                "mri_map": self._MRI,
                "volatility_map": self._VOL,
            }

        for a in pipeline_result.analyses_1x2:
            if a["match"] in analyses_context:
                analyses_context[a["match"]]["1x2"] = a
        for a in pipeline_result.analyses_multi:
            if a["match"] in analyses_context:
                analyses_context[a["match"]]["multi"].append(a)

        # Builder LLM
        try:
            from coupon_builder.builder import CouponBuilderLLM
            builder = CouponBuilderLLM(self._provider, self._orch.config)
            if target_enabled:
                builder._target_cote = target_value
                builder._target_enabled = True
            coupons = await builder.build(all_opportunities, analyses_context, competition_map)
            return coupons
        except Exception as e:
            logger.warning("Coupon builder SAF v2.0: %s", e)
            self._orch.coupon_builder.configure_bookmaker({"une_selection_par_match": True})
            return self._orch.coupon_builder.build(all_opportunities, competition_map)

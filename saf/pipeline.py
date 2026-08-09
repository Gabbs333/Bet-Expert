"""Pipeline SAF complet — Orchestration de bout en bout.

Phases :
0. Match Discovery (API-Football + LLM)
1. SAF Pre-Filter (Red Flags + Context Score + VSI)
2. SAF Qualification (CSI)
3. Enrichissement + Web Research
4. Analyse (1X2 + Multi-Marchés)
5. SAF Score Calculator (8 piliers + SCI + Data Quality)
6. Coupon Builder SAF (avec seuils CSI)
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
    """Résultat complet d'une exécution du pipeline SAF."""
    request: MatchDiscoveryRequest
    total_discovered: int = 0
    after_pre_filter: int = 0
    after_qualification: int = 0
    candidates: list[SAFMatchCandidate] = field(default_factory=list)
    saf_scores: list[dict] = field(default_factory=list)
    analyses_1x2: list[dict] = field(default_factory=list)
    analyses_multi: list[dict] = field(default_factory=list)
    coupons: list[Any] = field(default_factory=list)
    web_odds: dict[str, dict[str, float]] = field(default_factory=dict)  # match_name → odds_1x2
    execution_time_seconds: float = 0.0
    errors: list[str] = field(default_factory=list)
    stats: dict = field(default_factory=dict)


class SAFPipeline:
    """Orchestrateur du pipeline SAF complet.
    
    Usage:
        pipeline = SAFPipeline(orchestrator)
        result = await pipeline.run(
            date_preset="today",
            risk_profile="equilibre",
        )
    """
    
    def __init__(self, orchestrator):
        self._orch = orchestrator
        self._provider = orchestrator.provider
    
    @staticmethod
    def _safe_to_dict(obj: Any) -> dict | None:
        """Convertit un objet en dict de manière robuste (Pydantic v1/v2, dataclass, etc.)."""
        if obj is None:
            return None
        if isinstance(obj, dict):
            return obj
        if hasattr(obj, 'model_dump'):
            return obj.model_dump()
        if hasattr(obj, 'dict'):
            return obj.dict()
        if hasattr(obj, '__dict__'):
            return {k: v for k, v in obj.__dict__.items() if not k.startswith('_')}
        return str(obj)
    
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
        """Exécute le pipeline SAF complet.
        
        Args:
            date_preset: "today", "tomorrow", "week", "weekend"
            risk_profile: "prudent", "equilibre", "audacieux"
            max_matches: Nombre max de matchs à analyser
            pre_discovered: Matchs déjà découverts (ex: depuis /api/discover).
                            Si fourni, on saute la Phase 0 (Discovery).
                            Format: [{"equipe_domicile": ..., "equipe_exterieur": ..., "competition": ..., "date": ..., "coup_envoi": ...}]
        """
        start_time = time.monotonic()
        
        request = MatchDiscoveryRequest(
            date_from=date_from or "",
            date_to=date_to or "",
            competitions=competitions or [],
            risk_profile=risk_profile,
            max_matches=max_matches,
        )
        
        result = SAFPipelineResult(request=request)
        
        try:
            # === Phase 0: Match Discovery (sautée si pre_discovered) ===
            if pre_discovered:
                logger.info("SAF Pipeline: Phase 0 — SKIPPED (%d matchs pré-découverts)", len(pre_discovered))
                # Convertir au format attendu par la suite du pipeline
                raw_matches = []
                for m in pre_discovered:
                    raw_matches.append({
                        "equipe_domicile": m.get("equipe_domicile", m.get("home_team", "")),
                        "equipe_exterieur": m.get("equipe_exterieur", m.get("away_team", "")),
                        "competition": m.get("competition", ""),
                        "date": m.get("date", m.get("match_date", date_from or "")),
                        "coup_envoi": m.get("coup_envoi", m.get("kickoff_time", "")),
                    })
                result.total_discovered = len(raw_matches)
            else:
                logger.info("SAF Pipeline: Phase 0 — Discovery")
                from agents.match_discovery import MatchDiscoveryAgent
                
                discovery = MatchDiscoveryAgent(self._provider, self._orch.web_research)
                disc_result, raw_matches = await discovery.discover_and_filter(
                    date_from=date_from, date_to=date_to, preset=date_preset,
                    competitions=competitions, max_matches=max_matches,
                )
                result.total_discovered = len(raw_matches)
            
            if not raw_matches:
                result.errors.append("Aucun match découvert")
                return result
            
            # === Phase 1: SAF Pre-Filter ===
            logger.info("SAF Pipeline: Phase 1 — Pre-Filter (%d matchs)", len(raw_matches))
            from agents.saf_pre_filter import SAFPreFilterAgent
            
            pre_filter = SAFPreFilterAgent(self._provider)
            candidates = await pre_filter.pre_filter(raw_matches[:max_matches])
            result.after_pre_filter = len(candidates)
            
            if not candidates:
                result.errors.append("Aucun match n'a passé le pré-filtre SAF")
                return result
            
            # === Phase 2: SAF Qualification (CSI) ===
            logger.info("SAF Pipeline: Phase 2 — Qualification CSI (%d candidats)", len(candidates))
            from agents.saf_qualification import SAFQualificationAgent
            
            qualifier = SAFQualificationAgent(self._provider)
            qualified = await qualifier.qualify(candidates, risk_profile=risk_profile)
            result.after_qualification = len(qualified)
            
            if not qualified:
                result.errors.append(f"Aucun match qualifié pour le profil {risk_profile}")
                return result
            
            # === Phase 3-5: Enrichissement + Analyse + SAF Score (PARALLÉLISÉ) ===
            logger.info("SAF Pipeline: Phases 3-5 — Analyse parallèle (%d matchs)", len(qualified))
            
            # Limiter à 3 matchs en parallèle pour ne pas saturer l'API
            semaphore = asyncio.Semaphore(3)
            
            async def analyze_one(candidate: SAFMatchCandidate):
                async with semaphore:
                    return await self._analyze_single_match(candidate, result)
            
            tasks = [analyze_one(c) for c in qualified]
            await asyncio.gather(*tasks, return_exceptions=True)
            
            # === Phase 6: Coupon Builder ===
            logger.info("SAF Pipeline: Phase 6 — Coupon Builder")
            result.coupons = await self._build_coupons(
                qualified, result, risk_profile, target_odds_enabled, target_odds_value
            )
            
            result.candidates = qualified
            result.stats = {
                "phases": {
                    "discovered": result.total_discovered,
                    "pre_filtered": result.after_pre_filter,
                    "qualified": result.after_qualification,
                    "analyzed": len(qualified),
                },
                "risk_profile": risk_profile,
                "avg_csi": sum(c.csi.total for c in qualified if c.csi) / max(1, len(qualified)),
                "avg_saf": sum(s["saf_score"] for s in result.saf_scores) / max(1, len(result.saf_scores)),
            }
            
        except Exception as e:
            logger.exception("SAF Pipeline: erreur fatale")
            result.errors.append(str(e))
        
        result.execution_time_seconds = time.monotonic() - start_time
        logger.info("SAF Pipeline: terminé en %.1fs — %d coupons",
                   result.execution_time_seconds, len(result.coupons))
        
        return result
    
    async def _analyze_single_match(
        self, candidate: SAFMatchCandidate, result: SAFPipelineResult
    ) -> None:
        """Analyse un seul match (appelé en parallèle)."""
        dom = candidate.home_team
        ext = candidate.away_team
        comp = candidate.competition
        match_name = f"{dom} vs {ext}"
        
        logger.info("  Début: %s (CSI=%.0f)", match_name, 
                   candidate.csi.total if candidate.csi else 0)
        
        # Enrichissement (avec timeout)
        try:
            enriched = await asyncio.wait_for(
                self._orch.enrichment_agent.enrich_match_full(
                    equipe_domicile=dom, equipe_exterieur=ext, competition=comp,
                ),
                timeout=30.0
            )
            analyst_input = enriched.to_analyst_input()
        except asyncio.TimeoutError:
            logger.warning("  Enrichissement timeout %s", match_name)
            analyst_input = {"equipe_domicile": dom, "equipe_exterieur": ext, "competition": comp}
        except Exception as e:
            logger.warning("  Enrichissement %s: %s", match_name, e)
            analyst_input = {"equipe_domicile": dom, "equipe_exterieur": ext, "competition": comp}
        
        # Web Research Agent v3 — ReAct pattern (OpenAI-style)
        try:
            if self._orch.web_research:
                web_result = await asyncio.wait_for(
                    self._orch.web_research.research(
                        equipe_domicile=dom, equipe_exterieur=ext, competition=comp,
                        existing_data=analyst_input,
                    ),
                    timeout=60.0  # Extraction LLM + analyse (30-45s nécessaires)
                )
                if web_result:
                    web_ctx = self._orch.web_research.to_analyst_context(web_result)
                    if web_ctx:
                        # Données structurées (noms alignés avec le prompt analyste_principal.md §2.0c)
                        analyst_input["recherche_web"] = web_ctx
                        # Injecter aussi les données brutes au top-level pour l'analyste
                        # (le prompt §2.4 les attend pour la comparaison cotes/value)
                        if web_result.odds_1x2:
                            analyst_input["cotes_web"] = web_result.odds_1x2
                        # Résumé lisible injecté directement
                        resume_parts = []
                        if web_result.recent_form_home:
                            resume_parts.append(f"Forme dom: {web_result.recent_form_home}")
                        if web_result.recent_form_away:
                            resume_parts.append(f"Forme ext: {web_result.recent_form_away}")
                        if web_result.xg_home or web_result.xg_away:
                            resume_parts.append(f"xG: dom={web_result.xg_home} ext={web_result.xg_away}")
                        if web_result.injuries_home or web_result.injuries_away:
                            n_inj = len(web_result.injuries_home) + len(web_result.injuries_away)
                            resume_parts.append(f"Blessés: {n_inj} joueurs")
                        if web_result.h2h_summary:
                            resume_parts.append(f"H2H: {web_result.h2h_summary[:100]}")
                        if resume_parts:
                            analyst_input["resume_web"] = " | ".join(resume_parts)
                        # Log
                        n_sources = len(web_result.sources_visitees) if hasattr(web_result, 'sources_visitees') else 0
                        n_injuries = len(web_result.injuries_home) + len(web_result.injuries_away)
                        logger.info("  Web research v3: %d src, cotes=%s, forme=%s/%s, xG=%.1f/%.1f, blessés=%d",
                                   n_sources,
                                   "oui" if web_result.odds_1x2 else "non",
                                   web_result.recent_form_home or "?", web_result.recent_form_away or "?",
                                   web_result.xg_home or 0, web_result.xg_away or 0,
                                   n_injuries)
                        # Stocker les cotes web pour le coupon builder
                        if web_result.odds_1x2:
                            result.web_odds[match_name] = web_result.odds_1x2
        except asyncio.TimeoutError:
            logger.warning("  Web research timeout (60s) %s — données web non disponibles", match_name)
        except Exception as e:
            logger.warning("  Web research %s: %s", match_name, str(e)[:80])
        
        # Injecter le contexte SAF
        analyst_input["saf_context"] = {
            "context_score": candidate.context_score.raw_total if candidate.context_score else 0,
            "vsi": candidate.vsi.total if candidate.vsi else 50,
            "red_flags": len(candidate.red_flags.flags) if candidate.red_flags else 0,
            "competition_type": candidate.context_score.competition_type.value if candidate.context_score else "autre",
            "csi": candidate.csi.total if candidate.csi else 0,
            "csi_qualification": candidate.csi.qualification if candidate.csi else "?",
        }
        
        # Analyse 1X2
        a1x2 = None
        try:
            a1x2 = await asyncio.wait_for(
                self._orch.analyste_1x2.analyze(analyst_input),
                timeout=90.0
            )
            result.analyses_1x2.append({
                "match": match_name,
                "victoire_domicile": a1x2.probabilites.victoire_domicile,
                "nul": a1x2.probabilites.nul,
                "victoire_exterieur": a1x2.probabilites.victoire_exterieur,
                "confiance": a1x2.niveau_confiance,
                "justification": a1x2.justification,
            })
        except asyncio.TimeoutError:
            logger.warning("  1X2 timeout %s", match_name)
        except Exception as e:
            logger.warning("  1X2 %s: %s", match_name, e)
        
        # Analyse multi-marchés
        try:
            dense = await asyncio.wait_for(
                self._orch.analyste_multi.analyze_dense(analyst_input),
                timeout=120.0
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
        except asyncio.TimeoutError:
            logger.warning("  Multi timeout %s", match_name)
        except Exception as e:
            logger.warning("  Multi %s: %s", match_name, e)
        
        # SAF Score Calculator (rapide, pas de LLM)
        try:
            # Injecter les probas 1X2 dans l'input pour le scoring
            if a1x2 and hasattr(a1x2, 'probabilites'):
                analyst_input["probabilites_1x2"] = {
                    "domicile": a1x2.probabilites.victoire_domicile,
                    "nul": a1x2.probabilites.nul,
                    "exterieur": a1x2.probabilites.victoire_exterieur,
                }
                analyst_input["confiance_1x2"] = a1x2.niveau_confiance
            
            from saf.score_calculator import SAFScoreCalculator
            calc = SAFScoreCalculator(self._provider)
            saf_score, sci, dq = await asyncio.wait_for(
                calc.compute_full(
                    analyst_input, candidate,
                    analyst_1x2=self._safe_to_dict(a1x2),
                    analyst_multi=[
                        a for a in result.analyses_multi if a["match"] == match_name
                    ],
                ),
                timeout=15.0
            )
            
            candidate.saf_score = saf_score
            candidate.sci = sci
            candidate.data_quality = dq
            
            # Thread-safe append
            result.saf_scores.append({
                "match": match_name,
                "saf_score": round(saf_score.adjusted_total, 1),
                "saf_decision": saf_score.decision.value,
                "sci": round(sci.total, 1),
                "sci_level": sci.level.value,
                "data_quality": round(dq.total, 1),
                "data_quality_level": dq.level,
                "csi": round(candidate.csi.total, 1) if candidate.csi else 0,
                "context_score": round(candidate.context_score.raw_total, 1) if candidate.context_score else 0,
                "vsi": round(candidate.vsi.total, 1) if candidate.vsi else 50,
            })
            
            logger.info("  ✓ %s | SAF=%.0f SCI=%.0f%% DQ=%.0f %s",
                       match_name, saf_score.adjusted_total, sci.total, dq.total,
                       saf_score.decision.value)
        except asyncio.TimeoutError:
            logger.warning("  SAF Score timeout %s", match_name)
        except Exception as e:
            logger.warning("  SAF Score %s: %s", match_name, e)

    # MRI, Volatility, Match Templates — SAF Chapters 44, 48, 69
    _MRI = {"double_chance":97,"under_45":95,"over_15":91,"over_25":82,"over_05":93,"btts":77,"1x2":85,"total_buts":82,"over_35":63,"victoire_btts":58,"score_exact":21}
    _VOL = {"double_chance":8,"under_45":12,"over_15":19,"over_25":28,"btts":31,"1x2":35,"over_35":45,"score_exact":84}
    _TEMPLATES = {
        "championnat": {"rec":["double_chance","over_15","over_25"],"avoid":["score_exact"]},
        "coupe_nationale": {"rec":["double_chance","under_45"],"avoid":["1x2"]},
        "qualification": {"rec":["under_45","double_chance"],"avoid":["over_35"]},
        "finale": {"rec":["under_45","double_chance"],"avoid":["1x2","over_25","btts"]},
        "amical": {"rec":["over_15","btts"],"avoid":["1x2"]},
        "autre": {"rec":["double_chance","over_15","over_25","btts"],"avoid":["score_exact"]},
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

    async def _build_coupons(
        self,
        candidates: list[SAFMatchCandidate],
        pipeline_result: SAFPipelineResult,
        risk_profile: str,
        target_enabled: bool,
        target_value: float,
    ) -> list[Any]:
        """Construit les coupons enrichis SAF (MSE + CCE + Match Templates)."""
        from comparator.value_calculator import Opportunity
        
        all_opportunities = []
        competition_map = {}
        
        for candidate in candidates:
            match_name = f"{candidate.home_team} vs {candidate.away_team}"
            competition_map[match_name] = candidate.competition
            csi = candidate.csi.total if candidate.csi else 60
            
            # Match template selon le type de compétition
            comp_type = (candidate.context_score.competition_type.value 
                        if candidate.context_score and hasattr(candidate.context_score, 'competition_type') 
                        else "autre")
            template = self._TEMPLATES.get(comp_type, self._TEMPLATES["autre"])
            web_odds_1x2 = pipeline_result.web_odds.get(match_name, {})
            
            # SOURCE 1: Analyses multi-marchés (riches, variées)
            for a in pipeline_result.analyses_multi:
                if a["match"] != match_name:
                    continue
                famille = a.get("famille","")
                selection = a.get("selection","")
                proba = a.get("probabilite",0.5)
                confiance = a.get("confiance","moyen")
                
                # Cote réelle si dispo
                cote_reelle = self._map_web_odd(a, web_odds_1x2)
                if not cote_reelle:
                    cote_reelle = round(0.92 / max(proba, 0.05), 2)
                
                mri = self._get_mri(famille)
                vol = self._get_volatility(famille)
                value = round((proba * cote_reelle) - 1, 4)
                
                # Template fit
                famille_clean = famille.lower().replace(" ","_").replace("-","_")
                is_rec = any(t in famille_clean for t in template["rec"])
                is_avoid = any(t in famille_clean for t in template["avoid"])
                
                score_composite = (
                    proba * 0.30 + max(0, value) * 0.20 + mri/100 * 0.25 +
                    (0.15 if confiance=="eleve" else 0.08 if confiance=="moyen" else 0.03) +
                    (0.10 if is_rec else -0.15 if is_avoid else 0.0)
                )
                
                if is_avoid and risk_profile == "prudent":
                    continue
                
                all_opportunities.append(Opportunity(
                    match_id=match_name, marche=famille, selection=selection,
                    cible=a.get("cible"), cote=cote_reelle,
                    probabilite_estimee=proba,
                    probabilite_implicite=round(1.0/cote_reelle,4) if cote_reelle>0 else 0.5,
                    value=value, niveau_confiance_analyse=confiance,
                    niveau_confiance_extraction="eleve",
                    score_composite=score_composite,
                ))
        
        logger.info("CouponBuilder SAF: %d opportunités multi-marchés", len(all_opportunities))
        
        # Dédupliquer
        seen = set()
        unique_opps = []
        for opp in sorted(all_opportunities, key=lambda o: -o.score_composite):
            key = (opp.match_id, opp.marche, opp.selection)
            if key not in seen:
                seen.add(key)
                unique_opps.append(opp)
        all_opportunities = unique_opps[:60]
        
        # Appliquer les cotes web réelles où possible
        for opp in all_opportunities:
            w_odds = pipeline_result.web_odds.get(opp.match_id, {})
            if w_odds and len(w_odds) >= 3:
                new_cote = self._map_web_odd(opp, w_odds)
                if new_cote and new_cote > 1.0:
                    opp.cote = new_cote
                    opp.probabilite_implicite = round(1.0 / new_cote, 4)
                    opp.value = round((opp.probabilite_estimee * new_cote) - 1, 4)

        # Construire le contexte d'analyse enrichi SAF
        analyses_context = {}
        for candidate in candidates:
            mn = f"{candidate.home_team} vs {candidate.away_team}"
            comp_type = (candidate.context_score.competition_type.value 
                        if candidate.context_score and hasattr(candidate.context_score, 'competition_type') 
                        else "autre")
            template = self._TEMPLATES.get(comp_type, self._TEMPLATES["autre"])
            analyses_context[mn] = {
                "1x2": {},
                "multi": [],
                "saf_context": {
                    "csi": candidate.csi.total if candidate.csi else 0,
                    "context_score": candidate.context_score.raw_total if candidate.context_score else 0,
                    "vsi": candidate.vsi.total if candidate.vsi else 50,
                    "red_flags": len(candidate.red_flags.flags) if candidate.red_flags else 0,
                    "competition_type": comp_type,
                    "competition_level": "A" if comp_type=="championnat" else "B" if comp_type in ("coupe_nationale","qualification") else "C" if comp_type=="finale" else "D",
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
            logger.warning("Coupon builder SAF: %s", e)
            # Fallback déterministe
            self._orch.coupon_builder.configure_bookmaker({"une_selection_par_match": True})
            return self._orch.coupon_builder.build(all_opportunities, competition_map)

    def _map_web_odd(self, opp, w_odds: dict) -> float | None:
        """Mappe une opportunité (dict ou Opportunity) vers une cote web réelle."""
        # Supporte à la fois les objets Opportunity et les dicts
        if isinstance(opp, dict):
            ml = (opp.get("famille", "") or opp.get("marche", "")).lower()
            sel = (opp.get("selection", "") or "").lower()
        else:
            ml = opp.marche.lower()
            sel = (opp.selection or "").lower()
        if not w_odds or len(w_odds) < 3:
            return None
        # 1X2 simple
        if "victoire_domicile" in ml or ("1x2" in ml and "domicile" in sel):
            return w_odds.get("1")
        if "victoire_exterieur" in ml or ("1x2" in ml and "exterieur" in sel):
            return w_odds.get("2")
        if "nul" in ml or ("1x2" in ml and "nul" in sel):
            return w_odds.get("X")
        # Double chance
        if "double_chance" in ml or "1x" in ml or "x2" in ml or "12" in ml:
            if ("1x" in ml or "1x" in sel) and "1" in w_odds and "X" in w_odds:
                return round(1.0/(1.0/w_odds["1"]+1.0/w_odds["X"]),2)
            if ("x2" in ml or "x2" in sel) and "X" in w_odds and "2" in w_odds:
                return round(1.0/(1.0/w_odds["X"]+1.0/w_odds["2"]),2)
            if ("12" in ml or "12" in sel) and "1" in w_odds and "2" in w_odds:
                return round(1.0/(1.0/w_odds["1"]+1.0/w_odds["2"]),2)
        return None

    def _template_strategy_note(self, comp_type: str) -> str:
        """Note stratégique selon le type de compétition (SAF Ch.48)."""
        notes = {
            "championnat": "Championnat: marchés structurels fiables. Double Chance + Over 1.5 privilégiés. Éviter score exact.",
            "coupe_nationale": "Coupe: surprises fréquentes. Under 4.5 + Double Chance recommandés. Éviter 1X2.",
            "qualification": "Qualif européenne: match aller = prudence. Under 4.5 + Double Chance. Pas de over 3.5.",
            "finale": "Finale: haute pression, match souvent fermé. Under 4.5 + Double Chance. Pas de 1X2.",
            "amical": "Amical: rotations, manque d'enjeu. Over 1.5 et BTTS uniquement. Pas de 1X2.",
        }
        return notes.get(comp_type, "Compétition standard: Double Chance, Over 1.5, Over 2.5, BTTS.")

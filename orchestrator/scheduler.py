"""Orchestrateur — coordination du pipeline complet.

Coordonne l'exécution des agents en aval de la capture utilisateur.

Flux : upload → extraction → matching → confirmation → enrichissement
       → analyse → risque → comparaison → coupon → restitution

Référence : SPEC_TECHNIQUE_v2.md, section 2.3
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from agents.analyste_multi_marches import AnalysteMultiMarchesAgent
from agents.analyste_principal import AnalystePrincipalAgent
from agents.extraction_vision import VisionExtractionAgent
from agents.web_research_v3 import WebResearchAgentV3
from agents.schemas import (
    AnalysteMultiOutput,
    AnalystePrincipalOutput,
    ExtractionVisionItem,
)
from comparator.value_calculator import Opportunity, ValueCalculator
from config.llm_provider import BaseLLMProvider, get_llm_provider
from config.loader import Config
from coupon_builder.builder import CouponBuilder, CouponProposal
from enrichment.external_sources import EnrichedMatchData, EnrichmentAgent
from extraction_validator import ExtractionValidator
from ingestion.entity_matching import EntityMatcher, EntityMatchResult
from integrity.risk_scoring import IntegrityResult, IntegrityScorer

logger = logging.getLogger(__name__)


# =============================================================================
# Modèles de données du pipeline
# =============================================================================


@dataclass
class PipelineMatch:
    """État d'un match dans le pipeline."""

    match_id: str
    statut: str = "en_attente_extraction"  # en_attente_extraction, extrait, confirme, analyse, termine, erreur
    equipe_domicile_brut: str = ""
    equipe_exterieur_brut: str = ""
    competition_brut: str = ""
    equipe_domicile_id: Optional[str] = None
    equipe_exterieur_id: Optional[str] = None
    competition_id: Optional[str] = None
    coup_envoi: Optional[str] = None
    extractions: List[ExtractionVisionItem] = field(default_factory=list)
    enriched_data: Optional[EnrichedMatchData] = None
    analyse_1x2: Optional[AnalystePrincipalOutput] = None
    analyses_multi: List[AnalysteMultiOutput] = field(default_factory=list)
    risque_integrite: Optional[IntegrityResult] = None
    erreurs: List[str] = field(default_factory=list)


@dataclass
class PipelineResult:
    """Résultat complet d'une exécution du pipeline."""

    cycle_id: str
    matches: List[PipelineMatch] = field(default_factory=list)
    opportunities: List[Opportunity] = field(default_factory=list)
    coupons: List[CouponProposal] = field(default_factory=list)
    stats: Dict[str, Any] = field(default_factory=dict)
    erreurs: List[str] = field(default_factory=list)


# =============================================================================
# Orchestrateur
# =============================================================================


class Orchestrator:
    """Coordonne l'exécution du pipeline d'analyse.

    Usage :
        orch = Orchestrator()
        result = await orch.process_captures(["capture1.png", "capture2.png"])
    """

    def __init__(
        self, config: Optional[Config] = None, provider: Optional[BaseLLMProvider] = None
    ) -> None:
        self.config = config or Config()
        self.provider = provider or get_llm_provider(self.config)

        # Suivi de progression pour le frontend
        self._progress: Dict[str, Any] = {"processed": 0, "total": 0, "status": "idle", "cycle_id": ""}

        # Provider vision distinct (Claude recommandé pour la lecture d'image)
        vision_provider_name = self.config.get("llm", "provider_vision", default=None)
        if vision_provider_name == "hf":
            from config.hf_vision_provider import HuggingFaceVisionProvider
            self.vision_provider = HuggingFaceVisionProvider(self.config)
            logger.info("Provider vision : HuggingFace Florence-2")
        elif vision_provider_name:
            try:
                self.vision_provider = get_llm_provider(self.config, vision_provider_name)
                logger.info("Provider vision : %s", vision_provider_name)
            except Exception as e:
                logger.warning("Provider vision %s indisponible, fallback %s : %s",
                               vision_provider_name, type(self.provider).__name__, e)
                self.vision_provider = self.provider
        else:
            self.vision_provider = self.provider

        # Agents
        self.vision_agent = VisionExtractionAgent(self.vision_provider, classifier_provider=self.provider)
        self.analyste_1x2 = AnalystePrincipalAgent(self.provider)
        self.analyste_multi = AnalysteMultiMarchesAgent(self.provider, self.config)

        # Modules metier
        self.entity_matcher = EntityMatcher(self.config)
        self._enrichment_agent = None  # Lazy init (evite de bloquer l'extraction)
        self.integrity_scorer = IntegrityScorer(self.config)
        self.value_calculator = ValueCalculator(self.config)
        self.coupon_builder = CouponBuilder(self.config)
        self.extraction_validator = ExtractionValidator()

        # Agent de recherche web (DeepSeek v4 Pro, pattern ReAct)
        self.web_research = WebResearchAgentV3(self.provider)

        self._matches: Dict[str, PipelineMatch] = {}
        self._competition_map: Dict[str, str] = {}  # match_id → competition

    @property
    def enrichment_agent(self) -> EnrichmentAgent:
        """Accès lazy à l'agent d'enrichissement (évite de bloquer l'extraction)."""
        if self._enrichment_agent is None:
            self._enrichment_agent = self._init_enrichment()
        return self._enrichment_agent

    @staticmethod
    def _init_enrichment() -> EnrichmentAgent:
        """Initialise l'agent d'enrichissement multi-sources.

        Priorite : Understat (xG, JSON) > FBref (xG, tables) >
                   Kalshi (prediction) > APIs (FootballData, Odds, etc.) > News.
        """
        import os
        from enrichment.external_sources import (
            EnrichmentAgent,
            APIFootballSource,
            FlashscoreSource,
            FootballDataOrgSource,
            OddsAPISource,
            OddsPapiSource,
            SoccerDataXGSource,
            SofascoreSource,
            SportmonksSource,
        )
        from enrichment.fbref_understat_sources import (
            FBrefLightSource,
            UnderstatLightSource,
        )
        from enrichment.kalshi_source import KalshiSource
        from enrichment.news_source import NewsEnrichmentSource

        sources = []

        # 1. Understat Light — xG, forme, H2H (endpoint JSON, prioritaire)
        sources.append(UnderstatLightSource())
        logger.info("Enrichissement : Understat Light active")

        # FBref Light - desactive temporairement (pandas lent sur disque externe)
        # sources.append(FBrefLightSource())
        # logger.info("Enrichissement : FBref Light active")

        # 3. Kalshi — marches predictifs (sentiment du marche)
        sources.append(KalshiSource())
        logger.info("Enrichissement : Kalshi active")

        # 4. Sources avec API key (optionnelles, usage conditionnel)
        if os.getenv("SOFASCORE_API_KEY"):
            sources.append(SofascoreSource())
            logger.info("Enrichissement : Sofascore active")
        if os.getenv("FOOTBALLDATA_API_KEY"):
            sources.append(FootballDataOrgSource())
            logger.info("Enrichissement : FootballData.org active")
        if os.getenv("ODDSAPI_KEY"):
            sources.append(OddsAPISource())
            logger.info("Enrichissement : Odds-API active")
        if os.getenv("ODDSPAPI_KEY"):
            sources.append(OddsPapiSource())
            logger.info("Enrichissement : OddsPapi active")
        if os.getenv("SPORTMONKS_API_TOKEN"):
            sources.append(SportmonksSource())
            logger.info("Enrichissement : Sportmonks active")
        if os.getenv("ENRICHMENT_API_KEY"):
            sources.append(APIFootballSource())
            logger.info("Enrichissement : API-Football active")

        # 5. News — fallback, dernier recours
        sources.append(NewsEnrichmentSource())
        logger.info("Enrichissement : News active")

        return EnrichmentAgent(sources=sources)

    @property
    def progress(self) -> Dict[str, Any]:
        """Progression de l'extraction en cours (pour le frontend)."""
        return dict(self._progress)

    # ==================================================================
    # Point d'entree principal
    # ==================================================================

    async def process_captures(
        self,
        image_paths: list[str | Path],
        cycle_id: str = "cycle-1",
        *,
        extract_only: bool = True,  # Par défaut : extraction seule
    ) -> PipelineResult:
        """Lance le pipeline sur une liste de captures.

        Args:
            image_paths: Chemins des captures uploadées.
            cycle_id: Identifiant du cycle.
            extract_only: Si True, s'arrête après extraction (pas d'enrichissement).
        """
        logger.info("=== Demarrage pipeline cycle=%s, %d captures ===", cycle_id, len(image_paths))
        result = PipelineResult(cycle_id=cycle_id)

        # Nettoyer les matches du cycle precedent
        self._matches.clear()
        self._competition_map.clear()
        logger.info("State cleared: %d matches reset", len(self._matches))

        # Initialiser le suivi de progression
        self._progress = {"processed": 0, "total": len(image_paths), "status": "extracting", "cycle_id": cycle_id}

        # Étape 1 : Extraction vision
        await self._step_extraction(image_paths)

        # Étape 2 : Rapprochement d'entités
        self._step_entity_matching()

        if extract_only:
            result.matches = list(self._matches.values())
            result.stats = self._compute_stats(result)
            self._progress["status"] = "done"
            logger.info("=== Extraction seule terminee : %d matchs ===", len(result.matches))
            return result

        # Étape 3-7 : Pipeline complet
        await self._step_enrichment()
        self._step_integrity()
        await self._step_analysis()
        self._step_comparison(result)
        self._step_coupons(result)

        # Assemblage du résultat
        result.matches = list(self._matches.values())
        result.stats = self._compute_stats(result)

        logger.info(
            "=== Pipeline terminé : %d matchs, %d opportunités, %d coupons ===",
            len(result.matches),
            len(result.opportunities),
            len(result.coupons),
        )
        return result

    # ==================================================================
    # Étapes du pipeline
    # ==================================================================

    async def _step_extraction(self, image_paths: list[str | Path]) -> None:
        """Étape 1 : Extraction vision parallèle avec fallback automatique.

        Traite les images par lots parallèles (5 à la fois) pour accélérer
        sans saturer l'API NVIDIA. Utilise un verrou pour éviter les
        race conditions sur self._matches.
        """
        logger.info("--- Étape 1 : Extraction vision (%d images) ---", len(image_paths))

        semaphore = asyncio.Semaphore(3)  # Max 3 appels NVIDIA simultanés
        lock = asyncio.Lock()

        async def _process_one(path: Path) -> None:
            async with semaphore:
                logger.info("  Debut extraction %s", Path(path).name)
                items = await self._try_extract_with_fallback(path)
                if items is None:
                    logger.warning("  Echec extraction %s", Path(path).name)
                    async with lock:
                        self._progress["processed"] += 1
                    return

                # Validation post-classification
                items = self.extraction_validator.validate(items)
                needs_review = sum(1 for it in items if it.status == "needs_review")
                if needs_review:
                    logger.warning("  %s : %d/%d items a revoir",
                                   Path(path).name, needs_review, len(items))

                async with lock:
                    for item in items:
                        match_id = self._find_or_create_match(item)
                        self._matches[match_id].extractions.append(item)
                        match = self._matches[match_id]
                        if not match.equipe_domicile_brut:
                            match.equipe_domicile_brut = item.equipe_domicile_texte_brut
                        if not match.equipe_exterieur_brut:
                            match.equipe_exterieur_brut = item.equipe_exterieure_texte_brut
                        if not match.competition_brut and item.competition_texte_brut:
                            match.competition_brut = item.competition_texte_brut
                        if not match.coup_envoi and item.heure_coup_envoi_texte_brut:
                            match.coup_envoi = item.heure_coup_envoi_texte_brut
                        match.statut = "extrait"
                    logger.info("  %s : %d selections", Path(path).name, len(items))

                    # Incrementer la progression
                    self._progress["processed"] += 1
                    logger.debug("Progress: %d/%d", self._progress["processed"], self._progress["total"])

        tasks = [_process_one(Path(p)) for p in image_paths]
        await asyncio.gather(*tasks)

        # Post-traitement : propager la compétition entre items du même match
        # (l'image d'affiche contient la compétition, pas les images de marchés)
        self._propagate_competition()
        logger.info("  Total : %d matchs extraits", len(self._matches))

    def _propagate_competition(self) -> None:
        """Propage la compétition des items qui l'ont vers ceux qui ne l'ont pas.

        Problème : l'image 'affiche du match' contient la compétition (ex: 'Premier League'),
        mais les images de marchés (1X2, Over/Under, etc.) ne l'ont pas.
        Cette méthode propage la compétition au sein de chaque match.
        """
        for match_id, match in self._matches.items():
            # Trouver la compétition dans n'importe quel item du match
            competition = match.competition_brut
            if not competition:
                for ext in match.extractions:
                    if ext.competition_texte_brut:
                        competition = ext.competition_texte_brut
                        match.competition_brut = competition
                        break
            
            # Si toujours pas trouvé, chercher dans les items bruts
            if not competition:
                for ext in match.extractions:
                    comp = ext.competition_texte_brut
                    if comp and comp not in ("None", "null", ""):
                        competition = comp
                        match.competition_brut = competition
                        break
            
            # Propager a tous les items
            if competition and competition not in ("None", "null", ""):
                # Nettoyer: competition = nom d'equipe -> effacer
                dom_l = (match.equipe_domicile_brut or "").lower().strip()
                ext_l = (match.equipe_exterieur_brut or "").lower().strip()
                comp_l = competition.lower().strip()
                if " vs " in comp_l or comp_l == dom_l or comp_l == ext_l:
                    competition = ""
                    match.competition_brut = ""
                elif dom_l and (comp_l in dom_l or dom_l in comp_l):
                    if len(comp_l) >= len(dom_l) * 0.7:
                        competition = ""
                        match.competition_brut = ""
            
            if competition and competition not in ("None", "null", ""):
                for ext in match.extractions:
                    if not ext.competition_texte_brut or ext.competition_texte_brut in ("None", "null", ""):
                        ext.competition_texte_brut = competition
                logger.debug("  Competition propagated: %s -> %d items", competition, len(match.extractions))

    async def _try_extract_with_fallback(self, path: Path):
        """Extraction simple (v11 canonique) — mono-modele, pas de cross-ref destructif."""
        try:
            items = await self.vision_agent.extract_simple(
                path, model="meta/llama-3.2-11b-vision-instruct"
            )
            if items:
                logger.info("  %s : %d selections extraites", Path(path).name, len(items))
                return items
            logger.warning("  Aucune selection extraite de %s", Path(path).name)
        except asyncio.TimeoutError:
            logger.error("  ⏰ TIMEOUT extraction %s (180s)", Path(path).name)
        except Exception as e:
            logger.error("  ❌ Erreur extraction %s : %s", Path(path).name, str(e)[:150])
        return None

    def _step_entity_matching(self) -> None:
        """Étape 2 : Rapprochement des entités (fuzzy matching)."""
        logger.info("--- Étape 2 : Rapprochement d'entités ---")

        for match_id, match in self._matches.items():
            if match.equipe_domicile_brut:
                result = self.entity_matcher.match_team(match.equipe_domicile_brut)
                if result.best_match and not result.needs_confirmation:
                    match.equipe_domicile_id = result.best_match.entity_id

            if match.equipe_exterieur_brut:
                result = self.entity_matcher.match_team(match.equipe_exterieur_brut)
                if result.best_match and not result.needs_confirmation:
                    match.equipe_exterieur_id = result.best_match.entity_id

            if match.competition_brut:
                result = self.entity_matcher.match_competition(match.competition_brut)
                if result.best_match and not result.needs_confirmation:
                    match.competition_id = result.best_match.entity_id
                self._competition_map[match_id] = match.competition_brut or "Inconnue"

        # Marquer comme confirmé si les 2 équipes sont matchées
        for match in self._matches.values():
            if match.equipe_domicile_id and match.equipe_exterieur_id:
                if match.statut == "extrait":
                    match.statut = "confirme"

        confirms = sum(1 for m in self._matches.values() if m.statut == "confirme")
        logger.info("  %d/%d matchs confirmés automatiquement", confirms, len(self._matches))

    async def _step_enrichment(self) -> None:
        """Étape 3 : Enrichissement — Aspect 1 (match) + Aspect 2 (joueurs)."""
        logger.info("--- Étape 3 : Enrichissement ---")

        for match_id, match in self._matches.items():
            if match.statut not in ("confirme", "extrait"):
                continue

            try:
                # Aspect 1 : données match via sources API
                data = await self.enrichment_agent.enrich_match_full(
                    equipe_domicile=match.equipe_domicile_brut,
                    equipe_exterieur=match.equipe_exterieur_brut,
                    competition=match.competition_brut or "",
                )
                data.match_id = match_id

                # Aspect 2 : Recherche web autonome (v3 — pattern ReAct, OpenAI-style)
                try:
                    web_result = await self.web_research.research(
                        equipe_domicile=match.equipe_domicile_brut,
                        equipe_exterieur=match.equipe_exterieur_brut,
                        competition=match.competition_brut or "",
                    )
                    if web_result and web_result.sources_visitees:
                        web_context = self.web_research.to_analyst_context(web_result)
                        data.web_research = web_context
                        # Fusionner les infos clés v3
                        if web_result.context_notes:
                            data.enjeu = data.enjeu or web_result.context_notes
                        if web_result.h2h_summary:
                            data.donnees_manquantes.append(
                                f"web: H2H disponible"
                            )
                        if web_result.odds_1x2:
                            data.donnees_manquantes.append(
                                f"web: {len(web_result.odds_1x2)} cotes 1X2"
                            )
                        if web_result.recent_form_home or web_result.recent_form_away:
                            data.donnees_manquantes.append(
                                f"web: forme récente disponible"
                            )
                        logger.info("  Web research v3: %d sources, %d itérations",
                                     len(web_result.sources_visitees), web_result.iterations)
                except Exception as e:
                    logger.debug("Web research v2: %s", e)

                match.enriched_data = data
                logger.info(
                    "  Enrichi [%s] via %s : %s",
                    match_id[:8],
                    data.source,
                    data.enjeu or "-",
                )
            except Exception as e:
                logger.error("  Erreur enrichissement [%s] : %s", match_id[:8], e)

        enriched = sum(1 for m in self._matches.values() if m.enriched_data is not None)
        logger.info("  %d/%d matchs enrichis", enriched, len(self._matches))

    def _step_integrity(self) -> None:
        """Étape 3 : Évaluation du risque d'intégrité."""
        logger.info("--- Étape 3 : Risque d'intégrité ---")

        for match_id, match in self._matches.items():
            # Construire les cotes historiques si disponibles
            cotes: List[float] = []
            for ext in match.extractions:
                if ext.cote_extraite:
                    cotes.append(ext.cote_extraite)

            result = self.integrity_scorer.evaluate(
                match_id=match_id,
                competition=match.competition_brut or "",
                cotes_historiques=cotes if len(cotes) > 1 else None,
            )
            match.risque_integrite = result

        risques = [
            m.risque_integrite.niveau_risque for m in self._matches.values() if m.risque_integrite
        ]
        logger.info("  Risques : %s", {r: risques.count(r) for r in set(risques)})

    async def _step_analysis(self) -> None:
        """Étape 4 : Analyses LLM (1X2 + multi-marchés)."""
        logger.info("--- Étape 4 : Analyses LLM ---")

        for match_id, match in self._matches.items():
            if match.statut != "confirme":
                continue

            try:
                # Analyse 1X2
                match_data_1x2 = self._build_match_context(match)
                match.analyse_1x2 = await self.analyste_1x2.analyze(match_data_1x2)
                logger.info(
                    "  1X2 [%s] : D=%.0f%% N=%.0f%% E=%.0f%%",
                    match_id[:8],
                    match.analyse_1x2.probabilites.victoire_domicile * 100,
                    match.analyse_1x2.probabilites.nul * 100,
                    match.analyse_1x2.probabilites.victoire_exterieur * 100,
                )
                match.statut = "analyse"
            except Exception as e:
                logger.error("  Erreur analyse 1X2 [%s] : %s", match_id[:8], e)
                match.erreurs.append(f"1X2: {e}")

            # Analyses multi-marchés (une par extraction non-1X2)
            for ext in match.extractions:
                if ext.marche == "1x2":
                    continue
                try:
                    multi_data = self._build_multi_context(match, ext)
                    analysis = await self.analyste_multi.analyze(multi_data)
                    match.analyses_multi.append(analysis)
                    logger.info(
                        "  Multi [%s/%s] : proba=%.0f%%",
                        match_id[:8],
                        ext.marche,
                        analysis.probabilite * 100,
                    )
                except Exception as e:
                    logger.error("  Erreur analyse multi [%s/%s] : %s", match_id[:8], ext.marche, e)

    def _step_comparison(self, result: PipelineResult) -> None:
        """Étape 5 : Comparaison et filtrage des opportunités."""
        logger.info("--- Étape 5 : Comparateur ---")

        for match_id, match in self._matches.items():
            risk_level = (
                match.risque_integrite.niveau_risque if match.risque_integrite else "faible"
            )

            for ext in match.extractions:
                if ext.niveau_confiance_extraction == "faible":
                    continue  # Règle R4 : pas d'avancement sans confirmation

                # Trouver l'analyse correspondante
                if ext.marche == "1x2" and match.analyse_1x2:
                    proba = self._get_1x2_proba(match.analyse_1x2, ext.selection)
                    confiance = match.analyse_1x2.niveau_confiance
                else:
                    multi = self._find_multi_analysis(match, ext.marche, ext.selection)
                    if not multi:
                        continue
                    proba = multi.probabilite
                    confiance = multi.niveau_confiance

                if proba is None:
                    continue

                opp = self.value_calculator.evaluate(
                    match_id=match_id,
                    marche=ext.marche,
                    selection=ext.selection,
                    cote=ext.cote_extraite,
                    probabilite_estimee=proba,
                    toutes_les_cotes=self._collect_all_cotes(match, ext.marche),
                    niveau_confiance_analyse=confiance,
                    niveau_confiance_extraction=ext.niveau_confiance_extraction,
                    niveau_risque_integrite=risk_level,
                )

                if opp:
                    result.opportunities.append(opp)

        logger.info("  %d opportunités retenues", len(result.opportunities))

    def _step_coupons(self, result: PipelineResult) -> None:
        """Étape 6 : Construction des coupons."""
        logger.info("--- Étape 6 : Coupon Builder ---")
        result.coupons = self.coupon_builder.build(result.opportunities, self._competition_map)
        for c in result.coupons:
            logger.info(
                "  Coupon %s : %d sélections, cote=%.2f, value=%.3f",
                c.profil_risque,
                len(c.selections),
                c.cote_combinee,
                c.value_coupon,
            )

    # ==================================================================
    # Helpers
    # ==================================================================

    def _find_or_create_match(self, item: ExtractionVisionItem) -> str:
        """Trouve un match existant (fuzzy) ou en crée un nouveau.
        
        Utilise rapidfuzz + word-by-word matching pour le matching fuzzy.
        Gère les variations OCR : abréviations, casse, accents.
        """
        dom = (item.equipe_domicile_texte_brut or "").strip()
        ext = (item.equipe_exterieure_texte_brut or "").strip()
        if not dom or not ext:
            import uuid
            match_id = str(uuid.uuid4())[:8]
            self._matches[match_id] = PipelineMatch(match_id=match_id)
            return match_id
        
        try:
            from rapidfuzz import fuzz
            _has_fuzz = True
        except ImportError:
            _has_fuzz = False
        
        def _names_match(a: str, b: str) -> bool:
            a = a.lower().strip()
            b = b.lower().strip()
            if not a or not b:
                return False
            if a == b:
                return True
            # Un seul est dans l'autre ET le plus court fait au moins 5 caracteres
            # (evite "City" dans "Manchester City" qui matcherait avec "Leicester City")
            if len(a) >= 5 and len(b) >= 5:
                if a in b or b in a:
                    return True
            # First 6 chars identiques (ex: "Manche" matches "Manchester" mais pas "Arsen"->"Arsenal Tula")
            if len(a) >= 6 and len(b) >= 6 and a[:6] == b[:6]:
                return True
            # Word-by-word: au moins 2 mots significatifs doivent matcher
            a_words = a.split()
            b_words = b.split()
            if len(a_words) >= 2 and len(b_words) >= 2:
                shorter, longer = (a_words, b_words) if len(a_words) <= len(b_words) else (b_words, a_words)
                word_matches = 0
                significant_short = [w for w in shorter if len(w) > 2]
                for sw in significant_short:
                    for lw in longer:
                        if sw == lw or (len(sw) >= 4 and len(lw) >= 4 and (sw in lw or lw in sw)):
                            word_matches += 1
                            break
                if len(significant_short) >= 2 and word_matches >= len(significant_short) * 0.7:
                    return True
            # rapidfuzz avec seuil eleve
            if _has_fuzz:
                if fuzz.token_sort_ratio(a, b) >= 85:
                    return True
                if fuzz.partial_ratio(a, b) >= 90:
                    return True
                if fuzz.token_set_ratio(a, b) >= 80:
                    return True
                if min(len(a), len(b)) > 6 and fuzz.ratio(a, b) >= 80:
                    return True
            return False
        
        for mid, match in self._matches.items():
            m_dom = (match.equipe_domicile_brut or "").strip()
            m_ext = (match.equipe_exterieur_brut or "").strip()
            if not m_dom or not m_ext:
                continue
            if _names_match(dom, m_dom) and _names_match(ext, m_ext):
                if len(dom) > len(match.equipe_domicile_brut or ""):
                    match.equipe_domicile_brut = dom
                if len(ext) > len(match.equipe_exterieur_brut or ""):
                    match.equipe_exterieur_brut = ext
                logger.debug("Fusion match: %s vs %s -> %s", dom, ext, mid[:8])
                return mid

        import uuid
        match_id = str(uuid.uuid4())[:8]
        self._matches[match_id] = PipelineMatch(match_id=match_id)
        logger.debug("Nouveau match: %s vs %s -> %s", dom, ext, match_id[:8])
        return match_id
    def _build_match_context(self, match: PipelineMatch) -> Dict[str, Any]:
        """Construit le contexte pour l'analyse 1X2 à partir des données enrichies."""
        # Utiliser les données enrichies si disponibles
        if match.enriched_data:
            return match.enriched_data.to_analyst_input()

        # Fallback : contexte minimal
        return {
            "match_id": match.match_id,
            "equipe_domicile": match.equipe_domicile_brut,
            "equipe_exterieur": match.equipe_exterieur_brut,
            "competition": match.competition_brut or "Inconnue",
            "date": match.coup_envoi or "Date inconnue",
            "enjeu": "À déterminer",
            "forme_recente": {"domicile": {}, "exterieur": {}},
            "effectif": {},
            "confrontations_directes": {},
            "classement": {},
            "stats_domicile_exterieur": {},
        }

    def _build_multi_context(
        self, match: PipelineMatch, ext: ExtractionVisionItem
    ) -> Dict[str, Any]:
        """Construit le contexte pour l'analyse multi-marchés."""
        # Utiliser les données enrichies si disponibles
        if match.enriched_data:
            return match.enriched_data.to_multi_input(ext.marche, ext.selection)

        # Fallback
        return {
            "match_id": match.match_id,
            "marche": ext.marche,
            "selection_evaluee": ext.selection,
            "contexte_general": (
                f"{match.equipe_domicile_brut} vs {match.equipe_exterieur_brut}, "
                f"{match.competition_brut or 'Compétition inconnue'}"
            ),
            "stats_offensives": {},
            "arbitre": {},
            "joueur": {},
        }

    def _get_1x2_proba(self, analysis: AnalystePrincipalOutput, selection: str) -> Optional[float]:
        """Extrait la probabilité 1X2 correspondant à la sélection."""
        mapping = {
            "victoire_domicile": analysis.probabilites.victoire_domicile,
            "nul": analysis.probabilites.nul,
            "match_nul": analysis.probabilites.nul,
            "victoire_exterieur": analysis.probabilites.victoire_exterieur,
            "victoire_exterieure": analysis.probabilites.victoire_exterieur,
            "1": analysis.probabilites.victoire_domicile,
            "x": analysis.probabilites.nul,
            "2": analysis.probabilites.victoire_exterieur,
        }
        return mapping.get(selection.lower().replace(" ", "_"))

    def _find_multi_analysis(
        self, match: PipelineMatch, marche: str, selection: str
    ) -> Optional[AnalysteMultiOutput]:
        """Trouve l'analyse multi correspondante."""
        for a in match.analyses_multi:
            if a.marche == marche and a.selection_evaluee.lower() == selection.lower():
                return a
        return None

    def _collect_all_cotes(self, match: PipelineMatch, marche: str) -> List[float]:
        """Collecte toutes les cotes d'un même marché pour la normalisation."""
        return [ext.cote_extraite for ext in match.extractions if ext.marche == marche]

    def _compute_stats(self, result: PipelineResult) -> Dict[str, Any]:
        """Calcule les statistiques du pipeline."""
        total_matchs = len(self._matches)
        confirmes = sum(
            1 for m in self._matches.values() if m.statut in ("confirme", "analyse", "termine")
        )
        errors = sum(1 for m in self._matches.values() if m.statut == "erreur")
        return {
            "total_matchs": total_matchs,
            "matchs_confirmes": confirmes,
            "matchs_en_erreur": errors,
            "opportunites": len(result.opportunities),
            "coupons": len(result.coupons),
        }

    # ==================================================================
    # Exécution simplifiée (pour les tests rapides)
    # ==================================================================

    async def run_quick_analysis(
        self,
        match_data: Dict[str, Any],
        marches: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Analyse rapide d'un match sans capture (pour test/dev).

        Args:
            match_data: Données du match (format analyste 1X2).
            marches: Marchés supplémentaires à analyser.

        Returns:
            Dict avec analyse 1X2 et analyses multi.
        """
        result: Dict[str, Any] = {}

        # 1X2
        result["1x2"] = await self.analyste_1x2.analyze(match_data)

        # Multi
        if marches:
            result["multi"] = []
            for marche in marches:
                multi_data = {
                    **match_data,
                    "marche": marche,
                    "selection_evaluee": match_data.get("selection", ""),
                }
                analysis = await self.analyste_multi.analyze(multi_data)
                result["multi"].append(analysis)

        return result

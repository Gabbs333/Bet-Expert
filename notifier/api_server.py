"""Serveur API FastAPI — Le Parieur de Luxe.

Endpoints:
- POST /api/extract : upload d'images, lance l'extraction, retourne les items
- POST /api/analyze : lance l'analyse (enrichissement + IA + coupons)
- GET  /api/health  : health check

Lancement :
    cd le-parieur-de-luxe-agent
    python -m uvicorn notifier.api_server:app --host 0.0.0.0 --port 8501 --reload
"""

from __future__ import annotations

import logging
import json
import os
import shutil
import sys
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv

_env_path = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(_env_path, override=True)

from fastapi import FastAPI, File, UploadFile, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

app = FastAPI(title="Le Parieur de Luxe", version="5.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# =============================================================================
# Modeles de donnees
# =============================================================================

class ExtractionItemResponse(BaseModel):
    uid: str
    match_id: str
    equipe_domicile: str
    equipe_exterieur: str
    competition: str
    marche: str
    periode: str
    cible: Optional[str] = None
    selection: str
    cote: float
    coup_envoi: str
    confiance: str


class ExtractResponse(BaseModel):
    items: List[ExtractionItemResponse]
    nb_matchs: int
    nb_items: int


class AnalyseRequest(BaseModel):
    items: List[ExtractionItemResponse]
    target_odds_enabled: bool = False
    target_odds_value: float = 5.0
    multi_sel_par_match: bool = False


class Analyse1X2Item(BaseModel):
    match: str
    victoire_domicile: float
    nul: float
    victoire_exterieur: float
    confiance: str
    justification: str


class AnalyseMultiItem(BaseModel):
    match: str
    famille: str
    periode: str = "fin_de_match"
    cible: Optional[str] = None
    selection: str
    probabilite: float
    confiance: str
    justification: str


class CouponSelection(BaseModel):
    match: str
    marche: str
    selection: str
    cible: Optional[str] = None
    cote: float


class CouponResponse(BaseModel):
    profil: str
    cote_combinee: float
    probabilite_combinee: float
    value_coupon: float
    nb_selections: int
    avertissement_proba: bool = False
    message_avertissement: str = ""
    selections: List[CouponSelection]


class AnalyseResponse(BaseModel):
    analyses_1x2: List[Analyse1X2Item] = []
    analyses_multi: List[AnalyseMultiItem] = []
    coupons: List[CouponResponse] = []
    builder_source: str = ""


# =============================================================================
# Orchestrator (singleton)
# =============================================================================

_orchestrator = None


def _get_orchestrator():
    global _orchestrator
    if _orchestrator is None:
        from orchestrator.scheduler import Orchestrator
        _orchestrator = Orchestrator()
        logger.info("Orchestrator initialise")
    return _orchestrator


# =============================================================================
# Routes API
# =============================================================================


@app.get("/api/health")
async def health():
    return {"status": "ok", "service": "bet-expert-api"}


@app.post("/api/reset")
async def reset_orchestrator():
    """Reinitialise l'orchestrateur pour un nouveau cycle propre."""
    global _orchestrator
    _orchestrator = None
    logger.info("Orchestrator reinitialise")
    return {"status": "ok", "message": "Orchestrator reset"}


# =============================================================================
# SAF — Sportsbet Analytics Framework (Nouveaux endpoints)
# =============================================================================


class DiscoverRequest(BaseModel):
    """Requête de découverte de matchs."""
    date_preset: str = "today"  # "today", "tomorrow", "week", "weekend", ou "YYYY-MM-DD"
    date_from: Optional[str] = None  # Prioritaire sur date_preset
    date_to: Optional[str] = None
    competitions: List[str] = []
    max_matches: int = 20
    auto_analyze: bool = False  # Si true, lance l'analyse SAF complète après découverte
    timezone: str = "Europe/Paris"  # Fuseau horaire pour les heures de match (ex: "Africa/Douala")


class DiscoveredMatchResponse(BaseModel):
    equipe_domicile: str
    equipe_exterieur: str
    competition: str
    date: str
    coup_envoi: str
    source: str


class DiscoverResponse(BaseModel):
    date_from: str
    date_to: str
    total_decouverts: int
    matches: List[DiscoveredMatchResponse]
    sources_utilisees: List[str] = []
    timezone: str = "Europe/Paris"


class SAFAnalyzeRequest(BaseModel):
    """Requête d'analyse SAF complète."""
    matches: List[DiscoveredMatchResponse]
    target_odds_enabled: bool = False
    target_odds_value: float = 5.0
    risk_profile: str = "equilibre"  # "prudent", "equilibre", "audacieux"
    date_preset: str = "today"  # Contexte temporel pour l'enrichissement
    date_from: Optional[str] = None
    date_to: Optional[str] = None


class SAFAnalyzeResponse(BaseModel):
    analyses_1x2: List[Analyse1X2Item] = []
    analyses_multi: List[AnalyseMultiItem] = []
    coupons: List[CouponResponse] = []
    saf_scores: List[dict] = []  # Scores SAF par match
    builder_source: str = ""
    stats: dict = {}
    errors: List[str] = []


@app.post("/api/discover", response_model=DiscoverResponse)
async def discover_matches(request: DiscoverRequest):
    """Découvre les matchs à venir pour une période donnée (SAF Phase 0).
    
    Presets supportés : today, tomorrow, week, weekend
    Ou date_from/date_to en ISO (YYYY-MM-DD).
    """
    try:
        from agents.match_discovery import MatchDiscoveryAgent
        from config.llm_provider import get_llm_provider
        from config.loader import Config
        
        config = Config()
        provider = get_llm_provider(config)
        agent = MatchDiscoveryAgent(provider)
        agent.timezone = request.timezone  # Configurer le fuseau horaire
        
        result, _ = await agent.discover_and_filter(
            date_from=request.date_from,
            date_to=request.date_to,
            preset=request.date_preset,
            competitions=request.competitions if request.competitions else None,
            max_matches=request.max_matches,
        )
        
        matches_resp = [
            DiscoveredMatchResponse(
                equipe_domicile=m.home_team,
                equipe_exterieur=m.away_team,
                competition=m.competition,
                date=m.match_date,
                coup_envoi=m.kickoff_time,
                source=m.source,
            )
            for m in result.matches
        ]
        
        logger.info("SAF Discover: %d matchs trouvés pour %s → %s",
                    len(matches_resp), result.date_from, result.date_to)
        
        return DiscoverResponse(
            date_from=result.date_from,
            date_to=result.date_to,
            total_decouverts=len(matches_resp),
            matches=matches_resp,
            sources_utilisees=result.sources_used,
            timezone=request.timezone,
        )
    except Exception as e:
        logger.exception("Erreur découverte matchs")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/analyze-saf", response_model=SAFAnalyzeResponse)
async def analyze_saf(request: SAFAnalyzeRequest):
    """Pipeline SAF complet — utilise SAFPipeline (parallèle, optimisé)."""
    if not request.matches:
        raise HTTPException(status_code=400, detail="Aucun match fourni")
    
    logger.info("SAF Analyze: %d matchs, risk=%s", len(request.matches), request.risk_profile)
    
    try:
        orch = _get_orchestrator()
        
        from saf.pipeline import SAFPipeline
        pipeline = SAFPipeline(orch)
        
        # Convertir les matchs découverts en dicts pour le pipeline
        pre_discovered = [
            {
                "equipe_domicile": m.equipe_domicile,
                "equipe_exterieur": m.equipe_exterieur,
                "competition": m.competition,
                "date": m.date,
                "coup_envoi": m.coup_envoi,
            }
            for m in request.matches
        ]
        
        result = await pipeline.run(
            risk_profile=request.risk_profile,
            max_matches=min(len(request.matches), 10),
            target_odds_enabled=request.target_odds_enabled,
            target_odds_value=request.target_odds_value,
            pre_discovered=pre_discovered,
            date_preset=request.date_preset,
            date_from=request.date_from,
            date_to=request.date_to,
        )
        
        # Formater les coupons
        coupons = []
        for c in (result.coupons or []):
            coupons.append(CouponResponse(
                profil=c.profil_risque if hasattr(c, 'profil_risque') else "equilibre",
                cote_combinee=c.cote_combinee if hasattr(c, 'cote_combinee') else 1.0,
                probabilite_combinee=c.probabilite_combinee if hasattr(c, 'probabilite_combinee') else 0.5,
                value_coupon=c.value_coupon if hasattr(c, 'value_coupon') else 0.0,
                nb_selections=len(c.selections) if hasattr(c, 'selections') else 0,
                avertissement_proba=getattr(c, 'avertissement_proba', False),
                message_avertissement=getattr(c, 'message_avertissement', "") or "",
                selections=[CouponSelection(
                    match=s.match_id if hasattr(s, 'match_id') else "?",
                    marche=s.marche if hasattr(s, 'marche') else "?",
                    selection=s.selection if hasattr(s, 'selection') else "?",
                    cible=s.cible if hasattr(s, 'cible') else None,
                    cote=s.cote if hasattr(s, 'cote') else 1.0,
                ) for s in (c.selections if hasattr(c, 'selections') else [])],
            ))
        
        return SAFAnalyzeResponse(
            analyses_1x2=result.analyses_1x2,
            analyses_multi=result.analyses_multi,
            coupons=coupons,
            saf_scores=result.saf_scores,
            builder_source=f"Le Parieur de Luxe SAF — {len(coupons)} coupons",
            stats=result.stats,
            errors=result.errors,
        )
    except Exception as e:
        logger.exception("Erreur analyse SAF")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/extract/progress")
async def extraction_progress():
    """Retourne la progression de l'extraction en cours."""
    orch = _get_orchestrator()
    return orch.progress


@app.post("/api/extract", response_model=ExtractResponse)
async def extract_from_images(files: List[UploadFile] = File(...)):
    if not files:
        raise HTTPException(status_code=400, detail="Aucun fichier fourni")

    temp_dir = tempfile.mkdtemp(prefix="betexpert_")
    saved_paths: List[str] = []

    try:
        for f in files:
            if not f.filename:
                continue
            ext = Path(f.filename).suffix or ".png"
            safe_name = f"{uuid.uuid4().hex}{ext}"
            dest = os.path.join(temp_dir, safe_name)
            with open(dest, "wb") as buffer:
                shutil.copyfileobj(f.file, buffer)
            saved_paths.append(dest)
            logger.info("Fichier sauvegarde : %s -> %s", f.filename, dest)

        if not saved_paths:
            raise HTTPException(status_code=400, detail="Aucun fichier valide")

        logger.info("Lancement extraction sur %d fichiers...", len(saved_paths))
        orch = _get_orchestrator()
        result = await orch.process_captures(
            saved_paths, cycle_id="api-extract", extract_only=True
        )

        items: List[ExtractionItemResponse] = []
        for match in result.matches:
            dom = (match.equipe_domicile_brut or "").strip()
            ext = (match.equipe_exterieur_brut or "").strip()
            if not dom or not ext:
                continue
            for ext_item in match.extractions:
                uid = f"{match.match_id}_{len(items)}"
                items.append(ExtractionItemResponse(
                    uid=uid,
                    match_id=match.match_id,
                    equipe_domicile=dom,
                    equipe_exterieur=ext,
                    competition=match.competition_brut or "Non visible",
                    marche=ext_item.marche,
                    periode=getattr(ext_item, "periode", "fin_de_match"),
                    cible=getattr(ext_item, "cible", None),
                    selection=ext_item.selection,
                    cote=ext_item.cote_extraite,
                    coup_envoi=match.coup_envoi or "Non visible",
                    confiance=ext_item.niveau_confiance_extraction,
                ))

        logger.info("Extraction terminee : %d matchs, %d items", len(result.matches), len(items))
        return ExtractResponse(
            items=items,
            nb_matchs=len(result.matches),
            nb_items=len(items),
        )

    except Exception as e:
        logger.exception("Erreur extraction")
        raise HTTPException(status_code=500, detail=str(e))

    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


# =============================================================================
# Endpoint fusionné : Capture → SAF Pipeline (sans découverte API)
# =============================================================================

class SAFExtractRequest(BaseModel):
    """Requête pour lancer le pipeline SAF depuis des captures."""
    risk_profile: str = "equilibre"
    target_odds_enabled: bool = False
    target_odds_value: float = 5.0
    date_preset: str = "today"


@app.post("/api/saf-extract")
async def saf_from_captures(
    files: List[UploadFile] = File(...),
    risk_profile: str = Query("equilibre"),
    target_odds_enabled: bool = Query(False),
    target_odds_value: float = Query(5.0),
):
    """Pipeline SAF complet depuis captures d'écran.

    1. Extraction des matchs (équipes, compétition, coup d'envoi)
    2. Injection directe dans le pipeline SAF (sans découverte API)
    3. Retourne analyses + coupons
    """
    if not files:
        raise HTTPException(status_code=400, detail="Aucun fichier fourni")

    temp_dir = tempfile.mkdtemp(prefix="betexpert_saf_")
    saved_paths: List[str] = []

    try:
        # ── Étape 1: Sauvegarder les fichiers ──
        for f in files:
            if not f.filename:
                continue
            ext = Path(f.filename).suffix or ".png"
            safe_name = f"{uuid.uuid4().hex}{ext}"
            dest = os.path.join(temp_dir, safe_name)
            with open(dest, "wb") as buffer:
                shutil.copyfileobj(f.file, buffer)
            saved_paths.append(dest)
            logger.info("SAF-Extract: fichier sauvegardé %s", f.filename)

        if not saved_paths:
            raise HTTPException(status_code=400, detail="Aucun fichier valide")

        # ── Étape 2: Extraction des matchs ──
        logger.info("SAF-Extract: lancement extraction sur %d fichiers...", len(saved_paths))
        orch = _get_orchestrator()
        result = await orch.process_captures(
            saved_paths, cycle_id="saf-extract", extract_only=True
        )

        # Dédupliquer les matchs (un match peut avoir plusieurs marchés)
        matches_map: dict[str, dict] = {}
        for match in result.matches:
            dom = (match.equipe_domicile_brut or "").strip()
            ext = (match.equipe_exterieur_brut or "").strip()
            if not dom or not ext:
                continue
            key = f"{dom.lower()}|{ext.lower()}"
            if key not in matches_map:
                matches_map[key] = {
                    "equipe_domicile": dom,
                    "equipe_exterieur": ext,
                    "competition": match.competition_brut or "Non visible",
                    "date": match.coup_envoi[:10] if match.coup_envoi and len(match.coup_envoi) >= 10 else datetime.now().strftime("%Y-%m-%d"),
                    "coup_envoi": match.coup_envoi[11:16] if match.coup_envoi and len(match.coup_envoi) >= 16 else match.coup_envoi or "00:00",
                    "source": "capture",
                }

        if not matches_map:
            raise HTTPException(status_code=400, detail="Aucun match détecté dans les captures")

        unique_matches = list(matches_map.values())
        logger.info("SAF-Extract: %d matchs uniques extraits", len(unique_matches))
        for m in unique_matches:
            logger.info("  %s vs %s | %s | %s",
                       m["equipe_domicile"], m["equipe_exterieur"],
                       m["competition"], m["coup_envoi"])

        # ── Étape 3: Pipeline SAF ──
        from saf.pipeline import SAFPipeline
        pipeline = SAFPipeline(orch)

        saf_result = await pipeline.run(
            risk_profile=risk_profile,
            max_matches=min(len(unique_matches), 10),
            target_odds_enabled=target_odds_enabled,
            target_odds_value=target_odds_value,
            pre_discovered=unique_matches,
            date_preset="today",
        )

        # ── Étape 4: Formater la réponse ──
        coupons = []
        for c in (saf_result.coupons or []):
            coupons.append(CouponResponse(
                profil=c.profil_risque if hasattr(c, 'profil_risque') else "equilibre",
                cote_combinee=c.cote_combinee if hasattr(c, 'cote_combinee') else 1.0,
                probabilite_combinee=c.probabilite_combinee if hasattr(c, 'probabilite_combinee') else 0.5,
                value_coupon=c.value_coupon if hasattr(c, 'value_coupon') else 0.0,
                nb_selections=len(c.selections) if hasattr(c, 'selections') else 0,
                avertissement_proba=getattr(c, 'avertissement_proba', False),
                message_avertissement=getattr(c, 'message_avertissement', "") or "",
                selections=[CouponSelection(
                    match=s.match_id if hasattr(s, 'match_id') else "?",
                    marche=s.marche if hasattr(s, 'marche') else "?",
                    selection=s.selection if hasattr(s, 'selection') else "?",
                    cible=getattr(s, 'cible', None),
                    cote=s.cote if hasattr(s, 'cote') else 1.0,
                ) for s in (c.selections if hasattr(c, 'selections') else [])]
            ))

        analyses_saf = []
        for s in (saf_result.saf_scores or []):
            analyses_saf.append({
                "match": s.get("match", ""),
                "saf_score": s.get("saf_score", 0),
                "saf_decision": s.get("saf_decision", "?"),
                "csi": s.get("csi", 0),
                "csi_clarity": s.get("csi_clarity", 0),
                "csi_qualification": s.get("csi_qualification", "?"),
                "data_quality": s.get("data_quality", 0),
                "sci": s.get("sci", 0),
            })

        return {
            "status": "ok",
            "phase": "complete",
            "matchs_decouverts": len(unique_matches),
            "matchs_analyses": len(analyses_saf),
            "saf_scores": analyses_saf,
            "coupons": coupons,
            "stats": saf_result.stats,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Erreur SAF-Extract")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


class StatsUploadResponse(BaseModel):
    match: str = ""
    stats: dict = {}
    raw_text: str = ""


@app.post("/api/stats", response_model=List[StatsUploadResponse])
async def upload_stats(files: List[UploadFile] = File(...)):
    """Upload des captures de statistiques (xG, forme, H2H) pour enrichir l'analyse."""
    if not files:
        raise HTTPException(status_code=400, detail="Fichiers requis")
    
    results = []
    orch = _get_orchestrator()
    
    for file in files:
        if not file.filename:
            continue
        
        ext = Path(file.filename).suffix or ".png"
        safe_name = f"stats_{uuid.uuid4().hex}{ext}"
        temp_dir = tempfile.mkdtemp(prefix="betexpert_stats_")
        dest = os.path.join(temp_dir, safe_name)
        
        try:
            with open(dest, "wb") as buffer:
                shutil.copyfileobj(file.file, buffer)
            
            stats_prompt = (
                "Extract ALL statistics from this bookmaker stats screenshot.\n"
                "Return JSON with these fields if visible:\n"
                "- equipe_domicile, equipe_exterieur\n"
                "- xg_domicile, xg_exterieur (expected goals)\n"
                "- forme_domicile, forme_exterieur (last 5 results: W/D/L)\n"
                "- h2h (head to head summary)\n"
                "- blessures (injuries/suspensions)\n"
                "- possession_moyenne, tirs_par_match, corners_par_match\n"
                "- classement (league position)\n"
                "Output ONLY valid JSON, no markdown."
            )
            
            response = await orch.vision_agent.provider.generate_vision(
                system_prompt="You are a sports stats OCR. Extract precisely.",
                user_text=stats_prompt,
                images=[dest],
                max_tokens=2048,
            )
            
            raw = response.content.strip()
            if raw.startswith("```"):
                raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0]
            
            try:
                stats = json.loads(raw)
            except json.JSONDecodeError:
                stats = {"raw_text": raw}
            
            match_name = f"{stats.get('equipe_domicile', '')} vs {stats.get('equipe_exterieur', '')}"
            if match_name.strip() != " vs ":
                orch._stats_cache = getattr(orch, '_stats_cache', {})
                
                # Fuzzy merge : chercher un match existant proche
                dom_new = (stats.get('equipe_domicile') or '').lower().strip()
                ext_new = (stats.get('equipe_exterieur') or '').lower().strip()
                merged = False
                for existing_key in list(orch._stats_cache.keys()):
                    if " vs " in existing_key:
                        parts = existing_key.split(" vs ", 1)
                        dom_ex = parts[0].lower().strip()
                        ext_ex = parts[1].lower().strip()
                        # Match si les noms sont très proches (1-2 lettres de diff)
                        dom_ok = (dom_new in dom_ex or dom_ex in dom_new or 
                                  (len(dom_new) > 4 and len(dom_ex) > 4 and 
                                   (dom_new[:5] == dom_ex[:5] or dom_new[-5:] == dom_ex[-5:])))
                        ext_ok = (ext_new in ext_ex or ext_ex in ext_new or
                                  (len(ext_new) > 4 and len(ext_ex) > 4 and
                                   (ext_new[:5] == ext_ex[:5] or ext_new[-5:] == ext_ex[-5:])))
                        if dom_ok and ext_ok:
                            # Fusionner : ajouter les champs non nuls du nouveau dans l'existant
                            existing = orch._stats_cache[existing_key]
                            for k, v in stats.items():
                                if v is not None and v != "" and (k not in existing or existing[k] is None or existing[k] == ""):
                                    existing[k] = v
                            logger.info("Stats fusionnées avec %s", existing_key)
                            merged = True
                            break
                
                if not merged:
                    orch._stats_cache[match_name] = stats
                    logger.info("Stats stockées pour %s", match_name)
            
            results.append(StatsUploadResponse(match=match_name, stats=stats, raw_text=raw[:500]))
        except Exception as e:
            logger.exception("Erreur extraction stats")
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)
    
    return results


@app.post("/api/analyze", response_model=AnalyseResponse)
async def analyze(request: AnalyseRequest):
    if not request.items:
        raise HTTPException(status_code=400, detail="Aucun item fourni")

    logger.info("Analyse lancee : %d items, target_odds=%s, multi_sel=%s",
                len(request.items), request.target_odds_enabled, request.multi_sel_par_match)

    try:
        orch = _get_orchestrator()

        # Regrouper par match avec gestion robuste de l'ordre inverse et fuzzy
        match_groups = {}
        for item in request.items:
            dom_raw = item.equipe_domicile.strip()
            ext_raw = item.equipe_exterieur.strip()
            
            # Creer une cle de match triee alphabetiquement pour fusionner A vs B et B vs A
            teams = sorted([dom_raw.lower(), ext_raw.lower()])
            mid_key = f"{teams[0]}||{teams[1]}"

            # Si le match existe dejà sous une autre forme, on fusionne
            found_key = None
            for existing_key in match_groups.keys():
                # Matching fuzzy simple : si l'une des cles est incluse ou tres proche
                if existing_key == mid_key or existing_key.replace(" ", "") == mid_key.replace(" ", ""):
                    found_key = existing_key
                    break
            
            if found_key:
                match_groups[found_key]["items"].append(item)
            else:
                match_groups[mid_key] = {
                    "dom": dom_raw,
                    "ext": ext_raw,
                    "competition": item.competition if item.competition != "Non visible" else "",
                    "items": [item],
                }

        all_analyses_1x2 = []
        all_analyses_multi = []
        all_opportunities = []

        for mid, group in match_groups.items():
            dom = group["dom"]
            ext = group["ext"]
            comp = group["competition"]
            match_name = f"{dom} vs {ext}"

            # Enrichissement (avec stats uploadées si dispo)
            logger.info("Enrichissement %s vs %s...", dom, ext)
            try:
                # Injecter les stats uploadées dans le contexte (matching fuzzy)
                stats_cache = getattr(orch, '_stats_cache', {})
                extra_context = {}
                # Chercher le match dans le cache avec fuzzy matching
                dom_lower = dom.lower().strip()
                ext_lower = ext.lower().strip()
                for cache_key, cache_stats in stats_cache.items():
                    if " vs " in cache_key:
                        cache_parts = cache_key.split(" vs ", 1)
                        cache_dom = cache_parts[0].lower().strip()
                        cache_ext = cache_parts[1].lower().strip()
                        # Match si les noms se contiennent mutuellement (tolérance OCR)
                        dom_match = (dom_lower in cache_dom or cache_dom in dom_lower or
                                     (len(dom_lower) > 4 and len(cache_dom) > 4 and 
                                      (dom_lower[:5] == cache_dom[:5] or dom_lower[-5:] == cache_dom[-5:])))
                        ext_match = (ext_lower in cache_ext or cache_ext in ext_lower or
                                     (len(ext_lower) > 4 and len(cache_ext) > 4 and
                                      (ext_lower[:5] == cache_ext[:5] or ext_lower[-5:] == cache_ext[-5:])))
                        if dom_match and ext_match:
                            extra_context = cache_stats
                            logger.info("Stats uploadees trouvees pour %s (cache: %s)", match_name, cache_key)
                            break
                
                enriched = await orch.enrichment_agent.enrich_match_full(
                    equipe_domicile=dom,
                    equipe_exterieur=ext,
                    competition=comp,
                )
                analyst_input = enriched.to_analyst_input()
                
                # Fusionner les stats uploadées
                if extra_context:
                    analyst_input["stats_uploadees"] = extra_context
                    logger.info("Stats uploadees injectees dans analyst_input pour %s", match_name)
            except Exception as e:
                logger.warning("Enrichissement echec %s: %s, fallback AnalystInput", match_name, e)
                from enrichment.match_context import AnalystInput
                analyst_input = AnalystInput(
                    equipe_domicile=dom, equipe_exterieur=ext,
                    competition=comp,
                )
                # Injecter les stats même en fallback
                if extra_context:
                    analyst_input.stats_uploadees = extra_context
                    logger.info("Stats uploadees injectees dans fallback AnalystInput pour %s", match_name)
                analyst_input = analyst_input.to_dict()

            # Recherche web autonome (supplémente les APIs — entre enrichissement et analyse)
            try:
                web_result = await orch.web_research.research(
                    equipe_domicile=dom,
                    equipe_exterieur=ext,
                    competition=comp,
                    existing_data=analyst_input,
                )
                if web_result and web_result.sources_visitees:
                    web_context = orch.web_research.to_analyst_context(web_result)
                    analyst_input["recherche_web"] = web_context
                    logger.info("Web research OK pour %s: %d sources, %d actualites",
                                match_name, len(web_result.sources_visitees), len(web_result.actualites))
                else:
                    logger.info("Web research pour %s: aucune donnee exploitable", match_name)
            except Exception as e:
                logger.warning("Web research echec pour %s: %s", match_name, e)

            # Analyse 1X2
            try:
                result_1x2 = await orch.analyste_1x2.analyze(analyst_input)
                all_analyses_1x2.append({
                    "match": match_name,
                    "victoire_domicile": result_1x2.probabilites.victoire_domicile,
                    "nul": result_1x2.probabilites.nul,
                    "victoire_exterieur": result_1x2.probabilites.victoire_exterieur,
                    "confiance": result_1x2.niveau_confiance,
                    "justification": result_1x2.justification,
                })
                logger.info("1X2 OK: %s", match_name)
            except Exception as e:
                logger.warning("1X2 echec %s: %s", match_name, e)

            # Analyse multi-marches
            try:
                dense = await orch.analyste_multi.analyze_dense(analyst_input)
                for est in dense.estimations:
                    all_analyses_multi.append({
                        "match": match_name,
                        "famille": est.famille,
                        "periode": est.periode,
                        "cible": est.cible,
                        "selection": est.selection,
                        "probabilite": est.probabilite,
                        "confiance": est.niveau_confiance,
                        "justification": est.justification,
                    })
                logger.info("Multi OK: %s (%d estimations)", match_name, len(dense.estimations))
            except Exception as e:
                logger.warning("Multi echec %s: %s", match_name, e)

                # Si recherche web a des cotes, on les ajoute aux opportunités
            if "recherche_web" in analyst_input:
                web_context = analyst_input["recherche_web"]
                odds_web = web_context.get("odds_web", {})
                # odds_web peut être un dict (format 1X2: {"1": 1.85, "X": 3.40}) ou une liste
                if isinstance(odds_web, dict) and odds_web:
                    for sel_name, sel_cote in odds_web.items():
                        if not isinstance(sel_cote, (int, float)):
                            continue
                        all_opportunities.append(Opportunity(
                            match_id=match_name,
                            marche="1x2_web",
                            selection={"1": "victoire_domicile", "X": "nul", "2": "victoire_exterieur"}.get(sel_name, sel_name),
                            cote=float(sel_cote),
                            probabilite_estimee=0.5,
                            probabilite_implicite=1.0 / float(sel_cote) if sel_cote > 0 else 0.5,
                            value=(0.5 * float(sel_cote)) - 1,
                            niveau_confiance_analyse="moyen",
                            niveau_confiance_extraction="eleve",
                            score_composite=0.5,
                        ))

            # Opportunites pour le coupon builder (existing BetPawa ones)
            from comparator.value_calculator import Opportunity
            for item in group["items"]:
                cote = item.cote
                proba = 0.5
                confiance = "moyen"

                for a in all_analyses_1x2:
                    if a.get("match") == match_name:
                        sel_map = {
                            "1": a["victoire_domicile"], "victoire_domicile": a["victoire_domicile"],
                            "x": a["nul"], "nul": a["nul"],
                            "2": a["victoire_exterieur"], "victoire_exterieur": a["victoire_exterieur"],
                        }
                        sel_key = item.selection.lower().replace(" ", "_")
                        proba = sel_map.get(sel_key, 0.5)
                        confiance = a.get("confiance", "moyen")
                        break

                for a in all_analyses_multi:
                    if a.get("match") == match_name and a.get("famille") == item.marche:
                        if a.get("selection") == item.selection:
                            proba = a.get("probabilite", 0.5)
                            confiance = a.get("confiance", "moyen")
                            break

                all_opportunities.append(Opportunity(
                    match_id=match_name, marche=item.marche, selection=item.selection,
                    cible=item.cible,
                    cote=cote, probabilite_estimee=proba,
                    probabilite_implicite=1.0 / cote if cote > 0 else 0.5,
                    value=(proba * cote) - 1,
                    niveau_confiance_analyse=confiance,
                    niveau_confiance_extraction=item.confiance,
                    niveau_risque_integrite="faible",
                ))

        # Coupon Builder
        coupons_raw = []
        builder_source = ""
        try:
            from coupon_builder.builder import CouponBuilderLLM

            competition_map = {
                g["dom"] + " vs " + g["ext"]: g["competition"]
                for g in match_groups.values()
            }

            builder_llm = CouponBuilderLLM(orch.provider, orch.config)
            if request.target_odds_enabled:
                builder_llm._target_cote = request.target_odds_value
                builder_llm._target_enabled = True
            else:
                builder_llm._target_enabled = False

            orch.coupon_builder.configure_bookmaker(
                {"une_selection_par_match": not request.multi_sel_par_match}
            )

            analyses_context = {}
            for g in match_groups.values():
                mn = g["dom"] + " vs " + g["ext"]
                analyses_context[mn] = {"1x2": {}, "multi": []}
            for a in all_analyses_1x2:
                if a["match"] in analyses_context:
                    analyses_context[a["match"]]["1x2"] = a
            for a in all_analyses_multi:
                if a["match"] in analyses_context:
                    analyses_context[a["match"]]["multi"].append(a)

            coupons_raw_ia = await builder_llm.build(
                all_opportunities, analyses_context, competition_map
            )

            if len(coupons_raw_ia) < 2:
                orch.coupon_builder.configure_bookmaker(
                    {"une_selection_par_match": not request.multi_sel_par_match}
                )
                coupons_raw_det = orch.coupon_builder.build(all_opportunities, competition_map)
                existing_profils = {c.profil_risque for c in coupons_raw_ia}
                for c in coupons_raw_det:
                    if c.profil_risque not in existing_profils:
                        coupons_raw_ia.append(c)
                builder_source = f"Bet Expert — {len(coupons_raw_ia)} coupons"
            else:
                builder_source = f"Bet Expert — {len(coupons_raw_ia)} coupons"
            coupons_raw = coupons_raw_ia
        except Exception as e:
            logger.warning("Coupon builder echec: %s", e)

        coupons = []
        for c in coupons_raw:
            coupons.append(CouponResponse(
                profil=c.profil_risque,
                cote_combinee=c.cote_combinee,
                probabilite_combinee=c.probabilite_combinee,
                value_coupon=c.value_coupon,
                nb_selections=len(c.selections),
                avertissement_proba=c.avertissement_proba,
                message_avertissement=c.message_avertissement or "",
                selections=[CouponSelection(
                    match=s.match_id, marche=s.marche,
                    selection=s.selection, cible=s.cible, cote=s.cote,
                ) for s in c.selections],
            ))

        logger.info("Analyse terminee: %d 1X2, %d multi, %d coupons",
                    len(all_analyses_1x2), len(all_analyses_multi), len(coupons))

        return AnalyseResponse(
            analyses_1x2=all_analyses_1x2,
            analyses_multi=all_analyses_multi,
            coupons=coupons,
            builder_source=builder_source,
        )

    except Exception as e:
        logger.exception("Erreur analyse")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/filter-invalid", response_model=ExtractResponse)
async def filter_invalid(request: AnalyseRequest):
    """Filtre simple base sur des regles heuristiques."""
    accepted = []
    rejected = []
    for item in request.items:
        sel = item.selection.lower().strip()
        # Filtrage basique pour retirer les stats/head-to-head
        is_invalid = False
        if '1:1' in sel or '0:1' in sel or '2:1' in sel or '3:0' in sel:
            is_invalid = True
        if not is_invalid:
            accepted.append(item)
        else:
            rejected.append({"uid": item.uid, "reason": f"Score detecte dans la selection: {sel}"})
    logger.info("Filtrage simple: %d acceptes, %d rejetes", len(accepted), len(rejected))
    return ExtractResponse(
        items=accepted,
        nb_matchs=len(set(it.match_id for it in accepted)),
        nb_items=len(accepted),
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8501, log_level="info")

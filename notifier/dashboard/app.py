"""Dashboard Streamlit v5 — Bet Expert."""

import asyncio
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

# Charger les variables d'environnement depuis .env
from dotenv import load_dotenv
_env_path = Path(__file__).resolve().parent.parent.parent / ".env"
load_dotenv(_env_path, override=True)

import streamlit as st
import pandas as pd
import logging
logger = logging.getLogger(__name__)

st.set_page_config(page_title="Bet Expert v5 — Dashboard", page_icon="⚽", layout="wide")


def _normalize_match_name(raw: str) -> str:
    """Normalise un nom de match pour le regroupement fuzzy."""
    if " vs " not in raw:
        return raw.strip()
    parts = raw.split(" vs ")
    dom = parts[0].strip().lower()
    ext = parts[-1].strip().lower()
    # Garder les 8 premiers caractères de chaque nom pour le matching fuzzy
    dom_key = dom[:8] if len(dom) > 4 else dom
    ext_key = ext[:8] if len(ext) > 4 else ext
    return f"{dom_key}||{ext_key}"


# =============================================================================
# Helpers d'affichage (doivent être définis avant l'UI)
# =============================================================================

def _periode_label(periode: str) -> str:
    labels = {
        "fin_de_match": "Fin de match", "1ere_mi_temps": "1ère MT",
        "2eme_mi_temps": "2ème MT", "intervalle_10min": "10 min",
    }
    return labels.get(periode, periode)


def _famille_label(famille: str) -> str:
    """Affiche un label lisible pour un marche. Dynamique : accepte tout nom."""
    f = famille.lower().strip()
    # Fallback: return the original name formatted nicely
    return famille.strip()


# =============================================================================
# Fonctions d'appel au pipeline (doivent être définies avant l'UI)
# =============================================================================

async def _run_extraction_batch(batch_paths):
    """Extrait un lot d'images et ajoute les résultats à st.session_state.extractions.
    
    Réutilise l'Orchestrator persistant pour garantir la cohérence des match_id
    entre les batches d'un même cycle d'extraction.
    """
    from orchestrator.scheduler import Orchestrator
    
    # Réutiliser ou créer l'Orchestrator (persistant entre batches)
    if "_orchestrator" not in st.session_state:
        st.session_state._orchestrator = Orchestrator()
    orch = st.session_state._orchestrator
    
    result = await orch.process_captures(batch_paths, cycle_id="dashboard", extract_only=True)
    
    existing = list(st.session_state.get("extractions", []))
    seen = set(
        (e["match_id"], e["marche"], e["selection"], round(e["cote"], 2))
        for e in existing
    )
    
    for match in result.matches:
        dom = (match.equipe_domicile_brut or "").strip()
        ext = (match.equipe_exterieur_brut or "").strip()
        if not dom or not ext:
            continue
        for ext_item in match.extractions:
            dedup = (match.match_id, ext_item.marche, ext_item.selection, round(ext_item.cote_extraite, 2))
            if dedup in seen:
                continue
            seen.add(dedup)
            uid = f"{match.match_id}_{len(existing)}"
            existing.append({
                "uid": uid, "match_id": match.match_id,
                "equipe_domicile": dom, "equipe_exterieur": ext,
                "competition": match.competition_brut or "Non visible",
                "marche": ext_item.marche,
                "periode": getattr(ext_item, "periode", "fin_de_match"),
                "cible": getattr(ext_item, "cible", None),
                "selection": ext_item.selection,
                "cote": ext_item.cote_extraite,
                "coup_envoi": match.coup_envoi or "Non visible",
                "confiance": ext_item.niveau_confiance_extraction,
            })
    
    st.session_state.extractions = existing


async def _run_analysis_dense():
    """Analyse dense v5 : 1 appel DeepSeek par match, toutes familles N1."""
    from orchestrator.scheduler import Orchestrator

    orch = Orchestrator()
    all_analyses = []

    # Regrouper les sélections par match
    match_groups: dict = {}
    for i, item in enumerate(st.session_state.extractions):
        item_uid = item.get("uid", str(i))
        if not st.session_state.get(f"ok_{item_uid}", True):
            continue
        # Utiliser match_id pour le groupement (PAS le nom d'équipe)
        # Ça évite les doublons quand l'OCR produit des variations du même nom
        mid = item.get("match_id", "")
        equipe_dom = item.get("equipe_domicile", st.session_state.get(f"equipe_domicile_{item_uid}", ""))
        equipe_ext = item.get("equipe_exterieur", st.session_state.get(f"equipe_exterieur_{item_uid}", ""))
        if not mid:
            mid = f"{equipe_dom}||{equipe_ext}"
        if mid not in match_groups:
            match_groups[mid] = {"dom": equipe_dom, "ext": equipe_ext, "match_id": mid, "items": []}
        # Garder le nom le plus long/complet
        if len(equipe_dom) > len(match_groups[mid]["dom"]):
            match_groups[mid]["dom"] = equipe_dom
        if len(equipe_ext) > len(match_groups[mid]["ext"]):
            match_groups[mid]["ext"] = equipe_ext
        match_groups[mid]["items"].append((item_uid, item))

    for key, group in match_groups.items():
        equipe_dom = group["dom"]
        equipe_ext = group["ext"]
        competition = group["items"][0][1].get("competition", "")

        # Étape 1 : Enrichissement (APIs + recherche web + Kalshi)
        with st.spinner(f"Enrichissement {equipe_dom} vs {equipe_ext}..."):
            enriched_data = await orch.enrichment_agent.enrich_match_full(
                equipe_domicile=equipe_dom,
                equipe_exterieur=equipe_ext,
                competition=competition,
            )
            # Recherche web dynamique (DeepSeek synthétise)
            try:
                web_info = await orch.web_research.research_match(
                    equipe_domicile=equipe_dom,
                    equipe_exterieur=equipe_ext,
                    competition=competition,
                )
                if web_info:
                    enriched_data.web_research = {
                        k: v for k, v in web_info.items() if not k.startswith("_")
                    }
                    if web_info.get("enjeu_match"):
                        enriched_data.enjeu = enriched_data.enjeu or web_info["enjeu_match"]
                    if web_info.get("blessures_absents"):
                        for b in web_info.get("blessures_absents", []):
                            if b not in enriched_data.effectif_domicile.blessures:
                                enriched_data.effectif_domicile.blessures.append(b)
                    if web_info.get("facteurs_cles"):
                        enriched_data.donnees_manquantes.append(
                            f"facteurs web: {'; '.join(web_info['facteurs_cles'][:3])}"
                        )
            except Exception as e:
                pass  # Silencieux : la recherche web est un bonus
            
            analyst_input = enriched_data.to_analyst_input()
            nb_web = len(enriched_data.web_research)
            nb_kalshi = len(enriched_data.kalshi_predictions)
            nb_odds = len(enriched_data.odds_comparison)
            st.caption(
                f"📊 Enrichi via {enriched_data.source} — "
                f"{len(enriched_data.forme_domicile.derniers_matchs)}+{len(enriched_data.forme_exterieur.derniers_matchs)} matchs, "
                f"{len(enriched_data.h2h)} H2H | "
                f"Web: {nb_web} champs, Kalshi: {nb_kalshi} predictions, Odds: {nb_odds} marchés"
            )

        # Étape 2 : Analyse 1X2
        try:
            result_1x2 = await orch.analyste_1x2.analyze(analyst_input)
            all_analyses.append({
                "match": f"{equipe_dom} vs {equipe_ext}", "marche": "1x2",
                "probabilites": {
                    "victoire_domicile": result_1x2.probabilites.victoire_domicile,
                    "nul": result_1x2.probabilites.nul,
                    "victoire_exterieur": result_1x2.probabilites.victoire_exterieur,
                },
                "confiance": result_1x2.niveau_confiance,
                "justification": result_1x2.justification,
            })
        except Exception as e:
            st.warning(f"Erreur 1X2 {equipe_dom} vs {equipe_ext} : {e}")

        # Étape 3 : Analyse dense multi-marchés (avec données enrichies)
        try:
            dense = await orch.analyste_multi.analyze_dense(analyst_input)
            for est in dense.estimations:
                all_analyses.append({
                    "match": f"{equipe_dom} vs {equipe_ext}", "marche": est.famille,
                    "famille": est.famille, "periode": est.periode, "cible": est.cible,
                    "selection": est.selection, "probabilite": est.probabilite,
                    "confiance": est.niveau_confiance, "justification": est.justification,
                })
            st.session_state.analyse_dense = dense.model_dump()
        except Exception as e:
            st.warning(f"Erreur analyse dense {equipe_dom} vs {equipe_ext} : {e}")

    st.session_state.analyses = all_analyses

    # Construire les opportunités pour le CouponBuilder
    from comparator.value_calculator import Opportunity
    opportunities = []
    competition_map = {}

    for i, item in enumerate(st.session_state.extractions):
        item_uid = item.get("uid", str(i))
        if not st.session_state.get(f"ok_{item_uid}", True):
            continue
        equipe_dom_val = st.session_state.get(f"equipe_domicile_{item_uid}", item.get("equipe_domicile",""))
        equipe_ext_val = st.session_state.get(f"equipe_exterieur_{item_uid}", item.get("equipe_exterieur",""))
        # Utiliser les noms déjà propagés dans l'item (plus fiables que session_state)
        equipe_dom_val = item.get("equipe_domicile", equipe_dom_val)
        equipe_ext_val = item.get("equipe_exterieur", equipe_ext_val)
        match_name = f"{equipe_dom_val} vs {equipe_ext_val}"
        cote = float(st.session_state.get(f"cote_{item_uid}", item.get("cote", 1.5)))
        marche = st.session_state.get(f"marche_{item_uid}", item.get("marche", ""))
        selection = st.session_state.get(f"selection_{item_uid}", item.get("selection", ""))
        
        proba = 0.5
        confiance = "moyen"
        found = False
        
        for a in all_analyses:
            if a.get("match", "") != match_name:
                continue
            
            # Cas 1: Marché 1X2 — utiliser les probabilités structurées
            if marche in ("1x2", "resultat") and a.get("marche") == "1x2":
                probs = a.get("probabilites", {})
                mapping = {
                    "victoire_domicile": probs.get("victoire_domicile", 0.5),
                    "1": probs.get("victoire_domicile", 0.5),
                    "nul": probs.get("nul", 0.5),
                    "x": probs.get("nul", 0.5),
                    "victoire_exterieur": probs.get("victoire_exterieur", 0.5),
                    "2": probs.get("victoire_exterieur", 0.5),
                }
                sel_key = selection.lower().replace(" ", "_")
                proba = mapping.get(sel_key, 0.5)
                confiance = a.get("confiance", "moyen")
                found = True
                break
            
            # Cas 2: Marché multi — correspondance exacte famille + sélection
            a_famille = a.get("famille", a.get("marche", ""))
            a_sel = a.get("selection", "")
            if a_famille == marche and a_sel == selection:
                proba = a.get("probabilite", 0.5)
                confiance = a.get("confiance", "moyen")
                found = True
                break
            
            # Cas 2b: Fuzzy matching (tolérance variations d'écriture)
            a_famille = a.get("famille", a.get("marche", ""))
            a_sel = a.get("selection", "")
            if a_famille == marche and not found:
                a_clean = a_sel.lower().replace(" ", "_").replace("-", "_").replace(".", "")
                s_clean = selection.lower().replace(" ", "_").replace("-", "_").replace(".", "")
                if a_clean == s_clean or a_clean in s_clean or s_clean in a_clean:
                    proba = a.get("probabilite", 0.5)
                    confiance = a.get("confiance", "moyen")
                    found = True
                    break
        
        if not found:
            st.caption(f"⚠️ Pas d'analyse trouvée pour {match_name} / {marche} / {selection}")

        opportunities.append(Opportunity(
            match_id=match_name, marche=marche, selection=selection,
            cote=cote, probabilite_estimee=proba, probabilite_implicite=1.0/cote,
            value=(proba * cote) - 1, niveau_confiance_analyse=confiance,
            niveau_confiance_extraction="eleve", niveau_risque_integrite="faible",
        ))
        competition_map[match_name] = item.get("competition", "")

    # === Coupon Builder IA (LLM) ===
    # Construire le contexte d'analyse pour le LLM
    analyses_context: dict = {}
    for a in all_analyses:
        match = a.get("match", "")
        # Normaliser le nom du match pour le regroupement
        match_key = _normalize_match_name(match)
        # Trouver la clé existante ou utiliser le nom normalisé
        existing = None
        for k in analyses_context:
            if _normalize_match_name(k) == match_key:
                existing = k
                break
        if existing:
            match = existing
        if match not in analyses_context:
            analyses_context[match] = {"1x2": {}, "multi": []}
        if a.get("marche") == "1x2":
            analyses_context[match]["1x2"] = a
        else:
            analyses_context[match]["multi"].append(a)

    from coupon_builder.builder import CouponBuilderLLM
    builder_llm = CouponBuilderLLM(orch.provider, orch.config)
    
    # Configurer l'objectif de cote si activé
    target_enabled = st.session_state.get("target_odds_enabled", False)
    if target_enabled:
        target_val = float(st.session_state.get("target_odds_value", 5.0))
        orch.coupon_builder.configure_target(True, target_val)
        builder_llm._target_cote = target_val
        builder_llm._target_enabled = True
        # Injecter dans le contexte LLM ET dans les opportunités
        for match_name in analyses_context:
            if isinstance(analyses_context[match_name], dict):
                analyses_context[match_name]["_target_odds"] = target_val
        logger.info("Target odds enabled: %.2f", target_val)
    else:
        builder_llm._target_enabled = False

    # Configurer multi-sélection
    multi_sel = st.session_state.get("multi_sel_par_match", False)
    orch.coupon_builder.configure_bookmaker({"une_selection_par_match": not multi_sel})
    if multi_sel:
        for match_name in analyses_context:
            if isinstance(analyses_context[match_name], dict):
                analyses_context[match_name]["_allow_multi"] = True
    logger.info("Multi-sel: %s", multi_sel)


    
    coupons_raw = await builder_llm.build(opportunities, analyses_context, competition_map)

    # Indiquer la source du builder (toujours visible)
    ia_count = len(coupons_raw)
    det_count = 0
    
    if ia_count < 2:
        st.warning("⚠️ Coupon Builder IA a produit peu de coupons — complété par l'algorithme déterministe")
        orch.coupon_builder.configure_bookmaker({"une_selection_par_match": not st.session_state.get("multi_sel_par_match", False)})
        coupons_raw_det = orch.coupon_builder.build(opportunities, competition_map)
        det_count = len(coupons_raw_det)
        # Fusionner
        existing_profils = {c.profil_risque for c in coupons_raw}
        for c in coupons_raw_det:
            if c.profil_risque not in existing_profils:
                coupons_raw.append(c)
        st.session_state._coupon_builder_source = f"Mixte — IA: {ia_count} coupons, Déterministe: {det_count} coupons"
    elif ia_count >= 3:
        st.session_state._coupon_builder_source = f"🤖 IA (DeepSeek V4 Pro) — {ia_count} coupons"
    else:
        st.session_state._coupon_builder_source = f"🤖 IA ({ia_count} coupons) + compléments déterministes"
        orch.coupon_builder.configure_bookmaker({"une_selection_par_match": not st.session_state.get("multi_sel_par_match", False)})
        coupons_raw_det = orch.coupon_builder.build(opportunities, competition_map)
        existing_profils = {c.profil_risque for c in coupons_raw}
        for c in coupons_raw_det:
            if c.profil_risque not in existing_profils:
                coupons_raw.append(c)

    st.session_state.coupons = []
    for c in coupons_raw:
        st.session_state.coupons.append({
            "profil": c.profil_risque,
            "cote_combinee": c.cote_combinee,
            "probabilite_combinee": c.probabilite_combinee,
            "value_coupon": c.value_coupon,
            "nb_selections": len(c.selections),
            "avertissement_proba": c.avertissement_proba,
            "message_avertissement": c.message_avertissement,
            "selections": [{
                "match": s.match_id, "marche": s.marche,
                "selection": s.selection, "cote": s.cote,
            } for s in c.selections],
        })


def _apply_non_name_fields():
    """Lit les widgets NON-nom et les applique aux items.
    Les noms d'equipe sont geres par la propagation automatique avec debounce."""
    if not st.session_state.extractions:
        return
    for item in st.session_state.extractions:
        uid = item.get("uid", "")
        if not uid:
            continue
        for key in ("marche", "selection", "competition", "periode", "cible", "confiance", "coup_envoi"):
            wkey = f"{key}_{uid}"
            wval = st.session_state.get(wkey)
            if wval is not None and str(wval) != str(item.get(key, "")):
                item[key] = str(wval)
        wkey_c = f"cote_{uid}"
        wval_c = st.session_state.get(wkey_c)
        if wval_c is not None:
            try:
                item["cote"] = float(wval_c)
            except (ValueError, TypeError):
                pass
    for item in st.session_state.extractions:
        ek = f"{item.get('equipe_domicile','')}||{item.get('equipe_exterieur','')}"
        comp_key = f"comp_{ek}"
        new_comp = st.session_state.get(comp_key)
        if new_comp:
            item["competition"] = str(new_comp)

def _apply_all_edits():
    _apply_non_name_fields()

# =============================================================================
# Session State
# =============================================================================
for key, default in [
    ("extractions", []), ("confirmed", []), ("analyses", None),
    ("coupons", []), ("pipeline_result", None),
    ("target_odds_enabled", False), ("target_odds_value", 5.0),
    ("analyse_dense", None),
    ("multi_sel_par_match", False)
]:
    if key not in st.session_state:
        st.session_state[key] = default

# === PROPAGATION IMMÉDIATE DES NOMS D'ÉQUIPES (par match_id) ===
# Les widgets text_input stockent leur valeur dans st.session_state.
# On détecte les changements et on propage immédiatement par match_id.
if st.session_state.extractions:
    for item in st.session_state.extractions:
        uid = item.get("uid", "")
        if not uid:
            continue
        dom_key = f"equipe_domicile_{uid}"
        ext_key = f"equipe_exterieur_{uid}"
        w_dom = str(st.session_state.get(dom_key, "") or "")
        w_ext = str(st.session_state.get(ext_key, "") or "")
        if w_dom and w_dom != str(item.get("equipe_domicile", "") or ""):
            mid = item.get("match_id", "")
            if mid:
                for it in st.session_state.extractions:
                    if it.get("match_id") == mid:
                        it["equipe_domicile"] = w_dom
        if w_ext and w_ext != str(item.get("equipe_exterieur", "") or ""):
            mid = item.get("match_id", "")
            if mid:
                for it in st.session_state.extractions:
                    if it.get("match_id") == mid:
                        it["equipe_exterieur"] = w_ext

# =============================================================================
# Sidebar
# =============================================================================
with st.sidebar:
    st.title("⚽ Bet Expert v5")
    st.caption("DeepSeek V4 Pro · Shin · Dense")
    st.divider()
    st.metric("Sélections", len(st.session_state.extractions))
    st.metric("Analyses", len(st.session_state.analyses or []))
    st.metric("Coupons", len(st.session_state.coupons))

    st.divider()
    st.subheader("🎯 Cote cible")
    target_on = st.checkbox("Activer", value=st.session_state.target_odds_enabled)
    st.session_state.target_odds_enabled = target_on
    if target_on:
        st.session_state.target_odds_value = st.number_input(
            "Cote combinée cible", min_value=1.5, max_value=50.0,
            value=st.session_state.target_odds_value, step=0.5)
        st.caption(f"Objectif ~{st.session_state.target_odds_value}")

    st.divider()
    st.subheader("🔄 Options coupon")
    multi_sel = st.checkbox(
        "Plusieurs sélections par match",
        value=st.session_state.multi_sel_par_match,
        help="Activé : permet plusieurs sélections du même match dans un coupon (exploration). Désactivé : 1 sélection par match."
    )
    st.session_state.multi_sel_par_match = multi_sel
    if multi_sel:
        st.caption("⚠️ Mode exploration — les coupons peuvent contenir plusieurs sélections du même match.")

    st.divider()
    if st.button("🔄 Nouveau cycle", use_container_width=True):
        for k in ["extractions", "confirmed", "analyses", "coupons", "pipeline_result", "analyse_dense", "_orchestrator"]:
            st.session_state[k] = [] if k not in ("analyses", "analyse_dense", "_orchestrator") else (None if k != "_orchestrator" else None)
        st.rerun()

# =============================================================================
# Onglets
# =============================================================================
tab1, tab2, tab3 = st.tabs(["📤 Upload & Extraction", "✅ Confirmation", "📊 Analyses & Coupons"])

# ─── Onglet 1 : Upload & Extraction ───
with tab1:
    st.header("Upload de captures d'écran")
    st.caption("Prenez vos captures sur betpawa. DeepSeek V4 extrait équipes, marché, période, cible et cote.")

    uploaded_files = st.file_uploader(
        "Sélectionnez vos captures (PNG, JPEG)", type=["png", "jpg", "jpeg", "webp"],
        accept_multiple_files=True,
    )

    if uploaded_files:
        st.info(f"📤 {len(uploaded_files)} capture(s) prête(s) — ~15-20s par image")
        if st.button("🔍 Extraire", type="primary", use_container_width=True):
            # Sauvegarder les fichiers temporaires
            paths = []
            for uf in uploaded_files:
                with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as tmp:
                    tmp.write(uf.getbuffer())
                    paths.append(tmp.name)
            st.session_state._extract_paths = paths
            st.session_state._extract_batch = 0
            st.session_state._extract_done = False
            st.rerun()
    
    # Traitement par lot (progression visible)
    if st.session_state.get("_extract_paths") and not st.session_state.get("_extract_done"):
        paths = st.session_state._extract_paths
        batch_size = 3
        batch_start = st.session_state.get("_extract_batch", 0)
        total = len(paths)
        
        if batch_start < total:
            batch = paths[batch_start:batch_start + batch_size]
            progress_bar = st.progress(batch_start / total)
            status_text = st.empty()
            status_text.write(f"⏳ Extraction lot {batch_start//batch_size + 1}/{(total + batch_size - 1)//batch_size} ({batch_start+1}-{min(batch_start+batch_size, total)} sur {total})")
            
            with st.spinner(f"Extraction de {len(batch)} images..."):
                try:
                    asyncio.run(_run_extraction_batch(batch))
                except Exception as e:
                    st.error(f"Erreur lot {batch_start}: {e}")
            
            st.session_state._extract_batch = batch_start + batch_size
            st.rerun()
        else:
            progress_bar = st.progress(1.0)
            st.success(f"✅ {len(st.session_state.extractions)} sélections extraites — passez à l'onglet Confirmation")
            st.session_state._extract_done = True
            # Nettoyer les fichiers temporaires
            for p in paths:
                try:
                    os.unlink(p)
                except OSError:
                    pass
            st.session_state._extract_paths = None

            # Ajout manuel (fonctionne sans API vision)
            st.divider()
            st.subheader("📝 Ou ajouter manuellement")
            with st.form("add_manual"):
                c1, c2 = st.columns(2)
                dom = c1.text_input("Équipe domicile")
                ext = c2.text_input("Équipe extérieur")
                c3, c4, c5 = st.columns(3)
                marche = c3.selectbox("Marché", ["resultat","total_buts","btts","cartons","cage_inviolee","buteur_passeur","double_chance"])
                sel = c4.text_input("Sélection", "victoire_domicile")
                cote = c5.number_input("Cote", 1.01, 100.0, 1.85, 0.01)
                if st.form_submit_button("➕ Ajouter"):
                    if dom and ext:
                        import uuid
                        uid = f"manual_{uuid.uuid4().hex[:8]}"
                        st.session_state.extractions.append({
                            "uid": uid, "match_id": uid,
                            "equipe_domicile": dom, "equipe_exterieur": ext,
                            "competition": "", "marche": marche, "periode": "fin_de_match",
                            "cible": None, "selection": sel, "cote": cote,
                            "coup_envoi": "", "confiance": "moyen",
                        })
                        st.success(f"Ajouté : {dom} vs {ext} — {marche}")
                        st.rerun()

    if st.session_state.extractions:
        st.subheader(f"📋 {len(st.session_state.extractions)} sélections extraites")
        for i, item in enumerate(st.session_state.extractions):
            # Utiliser uid pour un identifiant stable
            item_uid = item.get("uid", str(i))
            periode_label = _periode_label(item.get("periode", "fin_de_match"))
            cible_str = f" · {item.get('cible', '')}" if item.get("cible") else ""
            with st.expander(
                f"#{i+1} {item.get('equipe_domicile','?')} vs {item.get('equipe_exterieur','?')} "
                f"— {item.get('marche','?')}{cible_str} ({periode_label})",
                expanded=False
            ):
                cols = st.columns(4)
                cols[0].metric("Cote", item.get("cote", "N/A"))
                cols[1].metric("Marché", item.get("marche", "N/A"))
                cols[2].metric("Période", periode_label)
                cols[3].metric("Confiance", item.get("confiance", "N/A"))
                if item.get("cible"):
                    st.caption(f"Cible : {item['cible']}")
                st.caption(f"Compétition : {item.get('competition', '?')} | Coup d'envoi : {item.get('coup_envoi', '?')}")

# ─── Onglet 2 : Confirmation (flexible par match) ───
with tab2:
    st.header("Confirmation & Correction")
    
    if not st.session_state.extractions:
        st.warning("Ajoutez d'abord des sélections (onglet 1).")
    else:
        # Liste des types de marchés connus pour les dropdowns
        MARCHE_TYPES_BASE = [
            "resultat", "double_chance", "handicap_asiatique", "handicap_3_choix",
            "total_buts", "btts", "cartons", "cage_inviolee", "buteur_passeur",
            "score_exact", "nombre_exact_buts", "marche_combine", "multiscores",
        ]
        PERIODE_TYPES = ["fin_de_match", "1ere_mi_temps", "2eme_mi_temps", "intervalle_10min"]
        CONFIANCE_TYPES = ["eleve", "moyen", "faible"]
        
        # =====================================================================
        # ÉDITEUR MAÎTRE PAR MATCH
        # =====================================================================
        st.subheader("✏️ Éditeur rapide par match")
        st.caption("Noms d'équipe et compétition — les changements se propagent à toutes les sélections du match.")
        
        matchs_uniques: dict = {}
        for item in st.session_state.extractions:
            mid = item.get("match_id", "")
            if not mid:
                continue
            if mid not in matchs_uniques:
                matchs_uniques[mid] = item
        
        for mid, item in matchs_uniques.items():
            dom_actuel = item.get("equipe_domicile", "?")
            ext_actuel = item.get("equipe_exterieur", "?")
            comp_actuel = item.get("competition", "")
            if comp_actuel in ("Non visible", "None", "null", "", None):
                comp_actuel = ""
            
            c1, c2, c3, c4 = st.columns([2, 2, 1.5, 0.8])
            new_dom = c1.text_input("Domicile", value=dom_actuel, key=f"master_dom_{mid}", placeholder="Équipe domicile", label_visibility="collapsed")
            new_ext = c2.text_input("Extérieur", value=ext_actuel, key=f"master_ext_{mid}", placeholder="Équipe extérieur", label_visibility="collapsed")
            new_comp = c3.text_input("Compétition", value=comp_actuel, key=f"master_comp_{mid}", placeholder="ex: Premier League", label_visibility="collapsed")
            nb_items = sum(1 for it in st.session_state.extractions if it.get("match_id") == mid)
            c4.metric("Sél.", nb_items)
            
            # Propagation inconditionnelle
            for it in st.session_state.extractions:
                if it.get("match_id") == mid:
                    if new_dom:
                        it["equipe_domicile"] = new_dom
                    if new_ext:
                        it["equipe_exterieur"] = new_ext
                    if new_comp:
                        it["competition"] = new_comp
        
        st.divider()
        
        # =====================================================================
        # TABLEAU DES SÉLECTIONS PAR MATCH (style BetPawa — refonte V6)
        # =====================================================================
        st.subheader("📋 Sélections par match")
        st.caption("Présentation style BetPawa pour une transition fluide. Cochez pour inclure, éditez les cotes.")
        
        # Style CSS BetPawa
        st.markdown("""
        <style>
        .bp-match-header {
            background: linear-gradient(135deg, #1a472a 0%, #2d8a4e 100%);
            border-radius: 8px 8px 0 0;
            padding: 12px 16px;
            color: white;
        }
        .bp-match-header h3 { color: white !important; margin: 0; font-size: 1.1rem; }
        .bp-match-header .bp-meta { opacity: 0.85; font-size: 0.8rem; }
        .bp-marche-card {
            background: #f8faf8;
            border: 1px solid #d4e8d4;
            border-radius: 6px;
            margin-bottom: 8px;
            overflow: hidden;
        }
        .bp-marche-title {
            background: #e8f5e9;
            padding: 6px 12px;
            font-weight: 600;
            font-size: 0.85rem;
            color: #1a472a;
            border-bottom: 1px solid #c8e6c9;
        }
        .bp-selection-row {
            display: flex;
            align-items: center;
            padding: 6px 12px;
            border-bottom: 1px solid #e0f0e0;
        }
        .bp-selection-row:last-child { border-bottom: none; }
        .bp-sel-name { flex: 2; font-size: 0.85rem; color: #333; }
        .bp-sel-odd {
            flex: 1;
            text-align: right;
            font-weight: 700;
            font-size: 0.9rem;
            color: #1a472a;
        }
        .bp-sel-odd input { text-align: right !important; font-weight: 700 !important; }
        </style>
        """, unsafe_allow_html=True)
        
        by_match: dict = {}
        for item in st.session_state.extractions:
            mid = item.get("match_id", "unknown")
            if mid not in by_match:
                by_match[mid] = []
            by_match[mid].append(item)
        
        for mid, items in by_match.items():
            dom = items[0].get("equipe_domicile", "?")
            ext = items[0].get("equipe_exterieur", "?")
            comp = items[0].get("competition", "")
            if comp in ("Non visible", "None", "null", ""):
                comp = ""
            coup_envoi = items[0].get("coup_envoi", "")
            if coup_envoi in ("Non visible", "None", "null", ""):
                coup_envoi = ""
            n_ok = sum(1 for it in items if st.session_state.get(f"ok_{it.get('uid','')}", True))
            n_combined = sum(1 for it in items if it.get("marche") == "marche_combine")
            
            # ── Match Header Card (BetPawa style) ──
            with st.container():
                # Entête du match (barre verte)
                meta_parts = []
                if coup_envoi:
                    meta_parts.append(f"🕐 {coup_envoi}")
                if comp:
                    meta_parts.append(f"🏆 {comp}")
                meta_str = " · ".join(meta_parts)
                
                st.markdown(f"""
                <div class="bp-match-header">
                    <h3>⚽ {dom} vs {ext}</h3>
                    <div class="bp-meta">{meta_str} — {len(items)} sélections · {n_ok} actives</div>
                </div>
                """, unsafe_allow_html=True)
                
                st.session_state.pop(f"_bulk_ok_{mid}", None)
                
                                # Grouper par marche (nom reel BetPawa)
                by_marche: dict = {}
                for it in items:
                    m = it.get("marche", "autre")
                    if m not in by_marche:
                        by_marche[m] = []
                    by_marche[m].append(it)
                
                for marche_nom, marche_items in by_marche.items():
                    is_combined = " et " in marche_nom.lower()
                    badge = " [COMBINE]" if is_combined else ""
                    
                    unique_sels = list(dict.fromkeys(it.get("selection", "?") for it in marche_items))
                    by_cible: dict = {}
                    for it in marche_items:
                        c = it.get("cible") or "-"
                        if c not in by_cible: by_cible[c] = {s: None for s in unique_sels}
                        by_cible[c][it.get("selection")] = it.get("cote")
                    
                    st.markdown(f"**{marche_nom}{badge}**")
                    df = pd.DataFrame.from_dict(by_cible, orient='index')
                    
                    edited_df = st.data_editor(
                        df,
                        column_config={c: st.column_config.NumberColumn(c, format="%.2f") for c in unique_sels},
                        use_container_width=True
                    )
                    
                    for cible, row in edited_df.iterrows():
                        for sel, new_cote in row.items():
                            for it in marche_items:
                                if it.get("cible", "-") == cible and it.get("selection") == sel:
                                    if new_cote and abs(float(new_cote) - float(it.get("cote", 0))) > 0.001:
                                        it["cote"] = float(new_cote)

                # Actions par match (footer)
                csel1, csel2, _, _ = st.columns([0.4, 0.4, 2.5, 0.7])
                if csel1.button("✅ Tout", key=f"all_ok_{mid}", use_container_width=True):
                    st.session_state[f"_bulk_ok_{mid}"] = True
                    st.rerun()
                if csel2.button("❌ Aucun", key=f"none_ok_{mid}", use_container_width=True):
                    st.session_state[f"_bulk_ok_{mid}"] = False
                    st.rerun()
                st.markdown("<br>", unsafe_allow_html=True)
        
        st.divider()
        
        # =====================================================================
        # BOUTONS D'ACTION
        # =====================================================================
        col1, col2 = st.columns([1, 1])
        if col1.button("💾 Appliquer les modifications", type="secondary", use_container_width=True):
            _apply_non_name_fields()
            st.success("Modifications appliquées")
            st.rerun()
        
        if col2.button("✅ Confirmer & Lancer l'analyse dense", type="primary", use_container_width=True):
            _apply_non_name_fields()
            with st.spinner("Enrichissement + Analyse dense DeepSeek..."):
                asyncio.run(_run_analysis_dense())
            st.success(f"{len(st.session_state.analyses or [])} marchés analysés")
            st.rerun()
with tab3:
    st.header("Résultats d'analyse")

    if not st.session_state.analyses:
        st.info("Lancez l'analyse depuis l'onglet Confirmation.")
    else:
        analyses_1x2 = [a for a in st.session_state.analyses if a.get("marche") == "1x2"]
        analyses_multi = [a for a in st.session_state.analyses 
                         if a.get("marche") != "1x2" 
                         and a.get("famille", a.get("marche", "")) != "resultat"]

        if analyses_1x2:
            st.subheader("📈 Résultat 1X2")
            # Grouper par match (fuzzy)
            by_fuzzy_1x2: dict = {}
            for a in analyses_1x2:
                raw = a.get("match", "?")
                fuzzy_key = _normalize_match_name(raw)
                if fuzzy_key not in by_fuzzy_1x2:
                    by_fuzzy_1x2[fuzzy_key] = {"name": raw.strip(), "items": []}
                by_fuzzy_1x2[fuzzy_key]["items"].append(a)
            
            for fuzzy_key, group in by_fuzzy_1x2.items():
                match_name = group["name"]
                st.markdown(f"**{match_name}**")
                for a in group["items"]:
                    with st.container():
                        c1, c2, c3, c4 = st.columns(4)
                        c1.metric("Domicile", f"{a['probabilites'].get('victoire_domicile', 0):.0%}")
                        c2.metric("Nul", f"{a['probabilites'].get('nul', 0):.0%}")
                        c3.metric("Extérieur", f"{a['probabilites'].get('victoire_exterieur', 0):.0%}")
                        c4.metric("Confiance", a.get("confiance", "?"))
                        with st.expander("Justification"):
                            st.write(a.get("justification", ""))

        if analyses_multi:
            st.subheader("📊 Analyse dense multi-marchés")
            # Grouper par MATCH avec fuzzy matching
            by_fuzzy: dict = {}  # fuzzy_key -> {"name": display_name, "items": []}
            for a in analyses_multi:
                raw = a.get("match", "?")
                fuzzy_key = _normalize_match_name(raw)
                if fuzzy_key not in by_fuzzy:
                    by_fuzzy[fuzzy_key] = {"name": raw.strip(), "items": []}
                by_fuzzy[fuzzy_key]["items"].append(a)

            for fuzzy_key, group in by_fuzzy.items():
                match_name = group["name"]
                match_items = group["items"]
                st.markdown(f"### {match_name}")
                by_famille: dict = {}
                for a in match_items:
                    famille = a.get("famille", a.get("marche", "?"))
                    if famille not in by_famille:
                        by_famille[famille] = []
                    by_famille[famille].append(a)

                for famille, items in by_famille.items():
                    with st.expander(f"{_famille_label(famille)} — {len(items)} estimations", expanded=(famille == "total_buts")):
                        for item in items:
                            periode = _periode_label(item.get("periode", "fin_de_match"))
                            cible = item.get("cible", "")
                            cible_str = f" ({cible})" if cible else ""
                            st.caption(f"{periode}{cible_str}")
                            if "probabilite" in item:
                                conf = item.get('confiance', '?')
                                st.metric(
                                    f"{item.get('selection', '?')}",
                                    f"{item['probabilite']:.0%}",
                                    help=f"Confiance: {conf}"
                                )

    if st.session_state.coupons:
        st.divider()
        st.subheader("🎫 Coupons proposés")
        # Indiquer la source du builder (IA vs déterministe)
        builder_source = st.session_state.get("_coupon_builder_source", "IA (DeepSeek)")
        st.caption(f"🤖 Builder : {builder_source}")
        
        for i, coupon in enumerate(st.session_state.coupons):
            with st.container():
                proba = coupon.get("probabilite_combinee", 0)
                averti = coupon.get("avertissement_proba", False) or (proba < 0.5)
                profil = coupon.get('profil', '?')
                emoji = {'prudent': '🛡️', 'equilibre': '⚖️', 'audacieux': '🚀'}.get(profil, '')
                st.markdown(f"#### {emoji} Coupon {i+1} — **{profil}**")
                if averti:
                    st.warning(coupon.get("message_avertissement", f"⚠️ Probabilité combinée : {proba:.1%}"))
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Cote combinée", f"{coupon.get('cote_combinee', 0):.2f}")
                c2.metric("Probabilité combinée", f"{proba:.1%}", help="Produit des probabilités individuelles — diminue avec le nombre de sélections")
                c3.metric("Value attendue", f"{coupon.get('value_coupon', 0):.3f}", help="(Probabilité × Cote) - 1. Positif = edge théorique")
                c4.metric("Sélections", coupon.get('nb_selections', 0))
                st.caption("---")
                for sel in coupon.get("selections", []):
                    st.caption(
                        f"• **{sel.get('match','?')}** — {sel.get('marche','?')}"
                        f" : {sel.get('selection','?')} @{sel.get('cote','?')}"
                    )
        st.divider()
        st.success("💡 Vérifiez ces coupons sur betpawa avant de miser. L'application ne mise jamais automatiquement.")
        st.caption(
            "⚠️ La probabilité combinée est le produit des probabilités individuelles. "
            "Ajouter des sélections diminue la probabilité de gain du ticket entier."
        )

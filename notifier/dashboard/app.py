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

st.set_page_config(page_title="Bet Expert v5 — Dashboard", page_icon="⚽", layout="wide")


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
    labels = {
        "resultat": "🏆 Résultat 1X2", "double_chance": "🎲 Double chance",
        "handicap_3_choix": "📐 Handicap 3 choix", "handicap_asiatique": "📐 Handicap asiatique",
        "total_buts": "⚽ Total buts", "btts": "🤝 Les 2 équipes marquent",
        "cartons": "🟨 Cartons", "cage_inviolee": "🧤 Cage inviolée",
        "buteur_passeur": "👤 Buteur/Passeur",
    }
    return labels.get(famille, famille)


# =============================================================================
# Fonctions d'appel au pipeline (doivent être définies avant l'UI)
# =============================================================================

async def _run_extraction(uploaded_files):
    """Extraction vision via l'orchestrateur (parallèle, 5 images à la fois)."""
    from orchestrator.scheduler import Orchestrator

    paths = []
    for uf in uploaded_files:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as tmp:
            tmp.write(uf.getbuffer())
            paths.append(tmp.name)

    try:
        orch = Orchestrator()
        result = await orch.process_captures(paths, cycle_id="dashboard", extract_only=True)

        extractions = []
        seen = set()  # Dédoublonnage
        for match in result.matches:
            # Valider que les noms d'équipes sont présents
            dom = (match.equipe_domicile_brut or "").strip()
            ext = (match.equipe_exterieur_brut or "").strip()
            if not dom or not ext:
                continue  # Skip les matchs sans équipes identifiées
            for ext_item in match.extractions:
                # Dédoublonnage : (match_id, marche, selection, cote)
                dedup_key = (
                    match.match_id,
                    ext_item.marche,
                    ext_item.selection,
                    round(ext_item.cote_extraite, 2),
                )
                if dedup_key in seen:
                    continue
                seen.add(dedup_key)
                # Générer un uid stable pour le tracking dans la confirmation
                uid = f"{match.match_id}_{len(extractions)}"
                extractions.append({
                    "uid": uid,
                    "match_id": match.match_id,
                    "equipe_domicile": dom,
                    "equipe_exterieur": ext,
                    "competition": match.competition_brut or "Non visible",
                    "marche": ext_item.marche,
                    "periode": getattr(ext_item, "periode", "fin_de_match"),
                    "cible": getattr(ext_item, "cible", None),
                    "selection": ext_item.selection,
                    "cote": ext_item.cote_extraite,
                    "coup_envoi": match.coup_envoi or "Non visible",
                    "confiance": ext_item.niveau_confiance_extraction,
                })
        st.session_state.extractions = extractions
        st.session_state.pipeline_result = result
    finally:
        for p in paths:
            try:
                os.unlink(p)
            except OSError:
                pass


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
        equipe_dom = st.session_state.get(f"equipe_domicile_{item_uid}", item.get("equipe_domicile", ""))
        equipe_ext = st.session_state.get(f"equipe_exterieur_{item_uid}", item.get("equipe_exterieur", ""))
        key = f"{equipe_dom}||{equipe_ext}"
        if key not in match_groups:
            match_groups[key] = {"dom": equipe_dom, "ext": equipe_ext, "items": []}
        match_groups[key]["items"].append((item_uid, item))

    for key, group in match_groups.items():
        equipe_dom = group["dom"]
        equipe_ext = group["ext"]
        competition = group["items"][0][1].get("competition", "")

        # Étape 1 : Enrichissement (données réelles via API-Football ou mock)
        with st.spinner(f"Enrichissement {equipe_dom} vs {equipe_ext}..."):
            enriched_data = await orch.enrichment_agent.enrich_match_full(
                equipe_domicile=equipe_dom,
                equipe_exterieur=equipe_ext,
                competition=competition,
            )
            analyst_input = enriched_data.to_analyst_input()
            st.caption(f"📊 Enrichi via {enriched_data.source} — "
                       f"{len(enriched_data.forme_domicile.derniers_matchs)}+{len(enriched_data.forme_exterieur.derniers_matchs)} matchs, "
                       f"{len(enriched_data.h2h)} H2H")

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
        if match not in analyses_context:
            analyses_context[match] = {"1x2": {}, "multi": []}
        if a.get("marche") == "1x2":
            analyses_context[match]["1x2"] = a
        else:
            analyses_context[match]["multi"].append(a)

    from coupon_builder.builder import CouponBuilderLLM
    builder_llm = CouponBuilderLLM(orch.provider, orch.config)
    coupons_raw = await builder_llm.build(opportunities, analyses_context, competition_map)

    # Fallback : si le LLM échoue, utiliser l'algo déterministe
    if not coupons_raw:
        st.warning("⚠️ Coupon Builder IA a échoué — fallback sur l'algorithme déterministe")
        orch.coupon_builder.configure_bookmaker({"une_selection_par_match": True})
        coupons_raw = orch.coupon_builder.build(opportunities, competition_map)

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


# =============================================================================
# Session State
# =============================================================================
for key, default in [
    ("extractions", []), ("confirmed", []), ("analyses", None),
    ("coupons", []), ("pipeline_result", None),
    ("target_odds_enabled", False), ("target_odds_value", 5.0),
    ("analyse_dense", None),
]:
    if key not in st.session_state:
        st.session_state[key] = default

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
    if st.button("🔄 Nouveau cycle", use_container_width=True):
        for k in ["extractions", "confirmed", "analyses", "coupons", "pipeline_result", "analyse_dense"]:
            st.session_state[k] = [] if k != "analyses" and k != "analyse_dense" else None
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
            with st.spinner(f"⏳ Extraction de {len(uploaded_files)} images... (patience, ~2-3 min pour 40 images)"):
                try:
                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                    loop.run_until_complete(_run_extraction(uploaded_files))
                    loop.close()
                except Exception as e:
                    st.error(f"Erreur extraction: {e}")
            n = len(st.session_state.extractions)
            if n > 0:
                st.success(f"✅ {n} sélections extraites — passez à l'onglet Confirmation")
            else:
                st.error("❌ Aucune donnée extraite. Vérifiez les images ou ajoutez manuellement.")
            st.rerun()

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

# ─── Onglet 2 : Confirmation (dynamique) ───
with tab2:
    st.header("Confirmation & Correction")
    st.caption("Vérifiez et corrigez les données avant analyse. Tous les champs extraits sont éditables.")

    if not st.session_state.extractions:
        st.warning("Ajoutez d'abord des sélections (onglet 1).")
    else:
        for i, item in enumerate(st.session_state.extractions):
            item_uid = item.get("uid", str(i))
            with st.expander(
                f"#{i+1} {item.get('equipe_domicile','?')} vs {item.get('equipe_exterieur','?')} — "
                f"{item.get('marche','?')} | {item.get('selection','?')} @{item.get('cote','?')}",
                expanded=(i == 0)
            ):
                # Chaque champ de l'extraction devient éditable
                fields = [
                    ("equipe_domicile", "Équipe domicile"),
                    ("equipe_exterieur", "Équipe extérieur"),
                    ("marche", "Marché"),
                    ("selection", "Sélection"),
                    ("cote", "Cote"),
                    ("competition", "Compétition"),
                    ("periode", "Période"),
                    ("cible", "Cible"),
                    ("confiance", "Confiance extraction"),
                    ("coup_envoi", "Coup d'envoi"),
                ]
                # Ajouter tout champ inconnu présent dans l'extraction
                known = {f[0] for f in fields}
                for key in item:
                    if key not in known and key not in ("match_id", "uid"):
                        fields.append((key, key.replace("_", " ").title()))

                for j in range(0, len(fields), 3):
                    cols = st.columns(3)
                    for k, (key, label) in enumerate(fields[j:j+3]):
                        val = item.get(key, "")
                        # Utiliser uid pour des clés stables entre matchs
                        stable_key = f"{key}_{item_uid}"
                        if isinstance(val, float):
                            cols[k].number_input(f"{label}", value=float(val), key=stable_key, format="%.2f")
                        else:
                            cols[k].text_input(f"{label}", value=str(val) if val else "", key=stable_key)

                st.checkbox("✅ Inclure dans l'analyse", value=True, key=f"ok_{item_uid}")

        st.divider()
        if st.button("✅ Confirmer & Lancer l'analyse dense", type="primary", use_container_width=True):
            with st.spinner("Enrichissement + Analyse dense DeepSeek..."):
                asyncio.run(_run_analysis_dense())
            st.success(f"{len(st.session_state.analyses or [])} marchés analysés")
            st.rerun()

# ─── Onglet 3 : Analyses & Coupons ───
with tab3:
    st.header("Résultats d'analyse")

    if not st.session_state.analyses:
        st.info("Lancez l'analyse depuis l'onglet Confirmation.")
    else:
        analyses_1x2 = [a for a in st.session_state.analyses if a.get("marche") == "1x2"]
        analyses_multi = [a for a in st.session_state.analyses if a.get("marche") != "1x2"]

        if analyses_1x2:
            st.subheader("📈 Résultat 1X2")
            for a in analyses_1x2:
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
            by_famille: dict = {}
            for a in analyses_multi:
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
                            st.metric(
                                f"{item.get('selection', '?')}",
                                f"{item['probabilite']:.0%}",
                                help=f"Confiance: {item.get('confiance','?')}"
                            )

    if st.session_state.coupons:
        st.divider()
        st.subheader("🎫 Coupons proposés")
        for i, coupon in enumerate(st.session_state.coupons):
            with st.container():
                proba = coupon.get("probabilite_combinee", 0)
                averti = coupon.get("avertissement_proba", False) or (proba < 0.5)
                if averti:
                    st.warning(coupon.get("message_avertissement", f"⚠️ Probabilité combinée : {proba:.1%}"))
                else:
                    st.markdown(f"#### Coupon {i+1} — **{coupon.get('profil', '?')}**")
                c1, c2, c3, c4 = st.columns(4)
                c1.metric("Cote", f"{coupon.get('cote_combinee', 0):.2f}")
                c2.metric("Probabilité", f"{proba:.1%}")
                c3.metric("Value", f"{coupon.get('value_coupon', 0):.3f}")
                c4.metric("Sélections", coupon.get('nb_selections', 0))
                for sel in coupon.get("selections", []):
                    st.caption(
                        f"• {sel.get('match','?')} — {sel.get('marche','?')}"
                        f" : {sel.get('selection','?')} @{sel.get('cote','?')}"
                    )
        st.divider()
        st.success("💡 Vérifiez ces coupons sur betpawa avant de miser. L'application ne mise jamais automatiquement.")
        st.caption(
            "⚠️ La probabilité combinée est le produit des probabilités individuelles. "
            "Ajouter des sélections diminue la probabilité de gain du ticket entier."
        )

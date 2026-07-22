#!/usr/bin/env python3
"""Refonte complète de l'onglet Confirmation — UI flexible par match avec dropdowns."""

PATH = 'notifier/dashboard/app.py'

with open(PATH, 'r', encoding='utf-8') as f:
    content = f.read()

# Trouver le début de l'onglet 2
old_tab2_start = """# ─── Onglet 2 : Confirmation (dynamique) ───
with tab2:
    st.header("Confirmation & Correction")
    st.caption("Vérifiez et corrigez les données avant analyse. Utilisez l'éditeur rapide pour les noms d'équipe.")

    if not st.session_state.extractions:
        st.warning("Ajoutez d'abord des sélections (onglet 1).")
    else:
        st.caption("💡 Modifiez les champs ci-dessous, Les **noms d'équipe** se propagent automatiquement. Pour les autres champs, utilisez le bouton **Appliquer**.")
        
        for i, item in enumerate(st.session_state.extractions):"""

# Trouver la fin (bouton Confirmer & Lancer)
old_tab2_end = """        if col_apply2.button("✅ Confirmer & Lancer l'analyse dense", type="primary", use_container_width=True):
            # D'abord appliquer les modifications en cours
            _apply_all_edits()
            with st.spinner("Enrichissement + Analyse dense DeepSeek..."):
                asyncio.run(_run_analysis_dense())
            st.success(f"{len(st.session_state.analyses or [])} marchés analysés")"""

# Remplacer tout l'onglet 2
idx_start = content.find(old_tab2_start)
idx_end = content.find(old_tab2_end) + len(old_tab2_end)
# Trouver le st.rerun() qui suit
after_end = content[idx_end:idx_end+50]
if 'st.rerun()' in after_end:
    idx_end = content.find('st.rerun()', idx_end) + len('st.rerun()')

if idx_start >= 0 and idx_end > idx_start:
    old_tab2 = content[idx_start:idx_end]
    
    new_tab2 = """# ─── Onglet 2 : Confirmation (flexible par match) ───
with tab2:
    st.header("Confirmation & Correction")
    
    if not st.session_state.extractions:
        st.warning("Ajoutez d'abord des sélections (onglet 1).")
    else:
        # Liste des types de marchés connus pour les dropdowns
        MARCHE_TYPES = [
            "resultat", "double_chance", "handicap_asiatique", "handicap_3_choix",
            "total_buts", "btts", "cartons", "cage_inviolee", "buteur_passeur",
            "score_exact", "nombre_exact_buts", "marche_combine",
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
        # TABLEAU DES SÉLECTIONS PAR MATCH (éditable)
        # =====================================================================
        st.subheader("📋 Sélections par match")
        st.caption("Modifiez marche, sélection, cote, période. Les marchés combinés sont surlignés en orange. Décochez pour exclure.")
        
        by_match: dict = {}
        for item in st.session_state.extractions:
            mid = item.get("match_id", "unknown")
            if mid not in by_match:
                by_match[mid] = []
            by_match[mid].append(item)
        
        for mid, items in by_match.items():
            dom = items[0].get("equipe_domicile", "?")
            ext = items[0].get("equipe_exterieur", "?")
            n_ok = sum(1 for it in items if st.session_state.get(f"ok_{it.get('uid','')}", True))
            n_combined = sum(1 for it in items if it.get("marche") == "marche_combine" or 
                           (it.get("selection","") and "&" in str(it.get("selection",""))))
            
            with st.expander(f"⚽ {dom} vs {ext} — {len(items)} sélections ({n_ok} actives)" + 
                           (f" ⚠️ {n_combined} combinés" if n_combined else ""),
                           expanded=(len(by_match) <= 2)):
                
                for idx, it in enumerate(items):
                    uid = it.get("uid", "")
                    is_combined = (it.get("marche") == "marche_combine" or 
                                  (it.get("selection","") and "&" in str(it.get("selection",""))))
                    
                    # Style visuel : orange pour marchés combinés
                    if is_combined:
                        st.markdown("---")
                        st.caption("🔶 **Marché combiné** — les cotes peuvent être partagées entre deux issues")
                    
                    c1, c2, c3, c4, c5, c6 = st.columns([1.5, 0.8, 1.2, 1, 0.8, 0.5])
                    
                    # Inclure
                    c6.checkbox("✅", value=st.session_state.get(f"ok_{uid}", True), key=f"ok_{uid}", label_visibility="collapsed")
                    
                    # Marché (dropdown)
                    current_marche = it.get("marche", "")
                    try:
                        default_idx = MARCHE_TYPES.index(current_marche) if current_marche in MARCHE_TYPES else 0
                    except ValueError:
                        default_idx = 0
                    new_marche = c1.selectbox(
                        "Marché", MARCHE_TYPES, index=default_idx,
                        key=f"marche_{uid}", label_visibility="collapsed"
                    )
                    if new_marche != current_marche:
                        it["marche"] = new_marche
                    
                    # Sélection
                    new_sel = c2.text_input("Sél.", value=str(it.get("selection", "")), key=f"selection_{uid}", label_visibility="collapsed")
                    if new_sel != str(it.get("selection", "")):
                        it["selection"] = new_sel
                    
                    # Cote
                    try:
                        cote_val = float(it.get("cote", 1.5))
                    except (ValueError, TypeError):
                        cote_val = 1.5
                    new_cote = c3.number_input("Cote", value=cote_val, key=f"cote_{uid}", format="%.2f", label_visibility="collapsed")
                    if abs(new_cote - cote_val) > 0.001:
                        it["cote"] = new_cote
                    
                    # Période (dropdown)
                    current_per = it.get("periode", "fin_de_match")
                    try:
                        per_idx = PERIODE_TYPES.index(current_per) if current_per in PERIODE_TYPES else 0
                    except ValueError:
                        per_idx = 0
                    new_per = c4.selectbox(
                        "Période", PERIODE_TYPES, index=per_idx,
                        key=f"periode_{uid}", label_visibility="collapsed"
                    )
                    if new_per != current_per:
                        it["periode"] = new_per
                    
                    # Cible
                    new_cible = c5.text_input("Cible", value=str(it.get("cible","") or ""), key=f"cible_{uid}", label_visibility="collapsed")
                    if new_cible != str(it.get("cible","") or ""):
                        it["cible"] = new_cible if new_cible else None
                
                # Action par match: tout (dé)sélectionner
                csel1, csel2, _ = st.columns([0.5, 0.5, 3])
                if csel1.button("✅ Tout inclure", key=f"all_ok_{mid}"):
                    for it in items:
                        st.session_state[f"ok_{it.get('uid','')}"] = True
                    st.rerun()
                if csel2.button("❌ Tout exclure", key=f"none_ok_{mid}"):
                    for it in items:
                        st.session_state[f"ok_{it.get('uid','')}"] = False
                    st.rerun()
        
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
            st.rerun()"""
    
    content = content.replace(old_tab2, new_tab2)
    print(f"✅ Onglet 2 refondu ({len(new_tab2)} caractères)")
else:
    print(f"❌ Balises non trouvées: start={idx_start}, end={idx_end}")

with open(PATH, 'w', encoding='utf-8') as f:
    f.write(content)
print("✅ Fichier sauvegardé")

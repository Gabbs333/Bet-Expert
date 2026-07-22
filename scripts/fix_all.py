#!/usr/bin/env python3
"""Corrections globales app.py : perfs, propagation, groupement par match_id, master editor."""

PATH = 'notifier/dashboard/app.py'

with open(PATH, 'r', encoding='utf-8') as f:
    content = f.read()

# ===========================================================================
# FIX 1: Restaurer la propagation IMMÉDIATE (supprimer le debounce)
# ===========================================================================
old_debounce = """# === PROPAGATION DES CORRECTIONS DE NOMS D'ÉQUIPES (debounce) ===
# Streamlit commit text_input a chaque frappe -> re-renders avec valeurs partielles.
# Solution : ne propager que quand la valeur est stable (identique sur 2 reruns).
if st.session_state.extractions and st.session_state.get("_widget_prev") is not None:
    prev_w = st.session_state._widget_prev
    new_w = {}
    for item in st.session_state.extractions:
        uid = item.get("uid", "")
        if not uid:
            continue
        dom_key = f"equipe_domicile_{uid}"
        ext_key = f"equipe_exterieur_{uid}"
        w_dom = str(st.session_state.get(dom_key, "") or "")
        w_ext = str(st.session_state.get(ext_key, "") or "")
        new_w[uid] = (w_dom, w_ext)
        p_dom, p_ext = prev_w.get(uid, ("", ""))
        if w_dom and w_dom == p_dom and w_dom != str(item.get("equipe_domicile", "") or ""):
            mid = item.get("match_id", "")
            if mid:
                for it in st.session_state.extractions:
                    if it.get("match_id") == mid:
                        it["equipe_domicile"] = w_dom
        if w_ext and w_ext == p_ext and w_ext != str(item.get("equipe_exterieur", "") or ""):
            mid = item.get("match_id", "")
            if mid:
                for it in st.session_state.extractions:
                    if it.get("match_id") == mid:
                        it["equipe_exterieur"] = w_ext
    st.session_state._widget_prev = new_w"""

new_immediate = """# === PROPAGATION IMMÉDIATE DES NOMS D'ÉQUIPES (par match_id) ===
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
                        it["equipe_exterieur"] = w_ext"""

content = content.replace(old_debounce, new_immediate)
print("FIX 1: Propagation immédiate restaurée")

# ===========================================================================
# FIX 2: Groupement par match_id dans _run_analysis_dense
# ===========================================================================
old_group = """        equipe_dom = st.session_state.get(f"equipe_domicile_{item_uid}", item.get("equipe_domicile", ""))
        equipe_ext = st.session_state.get(f"equipe_exterieur_{item_uid}", item.get("equipe_exterieur", ""))
        key = f"{equipe_dom}||{equipe_ext}"
        if key not in match_groups:
            match_groups[key] = {"dom": equipe_dom, "ext": equipe_ext, "items": []}
        match_groups[key]["items"].append((item_uid, item))"""

new_group = """        # Utiliser match_id pour le groupement (PAS le nom d'équipe)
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
        match_groups[mid]["items"].append((item_uid, item))"""

content = content.replace(old_group, new_group)
print("FIX 2: Groupement par match_id dans l'analyse")

# ===========================================================================
# FIX 3: Ajouter un éditeur maître de noms d'équipe par match
# ===========================================================================
# Trouver le bloc de saisie des compétitions et ajouter les noms d'équipe avant
old_comp_block = """        # Bloc de saisie manuelle des compétitions (propagation automatique)
        st.divider()
        st.subheader("🏆 Compétitions (saisie manuelle)")
        st.caption("Si la compétition n'a pas été détectée, saisissez-la ici. Elle sera propagée à toutes les sélections du match.")"""

new_comp_block = """        # Bloc éditeur maître : noms d'équipe + compétition par match
        st.divider()
        st.subheader("✏️ Éditeur rapide par match")
        st.caption("Modifiez les noms d'équipe ou la compétition ici — les changements se propagent à TOUTES les sélections du match.")
        
        # Grouper par match_id (pas par nom) pour éviter les doublons
        matchs_uniques: dict = {}
        for item in st.session_state.extractions:
            mid = item.get("match_id", "")
            if not mid:
                continue
            if mid not in matchs_uniques:
                matchs_uniques[mid] = item
        
        for idx, (mid, item) in enumerate(matchs_uniques.items()):
            dom_actuel = item.get("equipe_domicile", "?")
            ext_actuel = item.get("equipe_exterieur", "?")
            comp_actuel = item.get("competition", "")
            if comp_actuel in ("Non visible", "None", "null", "", None):
                comp_actuel = ""
            
            c1, c2, c3 = st.columns([2, 2, 1.5])
            new_dom = c1.text_input(
                f"Domicile", value=dom_actuel,
                key=f"master_dom_{mid}",
                placeholder="Équipe domicile",
                label_visibility="collapsed"
            )
            new_ext = c2.text_input(
                f"Extérieur", value=ext_actuel,
                key=f"master_ext_{mid}",
                placeholder="Équipe extérieur",
                label_visibility="collapsed"
            )
            new_comp = c3.text_input(
                f"Compétition", value=comp_actuel,
                key=f"master_comp_{mid}",
                placeholder="ex: Premier League",
                label_visibility="collapsed"
            )
            # Propager immédiatement si modifié
            if new_dom != dom_actuel or new_ext != ext_actuel or new_comp != comp_actuel:
                for it in st.session_state.extractions:
                    if it.get("match_id") == mid:
                        if new_dom != dom_actuel:
                            it["equipe_domicile"] = new_dom
                        if new_ext != ext_actuel:
                            it["equipe_exterieur"] = new_ext
                        if new_comp != comp_actuel:
                            it["competition"] = new_comp"""

content = content.replace(old_comp_block, new_comp_block)
print("FIX 3: Éditeur maître par match ajouté")

# ===========================================================================
# FIX 4: Supprimer l'ancien bloc de compétition qui suivait
# ===========================================================================
# L'ancien code de compétition est maintenant fusionné dans l'éditeur maître
# On le supprime (il commençait juste après le bloc ci-dessus)
old_comp_loop = """        # Grouper par match pour éviter les doublons
        matchs_uniques = {}
        for item in st.session_state.extractions:
            key = f"{item.get('equipe_domicile','')}||{item.get('equipe_exterieur','')}"
            if key not in matchs_uniques:
                matchs_uniques[key] = item
        
        cols_comp = st.columns(min(len(matchs_uniques), 3))
        for idx, (match_key, item) in enumerate(matchs_uniques.items()):
            col_idx = idx % 3
            dom = item.get('equipe_domicile', '?')
            ext = item.get('equipe_exterieur', '?')
            current_comp = item.get('competition', '')
            if current_comp in ('Non visible', 'None', 'null', '', None):
                current_comp = ''
            
            new_comp = cols_comp[col_idx].text_input(
                f"{dom} vs {ext}",
                value=current_comp,
                key=f"comp_{match_key}",
                placeholder="ex: Premier League",
                label_visibility="visible"
            )
            
            # Note: la propagation se fait maintenant via le bouton "Appliquer les modifications"
            # dans _apply_all_edits()."""

content = content.replace(old_comp_loop, "")
print("FIX 4: Ancien bloc compétition supprimé")

# ===========================================================================
# FIX 5: Simplifier la confirmation tab — ne plus montrer 4400 widgets
# ===========================================================================
# Remplacer l'affichage individuel par un affichage groupé par match
old_confirm_start = """        st.caption("💡 Les modifications des **noms d'équipe** se propagent automatiquement après la frappe. Pour les autres champs, utilisez le bouton **Appliquer**.")
        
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

                st.checkbox("✅ Inclure dans l'analyse", value=True, key=f"ok_{item_uid}")"""

new_confirm_start = """        st.caption("💡 Utilisez l'**éditeur rapide par match** ci-dessous pour les noms d'équipe et compétitions. Les autres champs sont éditables en développant chaque sélection.")
        
        # Grouper les extractions par match_id pour un affichage compact
        by_match: dict = {}
        for item in st.session_state.extractions:
            mid = item.get("match_id", "unknown")
            if mid not in by_match:
                by_match[mid] = {"dom": item.get("equipe_domicile","?"), "ext": item.get("equipe_exterieur","?"), "items": []}
            by_match[mid]["items"].append(item)
        
        for mid, group in by_match.items():
            dom = group["dom"]
            ext = group["ext"]
            items = group["items"]
            n_total = len(items)
            n_ok = sum(1 for it in items if st.session_state.get(f"ok_{it.get('uid','')}", True))
            
            with st.expander(f"⚽ {dom} vs {ext} — {n_total} sélections ({n_ok} incluses)", expanded=False):
                # Aperçu rapide : tableau des sélections
                rows = []
                for it in items:
                    uid = it.get("uid", "")
                    rows.append({
                        "Inclure": st.checkbox("✅", value=st.session_state.get(f"ok_{uid}", True), key=f"ok_{uid}", label_visibility="collapsed"),
                        "Marché": it.get("marche", "?"),
                        "Sélection": it.get("selection", "?"),
                        "Cote": it.get("cote", "?"),
                        "Période": _periode_label(it.get("periode", "fin_de_match")),
                        "Confiance": it.get("confiance", "?"),
                    })
                st.dataframe(rows, use_container_width=True, hide_index=True)
                
                # Édition détaillée (masquée par défaut)
                with st.expander(f"🔧 Éditer les détails de {dom} vs {ext}", expanded=False):
                    for it in items:
                        uid = it.get("uid", "")
                        c1, c2, c3, c4 = st.columns(4)
                        c1.text_input("Marché", value=str(it.get("marche","")), key=f"marche_{uid}")
                        c2.text_input("Sélection", value=str(it.get("selection","")), key=f"selection_{uid}")
                        c3.number_input("Cote", value=float(it.get("cote",1.5)), key=f"cote_{uid}", format="%.2f")
                        c4.text_input("Période", value=str(it.get("periode","")), key=f"periode_{uid}")
                        c5, c6 = st.columns(2)
                        c5.text_input("Cible", value=str(it.get("cible","") or ""), key=f"cible_{uid}")
                        c6.text_input("Confiance", value=str(it.get("confiance","")), key=f"confiance_{uid}")"""

content = content.replace(old_confirm_start, new_confirm_start)
print("FIX 5: Confirmation tab simplifiée (groupée par match)")

# ===========================================================================
# FIX 6: Supprimer _widget_prev du session state (plus nécessaire)
# ===========================================================================
content = content.replace(
    '("_widget_prev", {}),  # Debounce: {uid: (prev_dom, prev_ext)}',
    ''
)
# Nettoyer la virgule résiduelle
content = content.replace(',\n    \n', '\n')
print("FIX 6: _widget_prev nettoyé")

# ===========================================================================
# FIX 7: Mettre à jour le message d'aide
# ===========================================================================
content = content.replace(
    "Vérifiez et corrigez les données avant analyse. Tous les champs extraits sont éditables.",
    "Vérifiez et corrigez les données avant analyse. Utilisez l'éditeur rapide pour les noms d'équipe."
)

with open(PATH, 'w', encoding='utf-8') as f:
    f.write(content)

print("\n✅ Toutes les corrections appliquées!")

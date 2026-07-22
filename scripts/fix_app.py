#!/usr/bin/env python3
"""Applique les corrections a app.py : debounce propagation + _apply_non_name_fields."""

PATH = 'notifier/dashboard/app.py'

with open(PATH, 'r', encoding='utf-8') as f:
    content = f.read()

# 1. Ajouter _widget_prev au session state
old_ss = '("multi_sel_par_match", False),  # Toggle multi-sélections par match'
new_ss = '("multi_sel_par_match", False),\n    ("_widget_prev", {}),  # Debounce: {uid: (prev_dom, prev_ext)}'
content = content.replace(old_ss, new_ss)
print("1. _widget_prev added to session state")

# 2. Replace commented-out propagation with debounced version
# Find the old propagation block
old_prop_marker = '# === PROPAGATION DES CORRECTIONS DE NOMS'
new_prop_marker = '# === PROPAGATION DES CORRECTIONS DE NOMS D\'ÉQUIPES (debounce) ==='
end_marker = 'st.session_state._widget_prev = new_w'

# Find the old block
idx_start = content.find(old_prop_marker)
# Find where the old block ends (at the next section or function)
idx_sidebar = content.find('# =========', idx_start + 100)
if idx_sidebar < 0:
    idx_sidebar = content.find('with st.sidebar', idx_start + 100)

if idx_start >= 0 and idx_sidebar > idx_start:
    old_block = content[idx_start:idx_sidebar]
    new_block = """# === PROPAGATION DES CORRECTIONS DE NOMS D'ÉQUIPES (debounce) ===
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
    st.session_state._widget_prev = new_w

"""
    content = content.replace(old_block, new_block)
    print("2. Propagation with debounce restored")
else:
    print("WARNING: Could not find old propagation block")

# 3. Replace _apply_all_edits function
# Find the function definition
old_func_start = 'def _apply_all_edits():'
idx_func = content.find(old_func_start)
# Find the end of this function (next 'def ' or '# ====' or '# ----')
next_def = content.find('\ndef ', idx_func + 10)
next_section = content.find('\n# ===', idx_func + 10)
idx_func_end = min(next_def, next_section) if next_def > 0 and next_section > 0 else max(next_def, next_section)
if idx_func_end < 0:
    idx_func_end = content.find('\nwith st.sidebar', idx_func + 10)

if idx_func >= 0 and idx_func_end > idx_func:
    old_func = content[idx_func:idx_func_end]
    new_func = """def _apply_non_name_fields():
    \"\"\"Lit les widgets NON-nom et les applique aux items.
    Les noms d'equipe sont geres par la propagation automatique avec debounce.\"\"\"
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
"""
    content = content.replace(old_func, new_func)
    print("3. _apply_non_name_fields created + _apply_all_edits alias")
else:
    print(f"WARNING: Could not find old function. idx={idx_func}, end={idx_func_end}")

# 4. Update caption message
old_msg = "puis cliquez sur **Appliquer les modifications** pour sauvegarder et propager les changements."
new_msg = "Les **noms d'équipe** se propagent automatiquement. Pour les autres champs, utilisez le bouton **Appliquer**."
content = content.replace(old_msg, new_msg)
print("4. Help message updated")

with open(PATH, 'w', encoding='utf-8') as f:
    f.write(content)

print("\nDone - all modifications applied to", PATH)

#!/usr/bin/env python3
"""Corrections ciblées pour les 5 problèmes remontés."""

import sys

# ===========================================================================
# FIX 1: Mettre à jour EXCLUDED_MARKETS + ajouter rejet dans _parse_llm_response
# ===========================================================================
PATH_BUILDER = 'coupon_builder/builder.py'
with open(PATH_BUILDER, 'r', encoding='utf-8') as f:
    builder = f.read()

# 1a. Ajouter plus de variantes d'exclusion
old_excl = """EXCLUDED_MARKETS = frozenset({
    "score_exact", "nombre_exact_buts", "multiscores", "pair_impair",
    "mi_temps_resultat_final", "buteur_premier_but", "buteur_dernier_but",
    "methode_victoire", "score_exact_1ere_mt", "score_exact_2eme_mt",
})"""

new_excl = """EXCLUDED_MARKETS = frozenset({
    "score_exact", "nombre_exact_buts", "multiscores", "pair_impair",
    "mi_temps_resultat_final", "buteur_premier_but", "buteur_dernier_but",
    "methode_victoire", "score_exact_1ere_mt", "score_exact_2eme_mt",
    "scoreexact", "nombre_exact_de_buts", "score_exact_mi_temps",
    "score_a_la_mi_temps", "resultat_a_la_mi_temps",
    "1x2_et_buts", "1x2_et_total_buts", "1x2_btts", "double_chance_et_btts",
    "equipe_qui_marque_en_premier", "equipe_qui_marque_en_dernier",
    "remporte_une_periode", "remporte_les_deux_periodes",
    "periode_la_plus_prolifique", "prolifique_en_but",
    "gagne_sans_encaisser", "gagne_les_deux_mi_temps",
    "nombre_de_corners", "corners", "tirs_cadres", "possession",
})"""

builder = builder.replace(old_excl, new_excl)
print("1a. EXCLUDED_MARKETS élargi")

# 1b. Ajouter rejet dans _parse_llm_response pour les marchés exclus
old_parse_reject = """                if opp:
                    matched_opps.append(opp)
                    used_matches.add(opp.match_id)
                    logger.debug("Builder matched: %s/%s/%s -> cote=%.2f", 
                               llm_match[:30], llm_marche, llm_sel[:30], opp.cote)
                else:
                    logger.warning("Builder FAILED to match: match=%s marche=%s sel=%s", 
                                 llm_match[:30], llm_marche, llm_sel[:30])"""

new_parse_reject = """                # Rejeter les sélections sur marchés exclus (hallucination LLM)
                if llm_marche in EXCLUDED_MARKETS:
                    logger.warning("Builder REJECTED excluded market: %s/%s", llm_marche, llm_sel[:30])
                    continue
                if opp:
                    # Vérifier que l'opportunité matchée n'est pas sur un marché exclu
                    if opp.marche in EXCLUDED_MARKETS:
                        logger.warning("Builder REJECTED matched excluded: %s/%s", opp.marche, opp.selection)
                        continue
                    matched_opps.append(opp)
                    used_matches.add(opp.match_id)
                    logger.debug("Builder matched: %s/%s/%s -> cote=%.2f", 
                               llm_match[:30], llm_marche, llm_sel[:30], opp.cote)
                else:
                    logger.warning("Builder FAILED to match: match=%s marche=%s sel=%s", 
                                 llm_match[:30], llm_marche, llm_sel[:30])"""

builder = builder.replace(old_parse_reject, new_parse_reject)
print("1b. Rejet des marchés exclus dans _parse_llm_response")

with open(PATH_BUILDER, 'w', encoding='utf-8') as f:
    f.write(builder)
print("✅ FIX 1 terminé\n")


# ===========================================================================
# FIX 2: Corriger le passage du toggle target_odds et multi_sel au LLM builder
# ===========================================================================
PATH_APP = 'notifier/dashboard/app.py'
with open(PATH_APP, 'r', encoding='utf-8') as f:
    app = f.read()

# Le problème : le toggle est lu dans la sidebar (widgets), mais le builder
# est appelé dans _run_analysis_dense. Il faut s'assurer que les valeurs
# sont bien transmises.

# Vérifions que la construction des opportunités utilise bien les widgets lus
# Cherchons où target_odds est appliqué au builder_llm
old_target = """    # Configurer l'objectif de cote si activé
    if st.session_state.get("target_odds_enabled"):
        target_val = st.session_state.get("target_odds_value", 5.0)
        orch.coupon_builder.configure_target(True, target_val)
        builder_llm._target_cote = target_val
        builder_llm._target_enabled = True
        # Injecter l'objectif dans le contexte pour le LLM
        for match_name in analyses_context:
            if isinstance(analyses_context[match_name], dict):
                analyses_context[match_name]["_target_odds"] = target_val"""

new_target = """    # Configurer l'objectif de cote si activé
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
    logger.info("Multi-sel: %s", multi_sel)"""

# Ajouter import logging si pas déjà présent
if 'import logging' not in app[:500]:
    app = app.replace('import streamlit as st', 'import streamlit as st\nimport logging\nlogger = logging.getLogger(__name__)')

app = app.replace(old_target, new_target)
# Supprimer la section dupliquée qui configure multi_sel après
old_dup_multi = """    # Configurer le mode multi-sélections par match
    multi_sel = st.session_state.get("multi_sel_par_match", False)
    orch.coupon_builder.configure_bookmaker({"une_selection_par_match": not multi_sel})
    # Injecter dans le contexte LLM
    if multi_sel:
        for match_name in analyses_context:
            if isinstance(analyses_context[match_name], dict):
                analyses_context[match_name]["_allow_multi"] = True
    """

if old_dup_multi in app:
    app = app.replace(old_dup_multi, "\n    ")
    print("2. Section multi_sel dupliquée supprimée")

with open(PATH_APP, 'w', encoding='utf-8') as f:
    f.write(app)
print("✅ FIX 2 terminé\n")


# ===========================================================================
# FIX 3 & 4: Corriger la normalisation des marchés (handicap ≠ buteur_passeur)
# ===========================================================================
PATH_VISION = 'agents/extraction_vision.py'
with open(PATH_VISION, 'r', encoding='utf-8') as f:
    vision = f.read()

# 3a. Réorganiser marche_norm : handicap et cartons AVANT buteur/scorer
old_norm = """        # 2. Normaliser les noms de marché (avec correction des confusions période/marché)
        marche_norm = {
            "1x2": "resultat", "resultat": "resultat", "result": "resultat",
            "fin_de_match": "resultat", "full_time": "resultat", "match": "resultat",
            "temps_reglementaire": "resultat", "full_time_result": "resultat",
            "plus_de": "total_buts", "moins_de": "total_buts",
            "over": "total_buts", "under": "total_buts", "over_under": "total_buts",
            "total_goals": "total_buts", "total_buts": "total_buts",
            "buts": "total_buts", "goals": "total_buts",
            "nombre_de_buts": "total_buts",
            "btts": "btts", "both_teams_to_score": "btts",
            "les_deux_equipes_marquent": "btts",
            "handicap": "handicap_asiatique", "asian_handicap": "handicap_asiatique",
            "h_a": "handicap_asiatique", "handicap_asiatique": "handicap_asiatique",
            "handicap_3_choix": "handicap_3_choix", "eh": "handicap_3_choix",
            "cards": "cartons", "yellow_cards": "cartons", "bookings": "cartons",
            "cartons": "cartons", "cartons_jaunes": "cartons",
            "clean_sheet": "cage_inviolee", "cage_inviolee": "cage_inviolee",
            "goal_scorer": "buteur_passeur", "buteur": "buteur_passeur", "scorer": "buteur_passeur",
            "buteur_passeur": "buteur_passeur", "passeur": "buteur_passeur",
            "double_chance": "double_chance", "dc": "double_chance",
        }"""

new_norm = """        # 2. Normaliser les noms de marché (avec correction des confusions période/marché)
        # IMPORTANT: l'ordre des clés compte — les premières sont prioritaires
        marche_norm = {
            # Résultat et variantes
            "1x2": "resultat", "resultat": "resultat", "result": "resultat",
            "fin_de_match": "resultat", "full_time": "resultat", "match": "resultat",
            "temps_reglementaire": "resultat", "full_time_result": "resultat",
            # Handicaps (AVANT buts/scorer pour éviter les conflits)
            "handicap_asiatique": "handicap_asiatique",
            "handicap_3_choix": "handicap_3_choix",
            "handicap": "handicap_asiatique", "asian_handicap": "handicap_asiatique",
            "h_a": "handicap_asiatique", "ha": "handicap_asiatique",
            "eh": "handicap_3_choix", "handicap_europeen": "handicap_3_choix",
            "european_handicap": "handicap_3_choix",
            "home_handicap": "handicap_asiatique", "away_handicap": "handicap_asiatique",
            # Double chance
            "double_chance": "double_chance", "dc": "double_chance",
            # Total buts
            "total_buts": "total_buts", "total_goals": "total_buts",
            "over_under": "total_buts", "plus_de": "total_buts", "moins_de": "total_buts",
            "over": "total_buts", "under": "total_buts",
            "buts": "total_buts", "goals": "total_buts", "nombre_de_buts": "total_buts",
            "buts_domicile": "total_buts", "buts_exterieur": "total_buts",
            # BTTS
            "btts": "btts", "both_teams_to_score": "btts",
            "les_deux_equipes_marquent": "btts",
            # Cartons
            "cartons": "cartons", "cartons_jaunes": "cartons",
            "cards": "cartons", "yellow_cards": "cartons", "bookings": "cartons",
            "total_cartons": "cartons",
            # Cage inviolée
            "cage_inviolee": "cage_inviolee",
            "clean_sheet": "cage_inviolee", "clean_sheet_domicile": "cage_inviolee",
            "clean_sheet_exterieur": "cage_inviolee",
            # Buteur/Passeur (EN DERNIER car mots courts ambigus)
            "buteur_passeur": "buteur_passeur",
            "goal_scorer": "buteur_passeur", "buteur": "buteur_passeur",
            "passeur": "buteur_passeur", "scorer": "buteur_passeur",
            "buts_marques": "buteur_passeur",
        }"""

vision = vision.replace(old_norm, new_norm)
print("3a. Normalisation des marchés réorganisée")

# 3b. Ajouter détection des marchés combinés (1X2 & Buts, etc.)
old_clean_end = """        # 5. Normaliser la période"""

new_clean_end = """        # 4b. Détection des marchés combinés (1X2 & Buts, DC & BTTS, etc.)
        # Si la sélection contient "&" ou "+", c'est probablement un marché combiné
        sel_clean = str(item_data.get("selection", "") or "")
        if "&" in sel_clean or " et " in sel_clean.lower():
            item_data["niveau_confiance_extraction"] = "faible"
            item_data.setdefault("elements_illisibles", [])
            if isinstance(item_data.get("elements_illisibles"), list):
                item_data["elements_illisibles"].append("marche combine non supporte")

        # 5. Normaliser la période"""

vision = vision.replace(old_clean_end, new_clean_end)
print("3b. Détection marchés combinés ajoutée")

with open(PATH_VISION, 'w', encoding='utf-8') as f:
    f.write(vision)
print("✅ FIX 3 & 4 terminés\n")


# ===========================================================================
# FIX 5: Empêcher l'hallucination buteur_passeur dans le prompt LLM
# ===========================================================================
# Ajouter une règle dans le prompt système de classification
PATH_CLASSIF = 'agents/prompts/classification_paris.md'
with open(PATH_CLASSIF, 'r', encoding='utf-8') as f:
    classif = f.read()

old_rules = """## Règles

### Équipes et compétition"""

new_rules = """## Règles

### RÈGLE CRITIQUE — Anti-hallucination
- Ne JAMAIS inventer un marché qui n'est PAS visible sur la capture.
- Si tu ne trouves PAS de marché de type buteur/passeur dans le texte transcrit, ne mets PAS "buteur_passeur".
- Le marché DOIT correspondre EXACTEMENT à une section visible (1X2, Plus/Moins, Handicap, etc.).
- Si un marché est AMBIGU, mets confiance=faible et documente-le dans elements_illisibles.
- Si tu n'es PAS SÛR du type de marché, utilise "resultat" comme fallback safe.

### Équipes et compétition"""

classif = classif.replace(old_rules, new_rules)
print("5. Règle anti-hallucination ajoutée au prompt classification")

with open(PATH_CLASSIF, 'w', encoding='utf-8') as f:
    f.write(classif)

print("\n" + "="*60)
print("✅ TOUS LES FIX APPLIQUÉS")
print("="*60)
print("1. EXCLUDED_MARKETS élargi + rejet dans _parse_llm_response")
print("2. Toggles target_odds/multi_sel correctement transmis au LLM builder")
print("3. Normalisation marchés: handicap AVANT buteur_passeur")
print("4. Détection marchés combinés (1X2 & Buts)")
print("5. Règle anti-hallucination dans le prompt classification")

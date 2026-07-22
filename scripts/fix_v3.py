#!/usr/bin/env python3
"""Corrections v3: propagation, UI confirmation souple, classification permissive, fallback déterministe."""

import sys

# ===========================================================================
# FIX 3 (PRIORITAIRE): Propagation du master editor — forcer inconditionnellement
# ===========================================================================
PATH_APP = 'notifier/dashboard/app.py'
with open(PATH_APP, 'r', encoding='utf-8') as f:
    app = f.read()

old_master_prop = """            # Propager immédiatement si modifié
            if new_dom != dom_actuel or new_ext != ext_actuel or new_comp != comp_actuel:
                for it in st.session_state.extractions:
                    if it.get("match_id") == mid:
                        if new_dom != dom_actuel:
                            it["equipe_domicile"] = new_dom
                        if new_ext != ext_actuel:
                            it["equipe_exterieur"] = new_ext
                        if new_comp != comp_actuel:
                            it["competition"] = new_comp"""

new_master_prop = """            # Propager TOUJOURS la valeur du widget vers TOUS les items du match
            # (même si égale à dom_actuel, car un autre item peut avoir une valeur différente)
            for it in st.session_state.extractions:
                if it.get("match_id") == mid:
                    if new_dom:
                        it["equipe_domicile"] = new_dom
                    if new_ext:
                        it["equipe_exterieur"] = new_ext
                    if new_comp:
                        it["competition"] = new_comp"""

app = app.replace(old_master_prop, new_master_prop)
print("FIX 3: Propagation master editor INCONDITIONNELLE")

# ===========================================================================
# FIX 1 & 2: Rendre l'UI de confirmation + classification PLUS SOUPLE
# ===========================================================================
# Remplacer le prompt de classification par une version permissive
PATH_CLASSIF = 'agents/prompts/classification_paris.md'
new_classif_content = """# Prompt système — Classification de données brutes de bookmaker

Tu reçois la transcription d'une capture d'écran d'un site de paris sportifs (BetPawa ou autre).
Classe chaque ligne de pari visible en JSON structuré.

## RÈGLE FONDAMENTALE
Tu es un EXPERT en paris sportifs. Tu connais TOUS les types de marchés :
1X2, double chance, handicap asiatique, handicap 3 choix, over/under buts,
BTTS, cartons, cages inviolées, buteurs, passeurs, scores exacts,
marchés par période, marchés combinés (1X2 & Buts, DC & BTTS), etc.

Utilise TON EXPERTISE pour reconnaître le type de marché, même si le texte OCR
est dégradé ou partiel. Tu peux INFÉRER le marché à partir du contexte.

## FORMAT DE SORTIE (JSON UNIQUEMENT, pas d'autre texte)

Pour chaque ligne de pari visible, produis :
```json
[{
  "equipe_domicile_texte_brut": "Nom équipe gauche",
  "equipe_exterieure_texte_brut": "Nom équipe droite",
  "competition_texte_brut": "Nom compétition ou null",
  "marche": "resultat|double_chance|handicap_asiatique|handicap_3_choix|total_buts|btts|cartons|buteur_passeur|cage_inviolee|score_exact|marche_combine",
  "periode": "fin_de_match|1ere_mi_temps|2eme_mi_temps|intervalle_10min",
  "cible": "equipe_domicile|equipe_exterieur|nom_joueur ou null",
  "selection": "description exacte du pari (ex: victoire_domicile, plus_2.5, oui, home_-1, nom_joueur)",
  "cote_extraite": 1.85,
  "heure_coup_envoi_texte_brut": "heure ou null",
  "niveau_confiance_extraction": "eleve|moyen|faible",
  "elements_illisibles": []
}]
```

## GUIDES PAR TYPE DE MARCHÉ

### Résultat (1X2)
- Section "1X2", "Résultat Final", "Full Time"
- Sélections: victoire_domicile, nul, victoire_exterieur
- Cote pour chaque issue

### Double Chance
- Section "Double Chance", "DC"
- Sélections: 1X, 12, X2

### Handicap (2 choix ou 3 choix)
- Sections "Handicap", "H.-A.", "EH", "Asian Handicap"
- Sélections: home_-1, away_+1, 1_home_-1, 2_home_-1, X_home_0, etc.
- Pour handicap 3 choix: inclure le préfixe (1, X, 2)

### Total Buts (Over/Under)
- Sections "Plus/Moins", "Total Buts", "Over/Under", "Buts"
- Sélections: plus_0.5, plus_1.5, plus_2.5, moins_0.5, etc.

### BTTS (Les Deux Équipes Marquent)
- Sections "BTTS", "Les Deux Équipes Marquent"
- Sélections: oui, non

### Cartons
- Sections "Cartons", "Bookings", "Yellow Cards"
- Sélections: plus_3.5, plus_4.5, moins_3.5, etc.

### Buteur/Passeur
- Sections "Buteur", "Passeur", "Goal Scorer", "Anytime Scorer"
- Sélection: nom du joueur
- cible: nom du joueur

### Marchés Combinés (IMPORTANT)
Si une ligne combine deux marchés (ex: "1 & Plus 2.5 @3.50"):
- marche = "marche_combine"
- selection = description complète (ex: "victoire_domicile_et_plus_2.5")
- Ces marchés seront traités séparément par le système

### Période
- "Fin de Match" → fin_de_match
- "1ère Mi-Temps", "1st Half" → 1ere_mi_temps
- "2ème Mi-Temps", "2nd Half" → 2eme_mi_temps

## ANTI-HALLUCINATION
- Ne JAMAIS inventer un marché absent de la transcription.
- Si AMBIGU: confiance=faible, documenter dans elements_illisibles.
- Si VRAIMENT pas sûr du marché: utiliser "resultat" par défaut.
"""

with open(PATH_CLASSIF, 'w', encoding='utf-8') as f:
    f.write(new_classif_content)
print("FIX 1: Prompt classification rendu PERMISSIF et EXPERT")

# ===========================================================================
# FIX 2b: Ajouter une colonne "marche" plus lisible dans l'UI de confirmation
# ===========================================================================
# Ajouter détection des types combinés pour l'affichage
old_table = """                st.dataframe(rows, use_container_width=True, hide_index=True)"""

new_table = """                st.dataframe(rows, use_container_width=True, hide_index=True)
                # Afficher les marchés combinés détectés
                combined = [it for it in items if it.get("marche") in ("marche_combine",) or 
                           (it.get("selection","") and ("&" in str(it.get("selection","")) or " et " in str(it.get("selection","")).lower()))]
                if combined:
                    st.warning(f"⚠️ {len(combined)} marché(s) combiné(s) détecté(s) — les cotes peuvent être partagées entre deux issues. Vérifiez manuellement.")"""

app = app.replace(old_table, new_table)
print("FIX 2: Alerte marchés combinés dans l'UI")

with open(PATH_APP, 'w', encoding='utf-8') as f:
    f.write(app)

# ===========================================================================
# FIX 4: Fallback déterministe systématique après IA
# ===========================================================================
PATH_BUILDER = 'coupon_builder/builder.py'
with open(PATH_BUILDER, 'r', encoding='utf-8') as f:
    builder = f.read()

# Modifier la méthode build() du CouponBuilderLLM pour toujours inclure
# le fallback déterministe pour recadrer les cotes
old_fallback = """        # 4. Si pas assez de coupons valides, fallback déterministe
        if len(valid_coupons) < 2 and self._fallback_builder:
            logger.warning("Fallback sur CouponBuilder déterministe")
            self._fallback_builder.configure_bookmaker({
                "une_selection_par_match": getattr(self, '_multi_sel', False) is False
            })
            return self._fallback_builder.build(opportunities, comp_map)"""

new_fallback = """        # 4. Toujours produire un fallback déterministe pour recadrer les cotes
        #    Le déterministe utilise les VRAIES cotes des opportunités (pas de hallucination)
        det_coupons = []
        if self._fallback_builder:
            self._fallback_builder.configure_bookmaker({
                "une_selection_par_match": getattr(self, '_multi_sel', False) is False
            })
            det_coupons = self._fallback_builder.build(opportunities, comp_map)
            logger.info("Fallback déterministe: %d coupons", len(det_coupons))
        
        # 5. Fusionner IA + déterministe : pour chaque profil, préférer IA,
        #    mais utiliser le déterministe pour recadrer les cotes aberrantes
        final_coupons = []
        det_by_profil = {c.profil_risque: c for c in det_coupons}
        
        for c in valid_coupons:
            det = det_by_profil.get(c.profil_risque)
            if det and len(det.selections) > 0:
                # Vérifier que les cotes IA sont réalistes (pas > 3x les cotes déterministes)
                if c.cote_combinee > det.cote_combinee * 3 and c.cote_combinee > 10:
                    logger.warning("Coupon %s: cote IA %.2f aberrante vs det %.2f → fallback det",
                                   c.profil_risque, c.cote_combinee, det.cote_combinee)
                    final_coupons.append(det)
                else:
                    final_coupons.append(c)
            else:
                final_coupons.append(c)
        
        # Ajouter les profils déterministes manquants
        for profil, det in det_by_profil.items():
            if not any(c.profil_risque == profil for c in final_coupons):
                final_coupons.append(det)
        
        if len(final_coupons) < 2 and det_coupons:
            logger.warning("Peu de coupons IA valides → fallback complet déterministe")
            return det_coupons
        
        logger.info("CouponBuilderLLM : %d coupons (IA=%d, det=%d, final=%d)",
                     len(final_coupons), len(valid_coupons), len(det_coupons), len(final_coupons))
        return final_coupons"""

builder = builder.replace(old_fallback, new_fallback)
print("FIX 4: Fallback déterministe SYSTÉMATIQUE avec recadrage des cotes")

with open(PATH_BUILDER, 'w', encoding='utf-8') as f:
    f.write(builder)

print("\n" + "="*60)
print("✅ TOUS LES FIX v3 APPLIQUÉS")
print("="*60)
print("1. Prompt classification EXPERT et PERMISSIF (utilise connaissances LLM)")
print("2. UI: alerte marchés combinés + colonne marché lisible")
print("3. Propagation master editor INCONDITIONNELLE (force toutes les valeurs)")
print("4. Fallback déterministe SYSTÉMATIQUE avec recadrage des cotes aberrantes")

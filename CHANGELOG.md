# CHANGELOG — Bet Expert

## 2026-07-22 (v11) — Refonte canonique de l'extraction

### Diagnostic de fond
- **Probleme #1** : `extract_two_step` faisait du cross-reference destructif entre Llama et Nemotron, ne gardant que les items communs → perte de 80-90% des donnees
- **Probleme #2** : `_parse_grid_output` ne distinguait pas le Cas A (sous-marche en lignes) du Cas B (sous-marche en colonnes comme Oui/Non) → marches combines incomplets
- **Probleme #3** : Les donnees d'en-tete de match (H2H, Form, Team Stats) etaient extraites comme des paris
- **Probleme #4** : Barre de progression invisible apres la premiere extraction

### Correctifs appliques

#### 1. Nouveau prompt canonique (v11)
- Base sur `UI_PRINCIPLES.md` — format simple et robuste
- Format : `- cible, selection: cote` pour marches combines, `- selection: cote` pour simples
- Instructions explicites sur COMMENT lire les deux dispositions BetPawa (Cas A et Cas B)
- Regle d'or : la dimension avec MOINS d'options definit la plus courte (colonnes ou lignes)

#### 2. Nouveau parser `_parse_canonical`
- Mono-modele : Llama uniquement, plus de cross-reference destructif
- Filtre post-extraction pour eliminer les donnees d'en-tete (`_is_match_header_data`)
- Sections interdites explicites : H2H, Form, Team Stats, Matches, Standings, Lineup
- Parsing robuste avec regex pour les deux formats (simple et combine)

#### 3. UI — Barre de progression + Pagination
- Barre de progression globale visible pendant toute l'extraction (plus dans la drop zone)
- Notification orange quand la pagination est active : "X matchs extraits — Page Y/Z"
- Bouton "Tout afficher" pour voir tous les matchs sans pagination
- PAGE_SIZE augmente a 30 (etait 20)

#### 4. UI — Grille des marches combines
- `transformer.ts` detecte automatiquement les marches avec cible
- `BetGrid.tsx` affiche les marches combines en tableau HTML avec en-tetes de colonnes et labels de ligne
- Les marches simples restent en liste plate

#### 5. Coupon Builder — Contraintes assouplies
- Prudent : cote_max 6→12, max_selections 2→3, cote_max_par_sel 3→4
- Equilibre : cote_max 10→25, max_selections 3→4
- Audacieux : cote_max 35→60, max_selections 4→5
- `_build_coupon` ne rejette plus les coupons sous 500 de cote combinee (etait profil.cote_max)

#### 6. Debug script mis a jour
- `scripts/debug_extraction.py` utilise le nouveau parser canonique v11
- Affiche les stats par marche

### Fichiers modifies
- `agents/extraction_vision.py` — Refonte complete (extract_simple + _parse_canonical)
- `agents/prompts/extraction_vision.md` — Nouveau prompt canonique v11
- `orchestrator/scheduler.py` — Utilise extract_simple au lieu de extract_two_step
- `coupon_builder/builder.py` — Contraintes assouplies + _build_coupon simplifie
- `bet-expert-ui/src/App.tsx` — Barre de progression globale, notification pagination, Tout afficher
- `bet-expert-ui/src/App.css` — Styles pour barre globale et notification
- `bet-expert-ui/src/transformer.ts` — Detection marches combines + structuration grille
- `bet-expert-ui/src/components/BetGrid.tsx` — Affichage tableau pour marches combines
- `bet-expert-ui/src/components/BetGrid.css` — Styles tableau combine
- `scripts/debug_extraction.py` — Mise a jour v11

### Regressions evitees
- **NE PAS** reintroduire de validation complexe (_validate_item, _is_betting_section)
- **NE PAS** reintroduire de cross-reference destructif entre modeles
- **NE PAS** utiliser le format grille ambigu (COLONNES/Ligne N) qui ne distingue pas Cas A/B
- **NE PAS** cacher la barre de progression dans la drop zone

---

## 2026-07-22 — Restauration extraction V5 (precedente)

### Contexte
- Extraction visuelle fonctionnait (centaines d'items sur 23 captures)
- Modifications du prompt/parser ont causé une régression majeure (0-19 items)

### Correction finale
- `_validate_item()` → **SUPPRIMÉ**
- `_is_betting_section()` → **SUPPRIMÉ**
- Prompt → V5 propre avec 2 lignes IGNORE ajoutées
- Parser → V5 propre (SECTION/COLONNES/Ligne N)
- Timeout NVIDIA : 90s → 120s

### Prompt actuel
```
Decris UNIQUEMENT les tableaux de paris de cette capture BetPawa.
IGNORE l'en-tete du match (equipes, date, competition).
IGNORE les statistiques (H2H, forme, classement).

Pour CHAQUE tableau de paris visible :
1. SECTION: le titre exact du tableau
2. COLONNES: les entetes de colonnes (ex: 1 | X | 2)
3. Chaque LIGNE avec son ETIQUETTE puis les cotes

Format EXACT :
MATCH: equipe1 vs equipe2
SECTION: titre_exact_du_marche
COLONNES: col1 | col2 | ...
Ligne 1 (etiquette): cote1 | cote2 | ...
```

### UI — Frontend React
| Composant | Statut |
|-----------|--------|
| BetGrid (confirmation) | ✅ |
| Sidebar (cote cible, multi-sel) | ✅ |
| AnalysisPanel (1X2 + multi) | ✅ |
| CouponList | ✅ |
| Pagination (20/page) | ✅ |
| Barre progression (CSS pure) | ✅ |
| Vue JSON brute | ✅ |
| Bouton "Supprimer invalides" | ⚠️ Endpoint existe mais plus de filtre automatique |

### API — FastAPI
| Endpoint | Statut |
|----------|--------|
| GET /api/health | ✅ |
| POST /api/extract | ✅ |
| POST /api/analyze | ✅ |
| POST /api/filter-invalid | ⚠️ Appelle _validate_item (supprimé) → à mettre à jour |

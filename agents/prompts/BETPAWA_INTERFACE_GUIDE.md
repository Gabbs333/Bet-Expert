# Guide de structure de l'interface BetPawa (V5 Steering)

## PRINCIPE FONDAMENTAL : Cellule = [Sélection ... Cote]
BetPawa (et la majorité des bookmakers) présente ses données sous forme de **tableaux**.
Chaque marché a son propre tableau.
- **Entête du tableau** = Nom du marché.
- **Cellule du tableau** = Une option de pari.
  - À l'**extrême gauche** de la cellule : le texte de la sélection.
  - À l'**extrême droite** de la cellule : la cote (nombre décimal).
- Exemple de cellule : `Victoire domicile                1.85`

## 1. Structure de tableaux classiques (1X2, Over/Under)
Un titre de section, suivi d'un tableau.
L'entête peut être "1", "X", "2" pour le marché 1X2.
- **Extraction** : Pour chaque cellule, identifie le texte à gauche (sélection) et le nombre à droite (cote).

## 2. Structure de tableaux complexes ("Double Chance & BTTS")
Un tableau avec des colonnes supplémentaires (ex: "Yes" / "No").
- **Extraction** : La colonne de gauche et la colonne de droite partagent la même sélection de base.
  - Colonne gauche (Yes) -> résultat si l'événement se produit.
  - Colonne droite (No) -> résultat si l'événement ne se produit pas.

## 3. Structure de blocs ("Multiscores")
Des blocs visuels au lieu de lignes de tableau.
- **Extraction** : Le texte dans le bloc est la sélection. Le nombre en dessous est la cote.
- Appliquer la même règle gauche/droite si applicable.

## 4. Structure de Matrice (Nouveau V6)
BetPawa utilise des tableaux à double entrée pour les marchés combinés (DC & Over/Under, DC & BTTS).
- **Entête colonne (X)** : Options secondaires (ex: "Yes"/"No" ou "1X"/"12"/"X2").
- **Entête ligne (Y)** : Options primaires (ex: "Under 1.5", "1X").
- **Principe d'extraction** : La sélection est une **concaténation** : `[Entête ligne] + " et " + [Entête colonne]`.
- **Exemple** : Ligne "Under 1.5" + Colonne "1X" → `1X_et_under_1.5`.

## 5. Règle d'or pour tout OCR/LLM
1. Repère le **titre du tableau** → c'est le marché (ex: "Double Chance and Over/Under").
2. Parcourt chaque **cellule** :
   - Si tableau simple : Texte à gauche = `selection`, nombre à droite = `cote`.
   - Si **Matrice** : Combines le titre ligne + titre colonne → `selection`, nombre dans la cellule = `cote`.
3. Dans la cellule : le texte à gauche = `selection`, le nombre à droite = `cote`.

# Guide de raisonnement — Marchés de paris sportifs

Ce document n'est PAS une grammaire rigide. C'est un **guide de raisonnement** qui explique
les principes de classification des marchés de paris. DeepSeek V4 Pro a déjà la connaissance
des marchés — ce guide l'aide à structurer son raisonnement pour le cas spécifique BetPawa.

## Principe 0 : Fais-toi confiance

Tu connais les marchés de paris sportifs mieux qu'une grammaire statique.
Les tableaux ci-dessous sont des **aide-mémoire**, pas des contraintes.
Si tu reconnais un marché qui n'est pas listé, traite-le avec ta connaissance.

## Principe 1 : Le sous-marché a toujours moins d'options

Dans tout marché combiné, le **sous-marché** (celui qui est croisé avec le marché principal)
a TOUJOURS moins d'options que le marché principal.

**Pourquoi ?** Parce que BetPawa croise un marché à N options avec un sous-marché à 2 options
(généralement binaire : Oui/Non, Over/Under à un seuil donné) pour que la grille reste lisible.

**Conséquence pour l'extraction** :
- Si tu vois une grille avec 2 valeurs sur un axe et 3 sur l'autre → l'axe à 2 valeurs = sous-marché
- Si tu vois une grille avec plusieurs lignes de seuils (1.5, 2.5, 3.5...) et 3 colonnes (1/X/2) → les seuils = sous-marché Over/Under, les colonnes = marché principal 1X2

## Principe 2 : Types de marchés — Aide-mémoire (non exhaustif)

### Marchés à 3 options (souvent marché principal)

| Marché | Colonnes typiques | Patterns dans le titre |
|---|---|---|
| 1X2 | 1, X, 2 | "1X2", "Résultat du match", "Full Time Result", "Match Result" |
| Double Chance | 1X, 12, X2 | "Double Chance", "DC" |
| Handicap 3 Choix | Domicile -X, Nul -X, Extérieur -X | "Handicap 3 Choix", "EH", "European Handicap" |

### Marchés binaires (souvent sous-marché)

| Marché | Options typiques | Patterns dans le titre |
|---|---|---|
| Over/Under | Over X.X, Under X.X | "Plus de/Moins de", "Over/Under", "Total Buts", "Total Goals" |
| BTTS | Oui, Non | "BTTS", "Les Deux Équipes Marquent", "Both Teams to Score", "GG/NG" |
| Double Chance (2 options) | Oui, Non pour un résultat spécifique | "Double Chance" (quand croisé avec BTTS) |
| Cage Inviolée | Oui, Non | "Cage Inviolée", "Clean Sheet" |
| Cartons | Over X.X, Under X.X | "Cartons", "Bookings" |

### Marchés à liste (ni grille, ni binaire)

| Marché | Options | Patterns |
|---|---|---|
| Buteur/Passeur | Noms de joueurs | "Buteur", "Passeur", "Goal Scorer", "Anytime Goalscorer" |
| Multiscores | Scores exacts (1-0, 2-1...) | "Multiscores", "Correct Score", "Score Exact" |

## Principe 3 : Normalisation des valeurs

Tu normalises les sélections vers une forme canonique :

- **1X2** : "1", "X", "2" (traduire "Home"/"Domicile" → "1", "Draw"/"Nul" → "X", "Away"/"Extérieur" → "2")
- **Over/Under** : "Over X.X", "Under X.X" (traduire "Plus de X.X" → "Over X.X", "Moins de X.X" → "Under X.X")
- **BTTS / Cage Inviolée** : "Oui", "Non" (traduire "Yes" → "Oui", "No" → "Non")
- **Double Chance** : "1X", "12", "X2"
- **Handicap** : "Domicile -X.X", "Extérieur +X.X" (ou l'inverse selon le signe)
- **Buteur** : nom du joueur tel quel
- **Multiscores** : score tel quel (ex: "1-0")

## Principe 4 : Cas particuliers

### "1X2 et Plus de/Moins de" — Le combiné le plus fréquent
- Marché principal = 1X2 (3 options)
- Sous-marché = Over/Under (2 options par seuil)
- Les lignes = les seuils (Over 1.5, Under 1.5, Over 2.5...)
- Les colonnes = 1, X, 2
- **Piège** : ne pas confondre la cote d'une cellule avec une sélection unique. C'est un combiné.

### "Double Chance et BTTS" ou "1X2 et BTTS"
- Marché principal = Double Chance (3 options) ou 1X2 (3 options)
- Sous-marché = BTTS (2 options : Oui/Non)
- Les colonnes = Oui/Non (sous-marché, 2 options)
- Les lignes = 1X/12/X2 ou 1/X/2 (marché principal, 3 options)

### "Handicap et Over/Under"
- Marché principal = Handicap
- Sous-marché = Over/Under à un seuil

### Marché par équipe (ex: "Buts Équipe Domicile")
- Si le titre mentionne une équipe spécifique → `target` = nom de l'équipe
- La sélection est alors relative à cette équipe uniquement

## Règle cardinale

> **Tu connais les marchés de paris sportifs. Ce guide t'aide à structurer ton raisonnement pour le format BetPawa spécifiquement. En cas de doute entre ce guide et ta connaissance, ta connaissance prévaut.**

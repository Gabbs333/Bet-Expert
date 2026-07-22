# Principes de l'UI de Confirmation & Logique d'Extraction (BetPawa)

Ce document définit **pourquoi** BetPawa présente ses données comme il le fait, et comment
l'extraction doit interpréter cette présentation pour produire des données correctes.

---

## 1. Principe Fondamental : Cellule = Contexte Complet

Chaque cellule de pari chez BetPawa est une **unité atomique** identifiée par DEUX dimensions
dans le cas d'un marché combiné, et UNE dimension dans le cas d'un marché simple.

```
Cellule BetPawa = [CIBLE (sous-marché)] + [SELECTION (marché principal)] + [COTE]
```

Exemple concret — Marché "1X2 et Both Teams To Score" :
- **Cible** = `Oui` ou `Non` (le sous-marché BTTS)
- **Sélection** = `1`, `X`, ou `2` (le marché principal 1X2)
- **Cote** = le nombre dans la cellule

### Règle d'or pour l'extraction

> **Chaque cellule doit produire un item avec ses TROIS composants : cible, sélection, cote.**
> Si la cible est absente pour un marché combiné, l'item est INCOMPLET et doit être rejeté.

---

## 2. Logique de Disposition des Grilles BetPawa

BetPawa organise ses grilles selon une logique d'**espace visuel** :

### Marché Simple (1 dimension)
```
SECTION: 1X2
- 1: 1.85
- X: 3.40
- 2: 4.20
```
Une seule ligne de cellules. Pas de cible.

### Marché Combiné — Cas A : Sous-marché en LIGNES (ex: 1X2 & Over/Under)
```
|       | 1    | X    | 2    |
| O 1.5 | 1.40 | 7.49 | 14.12|
| U 1.5 | 7.47 | 17.59| 25.89|
```
- **Colonnes** = Marché principal (1, X, 2)
- **Lignes** = Sous-marché (Over 1.5, Under 1.5)
- **Cible** = étiquette de ligne (Over 1.5)
- **Sélection** = en-tête de colonne (1)

### Marché Combiné — Cas B : Sous-marché en COLONNES (ex: 1X2 & BTTS, DC & BTTS)
```
|       | Oui  | Non  |
| 1     | 1.85 | 3.50 |
| X     | 2.10 | 4.20 |
| 2     | 3.49 | 5.80 |
```
- **Colonnes** = Sous-marché (Oui, Non)
- **Lignes** = Marché principal (1, X, 2)
- **Cible** = en-tête de colonne (Oui)
- **Sélection** = étiquette de ligne (1)

### Règle de disposition

> **Le sous-marché (celui qui a MOINS d'options — binaire ou peu de seuils) est toujours
> celui qui définit les colonnes ou les lignes avec le moins de valeurs.**
>
> Peu importe la disposition visuelle, l'important est d'extraire le couple (CIBLE, SELECTION)
> pour chaque cellule. Le format `- Cible, Selection: cote` garantit cette atomicité.

---

## 3. Format d'Extraction Canonique

Le prompt de l'agent d'extraction doit demander ce format **indépendant de la disposition** :

```
SECTION: Nom exact du marche
- Cible, Selection: cote    ← marché combiné
- Selection: cote           ← marché simple
```

Exemples :
```
SECTION: 1X2 et Both Teams To Score
- Oui, 1: 1.85
- Non, 1: 3.50
- Oui, X: 2.10

SECTION: 1X2 et Plus de/Moins de
- Plus de 1.5, 1: 1.40
- Moins de 1.5, 1: 7.47

SECTION: 1X2
- 1: 1.85
- X: 3.40
```

---

## 4. Règles Anti-Hallucination pour l'Extraction

1. **Ne JAMAIS** traiter les données de l'en-tête du match (noms d'équipe, date, compétition)
   comme des SECTIONS ou des SÉLECTIONS.
2. **Toujours** exiger le couple (CIBLE, SELECTION) pour les marchés contenant "et" ou "&".
3. **Rejeter** tout item de marché combiné dont la cible est absente.
4. **Valider** que la cote est dans l'intervalle [1.01, 100].
5. **Valider** que la sélection ne contient pas un nom d'équipe.

---

## 5. Structure des Composants UI (React)

### BetCell (Atome)
```
[✓/✗] [libellé optionnel]    [cote]
```
- Toggle à l'extrême gauche
- Libellé au centre (présent uniquement pour les marchés simples)
- Cote à l'extrême droite, en gras

### Marché Simple → Pas d'en-têtes de colonnes, pas de labels de ligne
```
[✓] 1  1.85    [✓] X  3.40    [✓] 2  4.20
```

### Marché Combiné → En-têtes de colonnes (sélections) + labels de ligne (cibles)
```
        1          X          2
O 1.5   [✓] 1.40  [✓] 7.49   [✓] 14.12
U 1.5   [✓] 7.47  [✓] 17.59  [✓] 25.89
```

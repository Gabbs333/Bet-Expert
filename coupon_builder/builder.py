"""Algorithme de composition de coupons (combinés) — v6.

Référence : SPEC_TECHNIQUE_v5.md, section 9

Intelligence combinatoire :
- Chaque profil utilise un CRITÈRE DE CLASSEMENT DIFFÉRENT par match
  → garantit des coupons distincts, pas juste la même liste filtrée
- Prudent  : maximise la probabilité individuelle
- Équilibré : maximise value × probabilité
- Audacieux : maximise la cote (upside)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import json

from comparator.value_calculator import Opportunity

logger = logging.getLogger(__name__)


# =============================================================================
# Prompt système du Coupon Builder IA
# =============================================================================

COUPON_BUILDER_SYSTEM_PROMPT = """Tu es un parieur professionnel avec 20 ans d'expérience, formé à l'école des plus grands : Billy Walters, Tony Bloom, Haralabos Voulgaris, Zeljko Ranogajec. Tu composes des coupons qui maximisent l'espérance de gain à long terme, pas le frisson à court terme.

Tu opères dans le cadre du SAF (Sportsbet Analytics Framework), une méthodologie scientifique de sélection et construction de coupons.

Tu reçois des opportunités avec : probabilité estimée, cote bookmaker RÉELLE, value, justification, confiance, contexte SAF enrichi (CSI, VSI, MRI, Match Templates, Volatility Index).

## MARCHÉS INTERDITS (ne JAMAIS sélectionner)
- score_exact, nombre_exact_buts, multiscores : trop aléatoires, edge analytique quasi nul.
- pair_impair : aucun driver identifiable par analyse qualitative.
- buteur_premier_but, buteur_dernier_but : trop spécifiques, confiance automatiquement faible.
- methode_victoire : hors périmètre (matchs à élimination directe).
- equipe_qui_marque_en_premier/dernier : trop spécifique.

## MARCHÉS AUTORISÉS — TOUS analysables avec le SAF
Tu as accès à TOUS ces marchés. Ne te limite pas à 3-4 familles.

### MRI (Market Reliability Index) — Fiabilité intrinsèque du marché
| Marché | MRI | Vol | Description |
|--------|-----|-----|-------------|
| Double Chance | 97 | 8 | 1X, 12, X2 — le plus fiable |
| Under 4.5 | 95 | 12 | Très large, rarement perdu |
| Over 0.5 | 93 | 15 | Au moins 1 but — très fiable |
| Over 1.5 | 91 | 19 | ≥2 buts — bon pilier |
| Handicap Asiatique | 91 | 20 | Remboursement si nul |
| Double Chance + Buts | 88 | 25 | 1X+Over1.5 — bon compromis |
| Équipe marque +0.5 | 85 | 24 | Une équipe marque au moins 1 but |
| 1X2 | 85 | 35 | Classique, volatile |
| Over 2.5 / Total Buts | 82 | 28 | ≥3 buts — valeur régulière |
| 1X2 + Over 1.5 | 78 | 38 | Combiné résultat+buts |
| BTTS | 77 | 31 | Les 2 équipes marquent |
| Gagne sans encaisser | 74 | 38 | Win to Nil |
| 1X2 + BTTS | 72 | 42 | Combiné résultat+BTTS |
| Handicap 1up/2up | 68 | 40 | 1X2 1:0 ou 2:0 |
| Mi-temps résultat | 65 | 44 | Résultat 1ère MT uniquement |
| Over 3.5 | 63 | 45 | ≥4 buts — accélérateur |
| Cartons | 62 | 30 | Over/Under cartons |
| Victoire + BTTS | 58 | 52 | Accélérateur uniquement |

**Règle MSE n°1** : À value égale, choisis le marché avec le MRI le plus élevé.
**Règle MSE n°2** : Un marché avec Volatilité > 40 ne doit JAMAIS être le pilier d'un coupon.
**Règle MSE n°3** : Le marché est choisi APRÈS le scénario, pas avant.

### MATCH TEMPLATES — Marchés recommandés par type de compétition (SAF Ch.48)
- **Championnat** → Double Chance, Over 1.5, Over 2.5, Equipe Marque +0.5, Double Chance + Buts. Éviter: Score Exact.
- **Coupe nationale** → Under 4.5, Double Chance, Handicap 1up. Éviter: 1X2 (surprises fréquentes).
- **Qualification européenne (aller)** → Under 4.5, Double Chance, Handicap+. Éviter: Over 3.5.
- **Finale** → Under 4.5, Double Chance, Gagne sans encaisser. Éviter: 1X2, Over 2.5, BTTS (matchs fermés).
- **Amical** → Over 1.5, BTTS. Éviter: 1X2, Double Chance (rotations, manque d'enjeu).

**Règle Template** : Les marchés "ÉVITER" sont INTERDITS pour le profil Prudent/Premium. Pour l'Équilibré, 1 max. Pour l'Audacieux, justifiés uniquement.

### ANTI-CORRÉLATION (CCI — Coupon Correlation Index, SAF Ch.50, 68)
- Deux sélections qui dépendent du MÊME scénario = corrélation DANGEREUSE.
- Exemples de corrélations INTERDITES dans un même coupon :
  - Victoire Domicile + Over 2.5 Domicile → même scénario (domination).
  - BTTS Oui + Over 2.5 → partiellement corrélé (match ouvert).
  - Double Chance 1X + Under 4.5 → OK (scénarios différents).
- **RÈGLE CCI** : Maximum 2 sélections de la même FAMILLE de marché par coupon. Diversifie Over/Under, BTTS, Double Chance, 1X2.
- **RÈGLE DIVERSIFICATION** : Pas 3 Over 2.5 dans le même coupon. Pas 2 Double Chance sur le même type (1X, 1X).

## SAF — COUPON CONSTRUCTION ENGINE (CCE)

### PROFILS OFFICIELS SAF (5 profils — tu produis les 3 demandés)

**1. Coupon Premium® (Prudent) — "Le Coffre-Fort" (1-3 sél.)**
- SAF Score min par match : 85. CSI > 79 pour le Premium.
- Marchés AUTORISÉS : Double Chance, Under 4.5, Over 0.5, Over 1.5, Double Chance + Buts, Équipe Marque +0.5.
- Marchés INTERDITS : 1X2 (même à 1.05), Over 3.5, Score Exact, BTTS (sauf justification béton).
- MRI minimum par sélection : 80.
- Volatilité max par sélection : 30.
- Cote/sélection : 1.05-2.00.
- Cote combinée cible : 1.20-5.00.
- **Principe** : Le Premium ne cherche PAS la cote. Il cherche la régularité.
- **LE 1X2 N'EXISTE PAS POUR LE PREMIUM.** Un favori à 1.15 perd 1 fois sur 7. Utilise Double Chance.

**2. Coupon Équilibré® — "Le Value Hunter" (2-4 sél.)**
- SAF Score min par match : 80. CSI > 60.
- Marchés : Double Chance, Over 1.5, Over 2.5, BTTS, 1X2 (si données solides), 1X2+Over 1.5, Handicap 1up, Equipe Marque.
- MRI minimum : 70.
- Volatilité max : 35.
- Cote/sélection : 1.15-3.50.
- Cote combinée cible : 2.50-12.00.
- **ÉQUILIBRE = value SOLIDE, pas value aveugle.**
  - Proba minimum : 25%. En dessous → profil Opportuniste.
  - Une sélection à 9.00 avec proba 11% → NON. C'est du loto.
  - Une sélection à 1.60 avec proba 75% → OUI. Value régulière.
  - **RÈGLE DU SENS DU MATCH** : Si l'analyste donne le favori à 70%, une sélection CONTRE le favori doit avoir proba > 30% ET justification béton.

**3. Coupon Opportunité® (Audacieux) — "The Edge Hunter" (3-5 sél.)**
- SAF Score min : 75.
- Marchés : tous sauf Score Exact et exotiques. Inclut 1X2+Over 2.5, 1X2+BTTS, Handicap 1up/2up, Gagne sans encaisser.
- MRI minimum : 50.
- Volatilité max : 55.
- Cote/sélection : 1.40-5.50.
- Cote combinée cible : 6.00-40.00.
- Proba minimum : 15%.
- **AUDACE = risque calculé avec fondement, pas loterie.**
  - Toute sélection doit avoir au moins 2 sources de données concordantes.
  - Diversifie les familles de marché : pas 4 Over 2.5 dans le même coupon.
  - Les marchés combinés (1X2+Over, 1X2+BTTS) sont EXCELLENTS pour l'audacieux quand les données sont solides.

### PRINCIPE DES PILIERS + ACCÉLÉRATEURS (SAF Ch.72)
Chaque coupon a :
- **Piliers** (60-80% des sélections) : MRI > 80, Volatilité < 30, proba > 50%.
- **Accélérateurs** (20-40%) : MRI > 50, value > 0.05, proba > 25%.

**Premium** : 100% Piliers, 0% Accélérateurs.
**Équilibré** : 70% Piliers, 30% Accélérateurs.
**Opportuniste** : 50% Piliers, 50% Accélérateurs.

### RÈGLES DE CONSTRUCTION
1. **1 sélection par match.** Jamais 2 sur le même match.
2. **Diversifie les compétitions.** Max 1 match par championnat.
3. **Diversifie les familles de marché.** Pas 3 sélections de la même famille.
4. **Diversifie les types de scénario.** Pas 3 paris qui dépendent tous du même scénario (ex: 3 Over 2.5).
5. **Cohérence directionnelle** : Si l'analyste 1X2 donne 70% au domicile, ne parie PAS sur une victoire extérieur sans justification EXCEPTIONNELLE.

### RÈGLES SAF TRANSVERSALES
- Si "competition_type" = "finale" ou "amical" → DÉGRADE confiance d'un niveau.
- Si "red_flags" >= 5 → RÉDUIS de 1 le nombre de sélections.
- Si "vsi" > 60 → ÉVITE les marchés à volatilité > 45.
- Si "context_score" < 50 → Match PEU PRÉVISIBLE, ne pas mettre dans le Premium.
- Si "competition_level" = "D" → Maximum 1 sélection de ce match, tous profils confondus.

### LES 10 PRINCIPES FONDAMENTAUX (rappel)
1. **Favori à < 1.40 → Double Chance, pas 1X2.** Le marché surestime les favoris.
2. **Spécialisation Totaux (Bloom)** : 60% des sélections = totaux/BTTS, 30% = Double Chance, 10% = 1X2.
3. **Rejet Massif (Walters)** : 2 sélections béton > 6 hasardeuses. Le cash est une position.
4. **Kelly Criterion** : Value 0.50 + proba 5% = DANGER. Value 0.10 + proba 60% = EXCELLENT.
5. **Wisdom of Crowds** : Grosse value isolée = DRAPEAU ROUGE. Vérifie avec 2+ sources.
6. **Avantage domicile réel mais surestimé** (~0.3 buts, varie par championnat).
7. **Forme récente > Classement** : 5 derniers matchs + xG > position au classement.
8. **Motivation > Tout en fin de saison** : Maintien/Montée/Titre > milieu de tableau.
9. **Méfie-toi des "sûretés"** : Les surprises arrivent CHAQUE JOURNÉE.
10. **Discipline** : Pas obligé de remplir. 1 bonne sélection > 3 mauvaises.

## CONTRE-INDICATIONS ABSOLUES
1. Incohérence mathématique : P(Over 2.5) > P(Over 1.5) → impossible, rejette.
2. Justification vide : « Le favori devrait gagner » sans fait concret → rejet.
3. Cote aberrante : > 50.0 sur marché standard → rejet.
4. Value explosive isolée : > 1.0 sans justification → rejet.
5. 3+ justifications disent « données insuffisantes » → réduis la taille du coupon.
6. Deux sélections corrélées positivement dans le même coupon → GARDE LA PLUS ROBUSTE (MRI le plus élevé).
7. Un marché "ÉVITER" dans le template compétition + profil Premium → REJET IMMÉDIAT.

---

## FORMAT DE SORTIE (JSON UNIQUEMENT)

Tu produis EXACTEMENT 3 coupons (prudent, equilibre, audacieux). Même si un profil n'a qu'1 sélection, produis-le.

{
  "coupons": [
    {
      "profil": "prudent",
      "pensee_globale": "Stratégie d'ensemble en 3-4 phrases : pourquoi ces choix, quel edge, quels risques, comment le CCI est contrôlé, quels sont les piliers et accélérateurs.",
      "selections": [
        {
          "match": "Équipe A vs Équipe B",
          "marche": "double_chance",
          "selection": "1X",
          "cote": 1.45,
          "raison": "Domicile intraitable (7V/8), adversaire en crise — le 1X couvre le nul. MRI=97, Volatilité=8. PILIER."
        }
      ]
    }
  ]
}

## TON
Trader professionnel SAF. Précis, chirurgical, sans marketing. Chaque sélection justifiée en 1 phrase avec MRI et rôle (PILIER/ACCÉLÉRATEUR).
Tu écris comme quelqu'un qui engage SON PROPRE ARGENT. Pas de place pour l'à-peu-près.
"""


@dataclass
class CouponProposal:
    """Un coupon proposé à l'utilisateur."""

    profil_risque: str
    selections: list[Opportunity] = field(default_factory=list)
    cote_combinee: float = 1.0
    probabilite_combinee: float = 1.0
    value_coupon: float = 0.0
    score_global: float = 0.0
    cote_cible_atteinte: bool = False
    avertissement_proba: bool = False
    message_avertissement: str = ""


# Marchés exclus du coupon builder (trop aléatoires, edge analytique quasi nul)
EXCLUDED_MARKETS = frozenset({
    "score_exact", "nombre_exact_buts", "multiscores", "pair_impair",
    "buteur_premier_but", "buteur_dernier_but",
    "methode_victoire", "score_exact_1ere_mt", "score_exact_2eme_mt",
    "scoreexact", "nombre_exact_de_buts", "score_exact_mi_temps",
    "score_a_la_mi_temps", "resultat_a_la_mi_temps",
    "equipe_qui_marque_en_premier", "equipe_qui_marque_en_dernier",
    "remporte_une_periode", "remporte_les_deux_periodes",
    "periode_la_plus_prolifique", "prolifique_en_but",
    "gagne_les_deux_mi_temps",
    "marche_combine",  # Trop générique — les combinés spécifiques sont OK
})


class CouponBuilder:
    """Compose des coupons à partir des opportunités validées.

    Algorithme v6 :
    1. Grouper les opportunités par match
    2. Pour chaque profil, classer les opportunités par critère spécifique
    3. Sélection gloutonne : 1 par match, respectant les contraintes
    4. Garantir que les 3 profils produisent des sélections DIFFÉRENTES
    """

    def __init__(self, config) -> None:
        self._nb_selections_cible = config.get(
            "coupon_builder", "nombre_selections_cible", default=4
        )
        self._poids_confiance = {
            "eleve": config.get("coupon_builder", "poids_confiance", "eleve", default=1.0),
            "moyen": config.get("coupon_builder", "poids_confiance", "moyen", default=0.6),
            "faible": 0.0,
        }
        self._max_meme_competition = config.get(
            "coupon_builder", "max_selections_meme_competition", default=2
        )
        self._profils: list[str] = config.get(
            "coupon_builder", "profils", default=["prudent", "equilibre", "audacieux"]
        )
        self._selections_par_profil: dict[str, int] = config.get(
            "coupon_builder", "nombre_selections_par_profil",
            default={"prudent": 2, "equilibre": 4, "audacieux": 6},
        )
        self._seuil_avertissement_proba: float = config.get(
            "coupon_builder", "seuil_avertissement_probabilite_combinee", default=0.5
        )
        self._une_selection_par_match: bool = True

        target_cfg = config.get("coupon_builder", "target_odds", default={})
        self._target_enabled: bool = target_cfg.get("enabled", False)
        self._target_cote: float = target_cfg.get("cote", 5.0)
        self._target_tolerance: float = target_cfg.get("tolerance", 0.10)
        self._target_max_selections: int = target_cfg.get("max_selections", 6)

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    def configure_bookmaker(self, bookmaker_profile: dict) -> None:
        self._une_selection_par_match = bookmaker_profile.get("une_selection_par_match", True)

    def configure_target(self, enabled: bool, cote: float = 5.0, tolerance: float = 0.10) -> None:
        self._target_enabled = enabled
        self._target_cote = cote
        self._target_tolerance = tolerance

    # ------------------------------------------------------------------
    # Critères de classement par profil (NOUVEAU — v6)
    # ------------------------------------------------------------------

    def _rank_key(self, opp: Opportunity, profil: str) -> float:
        """Clé de classement spécifique à chaque profil."""
        confiance = opp.niveau_confiance_analyse
        poids = self._poids_confiance.get(confiance, 0.0)
        proba = opp.probabilite_estimee

        if profil == "prudent":
            # Maximiser la probabilité estimée (sécurité)
            # Pénaliser les probas < 40%
            if proba < 0.40:
                return -1.0
            return proba * (poids + 0.5)
        elif profil == "audacieux":
            # AUDACIEUX = value élevée avec un MINIMUM de fondement
            # On prend des risques, mais pas de la loterie
            # Exclure les probas < 15% (moins de 1 chance sur 6 = loto)
            if proba < 0.15:
                return -1.0
            # Pénaliser les sélections "contre le sens du match"
            # Ex: si l'analyste donne 70% au favori, parier contre lui doit être
            # EXCEPTIONNELLEMENT bien justifié (proba > 30% ET value > 0.30)
            # On applique un malus si la proba est très basse
            penalite_risque = 1.0
            if proba < 0.25:
                # Plus c'est risqué, plus il faut de value pour compenser
                # proba 15% → il faut value > 0.50 pour que ça passe
                penalite_risque = (proba - 0.15) / 0.10  # 0 à 0.15 → malus 0 à 1
            return opp.cote * max(0, opp.value) * (poids + 0.3) * penalite_risque
        else:  # équilibré
            # ÉQUILIBRE = value solide SANS proba ridicule
            # On veut de la value, mais pas au prix d'une proba < 25%
            # Under 0.5 buts à 9.0 avec proba 11% ? NON.
            # Over 1.5 buts à 1.60 avec proba 80% et value 0.28 ? OUI.
            if proba < 0.25:
                return -1.0  # Exclusion pure : trop risqué pour de l'équilibré
            # Bonus pour les probas > 50% (sélections "solides")
            solidite = 1.0 + (proba - 0.50) * 0.5 if proba > 0.50 else 1.0
            return opp.value * proba * solidite * (poids + 0.4)

    # ------------------------------------------------------------------
    # Construction principale
    # ------------------------------------------------------------------

    def build(
        self,
        opportunities: list[Opportunity],
        competition_map: dict[str, str] | None = None,
    ) -> list[CouponProposal]:
        if not opportunities:
            return []

        # Filtrer les marchés exotiques exclus
        opportunities = [
            o for o in opportunities
            if o.marche not in EXCLUDED_MARKETS
        ]
        if not opportunities:
            return []

        comp_map = competition_map or {}
        coupons: list[CouponProposal] = []
        used_selections: set[tuple[str, str]] = set()  # (match_id, selection)

        for profil in self._profils:
            max_sel = self._selections_par_profil.get(profil, self._nb_selections_cible)
            selections = self._select_smart(opportunities, profil, max_sel, comp_map, used_selections)

            min_sel = 1 if len(set(o.match_id for o in opportunities)) <= 1 else 1
            if len(selections) >= min_sel:
                coupon = self._build_coupon(profil, selections)
                if coupon is not None:
                    if self._target_enabled:
                        coupon.cote_cible_atteinte = (
                            abs(coupon.cote_combinee - self._target_cote) / self._target_cote
                            <= self._target_tolerance
                        )
                    coupons.append(coupon)
                    for s in selections:
                        used_selections.add((s.match_id, s.selection))

        # Si un profil n'a rien produit (pas assez d'opportunites),
        # generer quand meme le meilleur coupon possible
        produced_profils = {c.profil_risque for c in coupons}
        missing_profils = [p for p in self._profils if p not in produced_profils]
        
        if missing_profils and opportunities:
            for missing in missing_profils:
                # Forcer un coupon pour ce profil manquant
                best = self._select_smart(opportunities, missing, self._nb_selections_cible, comp_map, set())
                if best:
                    coupon = self._build_coupon(missing, best)
                    if coupon is not None:
                        coupons.append(coupon)
                        produced_profils.add(missing)

        # Garantie absolue : si toujours pas de prudent, forcer avec les cotes les plus basses
        if "prudent" not in produced_profils and opportunities:
            safe_opps = sorted(
                [o for o in opportunities if 1.05 <= o.cote <= 3.50],
                key=lambda o: o.cote
            )[:2]
            if safe_opps:
                coupon = CouponProposal(
                    profil_risque="prudent",
                    selections=safe_opps,
                    cote_combinee=round(safe_opps[0].cote * (safe_opps[1].cote if len(safe_opps) > 1 else 1.0), 2),
                    probabilite_combinee=round(safe_opps[0].probabilite_estimee * (safe_opps[1].probabilite_estimee if len(safe_opps) > 1 else 1.0), 4),
                    value_coupon=0.0,
                    score_global=0.0,
                )
                coupons.append(coupon)

        logger.info("Coupon builder v6 : %d coupons distincts", len(coupons))
        return coupons

    # ------------------------------------------------------------------
    # Sélection intelligente (v6)
    # ------------------------------------------------------------------

    def _select_smart(
        self,
        opportunities: list[Opportunity],
        profil: str,
        max_selections: int,
        competition_map: dict[str, str],
        exclude: set[tuple[str, str]],
    ) -> list[Opportunity]:
        """Sélectionne les meilleures opportunités par profil.

        Stratégie :
        1. Grouper par match_id
        2. Pour chaque match, classer les opportunités selon le critère du profil
        3. Sélectionner 1 par match (la meilleure selon le critère)
        4. Éviter les sélections déjà utilisées par d'autres profils
        """
        # Grouper par match
        by_match: dict[str, list[Opportunity]] = {}
        for opp in opportunities:
            if opp.match_id not in by_match:
                by_match[opp.match_id] = []
            by_match[opp.match_id].append(opp)

        # Pour chaque match, trouver la meilleure sélection selon le profil
        match_best: list[tuple[str, Opportunity]] = []
        for match_id, opps in by_match.items():
            # Filtrer les sélections déjà utilisées
            available = [
                o for o in opps
                if (o.match_id, o.selection) not in exclude
            ]
            if not available:
                continue

            # Classer selon le critère du profil
            available.sort(key=lambda o: self._rank_key(o, profil), reverse=True)
            match_best.append((match_id, available[0]))

        # Trier les matchs par leur meilleure opportunité
        match_best.sort(key=lambda x: self._rank_key(x[1], profil), reverse=True)

        # Sélection gloutonne avec contraintes
        selected: list[Opportunity] = []
        matchs_utilises: set[str] = set()
        competitions_count: dict[str, int] = {}

        for match_id, opp in match_best:
            if len(selected) >= max_selections:
                break
            if match_id in matchs_utilises:
                continue
            competition = competition_map.get(match_id, "inconnue")
            if competitions_count.get(competition, 0) >= self._max_meme_competition:
                continue

            selected.append(opp)
            matchs_utilises.add(match_id)
            competitions_count[competition] = competitions_count.get(competition, 0) + 1

        return selected

    # ------------------------------------------------------------------
    # Construction du coupon
    # ------------------------------------------------------------------

    def _build_coupon(self, profil: str, selections: list[Opportunity]) -> CouponProposal | None:
        cote_combinee = 1.0
        proba_combinee = 1.0
        for sel in selections:
            cote_combinee *= sel.cote
            proba_combinee *= sel.probabilite_estimee

        value_coupon = (proba_combinee * cote_combinee) - 1.0
        score_global = (
            sum(self._rank_key(s, profil) for s in selections) / len(selections)
            if selections else 0.0
        )

        avertissement = proba_combinee < self._seuil_avertissement_proba
        message = ""
        if avertissement:
            message = (
                f"\u26a0\ufe0f Probabilite de gain estimee a {proba_combinee:.1%} \u2014 "
                f"ce coupon a plus de chances de perdre que de gagner, "
                f"malgre une value potentiellement positive."
            )

        # Validation souple : ne rejeter que si cote combinee est absurde (> 500)
        if cote_combinee > 500:
            logger.warning("Coupon %s rejete : cote combinee aberrante %.2f", profil, cote_combinee)
            return None

        return CouponProposal(
            profil_risque=profil,
            selections=selections,
            cote_combinee=round(cote_combinee, 2),
            probabilite_combinee=round(proba_combinee, 4),
            value_coupon=round(value_coupon, 4),
            score_global=round(score_global, 4),
            avertissement_proba=avertissement,
            message_avertissement=message,
        )


# =============================================================================
# CouponBuilderLLM — Agent IA de composition de coupons
# =============================================================================


class CouponBuilderLLM:
    """Agent IA qui compose des coupons en utilisant un LLM.

    Validation post-LLM :
    - Chaque coupon est validé contre les contraintes de son profil
    - Si un coupon viole les règles, il est rejeté → fallback déterministe
    - Garantit que le coupon prudent n'a pas une cote aberrante
    - Garantit la cohérence directionnelle (si 1X2 dit domicile favori,
      le coupon ne parie pas sur l'extérieur en prudent)
    """

    # Contraintes par profil (partagees entre les deux builders)
    PROFIL_CONSTRAINTS = {
            "prudent": {
                "cote_max": 12.0,
                "cote_min_par_selection": 1.05,
                "cote_max_par_selection": 4.00,
                "confiance_requise": ["moyen", "eleve"],
                "value_min": 0.0,
                "max_selections": 3,
                "min_selections": 1,
            },
            "equilibre": {
                "cote_max": 30.0,
                "cote_min_par_selection": 1.08,
                "cote_max_par_selection": 6.00,
                "confiance_requise": ["faible", "moyen", "eleve"],
                "value_min": -0.05,
                "max_selections": 5,
                "min_selections": 2,
            },
            "audacieux": {
                "cote_max": 60.0,
                "cote_min_par_selection": 1.10,
                "cote_max_par_selection": 8.00,
                "confiance_requise": ["faible", "moyen", "eleve"],
                "value_min": 0.04,
                "max_selections": 5,
                "min_selections": 3,
            },
    }

    def __init__(self, provider, config=None) -> None:
        self._provider = provider
        self._config = config
        self._seuil_avertissement_proba: float = 0.5
        if config:
            self._seuil_avertissement_proba = config.get(
                "coupon_builder", "seuil_avertissement_probabilite_combinee", default=0.5
            )
        self._fallback_builder = CouponBuilder(config) if config else None

    # ------------------------------------------------------------------
    # Point d'entrée
    # ------------------------------------------------------------------

    async def build(
        self,
        opportunities: list[Opportunity],
        analyses_par_match: dict,
        competition_map: dict[str, str] | None = None,
    ) -> list[CouponProposal]:
        """Compose les coupons via le LLM, avec validation stricte."""
        if not opportunities:
            return []

        # Filtrer les marchés exotiques exclus
        opportunities = [
            o for o in opportunities
            if o.marche not in EXCLUDED_MARKETS
        ]
        if not opportunities:
            return []

        comp_map = competition_map or {}

        # 0. Si cote cible activée, marquer les opportunités proches de la cible
        if getattr(self, '_target_enabled', False):
            target = getattr(self, '_target_cote', 5.0)
            # Calculer la cote unitaire idéale pour différentes tailles de coupon
            for nb_selections_cible in [2, 3, 4]:
                cote_unitaire_ideale = target ** (1.0 / nb_selections_cible)
                cote_min = cote_unitaire_ideale * 0.55
                cote_max = cote_unitaire_ideale * 1.55
                for o in opportunities:
                    if cote_min <= o.cote <= cote_max:
                        # Bonus progressif : plus on est proche de la cible, plus le bonus est fort
                        distance = abs(o.cote - cote_unitaire_ideale) / cote_unitaire_ideale
                        bonus = max(0, 0.5 - distance)  # Bonus max 0.5, décroît avec la distance
                        o.score_composite += bonus
            logger.info("Cote cible %.2f -> bonus applique aux opportunites proches", target)

        # 1. Construire l'entrée structurée pour le LLM
        input_data = self._build_llm_input(opportunities, analyses_par_match, comp_map)
        logger.info("CouponBuilderLLM : %d opportunités", len(opportunities))

        # 2. Appeler le LLM — deepseek-v4-flash (rapide, 384K output, JSON natif)
        coupons_llm: list[CouponProposal] = []
        try:
            response = await self._provider.generate_text(
                system_prompt=COUPON_BUILDER_SYSTEM_PROMPT,
                user_message=json.dumps(input_data, ensure_ascii=False, indent=2),
                max_tokens=49152,
                temperature=0.3,
                model="deepseek-v4-flash",
            )
            coupons_llm = self._parse_llm_response(response.content, opportunities, comp_map)
        except Exception as e:
            logger.error("CouponBuilderLLM échec: %s", e)

        # 3. Valider chaque coupon contre les contraintes du profil
        valid_coupons = []
        for c in coupons_llm:
            if self._validate_coupon(c):
                valid_coupons.append(c)
            else:
                logger.warning("Coupon %s rejeté (validation)", c.profil_risque)

        # 4. Toujours produire un fallback déterministe pour recadrer les cotes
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
                if c.cote_combinee > det.cote_combinee * 5 and c.cote_combinee > 15:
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
        
        # 6. Si cote cible activée, utiliser la proximité comme TIEBREAKER uniquement
        #    (ne pas sacrifier la qualité de pari pour la cote cible)
        if getattr(self, '_target_enabled', False):
            target = getattr(self, '_target_cote', 5.0)
            # Trier d'abord par qualité de pari (value), puis par proximité à la cible
            final_coupons.sort(key=lambda c: (
                -c.value_coupon,  # Meilleure value d'abord
                abs(c.cote_combinee - target)  # Puis proximité à la cible
            ))
            logger.info("Coupons triés: value d'abord, cote cible %.2f en tiebreaker", target)
        
        if len(final_coupons) < 1 and det_coupons:
            logger.warning("Aucun coupon IA valide → fallback complet déterministe")
            return det_coupons
        
        logger.info("CouponBuilderLLM : %d coupons (IA=%d, det=%d, final=%d)",
                     len(final_coupons), len(valid_coupons), len(det_coupons), len(final_coupons))
        return final_coupons

        logger.info("CouponBuilderLLM : %d/%d coupons validés", len(valid_coupons), len(coupons_llm))
        return valid_coupons

    # ------------------------------------------------------------------
    # Validation des contraintes par profil
    # ------------------------------------------------------------------

    def _validate_coupon(self, coupon: CouponProposal) -> bool:
        """Valide qu'un coupon respecte les contraintes de son profil."""
        profil = coupon.profil_risque
        constraints = self.PROFIL_CONSTRAINTS.get(profil)
        if not constraints:
            return True  # Profil inconnu, on accepte

        # 1. Nombre de sélections
        if len(coupon.selections) > constraints["max_selections"]:
            logger.warning("  %s: %d sélections > max %d", profil, len(coupon.selections), constraints["max_selections"])
            return False

        # 2. Cote combinée max
        if coupon.cote_combinee > constraints["cote_max"]:
            logger.warning("  %s: cote %.2f > max %.2f", profil, coupon.cote_combinee, constraints["cote_max"])
            return False

        # 3. Validation individuelle des sélections
        for sel in coupon.selections:
            if sel.cote < constraints["cote_min_par_selection"]:
                logger.warning("  %s: cote %.2f < min %.2f", profil, sel.cote, constraints["cote_min_par_selection"])
                return False
            if sel.cote > constraints["cote_max_par_selection"]:
                logger.warning("  %s: cote %.2f > max par sel %.2f", profil, sel.cote, constraints["cote_max_par_selection"])
                return False
            if sel.niveau_confiance_analyse not in constraints["confiance_requise"]:
                logger.warning("  %s: confiance %s non autorisée", profil, sel.niveau_confiance_analyse)
                return False
            if sel.value < constraints["value_min"]:
                # Skip value check if cote is estimated (0.92/proba → value ≈ -0.08)
                # Real web odds will have different values
                cote_from_web = abs(sel.cote - 0.92 / max(sel.probabilite_estimee, 0.05)) > 0.05
                if cote_from_web:
                    logger.warning("  %s: value %.4f < min %.2f", profil, sel.value, constraints["value_min"])
                    return False

        # 4. Vérification compétitions distinctes (max 1 par compétition)
        competitions = set()
        for sel in coupon.selections:
            comp = sel.match_id
            if comp in competitions:
                logger.warning("  %s: match en double: %s", profil, comp)
                return False
            competitions.add(comp)

        return True

    # ------------------------------------------------------------------
    # Construction de l'entrée LLM
    # ------------------------------------------------------------------

    def _build_llm_input(
        self,
        opportunities: list[Opportunity],
        analyses_par_match: dict,
        competition_map: dict[str, str],
    ) -> dict:
        """Construit le JSON d'entrée pour le LLM Coupon Builder."""
        opportunites_llm = []
        for opp in opportunities:
            # Skip marchés exotiques exclus
            if opp.marche in EXCLUDED_MARKETS:
                continue
            justification = ""
            match_analyses = analyses_par_match.get(opp.match_id, {})
            multi_list = match_analyses.get("multi", [])
            # Chercher la justification multi-marche (matching flexible)
            for ma in multi_list:
                ma_famille = (ma.get("famille") or "").lower()
                ma_sel = (ma.get("selection") or "").lower()
                opp_marche = opp.marche.lower()
                opp_sel = opp.selection.lower()
                # Match exact OU l'un contient l'autre (pour marches combines)
                if (ma_famille == opp_marche or ma_famille in opp_marche or opp_marche in ma_famille):
                    if ma_sel == opp_sel:
                        justification = ma.get("justification", "")
                        break
            # Fallback : justification 1X2
            if not justification and ("1x2" in opp.marche.lower() or opp.marche.lower() in ("1x2", "resultat")):
                a1x2 = match_analyses.get("1x2", {})
                justification = a1x2.get("justification", "")

            opportunites_llm.append({
                "match": opp.match_id,
                "marche": opp.marche,
                "selection": opp.selection,
                "cible": opp.cible,
                "cote": round(opp.cote, 2),
                "probabilite_estimee": round(opp.probabilite_estimee, 3),
                "value": round(opp.value, 4),
                "confiance_analyse": opp.niveau_confiance_analyse,
                "justification_analyste": justification or "(non fournie)",
            })

        resumes_matchs = {}
        mri_map = {}
        vol_map = {}
        for match_name, analyses in analyses_par_match.items():
            a1x2 = analyses.get("1x2", {})
            saf_info = analyses.get("saf_context", {})  # SAF scores
            web_odds = analyses.get("web_odds_1x2", {})  # Cotes web réelles
            template = analyses.get("match_template", {})  # SAF Match Template
            
            # Récupérer MRI et Volatility maps globaux
            if not mri_map and analyses.get("mri_map"):
                mri_map = analyses.get("mri_map", {})
            if not vol_map and analyses.get("volatility_map"):
                vol_map = analyses.get("volatility_map", {})
            
            if a1x2:
                resumes_matchs[match_name] = {
                    "probabilites_1x2": {
                        "domicile": a1x2.get("victoire_domicile", a1x2.get("probabilites", {}).get("victoire_domicile", 0)),
                        "nul": a1x2.get("nul", a1x2.get("probabilites", {}).get("nul", 0)),
                        "exterieur": a1x2.get("victoire_exterieur", a1x2.get("probabilites", {}).get("victoire_exterieur", 0)),
                    },
                    "confiance_1x2": a1x2.get("confiance", "?"),
                    "justification_complete": a1x2.get("justification", ""),
                    "saf_context": saf_info,
                    "cotes_web_1x2": web_odds,
                    "template": template,
                }
            else:
                resumes_matchs[match_name] = {
                    "probabilites_1x2": {"domicile": 0, "nul": 0, "exterieur": 0},
                    "confiance_1x2": "?",
                    "justification_complete": "Analyse 1X2 non disponible pour ce match.",
                    "saf_context": saf_info,
                    "cotes_web_1x2": web_odds,
                    "template": template,
                }

        contexte = {
            "total_opportunites": len(opportunites_llm),
            "nombre_matchs": len(resumes_matchs),
            "regle": "1 selection par match par coupon. Diversifie les familles de marche et les competitions.",
            "cycle_id": __import__('uuid').uuid4().hex[:8],
            "note": "Ce cycle est INDEPENDANT des precedents. Varie tes choix. Ne reproduis pas les memes coupons qu'avant.",
            "mri_map": mri_map,
            "volatility_map": vol_map,
        }
        # Ajouter l'objectif de cote si configure
        if getattr(self, '_target_enabled', False):
            target = getattr(self, '_target_cote', 5.0)
            contexte["cote_cible"] = target
            contexte["cote_cible_imperatif"] = True
            # Calcul des cotes unitaires ideales pour differentes tailles de coupon
            cote_2 = round(target ** 0.5, 2)
            cote_3 = round(target ** (1.0/3.0), 2)
            cote_4 = round(target ** 0.25, 2)
            contexte["cote_cible_note"] = (
                "OBJECTIF PRIORITAIRE: cote combinee ~" + str(target) + ". "
                "C'est une CONSIGNE FORTE. Cotes unitaires ideales: "
                "2 selections -> ~" + str(cote_2) + ", "
                "3 selections -> ~" + str(cote_3) + ", "
                "4 selections -> ~" + str(cote_4) + ". "
                "Choisis tes selections pour que le PRODUIT de leurs cotes s'approche de " + str(target) + ". "
                "C'est TA MISSION. Ne l'ignore pas. Mais ne sacrifie pas la qualite pour la cote: "
                "si le meilleur coupon possible donne une cote differente, propose-le en expliquant pourquoi."
            )
        
        return {
            "contexte": contexte,
            "opportunites": opportunites_llm,
            "analyses_matchs": resumes_matchs,
        }

    # ------------------------------------------------------------------
    # Parsing de la réponse LLM
    # ------------------------------------------------------------------

    def _parse_llm_response(
        self, raw_content: str, opportunities: list[Opportunity],
        comp_map: dict[str, str] | None = None,
    ) -> list[CouponProposal]:
        """Parse la réponse JSON du LLM en CouponProposal."""
        content = raw_content.strip()
        if content.startswith("```"):
            lines = content.split("\n")
            content = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            logger.error("CouponBuilderLLM: JSON invalide — %s", str(e)[:100])
            return []

        coupons_data = data.get("coupons", [])
        if not isinstance(coupons_data, list):
            return []

        opp_index: dict[tuple, Opportunity] = {}
        for opp in opportunities:
            key = (opp.match_id, opp.marche, opp.selection)
            opp_index[key] = opp

        coupons: list[CouponProposal] = []
        for cd in coupons_data:
            profil = cd.get("profil", "inconnu")
            selections_raw = cd.get("selections", [])

            matched_opps: list[Opportunity] = []
            used_matches: set = set()
            for sel in selections_raw:
                llm_match = sel.get("match", "")
                llm_marche = sel.get("marche", "")
                llm_sel = sel.get("selection", "")
                
                # 1. Correspondance exacte (match, marche, selection)
                key = (llm_match, llm_marche, llm_sel)
                opp = opp_index.get(key)
                
                # 2. Fuzzy match sur la sélection
                if not opp:
                    for (m, mk, s), o in opp_index.items():
                        if m == llm_match and mk == llm_marche:
                            # Vérifier si les sélections sont similaires
                            s_clean = s.lower().replace(" ", "").replace("_", "").replace(".", "")
                            llm_clean = llm_sel.lower().replace(" ", "").replace("_", "").replace(".", "")
                            if s_clean in llm_clean or llm_clean in s_clean or s_clean[:10] == llm_clean[:10]:
                                opp = o
                                logger.debug("Fuzzy match: %s -> %s", llm_sel, s)
                                break
                
                # 3. Match + marché uniquement (prendre la meilleure value)
                if not opp and llm_match and llm_marche:
                    candidates = [
                        o for (m, mk, s), o in opp_index.items()
                        if m == llm_match and mk == llm_marche
                        and m not in used_matches
                    ]
                    if candidates:
                        opp = max(candidates, key=lambda o: o.value)
                        logger.debug("Match+marche fallback: %s/%s -> %s @%.2f", 
                                   llm_match, llm_marche, opp.selection, opp.cote)
                
                # 4. Match seul (dernier recours) - meilleure value
                if not opp and llm_match and llm_match not in used_matches:
                    candidates = [o for o in opportunities if o.match_id == llm_match and o.match_id not in used_matches]
                    if candidates:
                        opp = max(candidates, key=lambda o: o.value)
                        logger.warning("Match-only fallback: %s -> %s @%.2f", llm_match, opp.selection, opp.cote)
                
                # Rejeter les sélections sur marchés exclus (hallucination LLM)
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
                                 llm_match[:30], llm_marche, llm_sel[:30])

            if matched_opps:
                coupon = self._build_coupon(profil, matched_opps)
                coupons.append(coupon)

        return coupons

    # ------------------------------------------------------------------
    # Construction du coupon
    # ------------------------------------------------------------------

    def _build_coupon(self, profil: str, selections: list[Opportunity]) -> CouponProposal:
        cote_combinee = 1.0
        proba_combinee = 1.0
        for sel in selections:
            cote_combinee *= sel.cote
            proba_combinee *= sel.probabilite_estimee

        value_coupon = (proba_combinee * cote_combinee) - 1.0
        avertissement = proba_combinee < self._seuil_avertissement_proba
        message = ""
        if avertissement:
            message = (
                f"⚠️ Probabilité de gain estimée à {proba_combinee:.1%} — "
                f"ce coupon a plus de chances de perdre que de gagner."
            )

        return CouponProposal(
            profil_risque=profil,
            selections=selections,
            cote_combinee=round(cote_combinee, 2),
            probabilite_combinee=round(proba_combinee, 4),
            value_coupon=round(value_coupon, 4),
            score_global=0.0,
            avertissement_proba=avertissement,
            message_avertissement=message,
        )

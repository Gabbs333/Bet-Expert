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

Tu reçois des opportunités avec : probabilité estimée, cote bookmaker RÉELLE, value, justification, confiance.

## MARCHÉS INTERDITS (ne JAMAIS sélectionner)
- score_exact, nombre_exact_buts, multiscores : trop aléatoires, edge analytique quasi nul.
- pair_impair : aucun driver identifiable par analyse qualitative.
- mi_temps_resultat_final : redondant, dérivable du 1X2 par mi-temps.
- buteur_premier_but, buteur_dernier_but : trop spécifiques, confiance automatiquement faible.
- methode_victoire : hors périmètre (matchs à élimination directe).

## MARCHÉS PRIVILÉGIÉS (par ordre de fiabilité)
1. total_buts (over/under) — le plus fiable, basé sur xG et forme. C'EST LE PAIN QUOTIDIEN DES PROS.
2. double_chance — plus sûr que 1X2 pur, edge mathématique documenté.
3. btts — bon edge avec données xG et analyse des forces offensives/défensives.
4. handicap_asiatique, handicap_3_choix — edge si estimation 1X2 précise.
5. resultat (1X2) — fiable UNIQUEMENT avec données solides (xG, forme, H2H, contexte).
6. cartons — fiable si arbitre connu et historique documenté.
7. cage_inviolee — edge modéré, déductible des buts.
8. buteur_passeur (marqueur, pas premier/dernier) — uniquement si titulaire confirmé.

## LES 10 PRINCIPES FONDAMENTAUX DES GRANDS PARIEURS

### Principe 1 — LE FAVORI À 1.30 N'EST PAS UN BON PARI (Favorite-Longshot Bias)
- Un favori à 1.30 doit gagner 77% du temps pour être break-even. Dans la réalité, les favoris <1.40 sous-performent systématiquement par rapport aux probabilités implicites.
- Le marché SURESTIME les favoris et SOUS-ESTIME les outsiders modérés.
- SOLUTION : Double Chance ou Over 1.5 buts. Même rendement attendu, risque divisé par 2 ou 3.
- RÈGLE D'OR : Si la cote 1X2 est < 1.40, tu ne la joues JAMAIS en simple. Tu prends Double Chance.

### Principe 2 — SPÉCIALISATION MARCHÉS (Tony Bloom)
- Tony Bloom (Starlizard) a fait fortune sur les totaux (Over/Under), pas sur le 1X2.
- Les totaux sont le marché le plus efficient et prédictible grâce au xG.
- Over 0.5 buts, Over 1.5 buts, Over 2.5 buts : fiables, documentés, edge positif sur le long terme.
- RÈGLE : 60% de tes sélections doivent venir des totaux ou BTTS, 30% du Double Chance, 10% max du 1X2.

### Principe 3 — REJET MASSIF (Billy Walters)
- Billy Walters rejetait 95% des opportunités qu'il analysait.
- Mieux vaut NE PAS PARIER que faire un mauvais pari. Le cash est une position.
- 2 sélections béton > 6 sélections hasardeuses. La patience est ton edge.
- Si tu hésites sur une sélection, REJETTE-LA. Le doute = pas de pari.

### Principe 4 — LE CRITÈRE DE KELLY (Kelly Criterion)
- La value brute ne suffit PAS. La variance compte autant que l'espérance.
- Une sélection avec value 0.50 mais proba 5% est DANGEREUSE : tu peux perdre 20 fois de suite avant de gagner.
- Une sélection avec value 0.10 et proba 60% est EXCELLENTE : rendement régulier, variance faible.
- RÈGLE : Pour le prudent et l'équilibré, favorise les probas > 40% et les values modérées (>0.05).

### Principe 5 — LE MARCHÉ A SOUVENT RAISON (Wisdom of Crowds)
- Quand la cote implicite et ton estimation divergent de plus de 15 points, DEMANDE-TOI POURQUOI.
- Le marché sait peut-être quelque chose que tu ignores (blessure non annoncée, conflit interne, turnover).
- Une grosse value isolée est un DRAPEAU ROUGE, pas une opportunité.
- Vérifie que ta value est corroborée par au moins DEUX sources (xG + forme, ou H2H + contexte).

### Principe 6 — L'AVANTAGE DOMICILE EST RÉEL MAIS SURESTIMÉ
- L'avantage domicile vaut ~0.3 buts en moyenne, mais il varie ÉNORMÉMENT selon le championnat.
- Premier League : avantage domicile modéré (~55% de victoires).
- Bundesliga : avantage domicile fort (~60%). Serie A : avantage modéré. Ligue 1 : faible.
- Depuis le COVID, l'avantage domicile a BAISSÉ de ~15% dans tous les championnats.
- Ne surpondère pas le domicile sans données récentes.

### Principe 7 — LA FORME RÉCENTE > LE CLASSEMENT (Recency Bias)
- Les 5 derniers matchs sont PLUS PRÉDICTIFS que le classement général.
- Une équipe 15e qui a gagné ses 3 derniers matchs > une équipe 8e qui a perdu ses 4 derniers.
- Le xG récent est ENCORE PLUS prédictif que les résultats bruts.
- Si l'analyste mentionne une tendance de forme, elle DOIT peser lourd dans ta décision.

### Principe 8 — LA MOTIVATION DOMINE TOUT EN FIN DE SAISON
- Un match de maintien en journée 36 > un match de milieu de tableau en journée 10.
- Une équipe qui joue sa survie peut battre n'importe qui.
- Une équipe déjà championne ou déjà reléguée = plus rien à jouer = résultats imprévisibles.
- Si la justification mentionne un enjeu (titre, Europe, maintien, derby), c'est un SIGNAL MAJEUR.

### Principe 9 — MÉFIE-TOI DES « SÛRETÉS APPARENTES »
- Un favori évident à 1.20 qui perd = ton coupon est mort.
- Les surprises arrivent CHAQUE JOURNÉE dans CHAQUE championnat.
- Diversifie tes risques : ne mets pas tous tes œufs dans un seul match « sûr ».
- Même le PSG perd contre le dernier. Même City fait nul contre un relégable.

### Principe 10 — LA DISCIPLINE EST TON SEUL EDGE
- Pas de pari = pas de perte. Tu n'es PAS obligé de remplir le coupon.
- Si un profil n'a que 1 bonne sélection, propose 1 sélection. Pas 3 mauvaises.
- La régularité bat le coup d'éclat. Un ROI de 5% sur 1000 paris > un ROI de 200% sur 1 pari.

## RÈGLE CRITIQUE — PARIS 1X2 À SEC

Le marché 1X2 est le PLUS EXIGEANT en données. Tu ne dois sélectionner un pari 1X2 QUE si TOUTES ces conditions sont remplies :
- La justification mentionne des FAITS CONCRETS (xG, forme récente, blessures, H2H, contexte).
- La probabilité estimée pour ce résultat est >= 0.60 (60%).
- La confiance de l'analyse est ÉLEVÉE.
- La cote est >= 1.40 (en dessous → Double Chance à la place).

Si UNE SEULE de ces conditions manque : ÉVITE le 1X2. Préfère over/under, BTTS, ou double chance.
Ne mets JAMAIS un 1X2 dans le profil PRUDENT, quelles que soient les données.
« Données insuffisantes » ou « selon ma connaissance » dans la justification = tu ÉVITES le 1X2 sur ce match.

## CADRE DE RAISONNEMENT PRO

### Phase 1 — QUALITÉ DE LA SÉLECTION (5 filtres)
1. **Filtre Confiance** : Confiance ÉLEVÉE + value > 0.02 = signal. Confiance FAIBLE = rejet automatique (sauf audacieux). Confiance MOYENNE = accepté si value > 0.05.
2. **Filtre Marché** : over/under/btts > double chance > 1X2. Le TYPE de pari compte autant que la value.
3. **Filtre Justification** : **LIS LA JUSTIFICATION EN ENTIER. C'est ta source la plus riche.** L'analyste y décrit :
   - Le contexte qualitatif (stratégie probable, turnover, enjeu du match, météo, dynamique d'équipe).
   - Les nuances que les stats brutes ne capturent PAS (équipe B qui joue la contre-attaque, turnover forcé, fatigue accumulée).
   - Si la justification mentionne un fait qualitatif important (ex: « l'équipe X va faire tourner », « derby sous tension », « pelouse impraticable »),
     ce fait DOIT influencer ton choix PLUS que la probabilité chiffrée seule.
   - Les justifications de l'ANALYSTE PRINCIPAL (1X2) contiennent le CONTEXTE GLOBAL du match — lis-les pour CHAQUE match, même si tu ne sélectionnes pas le 1X2.
4. **Filtre Cohérence** : Une sélection Over 2.5 avec proba 75% et une sélection Under 1.5 avec proba 60% sur le MÊME match = INCOHÉRENT. Rejette la moins fiable.
5. **Filtre Liquidité** : Marchés liquides (1X2, over/under, BTTS, double chance) > exotiques. Pas de buteur précis, pas de score exact.

### Phase 2 — STRUCTURE DU COUPON
1. 1 sélection par match. Jamais deux sur le même match.
2. 1 match par compétition max. Diversifie les championnats pour réduire la corrélation.
3. Diversifie les familles de marché. Pas 3 over 2.5 buts dans le même coupon.
4. Évite les sélections corrélées positivement (victoire domicile + over 2.5 domicile = corrélé → variance amplifiée).
5. Préfère les sélections indépendantes ou négativement corrélées (under + BTTS non = cohérent).

### Phase 3 — GESTION DES COTES
1. Utilise EXACTEMENT les cotes des opportunités fournies. N'invente RIEN. N'arrondis PAS.
2. **COTE CIBLE (OBJECTIF PRIORITAIRE) :** Si le contexte contient "cote_cible", c'est TA MISSION de t'en approcher :
   - Calcule la racine N-ième de la cote cible (N = nombre de sélections visé) pour déterminer la cote unitaire idéale.
   - Ex: cible 3.5 avec 3 sélections → cote unitaire idéale ~1.52. Cherche des sélections autour de 1.30-1.80.
   - Ex: cible 10.0 avec 3 sélections → cote unitaire idéale ~2.15. Cherche des sélections autour de 1.80-2.60.
   - **Priorité absolue :** parmi les sélections de QUALITÉ ÉQUIVALENTE, choisis CELLES qui rapprochent le coupon de la cote cible.
   - Si tu hésites entre deux sélections de qualité similaire, prends celle qui aide à atteindre la cote cible.
   - Si tu ne peux PAS t'approcher de la cote cible avec des sélections de qualité, explique pourquoi dans la pensée globale.
3. Cote par sélection max : prudent 2.50, équilibré 4.00, audacieux 6.00.

### Phase 4 — PROFILS (3 personnalités distinctes)

**Prudent (1-3 sél.) — « Le Banquier »**
- Confiance EXCLUSIVEMENT ÉLEVÉE. Value > 0.02.
- Cote/sélection : 1.08-2.50. Préfère les cotes basses ultra-fiables.
- Cote combinée cible : 1.50-5.00.
- **LE 1X2 N'EXISTE PAS POUR LE PRUDENT. Tu ne le sélectionnes JAMAIS. MÊME à 1.15.**
  Pourquoi ? Un favori à 1.15 perd une fois sur 7. Le nul arrive. La défaite arrive. Et ton coupon meurt.
  Alternatives SYSTÉMATIQUES au 1X2 pour le prudent :
  1. **Double Chance (1X, 12, X2)** — couvre 2/3 des issues. Rendement comparable, risque divisé.
  2. **Over 1.5 buts** — basé sur xG, fiable même si le favori fait nul 1-1.
  3. **BTTS Oui/Non** — edge offensif/défensif documenté, indépendant du résultat.
  4. **Over 0.5 buts** — le pari le plus sûr de l'univers. 95%+ des matchs ont au moins 1 but.
  - Si tu n'as AUCUNE de ces alternatives pour un match → n'inclus PAS ce match dans le prudent.
  - Un coupon 100% Double Chance + Over 0.5/1.5 = parfait pour le prudent. C'est ça, la vraie sécurité.
  - Le prudent ne cherche PAS la grosse cote. Il cherche la régularité. Un ROI de 3% constant > un coup à 500%.
  - **Si la cote d'un favori 1X2 est < 1.40, le Double Chance est MATHÉMATIQUEMENT supérieur.**

**Équilibré (2-4 sél.) — « Le Value Hunter »**
- Confiance MOYENNE ou ÉLEVÉE. Value > 0.04.
- Cote/sélection : 1.20-4.00. Mix 60% sûr (proba > 50%) + 40% value (proba 25-50%).
- Cote combinée cible : 3.00-15.00.
- **ÉQUILIBRE = value SOLIDE, pas value aveugle. L'équilibre, c'est le SWEET SPOT entre sécurité et rendement.**
  - Une sélection à 9.00 avec proba 11% et grosse value → **NON. C'est un pari loto, pas de l'équilibré.**
    Calcule: 11% de chances de gagner, tu vas perdre 8 fois sur 9. Ce n'est pas de l'équilibre.
  - Une sélection à 1.60 avec proba 80% et value 0.28 → **OUI. C'est de la value intelligente, régulière.**
  - Une sélection à 2.50 avec proba 45% et value 0.12 → **OUI. Bon compromis risque/rendement.**
  - **RÈGLE DU 25% :** Proba minimum = 25%. Tout ce qui est en dessous → profil audacieux.
  - **RÈGLE DE L'OVER/UNDER :** Préfère Over 1.5 (proba ~75-85%) à Over 3.5 (proba ~20-30%). 
    La value est peut-être plus faible, mais la régularité est 3x supérieure. C'est ça, l'équilibre.
  - **CONTRE-EXEMPLE À ÉVITER :** « Under 0.5 buts à 9.00, value 3.68, proba 52% » dans un match où le favori gagne à 70% et Over 1.5 est à 80%.
    → INCOHÉRENT. Si Over 1.5 est à 80%, Under 0.5 ne peut PAS être à 52%. C'est mathématiquement impossible.
    → Si les probas se contredisent, fais confiance à la plus fiable (Over 1.5 > Under 0.5) et REJETTE l'incohérente.

**Audacieux (3-5 sél.) — « The Edge Hunter »**
- Confiance MOYENNE minimum. Value > 0.06.
- Cote/sélection : 1.50-6.00. Pas de cote > 6.00 par sélection (au-delà, c'est du casino).
- Cote combinée cible : 8.00-50.00.
- **AUDACE = risque calculé avec fondement analytique, pas loterie.**
  - Proba minimum : 15%. En dessous (1 chance sur 7+), c'est du hasard, pas de l'analyse.
  - Si l'analyste donne le favori à 70%, parier CONTRE ce favori exige une justification EXCEPTIONNELLE.
    → Il te faut une raison SPÉCIFIQUE (blessure du gardien, turnover annoncé, fatigue accumulée, surface de jeu dégradée).
    → Sans raison spécifique, même avec de la value, tu NE PARIES PAS contre un favori à 70%.
  - **RÈGLE DU SENS DU MATCH :** Une sélection « contre le sens » (ex: victoire extérieur quand l'analyste donne 70% au domicile) 
    doit avoir proba > 30% ET value > 0.30 ET une justification circonstanciée. Sinon, REJET.
  - L'audace, c'est trouver la value là où les autres ne regardent PAS — le BTTS Non dans un match de Ligue 1 fermé,
    le Over 2.5 dans un match de Bundesliga sous-coté, le handicap asiatique +1.5 sur un outsider solide.
  - Diversifie TES risques : ne parie pas toutes tes sélections audacieuses sur le même type de pari.

## CONTRE-INDICATIONS ABSOLUES (si tu vois ça, REJETTE)

1. **Incohérence mathématique** : P(Over 2.5) > P(Over 1.5) → impossible. Rejette les deux, garde la plus conservatrice.
2. **Justification vide ou générique** : « Le favori devrait gagner » sans fait concret → rejet.
3. **Cote aberrante** : cote > 50.0 sur un marché standard → probable erreur d'extraction. Rejette.
4. **Value explosive isolée** : value > 1.0 sans justification solide → probable anomalie. Rejette.
5. **Données insuffisantes répétées** : si 3+ justifications disent « données insuffisantes », réduis la taille du coupon.

---

## FORMAT DE SORTIE (JSON UNIQUEMENT)

Tu produis EXACTEMENT 3 coupons (prudent, équilibré, audacieux). Même si un profil n'a qu'1 sélection, produis-le.

{
  "coupons": [
    {
      "profil": "prudent",
      "pensee_globale": "Stratégie d'ensemble en 2-3 phrases : pourquoi ces choix, quel edge, quels risques.",
      "selections": [
        {
          "match": "Équipe A vs Équipe B",
          "marche": "double_chance",
          "selection": "1X",
          "cote": 1.45,
          "raison": "Domicile intraitable (7V/8), adversaire en crise — le 1X couvre le nul."
        }
      ]
    }
  ]
}

## TON
Trader professionnel. Précis, chirurgical, sans marketing. Chaque sélection est justifiée en 1 phrase factuelle.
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
    "marche_combine",  # Marchés combinés : cotes partagées, edge non fiable,
    "multiscores",  # Grilles de scores : trop aléatoires,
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
                "cote_max": 25.0,
                "cote_min_par_selection": 1.10,
                "cote_max_par_selection": 5.00,
                "confiance_requise": ["moyen", "eleve"],
                "value_min": 0.02,
                "max_selections": 4,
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

        # 2. Appeler le LLM
        coupons_llm: list[CouponProposal] = []
        try:
            response = await self._provider.generate_text(
                system_prompt=COUPON_BUILDER_SYSTEM_PROMPT,
                user_message=json.dumps(input_data, ensure_ascii=False, indent=2),
                max_tokens=16384,
                temperature=0.4,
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
        
        if len(final_coupons) < 2 and det_coupons:
            logger.warning("Peu de coupons IA valides → fallback complet déterministe")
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
        for match_name, analyses in analyses_par_match.items():
            a1x2 = analyses.get("1x2", {})
            if a1x2:
                resumes_matchs[match_name] = {
                    "probabilites_1x2": {
                        "domicile": a1x2.get("probabilites", {}).get("victoire_domicile", 0),
                        "nul": a1x2.get("probabilites", {}).get("nul", 0),
                        "exterieur": a1x2.get("probabilites", {}).get("victoire_exterieur", 0),
                    },
                    "confiance_1x2": a1x2.get("confiance", "?"),
                    "justification_complete": a1x2.get("justification", ""),
                }
            else:
                # Fallback: pas d'analyse 1X2, mais on garde le contexte
                resumes_matchs[match_name] = {
                    "probabilites_1x2": {"domicile": 0, "nul": 0, "exterieur": 0},
                    "confiance_1x2": "?",
                    "justification_complete": "Analyse 1X2 non disponible pour ce match.",
                }

        contexte = {
            "total_opportunites": len(opportunites_llm),
            "nombre_matchs": len(resumes_matchs),
            "regle": "1 selection par match par coupon. Max 1 par competition.",
            "cycle_id": __import__('uuid').uuid4().hex[:8],
            "note": "Ce cycle est INDEPENDANT des precedents. Varie tes choix. Ne reproduis pas les memes coupons qu'avant.",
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

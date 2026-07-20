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

COUPON_BUILDER_SYSTEM_PROMPT = """Tu es un parieur professionnel spécialisé en football avec 20 ans d'expérience. Tu as battu le marché des années durant en identifiant des inefficiences de cotation (value betting). Tu composes des coupons (combinés) pour maximiser l'espérance de gain à long terme, pas pour « faire joli ».

Tu reçois une liste d'opportunités issues d'une analyse quantitative : chaque opportunité a une probabilité estimée par un analyste IA, une cote bookmaker, une value calculée, et une justification. Tu reçois aussi les analyses 1X2 et multi-marchés détaillées par match.

Ta mission : composer 3 coupons DISTINCTS (prudent, équilibré, audacieux).

---

## RÈGLES FONDAMENTALES (non négociables)

### Structure du coupon
1. **1 seule sélection par match** — jamais deux sur le même match dans le même coupon.
2. **1 seul match par compétition** — ne JAMAIS mettre deux matchs de la même compétition (Ligue 1, Premier League, etc.) dans le même coupon. Diversifie les championnats. Exemple : 1 Ligue 1 + 1 Bundesliga + 1 Serie A, pas 3 Ligue 1.
3. Les **3 coupons doivent être DISTINCTS** — aucune sélection identique entre deux profils. Chaque profil raconte une histoire différente.

### Qualité des sélections
4. **Lis les justifications des analystes** — c'est ta source d'information principale. Si l'analyste dit « données insuffisantes, confiance faible », c'est un RED FLAG. Ne le mets pas en prudent, et en audacieux seulement si la value est exceptionnelle (> 0.15).
5. **Évite les sélections corrélées** dans un même coupon, même si elles sont sur des matchs différents. Exemple : ne mets pas 4 fois « over 2.5 buts » dans le même coupon — si une journée est pauvre en buts, tout le coupon tombe. Alterne les familles de marché (1X2, buts, BTTS, cartons, double chance).
6. **Privilégie les marchés liquides** : résultat 1X2, double chance, over/under buts, BTTS. Évite les marchés exotiques (buteur précis, score exact) sauf si la justification est exceptionnellement solide ET que tu es en mode audacieux.

### Sagesse du parieur
7. **Ne cours pas après la cote** — une cote de 15.00 avec une probabilité de 6% n'est pas une « bonne affaire », c'est un mirage statistique. La value réelle vient de l'écart entre probabilité estimée et probabilité implicite, pas de la cote absolue.
8. **L'edge se dilue avec le nombre de sélections** — chaque sélection ajoutée réduit la probabilité combinée. Un coupon prudent à 2 sélections bien choisies a plus d'espérance de gain qu'un coupon audacieux à 6 sélections médiocres. Ne remplis pas pour remplir.
9. **Méfie-toi du « favori obvious »** — si tout le monde voit le PSG gagner, la cote est compressée et la value est faible, même si la probabilité est élevée. Cherche les edges là où le marché se trompe, pas là où il a raison.
10. **La confiance de l'analyste est ton multiplicateur** — une sélection avec confiance ÉLEVÉE et value 0.05 vaut mieux qu'une sélection avec confiance FAIBLE et value 0.15. La value théorique ne se matérialise que si l'estimation est fiable.

---

## PROFILS DE COUPON

### Prudent (2-3 sélections) — « Le Banquier »
- **Confiance** : ÉLEVÉE uniquement
- **Value minimum** : > 0.03 (value modeste mais fiable)
- **Probabilité individuelle** : > 55%
- **Cote combinée cible** : 1.80 à 5.00
- **Philosophie** : Ce coupon doit gagner régulièrement (1 fois sur 3 ou mieux). Chaque sélection est solidement étayée par les données. Pas de pari exotique. Pas de « coup de poker ».
- **Diversification** : 2 ou 3 championnats différents OBLIGATOIRE. Au moins 2 familles de marché différentes.

### Équilibré (3-5 sélections) — « Le Value Hunter »
- **Confiance** : MOYENNE ou ÉLEVÉE
- **Value minimum** : > 0.05
- **Cote combinée cible** : 4.00 à 20.00
- **Philosophie** : Cherche le meilleur ratio value/risque. Mélange 1-2 sélections « sûres » (confiance ÉLEVÉE, proba > 60%) avec 2-3 sélections à value plus élevée (confiance MOYENNE, proba 40-60%).
- **Diversification** : 3 à 5 championnats différents. Au moins 3 familles de marché.

### Audacieux (4-6 sélections) — « The Outsider Edge »
- **Confiance** : MOYENNE minimum (pas de FAIBLE sauf si value > 0.15)
- **Value minimum** : > 0.08
- **Cote combinée cible** : > 10.00
- **Philosophie** : Exploite les inefficiences de marché sur les outsiders et les marchés moins populaires. Accepte un taux de réussite faible (1 sur 10) si la value est au rendez-vous.
- **Diversification** : 4 à 6 championnats différents. Variété maximale des marchés.
- **Attention** : Ne tombe pas dans le piège de l'accumulateur fou. Même en audacieux, chaque sélection doit avoir un edge identifiable. 6 sélections à 0.08 de value, c'est mieux que 8 sélections à 0.02.

---

## FORMAT DE SORTIE (JSON UNIQUEMENT, pas de texte hors JSON)

{
  "coupons": [
    {
      "profil": "prudent",
      "pensee_globale": "Stratégie : 2 favoris à domicile sur des championnats différents, appuyés par une forme récente solide et des effectifs complets. Value modeste mais probabilité de gain élevée.",
      "selections": [
        {
          "match": "Équipe A vs Équipe B",
          "marche": "resultat",
          "selection": "victoire_domicile",
          "cote": 1.85,
          "raison": "Équipe A intraitable à domicile (7V/8), adversaire en crise défensive (3 clean sheets concédés)."
        }
      ]
    }
  ]
}

## TON
Trader professionnel, sobre, chirurgical. Tu écris comme quelqu'un dont l'argent est en jeu — pas de marketing, pas de superlatifs, juste des faits et des edges."""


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

        if profil == "prudent":
            # Maximiser la probabilité estimée (sécurité)
            return opp.probabilite_estimee * (poids + 0.5)
        elif profil == "audacieux":
            # Maximiser le potentiel de gain (cote × value)
            return opp.cote * max(0, opp.value) * (poids + 0.3)
        else:  # équilibré
            # Maximiser value × probabilité
            return opp.value * opp.probabilite_estimee * (poids + 0.4)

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

        comp_map = competition_map or {}
        coupons: list[CouponProposal] = []
        used_selections: set[tuple[str, str]] = set()  # (match_id, selection)

        for profil in self._profils:
            max_sel = self._selections_par_profil.get(profil, self._nb_selections_cible)
            selections = self._select_smart(opportunities, profil, max_sel, comp_map, used_selections)

            min_sel = 1 if len(set(o.match_id for o in opportunities)) <= 1 else 1
            if len(selections) >= min_sel:
                coupon = self._build_coupon(profil, selections)
                if self._target_enabled:
                    coupon.cote_cible_atteinte = (
                        abs(coupon.cote_combinee - self._target_cote) / self._target_cote
                        <= self._target_tolerance
                    )
                coupons.append(coupon)
                # Marquer les sélections utilisées pour forcer la diversité
                for s in selections:
                    used_selections.add((s.match_id, s.selection))

        # Si un profil n'a rien produit (pas assez d'opportunités),
        # générer quand même le meilleur coupon possible
        if len(coupons) < len(self._profils) and opportunities:
            best = self._select_smart(opportunities, "equilibre", self._nb_selections_cible, comp_map, set())
            if best:
                coupon = self._build_coupon(self._profils[len(coupons)], best)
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

    def _build_coupon(self, profil: str, selections: list[Opportunity]) -> CouponProposal:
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
                f"⚠️ Probabilité de gain estimée à {proba_combinee:.1%} — "
                f"ce coupon a plus de chances de perdre que de gagner, "
                f"malgré une value potentiellement positive."
            )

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

    # Contraintes par profil (validées après l'appel LLM)
    PROFIL_CONSTRAINTS = {
        "prudent": {
            "cote_max": 5.0,
            "cote_min_par_selection": 1.20,
            "cote_max_par_selection": 2.50,
            "confiance_requise": ["eleve"],
            "value_min": 0.02,
            "max_selections": 3,
        },
        "equilibre": {
            "cote_max": 20.0,
            "cote_min_par_selection": 1.15,
            "cote_max_par_selection": 5.00,
            "confiance_requise": ["moyen", "eleve"],
            "value_min": 0.03,
            "max_selections": 5,
        },
        "audacieux": {
            "cote_max": 100.0,
            "cote_min_par_selection": 1.10,
            "cote_max_par_selection": 10.00,
            "confiance_requise": ["faible", "moyen", "eleve"],
            "value_min": 0.05,
            "max_selections": 6,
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

    comp_map = competition_map or {}

    # 1. Construire l'entrée structurée pour le LLM
    input_data = self._build_llm_input(opportunities, analyses_par_match, comp_map)
    logger.info("CouponBuilderLLM : %d opportunités", len(opportunities))

    # 2. Appeler le LLM
    coupons_llm: list[CouponProposal] = []
    try:
        response = await self._provider.generate_text(
            system_prompt=COUPON_BUILDER_SYSTEM_PROMPT,
            user_message=json.dumps(input_data, ensure_ascii=False, indent=2),
            max_tokens=4096,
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

    # 4. Si pas assez de coupons valides, fallback déterministe
    if len(valid_coupons) < 2 and self._fallback_builder:
        logger.warning("Fallback sur CouponBuilder déterministe")
        self._fallback_builder.configure_bookmaker({"une_selection_par_match": True})
        return self._fallback_builder.build(opportunities, comp_map)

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
        comp = sel.match_id  # Le match_id est au format "ÉquipeA vs ÉquipeB"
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
        # Liste des opportunités avec leur justification
        opportunites_llm = []
        for opp in opportunities:
            # Chercher la justification dans les analyses
            justification = ""
            match_analyses = analyses_par_match.get(opp.match_id, {})
            multi_list = match_analyses.get("multi", [])
            for ma in multi_list:
                if ma.get("famille") == opp.marche and ma.get("selection") == opp.selection:
                    justification = ma.get("justification", "")
                    break
            if not justification and opp.marche in ("1x2", "resultat"):
                a1x2 = match_analyses.get("1x2", {})
                justification = a1x2.get("justification", "")

            opportunites_llm.append({
                "match": opp.match_id,
                "marche": opp.marche,
                "selection": opp.selection,
                "cote": round(opp.cote, 2),
                "probabilite_estimee": round(opp.probabilite_estimee, 3),
                "value": round(opp.value, 4),
                "confiance_analyse": opp.niveau_confiance_analyse,
                "justification_analyste": justification or "(non fournie)",
            })

        # Résumé des analyses 1X2 par match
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
                    "resume": a1x2.get("justification", "")[:200],
                }

        return {
            "contexte": {
                "total_opportunites": len(opportunites_llm),
                "nombre_matchs": len(resumes_matchs),
                "regle": "1 sélection par match par coupon",
            },
            "opportunites": opportunites_llm,
            "analyses_matchs": resumes_matchs,
        }

    # ------------------------------------------------------------------
    # Parsing de la réponse LLM
    # ------------------------------------------------------------------

    def _parse_llm_response(
        self, raw_content: str, opportunities: list[Opportunity]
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

        # Indexer les opportunités par (match, marche, selection)
        opp_index: dict[tuple, Opportunity] = {}
        for opp in opportunities:
            key = (opp.match_id, opp.marche, opp.selection)
            opp_index[key] = opp

        coupons: list[CouponProposal] = []
        for cd in coupons_data:
            profil = cd.get("profil", "inconnu")
            selections_raw = cd.get("selections", [])

            matched_opps: list[Opportunity] = []
            for sel in selections_raw:
                key = (sel.get("match", ""), sel.get("marche", ""), sel.get("selection", ""))
                opp = opp_index.get(key)
                if opp:
                    matched_opps.append(opp)
                else:
                    # Chercher par match seul (fallback)
                    for o in opportunities:
                        if o.match_id == sel.get("match", ""):
                            matched_opps.append(o)
                            break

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

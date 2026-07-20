"""Rapprochement d'entités par fuzzy matching.

Relie les noms bruts extraits des captures aux entités canoniques en base.

Référence : SPEC_TECHNIQUE_v2.md, section 2.2 (agent rapprochement d'entités)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from rapidfuzz import fuzz, process

logger = logging.getLogger(__name__)


@dataclass
class MatchCandidate:
    """Candidat de matching avec score de similarité."""

    entity_id: str
    entity_name: str
    score: float  # 0.0 à 100.0
    is_ambiguous: bool = False


@dataclass
class EntityMatchResult:
    """Résultat du rapprochement pour une entité."""

    raw_text: str
    entity_type: str  # "team" | "competition"
    best_match: Optional[MatchCandidate] = None
    alternatives: List[MatchCandidate] = field(default_factory=list)
    needs_confirmation: bool = False


class EntityMatcher:
    """Fuzzy matcher pour les noms d'équipes et de compétitions.

    Utilise rapidfuzz pour la similarité de chaînes.
    En cas d'ambiguïté, demande confirmation à l'utilisateur.
    """

    def __init__(self, config) -> None:
        """Initialise le matcher.

        Args:
            config: Instance de Config.
        """
        self._seuil_minimum: float = config.get(
            "fuzzy_matching", "seuil_similarite_minimum", default=0.85
        )
        self._demander_confirmation: bool = config.get(
            "fuzzy_matching", "demander_confirmation_si_ambigu", default=True
        )
        self._seuil_ambiguite: float = 0.10  # Écart max entre 1er et 2e pour ambiguïté

        # Cache des entités connues
        self._teams: Dict[str, str] = {}  # id → nom
        self._team_aliases: Dict[str, List[str]] = {}  # id → [alias1, alias2, ...]
        self._competitions: Dict[str, str] = {}  # id → nom

    # ------------------------------------------------------------------
    # Chargement des entités
    # ------------------------------------------------------------------

    def load_entities(
        self,
        teams: Dict[str, str],
        team_aliases: Optional[Dict[str, List[str]]] = None,
        competitions: Optional[Dict[str, str]] = None,
    ) -> None:
        """Charge les entités connues depuis la base de données.

        Args:
            teams: Dict[id_team → nom_canonique].
            team_aliases: Dict[id_team → [alias1, alias2, ...]].
            competitions: Dict[id_comp → nom].
        """
        self._teams = teams
        self._team_aliases = team_aliases or {}
        self._competitions = competitions or {}
        logger.info(
            "EntityMatcher chargé : %d équipes, %d compétitions",
            len(teams),
            len(self._competitions),
        )

    def add_team_alias(self, team_id: str, alias: str) -> None:
        """Ajoute un alias pour une équipe (apprentissage continu)."""
        if team_id not in self._team_aliases:
            self._team_aliases[team_id] = []
        if alias not in self._team_aliases[team_id]:
            self._team_aliases[team_id].append(alias)

    # ------------------------------------------------------------------
    # Matching
    # ------------------------------------------------------------------

    def match_team(self, raw_name: str) -> EntityMatchResult:
        """Trouve la meilleure correspondance pour un nom d'équipe.

        Args:
            raw_name: Nom brut extrait de la capture.

        Returns:
            EntityMatchResult avec le meilleur match et les alternatives.
        """
        return self._match_entity(raw_name, "team", self._teams, self._team_aliases)

    def match_competition(self, raw_name: str) -> EntityMatchResult:
        """Trouve la meilleure correspondance pour un nom de compétition."""
        return self._match_entity(raw_name, "competition", self._competitions)

    def _match_entity(
        self,
        raw_name: str,
        entity_type: str,
        canonicals: Dict[str, str],
        aliases: Optional[Dict[str, List[str]]] = None,
    ) -> EntityMatchResult:
        """Logique de matching générique.

        Stratégie :
        1. Match exact (insensible à la casse)
        2. Match sur alias
        3. Fuzzy matching (rapidfuzz)
        4. Si score < seuil → pas de match, demande confirmation
        5. Si écart 1er/2e < seuil_ambiguïté → ambigu, demande confirmation
        """
        result = EntityMatchResult(raw_text=raw_name, entity_type=entity_type)
        raw_lower = raw_name.lower().strip()

        # 1. Match exact
        for eid, name in canonicals.items():
            if name.lower() == raw_lower:
                result.best_match = MatchCandidate(entity_id=eid, entity_name=name, score=100.0)
                result.needs_confirmation = False
                return result

        # 2. Match sur alias
        if aliases:
            for eid, alias_list in aliases.items():
                for alias in alias_list:
                    if alias.lower() == raw_lower:
                        name = canonicals.get(eid, eid)
                        result.best_match = MatchCandidate(
                            entity_id=eid, entity_name=name, score=95.0
                        )
                        result.needs_confirmation = False
                        return result

        # 3. Fuzzy matching sur les noms canoniques
        choices = {name: eid for eid, name in canonicals.items()}
        fuzzy_results: List[Tuple[str, float, str]] = process.extract(
            raw_lower,
            choices.keys(),
            scorer=fuzz.token_sort_ratio,
            limit=5,
        )

        if not fuzzy_results:
            result.needs_confirmation = True
            return result

        # Construire les candidats
        candidates: List[MatchCandidate] = []
        for match_name, score, _ in fuzzy_results:
            normalized_score = score / 100.0  # rapidfuzz retourne 0-100
            eid = choices[match_name]
            candidates.append(MatchCandidate(entity_id=eid, entity_name=match_name, score=score))

        candidates.sort(key=lambda c: c.score, reverse=True)

        # Meilleur match
        best = candidates[0]
        best_normalized = best.score / 100.0

        # 4. Score insuffisant
        if best_normalized < self._seuil_minimum:
            result.best_match = best if best_normalized > 0.5 else None
            result.alternatives = candidates[1:3] if len(candidates) > 1 else []
            result.needs_confirmation = True
            logger.info(
                "Fuzzy match faible pour '%s' : meilleur='%s' (%.1f%%)",
                raw_name,
                best.entity_name,
                best.score,
            )
            return result

        # 5. Ambiguité (écart faible entre 1er et 2e)
        if len(candidates) > 1:
            second = candidates[1]
            ecart = (best.score - second.score) / 100.0
            if ecart < self._seuil_ambiguite:
                result.best_match = best
                result.alternatives = candidates[1:3]
                result.needs_confirmation = self._demander_confirmation
                logger.info(
                    "Fuzzy match ambigu pour '%s' : '%s' (%.1f) vs '%s' (%.1f)",
                    raw_name,
                    best.entity_name,
                    best.score,
                    second.entity_name,
                    second.score,
                )
                return result

        # Match Franc et sans ambiguïté
        result.best_match = best
        result.needs_confirmation = False
        logger.info(
            "Fuzzy match OK pour '%s' → '%s' (%.1f%%)",
            raw_name,
            best.entity_name,
            best.score,
        )
        return result

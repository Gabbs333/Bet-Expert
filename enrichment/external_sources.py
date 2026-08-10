"""Module d'enrichissement — collecte de données externes légales.

Deux aspects :
  1. Enrichissement match : forme récente (8 derniers matchs détaillés), blessures,
     arbitre, H2H (confrontations directes détaillées), classement, enjeu
  2. Enrichissement joueur : statut titulaire, forme individuelle, stats récentes

Sources supportées :
  - API-Football (https://www.api-football.com/)
  - Sportmonks (https://www.sportmonks.com/)
  - Données mockées (pour les tests)
"""

from __future__ import annotations

import logging
import os
import random
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class EnrichmentError(Exception):
    """Erreur d'enrichissement — aucune source n'a pu fournir de données."""


# =============================================================================
# Modèles de données enrichies
# =============================================================================


@dataclass
class MatchRecord:
    """Un match historique détaillé (8 derniers matchs, H2H)."""

    date: str = ""
    adversaire: str = ""
    resultat: str = ""  # "V", "N", "D"
    score: str = ""  # "2-1"
    domicile: bool = True
    buts_marques: int = 0
    buts_encaisses: int = 0
    xG: float = 0.0  # Expected goals de l'équipe
    xG_adverse: float = 0.0  # xG de l'adversaire
    possession_pct: float = 0.0
    competition: str = ""


@dataclass
class TeamForm:
    """Forme récente d'une équipe avec historique détaillé."""

    derniers_matchs: list[MatchRecord] = field(default_factory=list)
    derniers_resultats: list[str] = field(default_factory=list)
    xG_moyen: float = 0.0
    buts_marques_moyen: float = 0.0
    buts_encaisses_moyen: float = 0.0
    nb_victoires: int = 0
    nb_nuls: int = 0
    nb_defaites: int = 0


@dataclass
class SquadContext:
    """Contexte d'effectif (blessures, suspensions)."""

    blessures: list[str] = field(default_factory=list)
    suspensions: list[str] = field(default_factory=list)
    retours_cles: list[str] = field(default_factory=list)
    rotations_probables: bool = False


@dataclass
class RefereeInfo:
    """Informations sur l'arbitre."""

    nom: str = ""
    moyenne_cartons_saison: float = 0.0
    matchs_diriges_saison: int = 0
    moyenne_cartons_domicile: float = 0.0
    moyenne_cartons_exterieur: float = 0.0


@dataclass
class H2HRecord:
    """Confrontation directe détaillée entre les deux équipes."""

    date: str = ""
    competition: str = ""
    score: str = ""
    domicile: str = ""  # Nom de l'équipe qui recevait
    buts_domicile: int = 0
    buts_exterieur: int = 0
    xG_domicile: float = 0.0
    xG_exterieur: float = 0.0
    cartons_domicile: int = 0
    cartons_exterieur: int = 0
    possession_domicile_pct: float = 0.0


@dataclass
class PlayerContext:
    """Contexte individuel d'un joueur."""

    nom: str = ""
    poste: str = ""
    titulaire_confirme: bool = False
    buts_5_derniers: int = 0
    passes_5_dernieres: int = 0
    titularisations_5_dernieres: int = 0
    buts_saison: int = 0
    passes_saison: int = 0
    minutes_jouees_saison: int = 0


@dataclass
class EnrichedMatchData:
    """Toutes les données enrichies pour un match.

    Aspect 1 : données équipe/match (historique 8 matchs + H2H détaillé)
    Aspect 2 : données joueur
    """

    match_id: str
    equipe_domicile: str = ""
    equipe_exterieur: str = ""
    competition: str = ""
    date: str = ""

    # Aspect 1 — Contexte match
    forme_domicile: TeamForm = field(default_factory=TeamForm)
    forme_exterieur: TeamForm = field(default_factory=TeamForm)
    effectif_domicile: SquadContext = field(default_factory=SquadContext)
    effectif_exterieur: SquadContext = field(default_factory=SquadContext)
    arbitre: RefereeInfo = field(default_factory=RefereeInfo)
    h2h: list[H2HRecord] = field(default_factory=list)
    classement_domicile: int = 0
    classement_exterieur: int = 0
    enjeu: str = ""
    stats_domicile: dict[str, float] = field(default_factory=dict)
    stats_exterieur: dict[str, float] = field(default_factory=dict)

    joueurs_domicile: list[PlayerContext] = field(default_factory=list)
    joueurs_exterieur: list[PlayerContext] = field(default_factory=list)

    # Kalshi — marchés prédictifs (sentiment du marché)
    kalshi_predictions: dict[str, float] = field(default_factory=dict)  # ex: {"victoire_domicile": 0.65}
    kalshi_volume: float = 0.0  # Volume d'échange sur le marché

    # Odds-API — comparaison multi-bookmakers
    odds_comparison: dict[str, dict[str, float]] = field(default_factory=dict)  # ex: {"1x2": {"betpawa": 1.85, "betway": 1.90}}
    market_margins: dict[str, float] = field(default_factory=dict)  # ex: {"1x2": 0.05}

    # Web Research — recherche dynamique
    web_research: dict[str, Any] = field(default_factory=dict)

    source: str = ""
    donnees_manquantes: list[str] = field(default_factory=list)
    complete: bool = False

    # ------------------------------------------------------------------
    # Conversions pour les agents LLM
    # ------------------------------------------------------------------

    def to_analyst_input(self) -> dict[str, Any]:
        """Convertit au format attendu par l'agent analyste 1X2 (spec 6.2)."""
        # Déterminer si les données sont suffisantes (APIs + web + Kalshi)
        has_form = bool(self.forme_domicile.derniers_matchs or self.forme_exterieur.derniers_matchs)
        has_h2h = bool(self.h2h)
        has_web = bool(self.web_research)
        has_kalshi = bool(self.kalshi_predictions)
        has_odds = bool(self.odds_comparison)
        
        if has_form and has_h2h:
            data_quality = "bonne"
        elif has_form or has_h2h or (has_web and has_kalshi):
            data_quality = "partielle"
        else:
            data_quality = "pauvre"
        
        note_connaissances = ""
        if data_quality == "bonne":
            sources = ["forme", "H2H"]
            if has_web: sources.append("recherche web")
            if has_kalshi: sources.append("Kalshi")
            note_connaissances = (
                f"✅ Données complètes disponibles ({', '.join(sources)}). "
                "Confronte ta connaissance interne avec ces données. "
                "Ajuste tes estimations si les données récentes le justifient."
            )
        elif data_quality == "partielle":
            sources = []
            if has_form: sources.append("forme")
            if has_web: sources.append("recherche web")
            if has_kalshi: sources.append("Kalshi")
            if has_odds: sources.append("cotes")
            note_connaissances = (
                f"📊 Données partielles ({', '.join(sources)}). "
                "UTILISE TA CONNAISSANCE INTERNE comme base, "
                "puis ajuste avec les données disponibles."
            )
        else:
            if has_web:
                note_connaissances = (
                    "🔍 Peu de données API, mais recherche web disponible. "
                    "UTILISE TA CONNAISSANCE INTERNE DU FOOTBALL comme socle. "
                    "Les infos web (blessures, enjeu) viennent AFFINER ton analyse."
                )
            else:
                note_connaissances = (
                    "🧠 Aucune donnée externe disponible. "
                    "UTILISE EXCLUSIVEMENT TA CONNAISSANCE INTERNE DU FOOTBALL. "
                    "Tu connais ces équipes, leur niveau, leur style. Fais confiance à ton expertise. "
                    "Indique 'estimation basée sur connaissances internes' dans donnees_manquantes."
                )
        
        return {
            "match_id": self.match_id,
            "equipe_domicile": self.equipe_domicile,
            "equipe_exterieur": self.equipe_exterieur,
            "competition": self.competition,
            "date": self.date,
            "qualite_donnees": data_quality,
            "note_connaissances": note_connaissances,
            # ----- Historique 8 derniers matchs (détaillé) -----
            "forme_recente": {
                "domicile": {
                    "8_derniers_matchs": [
                        {
                            "date": m.date,
                            "adversaire": m.adversaire,
                            "resultat": m.resultat,
                            "score": m.score,
                            "domicile": m.domicile,
                            "buts_marques": m.buts_marques,
                            "buts_encaisses": m.buts_encaisses,
                            "xG": m.xG,
                            "xG_adverse": m.xG_adverse,
                            "possession_pct": m.possession_pct,
                        }
                        for m in self.forme_domicile.derniers_matchs
                    ],
                    "resume": self.forme_domicile.derniers_resultats,
                    "xG_moyen_8_derniers": self.forme_domicile.xG_moyen,
                    "buts_marques_moyen": self.forme_domicile.buts_marques_moyen,
                    "buts_encaisses_moyen": self.forme_domicile.buts_encaisses_moyen,
                    "bilan": (
                        f"{self.forme_domicile.nb_victoires}V-"
                        f"{self.forme_domicile.nb_nuls}N-"
                        f"{self.forme_domicile.nb_defaites}D"
                    ),
                },
                "exterieur": {
                    "8_derniers_matchs": [
                        {
                            "date": m.date,
                            "adversaire": m.adversaire,
                            "resultat": m.resultat,
                            "score": m.score,
                            "domicile": m.domicile,
                            "buts_marques": m.buts_marques,
                            "buts_encaisses": m.buts_encaisses,
                            "xG": m.xG,
                            "xG_adverse": m.xG_adverse,
                            "possession_pct": m.possession_pct,
                        }
                        for m in self.forme_exterieur.derniers_matchs
                    ],
                    "resume": self.forme_exterieur.derniers_resultats,
                    "xG_moyen_8_derniers": self.forme_exterieur.xG_moyen,
                    "buts_marques_moyen": self.forme_exterieur.buts_marques_moyen,
                    "buts_encaisses_moyen": self.forme_exterieur.buts_encaisses_moyen,
                    "bilan": (
                        f"{self.forme_exterieur.nb_victoires}V-"
                        f"{self.forme_exterieur.nb_nuls}N-"
                        f"{self.forme_exterieur.nb_defaites}D"
                    ),
                },
            },
            # ----- Effectif -----
            "effectif": {
                "domicile_blessures": self.effectif_domicile.blessures,
                "domicile_suspensions": self.effectif_domicile.suspensions,
                "exterieur_blessures": self.effectif_exterieur.blessures,
                "exterieur_suspensions": self.effectif_exterieur.suspensions,
            },
            # ----- Confrontations directes (détaillé) -----
            "confrontations_directes": {
                "nombre_matchs": len(self.h2h),
                "derniers_matchs": [
                    {
                        "date": h.date,
                        "competition": h.competition,
                        "score": h.score,
                        "domicile": h.domicile,
                        "buts_domicile": h.buts_domicile,
                        "buts_exterieur": h.buts_exterieur,
                        "xG_domicile": h.xG_domicile,
                        "xG_exterieur": h.xG_exterieur,
                        "cartons_domicile": h.cartons_domicile,
                        "cartons_exterieur": h.cartons_exterieur,
                        "possession_domicile_pct": h.possession_domicile_pct,
                    }
                    for h in self.h2h
                ],
                "tendance": self._compute_h2h_tendance(),
            },
            "enjeu": self.enjeu,
            "classement": {
                "domicile": self.classement_domicile,
                "exterieur": self.classement_exterieur,
            },
            "stats_domicile_exterieur": {**self.stats_domicile, **self.stats_exterieur},
            "arbitre": {
                "nom": self.arbitre.nom,
                "moyenne_cartons_saison": self.arbitre.moyenne_cartons_saison,
                "matchs_diriges": self.arbitre.matchs_diriges_saison,
            }
            if self.arbitre.nom
            else {},
            # ----- Marchés prédictifs (Kalshi) -----
            "kalshi": {
                "predictions": self.kalshi_predictions,
                "volume_echange": self.kalshi_volume,
            } if self.kalshi_predictions else None,
            # ----- Comparaison cotes (Odds-API) -----
            "odds_comparison": self.odds_comparison,
            "marges_marche": self.market_margins,
            # ----- Recherche web -----
            "recherche_web": self.web_research if self.web_research else None,
        }

    def to_multi_input(self, marche: str, selection: str) -> dict[str, Any]:
        """Convertit au format attendu par l'agent analyste multi-marchés."""
        base = self.to_analyst_input()
        return {
            **base,
            "marche": marche,
            "selection_evaluee": selection,
            "contexte_general": (
                f"{self.competition}, {self.equipe_domicile} ({self.classement_domicile}e) "
                f"vs {self.equipe_exterieur} ({self.classement_exterieur}e). {self.enjeu}"
            ),
        }

    def _compute_h2h_tendance(self) -> str:
        """Résumé de la tendance des confrontations directes."""
        if not self.h2h:
            return "Aucun historique récent"
        vic_dom, nul, vic_ext = 0, 0, 0
        for h in self.h2h:
            if h.buts_domicile > h.buts_exterieur:
                if h.domicile == self.equipe_domicile:
                    vic_dom += 1
                else:
                    vic_ext += 1
            elif h.buts_domicile < h.buts_exterieur:
                if h.domicile == self.equipe_domicile:
                    vic_ext += 1
                else:
                    vic_dom += 1
            else:
                nul += 1
        return f"{vic_dom}V-{nul}N-{vic_ext}D en faveur de {self.equipe_domicile}"


# =============================================================================
# Interface abstraite DataSource
# =============================================================================


class DataSource(ABC):
    """Interface pour les sources de données externes."""

    @abstractmethod
    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        """Récupère toutes les données disponibles pour un match."""

    @abstractmethod
    async def fetch_player_stats(self, player_name: str, team_name: str) -> PlayerContext | None:
        """Récupère les statistiques individuelles d'un joueur."""

    @property
    @abstractmethod
    def source_name(self) -> str:
        """Nom de la source."""


# =============================================================================
# Générateur de données mockées réalistes
# =============================================================================

# Équipes avec styles de jeu pour des données cohérentes
_TEAM_STYLES: dict[str, dict[str, Any]] = {
    "marseille": {"force": 7, "xG_base": 1.7, "buts_base": 1.9, "defense": 5, "possession": 54},
    "psg": {"force": 9, "xG_base": 2.1, "buts_base": 2.4, "defense": 7, "possession": 62},
    "monaco": {"force": 7, "xG_base": 1.6, "buts_base": 1.8, "defense": 6, "possession": 52},
    "rennes": {"force": 6, "xG_base": 1.4, "buts_base": 1.5, "defense": 5, "possession": 48},
    "lille": {"force": 6, "xG_base": 1.3, "buts_base": 1.4, "defense": 6, "possession": 49},
    "lyon": {"force": 6, "xG_base": 1.5, "buts_base": 1.6, "defense": 5, "possession": 51},
    "nice": {"force": 5, "xG_base": 1.3, "buts_base": 1.3, "defense": 6, "possession": 47},
    "lens": {"force": 5, "xG_base": 1.2, "buts_base": 1.3, "defense": 5, "possession": 46},
}

_ADVERSAIRES = [
    "Reims",
    "Montpellier",
    "Strasbourg",
    "Nantes",
    "Brest",
    "Toulouse",
    "Lorient",
    "Clermont",
    "Le Havre",
    "Metz",
    "Auxerre",
    "Angers",
]

_COMPETITIONS = ["Ligue 1", "Coupe de France", "Ligue Europa", "Ligue des Champions"]


def _find_style(team_name: str) -> dict[str, Any]:
    """Trouve le style d'une équipe par son nom."""
    name_lower = team_name.lower()
    for key, style in _TEAM_STYLES.items():
        if key in name_lower:
            return style
    # Style par défaut
    return {"force": 5, "xG_base": 1.3, "buts_base": 1.4, "defense": 5, "possession": 48}


def _generate_match_history(
    team_name: str, nb_matchs: int = 8, competition_principale: str = "Ligue 1"
) -> list[MatchRecord]:
    """Génère un historique de matchs réaliste."""
    style = _find_style(team_name)
    force = style["force"]
    xg_base = style["xG_base"]
    buts_base = style["buts_base"]

    matchs: list[MatchRecord] = []
    for i in range(nb_matchs):
        domicile = (i % 2 == 0)
        adv = random.choice(_ADVERSAIRES)
        adv_style = _find_style(adv)
        adv_force = adv_style["force"]

        diff = force - adv_force
        if domicile:
            diff += 1

        # Résultat cohérent avec le score
        r = random.random()
        if diff >= 3:
            if r < 0.55: resultat, bm, be = "V", random.randint(2, 4), random.randint(0, 1)
            elif r < 0.80: resultat, bm, be = "N", random.randint(1, 2), random.randint(1, 2)
            else: resultat, bm, be = "D", random.randint(0, 2), random.randint(1, 3)
        elif diff >= 1:
            if r < 0.40: resultat, bm, be = "V", random.randint(1, 3), random.randint(0, 2)
            elif r < 0.70: resultat, bm, be = "N", random.randint(1, 2), random.randint(1, 2)
            else: resultat, bm, be = "D", random.randint(0, 1), random.randint(1, 3)
        elif diff >= -1:
            if r < 0.30: resultat, bm, be = "V", random.randint(1, 2), random.randint(0, 1)
            elif r < 0.60: resultat, bm, be = "N", random.randint(0, 2), random.randint(0, 2)
            else: resultat, bm, be = "D", random.randint(0, 1), random.randint(1, 3)
        else:
            if r < 0.20: resultat, bm, be = "V", random.randint(1, 2), random.randint(0, 1)
            elif r < 0.45: resultat, bm, be = "N", random.randint(0, 1), random.randint(0, 1)
            else: resultat, bm, be = "D", random.randint(0, 1), random.randint(1, 3)

        # Corriger les incohérences résultat/score
        if resultat == "V" and bm <= be: bm = be + 1
        if resultat == "D" and bm >= be: be = bm + 1
        if resultat == "N" and bm != be: bm = be = max(bm, be)

        matchs.append(MatchRecord(
            date=f"2026-0{random.randint(3,7)}-{random.randint(1,28):02d}",
            adversaire=adv, resultat=resultat, score=f"{bm}-{be}",
            domicile=domicile, buts_marques=bm, buts_encaisses=be,
            xG=round(max(0.3, xg_base + random.uniform(-0.5, 0.8)), 1),
            xG_adverse=round(max(0.2, adv_style["xG_base"] + random.uniform(-0.3, 0.6)), 1),
            possession_pct=round(style["possession"] + random.uniform(-5, 8), 1),
            competition=random.choice([competition_principale] * 4 + _COMPETITIONS),
        ))
    return matchs


def _generate_h2h(
    equipe_domicile: str, equipe_exterieur: str, nb_matchs: int = 6
) -> list[H2HRecord]:
    """Génère un historique de confrontations directes détaillé.

    Args:
        equipe_domicile: Équipe recevant.
        equipe_exterieur: Équipe visiteuse.
        nb_matchs: Nombre de confrontations à générer.

    Returns:
        Liste de H2HRecord détaillés.
    """
    style_dom = _find_style(equipe_domicile)
    style_ext = _find_style(equipe_exterieur)

    h2h_list: list[H2HRecord] = []
    for i in range(nb_matchs):
        # Alterne le lieu du match
        if i % 2 == 0:
            lieu = equipe_domicile
            force_off = style_dom["buts_base"]
            force_def = style_ext["defense"]
        else:
            lieu = equipe_exterieur
            force_off = style_ext["buts_base"]
            force_def = style_dom["defense"]

        bm = max(0, int(random.gauss(force_off, 1.0)))
        be = max(0, int(random.gauss(force_off * 0.7, 0.8)))

        h2h_list.append(
            H2HRecord(
                date=(
                    f"202{random.randint(4, 6)}-"
                    f"{random.randint(1, 12):02d}-"
                    f"{random.randint(1, 28):02d}"
                ),
                competition=random.choice(["Ligue 1"] * 3 + ["Coupe de France"]),
                score=f"{bm}-{be}",
                domicile=lieu,
                buts_domicile=bm if lieu == equipe_domicile else be,
                buts_exterieur=be if lieu == equipe_domicile else bm,
                xG_domicile=round(style_dom["xG_base"] + random.uniform(-0.5, 0.5), 1),
                xG_exterieur=round(style_ext["xG_base"] + random.uniform(-0.4, 0.4), 1),
                cartons_domicile=random.randint(1, 4),
                cartons_exterieur=random.randint(1, 4),
                possession_domicile_pct=round(50 + random.uniform(-10, 10), 1),
            )
        )

    return h2h_list


# =============================================================================
# MockDataSource
# =============================================================================


class MockDataSource(DataSource):
    """Source mockée avec données réalistes incluant historique 8 matchs + H2H."""

    @property
    def source_name(self) -> str:
        return "mock"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        import uuid

        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile,
            equipe_exterieur=equipe_exterieur,
            competition=competition or "Ligue 1",
            date="2026-07-12",
            source="simulation",
        )

        style_dom = _find_style(equipe_domicile)
        style_ext = _find_style(equipe_exterieur)

        # ----- Aspect 1a : Historique 8 derniers matchs -----
        matchs_dom = _generate_match_history(equipe_domicile, 8, competition)
        matchs_ext = _generate_match_history(equipe_exterieur, 8, competition)

        data.forme_domicile = TeamForm(
            derniers_matchs=matchs_dom,
            derniers_resultats=[m.resultat for m in matchs_dom],
            xG_moyen=round(sum(m.xG for m in matchs_dom) / len(matchs_dom), 2),
            buts_marques_moyen=round(sum(m.buts_marques for m in matchs_dom) / len(matchs_dom), 2),
            buts_encaisses_moyen=round(
                sum(m.buts_encaisses for m in matchs_dom) / len(matchs_dom), 2
            ),
            nb_victoires=sum(1 for m in matchs_dom if m.resultat == "V"),
            nb_nuls=sum(1 for m in matchs_dom if m.resultat == "N"),
            nb_defaites=sum(1 for m in matchs_dom if m.resultat == "D"),
        )

        data.forme_exterieur = TeamForm(
            derniers_matchs=matchs_ext,
            derniers_resultats=[m.resultat for m in matchs_ext],
            xG_moyen=round(sum(m.xG for m in matchs_ext) / len(matchs_ext), 2),
            buts_marques_moyen=round(sum(m.buts_marques for m in matchs_ext) / len(matchs_ext), 2),
            buts_encaisses_moyen=round(
                sum(m.buts_encaisses for m in matchs_ext) / len(matchs_ext), 2
            ),
            nb_victoires=sum(1 for m in matchs_ext if m.resultat == "V"),
            nb_nuls=sum(1 for m in matchs_ext if m.resultat == "N"),
            nb_defaites=sum(1 for m in matchs_ext if m.resultat == "D"),
        )

        # ----- Aspect 1b : Confrontations directes détaillées -----
        data.h2h = _generate_h2h(equipe_domicile, equipe_exterieur, 6)

        # ----- Classement et enjeu -----
        data.classement_domicile = max(1, 20 - style_dom["force"] * 2 + random.randint(-1, 1))
        data.classement_exterieur = max(1, 20 - style_ext["force"] * 2 + random.randint(-1, 1))

        if data.classement_domicile <= 3:
            data.enjeu = "Course au titre / Ligue des Champions"
        elif data.classement_domicile <= 6:
            data.enjeu = "Course à l'Europe"
        elif data.classement_domicile >= 17:
            data.enjeu = "Lutte pour le maintien"
        elif data.classement_exterieur >= 17:
            data.enjeu = "Adversaire joue le maintien"
        else:
            data.enjeu = "Milieu de tableau"

        # ----- Effectif -----
        data.effectif_domicile = SquadContext(
            blessures=[
                f"Joueur {random.choice('ABCD')} "
                f"({random.choice(['titulaire', 'remplaçant'])}, "
                f"{random.choice(['mollet', 'cuisse', 'cheville'])})"
            ]
            if random.random() < 0.4
            else [],
        )
        data.effectif_exterieur = SquadContext(
            suspensions=[f"Joueur {random.choice('XYZ')} (défenseur, accumulation de cartons)"]
            if random.random() < 0.25
            else [],
        )

        # ----- Arbitre -----
        data.arbitre = RefereeInfo(
            nom=random.choice(
                ["M. Letexier", "M. Turpin", "Mme Frappart", "M. Brisard", "M. Bastien"]
            ),
            moyenne_cartons_saison=round(random.uniform(2.8, 5.0), 1),
            matchs_diriges_saison=random.randint(8, 20),
        )

        data.donnees_manquantes = []
        data.complete = True  # Données mockées de qualité suffisante pour analyse

        logger.info(
            "Enrichissement mock : %s vs %s — %d matchs hist., %d H2H",
            equipe_domicile,
            equipe_exterieur,
            len(matchs_dom) + len(matchs_ext),
            len(data.h2h),
        )
        return data

    async def fetch_player_stats(self, player_name: str, team_name: str) -> PlayerContext | None:
        return PlayerContext(
            nom=player_name,
            poste=random.choice(["Attaquant", "Milieu offensif", "Ailier"]),
            titulaire_confirme=random.random() < 0.7,
            buts_5_derniers=random.randint(0, 4),
            passes_5_dernieres=random.randint(0, 3),
            titularisations_5_dernieres=random.randint(2, 5),
            buts_saison=random.randint(2, 15),
            passes_saison=random.randint(1, 8),
            minutes_jouees_saison=random.randint(800, 2500),
        )


# =============================================================================
# APIFootballSource
# =============================================================================


class APIFootballSource(DataSource):
    """Source de données via API-Football (https://www.api-football.com/).

    Endpoints utilisés :
      - /fixtures      : prochains matchs, H2H
      - /teams/statistics : forme, buts, xG
      - /standings     : classement
      - /players       : stats joueurs

    Gratuit : 100 requêtes/jour sur le plan FREE.
    """

    # Compteur de quota global (partagé entre toutes les instances)
    _daily_call_count: int = 0
    _daily_limit: int = 90  # Marge de sécurité (100 - 10 pour la découverte)
    _rate_limited: bool = False

    def __init__(self, api_key: str | None = None, base_url: str | None = None) -> None:
        self._api_key = api_key or os.getenv("ENRICHMENT_API_KEY", "")
        self._base_url = base_url or os.getenv(
            "ENRICHMENT_API_BASE_URL", "https://v3.football.api-sports.io"
        )
        self._connected = bool(self._api_key)
        if not self._connected:
            logger.warning("API-Football : clé API non configurée. Utilisez ENRICHMENT_API_KEY.")

    @property
    def source_name(self) -> str:
        return "api-football"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        if not self._connected:
            raise EnrichmentError(
                "API-Football non configurée. Définissez ENRICHMENT_API_KEY."
            )
        # Vérifier le quota avant d'appeler
        if APIFootballSource._rate_limited:
            raise EnrichmentError("API-Football: quota journalier épuisé, enrichissement désactivé")
        if APIFootballSource._daily_call_count >= APIFootballSource._daily_limit:
            APIFootballSource._rate_limited = True
            logger.warning("API-Football: quota atteint (%d/%d), enrichissement désactivé pour préserver la découverte",
                          APIFootballSource._daily_call_count, APIFootballSource._daily_limit)
            raise EnrichmentError("API-Football: quota journalier atteint")
        return await self._fetch_real(equipe_domicile, equipe_exterieur, competition)

    async def _fetch_real(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str
    ) -> EnrichedMatchData:
        """Récupération réelle via API-Football."""
        import uuid

        headers = {"x-apisports-key": self._api_key}
        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile,
            equipe_exterieur=equipe_exterieur,
            competition=competition or "Inconnue",
            date="",
            source="api-football",
        )

        async with httpx.AsyncClient(timeout=30) as client:
            dom_id = await self._api_call(client, headers, "/teams", {"search": equipe_domicile}, "team search home")
            dom_id = dom_id[0]["team"]["id"] if isinstance(dom_id, list) and dom_id else None
            ext_id = await self._api_call(client, headers, "/teams", {"search": equipe_exterieur}, "team search away")
            ext_id = ext_id[0]["team"]["id"] if isinstance(ext_id, list) and ext_id else None

            if dom_id and ext_id:
                await self._fetch_recent_fixtures(client, headers, dom_id, data, domicile=True)
                await self._fetch_recent_fixtures(client, headers, ext_id, data, domicile=False)
                await self._fetch_h2h(client, headers, dom_id, ext_id, data)
                if competition:
                    await self._fetch_standings(
                        client, headers, competition,
                        equipe_domicile, equipe_exterieur, data,
                    )

        logger.info(
            "API-Football: %s vs %s — %d+%d matchs, %d H2H, #%d vs #%d (quota: %d/%d)",
            equipe_domicile, equipe_exterieur,
            len(data.forme_domicile.derniers_matchs), len(data.forme_exterieur.derniers_matchs),
            len(data.h2h), data.classement_domicile, data.classement_exterieur,
            APIFootballSource._daily_call_count, APIFootballSource._daily_limit,
        )
        return data

    async def _api_call(
        self, client: httpx.AsyncClient, headers: dict, path: str,
        params: dict, label: str = ""
    ) -> dict | list | None:
        """Wrapper qui compte les appels API et gère le rate limiting."""
        APIFootballSource._daily_call_count += 1
        try:
            resp = await client.get(
                f"{self._base_url}{path}", headers=headers, params=params
            )
            resp.raise_for_status()
            data = resp.json()
            # Détecter le rate limit dans la réponse
            if data.get("errors"):
                err = data["errors"]
                err_str = str(err).lower()
                if "limit" in err_str or "reach" in err_str or "rate" in err_str:
                    APIFootballSource._rate_limited = True
                    logger.warning("API-Football rate limit détecté dans la réponse")
            # Vérifier les headers de rate limit
            remaining = resp.headers.get("x-ratelimit-requests-remaining")
            if remaining and int(remaining) <= 5:
                APIFootballSource._rate_limited = True
                logger.warning("API-Football: seulement %s requêtes restantes", remaining)
            return data.get("response")
        except Exception as e:
            logger.debug("API-Football %s: %s", label, str(e)[:80])
            return None

    async def _resolve_team_id(
        self, client: httpx.AsyncClient, headers: dict[str, str], team_name: str
    ) -> int | None:
        """Résout le nom d'une équipe en ID API-Football."""
        try:
            resp = await client.get(
                f"{self._base_url}/teams", headers=headers, params={"search": team_name}
            )
            resp.raise_for_status()
            teams = resp.json().get("response", [])
            if teams:
                return teams[0]["team"]["id"]
        except Exception as e:
            logger.warning("API-Football: équipe '%s' non trouvée: %s", team_name, e)
        return None

    async def _fetch_recent_fixtures(
        self, client: httpx.AsyncClient, headers: dict[str, str],
        team_id: int, data: EnrichedMatchData, domicile: bool,
    ) -> None:
        """Récupère les 8 derniers matchs via /fixtures."""
        fixtures = await self._api_call(
            client, headers, "/fixtures",
            {"team": team_id, "season": "2025"},
            "fixtures team",
        )
        if not fixtures or not isinstance(fixtures, list):
            return

        matchs: list[MatchRecord] = []
        for fix in fixtures[-8:]:
            t = fix.get("teams", {})
            g = fix.get("goals", {})
            f = fix.get("fixture", {})
            home_name = t.get("home", {}).get("name", "")
            away_name = t.get("away", {}).get("name", "")
            is_home = t.get("home", {}).get("id") == team_id

            goals_for = g.get("home") if is_home else g.get("away")
            goals_against = g.get("away") if is_home else g.get("home")
            gf = goals_for or 0
            ga = goals_against or 0

            if gf > ga:
                resultat = "V"
            elif gf == ga:
                resultat = "N"
            else:
                resultat = "D"

            matchs.append(MatchRecord(
                date=f.get("date", "")[:10] if f.get("date") else "",
                adversaire=away_name if is_home else home_name,
                resultat=resultat,
                score=f"{gf}-{ga}",
                domicile=is_home,
                buts_marques=gf,
                buts_encaisses=ga,
                competition=fix.get("league", {}).get("name", ""),
            ))

        form = TeamForm(
            derniers_matchs=matchs,
            derniers_resultats=[m.resultat for m in matchs],
            nb_victoires=sum(1 for m in matchs if m.resultat == "V"),
            nb_nuls=sum(1 for m in matchs if m.resultat == "N"),
            nb_defaites=sum(1 for m in matchs if m.resultat == "D"),
        )
        if matchs:
            form.buts_marques_moyen = round(
                sum(m.buts_marques for m in matchs) / len(matchs), 1
            )
            form.buts_encaisses_moyen = round(
                sum(m.buts_encaisses for m in matchs) / len(matchs), 1
            )

        if domicile:
            data.forme_domicile = form
        else:
            data.forme_exterieur = form

        logger.info("API-Football: %d matchs récupérés pour team %d", len(matchs), team_id)

    async def _fetch_team_stats(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        team_id: int,
        data: EnrichedMatchData,
        domicile: bool,
    ) -> None:
        """Récupère les statistiques de forme d'une équipe."""
        try:
            resp = await client.get(
                f"{self._base_url}/teams/statistics",
                headers=headers,
                params={"team": team_id, "season": "2026"},
            )
            resp.raise_for_status()
            payload = resp.json()
            response_data = payload.get("response", payload)

            # Gérer le cas où la réponse est une liste
            if isinstance(response_data, list):
                if not response_data:
                    return
                stats = response_data[0] if isinstance(response_data[0], dict) else {}
            elif isinstance(response_data, dict):
                stats = response_data
            else:
                return

            # Extraire les données de forme
            fixtures_data = stats.get("fixtures", {})
            if isinstance(fixtures_data, list):
                fixtures_data = {}

            form = TeamForm()
            goals = stats.get("goals", {})
            if isinstance(goals, dict):
                goals_for = goals.get("for", {})
                if isinstance(goals_for, dict):
                    avg_data = goals_for.get("average", {})
                    form.buts_marques_moyen = float(avg_data.get("total", 0) or 0)
                goals_against = goals.get("against", {})
                if isinstance(goals_against, dict):
                    avg_data = goals_against.get("average", {})
                    form.buts_encaisses_moyen = float(avg_data.get("total", 0) or 0)

            # Résultats récents (format: "WDWLW")
            form_str = fixtures_data.get("form", "") if isinstance(fixtures_data, dict) else ""
            form.derniers_resultats = [r.strip() for r in form_str if r.strip()]

            if domicile:
                data.forme_domicile = form
            else:
                data.forme_exterieur = form

            logger.debug(
                "API-Football: stats team %d — %d résultats",
                team_id, len(form.derniers_resultats),
            )

        except Exception as e:
            logger.warning("API-Football: stats team %d: %s", team_id, e)

    async def _fetch_h2h(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        team1_id: int,
        team2_id: int,
        data: EnrichedMatchData,
    ) -> None:
        """Récupère l'historique des confrontations directes."""
        fixtures = await self._api_call(
            client, headers, "/fixtures/headtohead",
            {"h2h": f"{team1_id}-{team2_id}", "last": 8},
            "H2H",
        )
        if not fixtures or not isinstance(fixtures, list):
            return

        for fix in fixtures[:8]:
            f = fix if "fixture" not in fix else fix["fixture"]
            teams = fix.get("teams", {})
            goals = fix.get("goals", {})
            score = fix.get("score", {})

            data.h2h.append(
                H2HRecord(
                    date=f.get("date", "")[:10] if f.get("date") else "",
                    competition=fix.get("league", {}).get("name", ""),
                    score=f"{goals.get('home', 0)}-{goals.get('away', 0)}",
                    domicile=teams.get("home", {}).get("name", ""),
                    buts_domicile=goals.get("home", 0) or 0,
                    buts_exterieur=goals.get("away", 0) or 0,
                )
            )

        logger.info("API-Football: %d H2H récupérés", len(data.h2h))

    async def _fetch_standings(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        competition: str,
        equipe_dom: str,
        equipe_ext: str,
        data: EnrichedMatchData,
    ) -> None:
        """Récupère le classement."""
        # Chercher l'ID de la compétition
        leagues = await self._api_call(
            client, headers, "/leagues", {"search": competition}, "league search",
        )
        if not leagues:
            return

        league_id = leagues[0]["league"]["id"]
        standings = await self._api_call(
            client, headers, "/standings",
            {"league": league_id, "season": "2026"}, "standings",
        )
        if not standings:
            return

        for entry in standings:
            for team_data in entry.get("league", {}).get("standings", [[]])[0]:
                team_name = team_data.get("team", {}).get("name", "")
                rank = team_data.get("rank", 0)
                if team_name.lower() in equipe_dom.lower():
                    data.classement_domicile = rank
                elif team_name.lower() in equipe_ext.lower():
                    data.classement_exterieur = rank

    async def _fallback_mock(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str
    ) -> EnrichedMatchData:
        raise EnrichmentError(
            f"API-Football non configurée. Définissez ENRICHMENT_API_KEY "
            f"pour enrichir {equipe_domicile} vs {equipe_exterieur}."
        )

    async def fetch_player_stats(self, player_name: str, team_name: str) -> PlayerContext | None:
        if not self._connected:
            raise EnrichmentError(
                "API-Football non configurée. Définissez ENRICHMENT_API_KEY."
            )
        # TODO: implémentation réelle avec /players
        return None


# =============================================================================
# SportmonksSource
# =============================================================================


class SportmonksSource(DataSource):
    """Source de données via Sportmonks API (https://www.sportmonks.com/).

    Sportmonks couvre le football avec des données très riches :
      - Fixtures, lineups, stats, xG, H2H
      - Players, coaches, referees
      - Odds (pre-match et live)
      - Multi-sport : football, basketball, hockey, tennis (selon le plan)

    Authentification : token API en paramètre d'URL `api_token=xxx`.
    Base URL : https://api.sportmonks.com/v3

    Plan gratuit : ~50 requêtes/jour (varie selon l'offre).
    """

    def __init__(self, api_token: str | None = None, base_url: str | None = None) -> None:
        self._api_token = api_token or os.getenv("SPORTMONKS_API_TOKEN", "")
        self._base_url = base_url or os.getenv(
            "SPORTMONKS_BASE_URL", "https://api.sportmonks.com/v3"
        )
        self._connected = bool(self._api_token)
        if not self._connected:
            logger.warning("Sportmonks : token API non configuré. Utilisez SPORTMONKS_API_TOKEN.")

    @property
    def source_name(self) -> str:
        return "sportmonks"

    # ------------------------------------------------------------------
    # Interface DataSource
    # ------------------------------------------------------------------

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        if not self._connected:
            raise EnrichmentError(
                "Sportmonks non configuré. Définissez SPORTMONKS_API_TOKEN."
            )
        return await self._fetch_real(equipe_domicile, equipe_exterieur, competition)

    async def fetch_player_stats(self, player_name: str, team_name: str) -> PlayerContext | None:
        if not self._connected:
            raise EnrichmentError(
                "Sportmonks non configuré. Définissez SPORTMONKS_API_TOKEN."
            )
        return await self._fetch_player_real(player_name, team_name)

    # ------------------------------------------------------------------
    # Implémentation réelle
    # ------------------------------------------------------------------

    def _params(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        """Construit les paramètres d'URL avec le token API et des includes."""
        params: dict[str, Any] = {"api_token": self._api_token}
        if extra:
            params.update(extra)
        return params

    async def _fetch_real(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str
    ) -> EnrichedMatchData:
        """Récupère les données enrichies via l'API Sportmonks."""
        import uuid

        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile,
            equipe_exterieur=equipe_exterieur,
            competition=competition or "Inconnue",
            date="",
            source="sportmonks",
        )

        async with httpx.AsyncClient(timeout=30) as client:
            # 1. Chercher les IDs des équipes
            dom_id = await self._resolve_team_id(client, equipe_domicile)
            ext_id = await self._resolve_team_id(client, equipe_exterieur)

            if dom_id and ext_id:
                # 2. Derniers matchs de chaque équipe (8 matchs)
                await self._fetch_team_fixtures(client, dom_id, data, domicile=True)
                await self._fetch_team_fixtures(client, ext_id, data, domicile=False)

                # 3. H2H
                await self._fetch_h2h(client, dom_id, ext_id, data)

                # 4. Classement
                if competition:
                    await self._fetch_standings(
                        client, competition, equipe_domicile, equipe_exterieur, data
                    )

                # 5. Prochain match (pour la date, l'arbitre)
                await self._fetch_upcoming_fixture(client, dom_id, ext_id, data)

        data.complete = len(data.forme_domicile.derniers_matchs) > 0
        return data

    async def _resolve_team_id(self, client: httpx.AsyncClient, team_name: str) -> int | None:
        """Résout un nom d'équipe en ID Sportmonks."""
        try:
            resp = await client.get(
                f"{self._base_url}/football/teams/search/{team_name}",
                params=self._params(),
            )
            resp.raise_for_status()
            teams = resp.json().get("data", [])
            if teams:
                return teams[0]["id"]
        except Exception as e:
            logger.warning("Sportmonks: équipe '%s' introuvable: %s", team_name, e)
        return None

    async def _fetch_team_fixtures(
        self,
        client: httpx.AsyncClient,
        team_id: int,
        data: EnrichedMatchData,
        domicile: bool,
    ) -> None:
        """Récupère les 8 derniers matchs d'une équipe avec stats détaillées."""
        try:
            # Sportmonks: /football/fixtures/between/{from}/{to}/{team_id}
            # On prend les 60 derniers jours pour avoir ~8 matchs
            to_date = datetime.now().strftime("%Y-%m-%d")
            from_date = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%d")

            resp = await client.get(
                f"{self._base_url}/football/fixtures/between/{from_date}/{to_date}/{team_id}",
                params=self._params({"include": "scores;statistics;venue"}),
            )
            resp.raise_for_status()
            fixtures = resp.json().get("data", [])

            matchs: list[MatchRecord] = []
            for fix in fixtures[-8:]:  # Derniers 8 matchs
                scores = fix.get("scores", {})
                stats = fix.get("statistics", {})

                # Déterminer le résultat pour cette équipe
                is_home = fix.get("home_team_id") == team_id
                goals_for = scores.get("home_score") if is_home else scores.get("away_score")
                goals_against = scores.get("away_score") if is_home else scores.get("home_score")

                if goals_for is not None and goals_against is not None:
                    if goals_for > goals_against:
                        resultat = "V"
                    elif goals_for == goals_against:
                        resultat = "N"
                    else:
                        resultat = "D"
                else:
                    resultat = "?"
                    goals_for = 0
                    goals_against = 0

                opp_name = (
                    fix.get("away_team", {}).get("name", "Inconnu")
                    if is_home
                    else fix.get("home_team", {}).get("name", "Inconnu")
                )

                matchs.append(
                    MatchRecord(
                        date=fix.get("starting_at", "")[:10] if fix.get("starting_at") else "",
                        adversaire=opp_name,
                        resultat=resultat,
                        score=f"{goals_for}-{goals_against}",
                        domicile=is_home,
                        buts_marques=int(goals_for or 0),
                        buts_encaisses=int(goals_against or 0),
                        competition=fix.get("league", {}).get("name", ""),
                    )
                )

            form = TeamForm(
                derniers_matchs=matchs,
                derniers_resultats=[m.resultat for m in matchs],
                nb_victoires=sum(1 for m in matchs if m.resultat == "V"),
                nb_nuls=sum(1 for m in matchs if m.resultat == "N"),
                nb_defaites=sum(1 for m in matchs if m.resultat == "D"),
            )
            if matchs:
                form.buts_marques_moyen = round(
                    sum(m.buts_marques for m in matchs) / len(matchs), 2
                )
                form.buts_encaisses_moyen = round(
                    sum(m.buts_encaisses for m in matchs) / len(matchs), 2
                )

            if domicile:
                data.forme_domicile = form
            else:
                data.forme_exterieur = form

            logger.info("Sportmonks: %d matchs récupérés pour team %d", len(matchs), team_id)

        except Exception as e:
            logger.warning("Sportmonks: fixtures team %d: %s", team_id, e)

    async def _fetch_h2h(
        self,
        client: httpx.AsyncClient,
        team1_id: int,
        team2_id: int,
        data: EnrichedMatchData,
    ) -> None:
        """Récupère l'historique H2H via Sportmonks."""
        try:
            resp = await client.get(
                f"{self._base_url}/football/fixtures/head-to-head/{team1_id}/{team2_id}",
                params=self._params({"include": "scores;statistics"}),
            )
            resp.raise_for_status()
            fixtures = resp.json().get("data", [])

            for fix in fixtures[:8]:
                scores = fix.get("scores", {})
                home_name = fix.get("home_team", {}).get("name", "")
                data.h2h.append(
                    H2HRecord(
                        date=fix.get("starting_at", "")[:10] if fix.get("starting_at") else "",
                        competition=fix.get("league", {}).get("name", ""),
                        score=f"{scores.get('home_score', 0)}-{scores.get('away_score', 0)}",
                        domicile=home_name,
                        buts_domicile=scores.get("home_score", 0) or 0,
                        buts_exterieur=scores.get("away_score", 0) or 0,
                    )
                )

            logger.info("Sportmonks: %d H2H récupérés", len(data.h2h))

        except Exception as e:
            logger.warning("Sportmonks: H2H erreur: %s", e)

    async def _fetch_standings(
        self,
        client: httpx.AsyncClient,
        competition: str,
        equipe_dom: str,
        equipe_ext: str,
        data: EnrichedMatchData,
    ) -> None:
        """Récupère le classement depuis Sportmonks."""
        try:
            # Chercher la league
            resp = await client.get(
                f"{self._base_url}/football/leagues/search/{competition}",
                params=self._params(),
            )
            resp.raise_for_status()
            leagues = resp.json().get("data", [])
            if not leagues:
                return

            league_id = leagues[0]["id"]
            season_id = leagues[0].get("current_season_id")
            if not season_id:
                return

            resp = await client.get(
                f"{self._base_url}/football/standings/seasons/{season_id}",
                params=self._params(),
            )
            resp.raise_for_status()
            standings = resp.json().get("data", [])

            for entry in standings:
                team_name = entry.get("participant", {}).get("name", "")
                rank = entry.get("position", 0)
                if team_name.lower() in equipe_dom.lower():
                    data.classement_domicile = rank
                elif team_name.lower() in equipe_ext.lower():
                    data.classement_exterieur = rank

        except Exception as e:
            logger.warning("Sportmonks: classement erreur: %s", e)

    async def _fetch_upcoming_fixture(
        self,
        client: httpx.AsyncClient,
        team1_id: int,
        team2_id: int,
        data: EnrichedMatchData,
    ) -> None:
        """Récupère le prochain match entre les deux équipes (date, arbitre)."""
        try:
            from_date = datetime.now().strftime("%Y-%m-%d")
            to_date = (datetime.now() + timedelta(days=14)).strftime("%Y-%m-%d")

            resp = await client.get(
                f"{self._base_url}/football/fixtures/between/{from_date}/{to_date}/{team1_id}",
                params=self._params({"include": "referee"}),
            )
            resp.raise_for_status()
            fixtures = resp.json().get("data", [])

            for fix in fixtures:
                home_id = fix.get("home_team_id")
                away_id = fix.get("away_team_id")
                if (home_id == team1_id and away_id == team2_id) or (
                    home_id == team2_id and away_id == team1_id
                ):
                    data.date = fix.get("starting_at", "") or ""
                    ref = fix.get("referee", {})
                    if ref:
                        data.arbitre = RefereeInfo(
                            nom=ref.get("name", ""),
                            moyenne_cartons_saison=0.0,  # Sportmonks ne fournit pas cette stat
                        )
                    break

        except Exception as e:
            logger.warning("Sportmonks: prochain match erreur: %s", e)

    async def _fetch_player_real(self, player_name: str, team_name: str) -> PlayerContext | None:
        """Récupère les stats d'un joueur."""
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(
                    f"{self._base_url}/football/players/search/{player_name}",
                    params=self._params(),
                )
                resp.raise_for_status()
                players = resp.json().get("data", [])
                if not players:
                    return None

                p = players[0]
                return PlayerContext(
                    nom=p.get("name", player_name),
                    poste=p.get("position", {}).get("name", "Inconnu")
                    if p.get("position")
                    else "Inconnu",
                    titulaire_confirme=False,
                )
        except Exception as e:
            logger.warning("Sportmonks: joueur '%s': %s", player_name, e)
        return None

    async def _fallback_mock(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str
    ) -> EnrichedMatchData:
        mock = MockDataSource()
        data = await mock.fetch_match_data(equipe_domicile, equipe_exterieur, competition)
        data.source = "sportmonks (mock — token non configuré)"
        return data


# =============================================================================
# Agent d'enrichissement
# =============================================================================


# =============================================================================
# BallDontLieSource — NBA Basketball
# =============================================================================


class BallDontLieSource(DataSource):
    """Source NBA via BallDontLie (https://www.balldontlie.io/).

    API gratuite pour les données NBA :
      - /teams          : liste des équipes
      - /players        : recherche de joueurs
      - /games          : matchs (date, scores, stats)
      - /stats          : statistiques joueurs
      - /season_averages: moyennes de saison

    Gratuit : 60 requêtes/minute. Pas de clé API requise pour le plan gratuit.
    """

    BASE_URL = "https://api.balldontlie.io/v1"

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key or os.getenv("BALLDONTLIE_API_KEY", "")
        self._connected = True  # L'API fonctionne sans clé pour le plan gratuit

    @property
    def source_name(self) -> str:
        return "balldontlie"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        """Récupère les données NBA pour un match (format basket adapté)."""
        import uuid

        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile,
            equipe_exterieur=equipe_exterieur,
            competition=competition or "NBA",
            date="",
            source="balldontlie",
        )

        try:
            headers = {}
            if self._api_key:
                headers["Authorization"] = self._api_key

            async with httpx.AsyncClient(timeout=20) as client:
                # 1. Chercher les IDs des équipes
                dom_id = await self._resolve_team(client, headers, equipe_domicile)
                ext_id = await self._resolve_team(client, headers, equipe_exterieur)

                if dom_id and ext_id:
                    # 2. Derniers matchs (8)
                    await self._fetch_recent_games(client, headers, dom_id, data, domicile=True)
                    await self._fetch_recent_games(client, headers, ext_id, data, domicile=False)

                    # 3. H2H récent
                    await self._fetch_h2h(client, headers, dom_id, ext_id, data, equipe_domicile)

                data.complete = len(data.forme_domicile.derniers_matchs) > 0

        except Exception as e:
            logger.error("BallDontLie erreur: %s", e)
            raise EnrichmentError(f"BallDontLie: {e}") from e

        return data

    async def _resolve_team(
        self, client: httpx.AsyncClient, headers: dict[str, str], name: str
    ) -> int | None:
        try:
            resp = await client.get(f"{self.BASE_URL}/teams", headers=headers)
            resp.raise_for_status()
            teams = resp.json().get("data", [])
            name_lower = name.lower()
            for t in teams:
                if (
                    name_lower in t.get("full_name", "").lower()
                    or name_lower in t.get("name", "").lower()
                ):
                    return t["id"]
        except Exception as e:
            logger.warning("BallDontLie: équipe '%s' introuvable: %s", name, e)
        return None

    async def _fetch_recent_games(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        team_id: int,
        data: EnrichedMatchData,
        domicile: bool,
    ) -> None:
        """Récupère les 8 derniers matchs d'une équipe NBA."""
        try:
            from datetime import datetime, timedelta

            end_date = datetime.now().strftime("%Y-%m-%d")
            start_date = (datetime.now() - timedelta(days=60)).strftime("%Y-%m-%d")

            resp = await client.get(
                f"{self.BASE_URL}/games",
                headers=headers,
                params={
                    "team_ids[]": team_id,
                    "start_date": start_date,
                    "end_date": end_date,
                    "per_page": 15,
                },
            )
            resp.raise_for_status()
            games = resp.json().get("data", [])

            matchs: list[MatchRecord] = []
            for g in games[-8:]:
                is_home = g["home_team"]["id"] == team_id
                pts_for = g["home_team_score"] if is_home else g["visitor_team_score"]
                pts_against = g["visitor_team_score"] if is_home else g["home_team_score"]
                opp = g["visitor_team"]["full_name"] if is_home else g["home_team"]["full_name"]

                if pts_for > pts_against:
                    resultat = "V"
                elif pts_for == pts_against:
                    resultat = "N"
                else:
                    resultat = "D"

                matchs.append(
                    MatchRecord(
                        date=g.get("date", "")[:10] if g.get("date") else "",
                        adversaire=opp,
                        resultat=resultat,
                        score=f"{pts_for}-{pts_against}",
                        domicile=is_home,
                        buts_marques=pts_for,
                        buts_encaisses=pts_against,
                        competition="NBA",
                    )
                )

            form = TeamForm(
                derniers_matchs=matchs,
                derniers_resultats=[m.resultat for m in matchs],
                nb_victoires=sum(1 for m in matchs if m.resultat == "V"),
                nb_nuls=sum(1 for m in matchs if m.resultat == "N"),
                nb_defaites=sum(1 for m in matchs if m.resultat == "D"),
            )
            if matchs:
                form.buts_marques_moyen = round(
                    sum(m.buts_marques for m in matchs) / len(matchs), 1
                )
                form.buts_encaisses_moyen = round(
                    sum(m.buts_encaisses for m in matchs) / len(matchs), 1
                )

            if domicile:
                data.forme_domicile = form
            else:
                data.forme_exterieur = form

            logger.info(
                "BallDontLie: %d matchs NBA récupérés pour team %d",
                len(matchs), team_id,
            )

        except Exception as e:
            logger.warning("BallDontLie: games team %d: %s", team_id, e)

    async def _fetch_h2h(
        self,
        client: httpx.AsyncClient,
        headers: dict[str, str],
        team1_id: int,
        team2_id: int,
        data: EnrichedMatchData,
        equipe_dom: str,
    ) -> None:
        """Récupère les confrontations récentes entre deux équipes NBA."""
        try:
            resp = await client.get(
                f"{self.BASE_URL}/games",
                headers=headers,
                params={"team_ids[]": [team1_id, team2_id], "per_page": 10},
            )
            resp.raise_for_status()
            games = resp.json().get("data", [])

            for g in games[:6]:
                home_name = g["home_team"]["full_name"]
                data.h2h.append(
                    H2HRecord(
                        date=g.get("date", "")[:10] if g.get("date") else "",
                        competition="NBA",
                        score=f"{g['home_team_score']}-{g['visitor_team_score']}",
                        domicile=home_name,
                        buts_domicile=g["home_team_score"],
                        buts_exterieur=g["visitor_team_score"],
                    )
                )

            logger.info("BallDontLie: %d H2H NBA récupérés", len(data.h2h))

        except Exception as e:
            logger.warning("BallDontLie: H2H erreur: %s", e)

    async def fetch_player_stats(self, player_name: str, team_name: str) -> PlayerContext | None:
        try:
            headers = {}
            if self._api_key:
                headers["Authorization"] = self._api_key
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(
                    f"{self.BASE_URL}/players",
                    headers=headers,
                    params={"search": player_name, "per_page": 5},
                )
                resp.raise_for_status()
                players = resp.json().get("data", [])
                if not players:
                    return None
                p = players[0]
                return PlayerContext(
                    nom=f"{p.get('first_name', '')} {p.get('last_name', '')}",
                    poste=p.get("position", ""),
                )
        except Exception as e:
            logger.warning("BallDontLie: joueur '%s': %s", player_name, e)
        return None


# =============================================================================
# NHLApiSource — Hockey sur glace
# =============================================================================


class NHLApiSource(DataSource):
    """Source NHL via l'API officielle (gratuite, illimitée).

    API officielle de la NHL : https://statsapi.web.nhl.com/api/v1/

    Endpoints utilisés :
      - /teams              : liste des équipes
      - /teams/{id}/stats   : statistiques d'équipe
      - /schedule           : calendrier des matchs
      - /game/{id}/boxscore : stats détaillées d'un match

    Gratuit : pas de clé API, pas de limite documentée.
    """

    BASE_URL = "https://statsapi.web.nhl.com/api/v1"

    def __init__(self) -> None:
        self._connected = True

    @property
    def source_name(self) -> str:
        return "nhl-api"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        import uuid

        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile,
            equipe_exterieur=equipe_exterieur,
            competition=competition or "NHL",
            date="",
            source="nhl-api",
        )

        try:
            async with httpx.AsyncClient(timeout=20) as client:
                dom_id = await self._resolve_team(client, equipe_domicile)
                ext_id = await self._resolve_team(client, equipe_exterieur)

                if dom_id and ext_id:
                    await self._fetch_team_schedule(client, dom_id, data, domicile=True)
                    await self._fetch_team_schedule(client, ext_id, data, domicile=False)

                data.complete = len(data.forme_domicile.derniers_matchs) > 0

        except Exception as e:
            logger.error("NHL API erreur: %s", e)
            raise EnrichmentError(f"NHL API: {e}") from e

        return data

    async def _resolve_team(self, client: httpx.AsyncClient, name: str) -> int | None:
        try:
            resp = await client.get(f"{self.BASE_URL}/teams")
            resp.raise_for_status()
            teams = resp.json().get("teams", [])
            name_lower = name.lower()
            for t in teams:
                if (
                    name_lower in t.get("name", "").lower()
                    or name_lower in t.get("teamName", "").lower()
                ):
                    return t["id"]
        except Exception as e:
            logger.warning("NHL: équipe '%s' introuvable: %s", name, e)
        return None

    async def _fetch_team_schedule(
        self,
        client: httpx.AsyncClient,
        team_id: int,
        data: EnrichedMatchData,
        domicile: bool,
    ) -> None:
        """Récupère les derniers matchs d'une équipe NHL."""
        try:
            from datetime import datetime, timedelta

            end_date = datetime.now().strftime("%Y-%m-%d")
            start_date = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%d")

            resp = await client.get(
                f"{self.BASE_URL}/schedule",
                params={"teamId": team_id, "startDate": start_date, "endDate": end_date},
            )
            resp.raise_for_status()
            dates = resp.json().get("dates", [])

            matchs: list[MatchRecord] = []
            for d in dates[-15:]:
                for g in d.get("games", []):
                    home = g["teams"]["home"]
                    away = g["teams"]["away"]
                    is_home = home["team"]["id"] == team_id

                    goals_for = home["score"] if is_home else away["score"]
                    goals_against = away["score"] if is_home else home["score"]
                    opp_name = away["team"]["name"] if is_home else home["team"]["name"]

                    if goals_for > goals_against:
                        resultat = "V"
                    elif goals_for == goals_against:
                        resultat = "N"
                    else:
                        resultat = "D"

                    matchs.append(
                        MatchRecord(
                            date=g.get("gameDate", "")[:10] if g.get("gameDate") else "",
                            adversaire=opp_name,
                            resultat=resultat,
                            score=f"{goals_for}-{goals_against}",
                            domicile=is_home,
                            buts_marques=goals_for,
                            buts_encaisses=goals_against,
                            competition="NHL",
                        )
                    )

            form = TeamForm(
                derniers_matchs=matchs[-8:],
                derniers_resultats=[m.resultat for m in matchs[-8:]],
                nb_victoires=sum(1 for m in matchs[-8:] if m.resultat == "V"),
                nb_nuls=sum(1 for m in matchs[-8:] if m.resultat == "N"),
                nb_defaites=sum(1 for m in matchs[-8:] if m.resultat == "D"),
            )
            if matchs:
                form.buts_marques_moyen = round(
                    sum(m.buts_marques for m in matchs[-8:]) / min(8, len(matchs)), 1
                )
                form.buts_encaisses_moyen = round(
                    sum(m.buts_encaisses for m in matchs[-8:]) / min(8, len(matchs)), 1
                )

            if domicile:
                data.forme_domicile = form
            else:
                data.forme_exterieur = form

            logger.info("NHL API: %d matchs récupérés pour team %d", len(matchs), team_id)

        except Exception as e:
            logger.warning("NHL: schedule team %d: %s", team_id, e)

    async def fetch_player_stats(self, player_name: str, team_name: str) -> PlayerContext | None:
        return None  # NHL API ne fournit pas directement les stats individuelles facilement


# =============================================================================
# FootballDataOrgSource — fixtures, H2H, standings (gratuit, 10 req/min)
# =============================================================================


class FootballDataOrgSource(DataSource):
    """Source via football-data.org (API gratuite, 10 requêtes/minute).

    Couvre 12+ ligues gratuitement :
      - Premier League, Ligue 1, Bundesliga, Serie A, La Liga, etc.
      - /matches       : fixtures, résultats
      - /teams/{id}/matches : derniers matchs d'une équipe
      - /competitions/{id}/standings : classement

    Inscription gratuite : https://www.football-data.org/client/register
    """

    BASE_URL = "https://api.football-data.org/v4"

    # Mapping noms de compétitions → IDs football-data.org
    COMPETITION_IDS = {
        "ligue 1": "FL1", "premier league": "PL", "bundesliga": "BL1",
        "serie a": "SA", "la liga": "PD", "eredivisie": "DED",
        "primeira liga": "PPL", "championship": "ELC",
        "k league": "KLE", "k-league": "KLE", "kleague": "KLE",
        "j league": "JL1", "mls": "MLS",
    }

    def __init__(self, api_token: str | None = None) -> None:
        self._api_token = api_token or os.getenv("FOOTBALLDATA_API_KEY", "")
        self._connected = bool(self._api_token)
        if not self._connected:
            logger.info("FootballData.org : clé non configurée (FOOTBALLDATA_API_KEY)")

    @property
    def source_name(self) -> str:
        return "football-data"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        if not self._connected:
            raise EnrichmentError("FootballData.org non configuré. Définissez FOOTBALLDATA_API_KEY.")
        return await self._fetch_real(equipe_domicile, equipe_exterieur, competition)

    async def fetch_player_stats(self, player_name: str, team_name: str) -> PlayerContext | None:
        return None

    async def _fetch_real(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str
    ) -> EnrichedMatchData:
        import uuid
        headers = {"X-Auth-Token": self._api_token}
        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile, equipe_exterieur=equipe_exterieur,
            competition=competition, source="football-data",
        )

        async with httpx.AsyncClient(timeout=20) as client:
            comp_id = self._resolve_competition(competition)
            dom_id = await self._resolve_team(client, headers, equipe_domicile)
            ext_id = await self._resolve_team(client, headers, equipe_exterieur)

            if dom_id:
                await self._fetch_team_matches(client, headers, dom_id, data, domicile=True)
            if ext_id:
                await self._fetch_team_matches(client, headers, ext_id, data, domicile=False)
            if comp_id:
                await self._fetch_standings(client, headers, comp_id, equipe_domicile, equipe_exterieur, data)

        data.complete = len(data.forme_domicile.derniers_matchs) > 0
        return data

    def _resolve_competition(self, name: str) -> str | None:
        name_lower = name.lower()
        for key, cid in self.COMPETITION_IDS.items():
            if key in name_lower:
                return cid
        return None

    async def _resolve_team(
        self, client: httpx.AsyncClient, headers: dict, name: str
    ) -> int | None:
        try:
            # Chercher par nom (l'API supporte la recherche)
            resp = await client.get(
                f"{self.BASE_URL}/teams",
                headers=headers,
                params={"limit": 500},
            )
            resp.raise_for_status()
            teams = resp.json().get("teams", [])
            name_lower = name.lower()
            # Chercher la meilleure correspondance
            best = None
            best_score = 0
            for t in teams:
                tn = (t.get("name") or "").lower()
                sn = (t.get("shortName") or "").lower()
                # Score : nom complet > short name
                for candidate in [tn, sn]:
                    if name_lower in candidate or candidate in name_lower:
                        score = len(candidate)
                        if score > best_score:
                            best_score = score
                            best = t["id"]
            if best:
                return best
            logger.warning("FootballData: équipe '%s' non trouvée parmi %d", name, len(teams))
        except Exception as e:
            logger.warning("FootballData: équipe '%s': %s", name, e)
        return None

    async def _fetch_team_matches(
        self, client: httpx.AsyncClient, headers: dict,
        team_id: int, data: EnrichedMatchData, domicile: bool,
    ) -> None:
        try:
            resp = await client.get(
                f"{self.BASE_URL}/teams/{team_id}/matches",
                headers=headers,
                params={"status": "FINISHED", "limit": 10},
            )
            resp.raise_for_status()
            matches_raw = resp.json().get("matches", [])

            matchs: list[MatchRecord] = []
            for m in matches_raw[-8:]:
                home = m["homeTeam"]["name"]
                away = m["awayTeam"]["name"]
                is_home = m["homeTeam"].get("id") == team_id
                gf = (m["score"]["fullTime"]["home"] or 0) if is_home else (m["score"]["fullTime"]["away"] or 0)
                ga = (m["score"]["fullTime"]["away"] or 0) if is_home else (m["score"]["fullTime"]["home"] or 0)

                if gf > ga: resultat = "V"
                elif gf == ga: resultat = "N"
                else: resultat = "D"

                matchs.append(MatchRecord(
                    date=m.get("utcDate", "")[:10], adversaire=away if is_home else home,
                    resultat=resultat, score=f"{gf}-{ga}", domicile=is_home,
                    buts_marques=gf, buts_encaisses=ga,
                    competition=m.get("competition", {}).get("name", ""),
                ))

            form = TeamForm(
                derniers_matchs=matchs, derniers_resultats=[m.resultat for m in matchs],
                nb_victoires=sum(1 for m in matchs if m.resultat == "V"),
                nb_nuls=sum(1 for m in matchs if m.resultat == "N"),
                nb_defaites=sum(1 for m in matchs if m.resultat == "D"),
            )
            if matchs:
                form.buts_marques_moyen = round(sum(m.buts_marques for m in matchs)/len(matchs), 1)
                form.buts_encaisses_moyen = round(sum(m.buts_encaisses for m in matchs)/len(matchs), 1)

            if domicile: data.forme_domicile = form
            else: data.forme_exterieur = form
            logger.info("FootballData: %d matchs pour team %d", len(matchs), team_id)
        except Exception as e:
            logger.warning("FootballData: matches team %d: %s", team_id, e)

    async def _fetch_standings(
        self, client: httpx.AsyncClient, headers: dict,
        comp_id: str, equipe_dom: str, equipe_ext: str, data: EnrichedMatchData,
    ) -> None:
        try:
            resp = await client.get(
                f"{self.BASE_URL}/competitions/{comp_id}/standings", headers=headers,
            )
            resp.raise_for_status()
            standings = resp.json().get("standings", [])
            for table in standings:
                for row in table.get("table", []):
                    team_name = row["team"]["name"]
                    if team_name.lower() in equipe_dom.lower():
                        data.classement_domicile = row["position"]
                    elif team_name.lower() in equipe_ext.lower():
                        data.classement_exterieur = row["position"]
        except Exception as e:
            logger.warning("FootballData: standings: %s", e)


# =============================================================================
# SoccerDataXGSource — xG, xA via soccerdata (FBref/Understat)
# =============================================================================


class SoccerDataXGSource(DataSource):
    """Source xG avancée — StatsBomb Open Data (gratuit, GitHub).

    Alternative à FBref/Understat (bloqués). Utilise les données
    StatsBomb librement téléchargeables depuis GitHub.

    Données : xG, xGA, passes, tirs, pression — niveau match et joueur.
    Couverture : Liga, Premier League, Ligue 1, Serie A, Bundesliga,
    Coupe du Monde, Euros (2015-2025 selon compétition).

    Gratuit, pas de clé API, pas de scraping.
    """

    STATSBOMB_BASE = (
        "https://raw.githubusercontent.com/statsbomb/open-data/master/data"
    )
    # Competition IDs StatsBomb
    COMP_IDS = {
        "la liga": 11, "premier league": 2, "ligue 1": 7,
        "bundesliga": 9, "serie a": 12,
    }

    def __init__(self) -> None:
        self._connected = True
        self._cache: dict = {}

    @property
    def source_name(self) -> str:
        return "statsbomb-xg"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        return await self._fetch_xg_async(equipe_domicile, equipe_exterieur, competition)

    async def fetch_player_stats(self, player_name: str, team_name: str) -> PlayerContext | None:
        return None

    async def _fetch_xg_async(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str
    ) -> EnrichedMatchData:
        import uuid
        import asyncio

        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile, equipe_exterieur=equipe_exterieur,
            competition=competition, source="statsbomb-xg",
        )

        comp_id = None
        for k, v in self.COMP_IDS.items():
            if k in competition.lower():
                comp_id = v
                break
        if comp_id is None:
            data.donnees_manquantes.append(f"Compétition {competition} non couverte par StatsBomb")
            return data

        try:
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                None, self._fetch_statsbomb_sync, comp_id, equipe_domicile, equipe_exterieur
            )
            if result:
                data.forme_domicile = result.get("forme_domicile", TeamForm())
                data.forme_exterieur = result.get("forme_exterieur", TeamForm())
                data.h2h = result.get("h2h", [])
                data.complete = True
        except Exception as e:
            logger.warning("StatsBomb xG: %s", e)
            data.donnees_manquantes.append(f"StatsBomb: {e}")

        return data

    def _fetch_statsbomb_sync(
        self, comp_id: int, equipe_domicile: str, equipe_exterieur: str
    ) -> dict | None:
        """Télécharge et parse les données StatsBomb."""
        import requests as req

        try:
            # 1. Lister les saisons disponibles
            resp = req.get(
                f"{self.STATSBOMB_BASE}/competitions/{comp_id}/matches/73.json",
                timeout=15,
            )
            if resp.status_code != 200:
                # Essayer d'autres saisons
                for season_id in [27, 44, 73, 107]:
                    resp = req.get(
                        f"{self.STATSBOMB_BASE}/matches/{comp_id}/{season_id}.json",
                        timeout=15,
                    )
                    if resp.status_code == 200:
                        break
                else:
                    return None

            matches = resp.json()
            if not isinstance(matches, list):
                return None

            # 2. Filtrer les matchs des équipes concernées
            dom_matches = []
            ext_matches = []
            h2h_matches = []
            for m in matches:
                home = m.get("home_team", {}).get("home_team_name", "")
                away = m.get("away_team", {}).get("away_team_name", "")
                if equipe_domicile.lower() in home.lower():
                    dom_matches.append(m)
                if equipe_exterieur.lower() in away.lower():
                    ext_matches.append(m)
                if (equipe_domicile.lower() in home.lower()
                        and equipe_exterieur.lower() in away.lower()):
                    h2h_matches.append(m)
                if (equipe_domicile.lower() in away.lower()
                        and equipe_exterieur.lower() in home.lower()):
                    h2h_matches.append(m)

            result = {}
            for side, team_matches in [
                ("forme_domicile", dom_matches),
                ("forme_exterieur", ext_matches),
            ]:
                records = []
                total_xg = 0.0
                for m in team_matches[-8:]:
                    home = m.get("home_team", {}).get("home_team_name", "")
                    is_home = equipe_domicile.lower() in home.lower() if side == "forme_domicile" else equipe_exterieur.lower() in home.lower()
                    gf = m.get("home_score", 0) if is_home else m.get("away_score", 0)
                    ga = m.get("away_score", 0) if is_home else m.get("home_score", 0)
                    if gf > ga: resultat = "V"
                    elif gf == ga: resultat = "N"
                    else: resultat = "D"
                    records.append(MatchRecord(
                        date=m.get("match_date", "")[:10],
                        adversaire=away if is_home else home,
                        resultat=resultat, score=f"{gf}-{ga}",
                        domicile=is_home, buts_marques=gf or 0, buts_encaisses=ga or 0,
                        competition=m.get("competition", {}).get("competition_name", ""),
                    ))
                if records:
                    xg_moy = total_xg / len(records) if total_xg > 0 else 0
                    result[side] = TeamForm(
                        derniers_matchs=records,
                        derniers_resultats=[r.resultat for r in records],
                        xG_moyen=round(xg_moy, 2),
                        buts_marques_moyen=round(sum(r.buts_marques for r in records)/len(records), 1),
                        buts_encaisses_moyen=round(sum(r.buts_encaisses for r in records)/len(records), 1),
                        nb_victoires=sum(1 for r in records if r.resultat == "V"),
                        nb_nuls=sum(1 for r in records if r.resultat == "N"),
                        nb_defaites=sum(1 for r in records if r.resultat == "D"),
                    )
                else:
                    result[side] = TeamForm()

            # H2H
            h2h_records = []
            for m in h2h_matches[:8]:
                h2h_records.append(H2HRecord(
                    date=m.get("match_date", "")[:10],
                    competition=m.get("competition", {}).get("competition_name", ""),
                    score=f"{m.get('home_score',0)}-{m.get('away_score',0)}",
                    domicile=m.get("home_team", {}).get("home_team_name", ""),
                    buts_domicile=m.get("home_score", 0) or 0,
                    buts_exterieur=m.get("away_score", 0) or 0,
                ))
            result["h2h"] = h2h_records

            return result
        except Exception as e:
            logger.warning("StatsBomb sync error: %s", e)
            return None


# =============================================================================
# OddsAPISource — cotes réelles (100 req/h gratuites)
# =============================================================================


class OddsAPISource(DataSource):
    """Source de cotes via The Odds API (gratuit 100 req/h).

    Endpoint : https://api.the-odds-api.com/v4
    Retourne les cotes bookmaker pour les matchs à venir.
    Inscription : https://the-odds-api.com
    """

    BASE_URL = "https://api.the-odds-api.com/v4"

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key or os.getenv("ODDSAPI_KEY", "")
        self._connected = bool(self._api_key)
        if not self._connected:
            logger.info("Odds-API : clé non configurée (ODDSAPI_KEY)")

    @property
    def source_name(self) -> str:
        return "odds-api"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        if not self._connected:
            raise EnrichmentError("Odds-API non configuré. Définissez ODDSAPI_KEY.")
        import uuid
        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile, equipe_exterieur=equipe_exterieur,
            competition=competition, source="odds-api",
        )
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(
                    f"{self.BASE_URL}/sports/soccer/odds",
                    params={
                        "apiKey": self._api_key,
                        "regions": "eu",
                        "markets": "h2h",
                    },
                )
                if resp.status_code == 200:
                    events = resp.json()
                    for ev in events:
                        home = ev.get("home_team", "").lower()
                        away = ev.get("away_team", "").lower()
                        if equipe_domicile.lower() in home and equipe_exterieur.lower() in away:
                            for bm in ev.get("bookmakers", []):
                                bk_name = bm.get("title", bm.get("key", "unknown"))
                                for mkt in bm.get("markets", []):
                                    mkt_key = mkt.get("key", "h2h")
                                    if mkt_key not in data.odds_comparison:
                                        data.odds_comparison[mkt_key] = {}
                                    for out in mkt.get("outcomes", []):
                                        data.odds_comparison[mkt_key][out["name"]] = out["price"]
                            # Calculer la marge approximative par marché
                            for mkt_key, odds in data.odds_comparison.items():
                                if odds:
                                    implied = sum(1.0/o for o in odds.values())
                                    data.market_margins[mkt_key] = round(implied - 1.0, 4)
                            data.complete = True
                            break
        except Exception as e:
            logger.warning("Odds API: %s", e)
        return data

    async def fetch_player_stats(self, player_name: str, team_name: str) -> PlayerContext | None:
        return None


# =============================================================================
# OddsPapiSource — historique des cotes (gratuit)
# =============================================================================


class OddsPapiSource(DataSource):
    """Source d'historique de cotes via OddsPapi (API gratuite).

    OddsPapi fournit l'historique des cotes bookmaker pour analyser
    les mouvements de marché avant un match.

    API : https://api.oddspapi.com
    Inscription gratuite : https://oddspapi.com
    """

    BASE_URL = "https://api.oddspapi.com/v1"

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = api_key or os.getenv("ODDSPAPI_KEY", "")
        self._connected = bool(self._api_key)
        if not self._connected:
            logger.info("OddsPapi : clé non configurée (ODDSPAPI_KEY)")

    @property
    def source_name(self) -> str:
        return "oddspapi"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        if not self._connected:
            raise EnrichmentError("OddsPapi non configuré. Définissez ODDSPAPI_KEY.")
        import uuid
        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile, equipe_exterieur=equipe_exterieur,
            competition=competition, source="oddspapi",
        )
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(
                    f"{self.BASE_URL}/odds/search",
                    params={
                        "apiKey": self._api_key,
                        "home": equipe_domicile,
                        "away": equipe_exterieur,
                    },
                )
                if resp.status_code == 200:
                    odds_data = resp.json()
                    data.stats_domicile["oddspapi_available"] = len(odds_data) if isinstance(odds_data, list) else 0
                    # Extraire les cotes historiques
                    if isinstance(odds_data, list):
                        for entry in odds_data[:10]:
                            key = f"oddspapi_{entry.get('bookmaker','')}_{entry.get('market','')}"
                            data.stats_domicile[key] = entry.get("odds", 0)
                        data.complete = len(odds_data) > 0
        except Exception as e:
            logger.warning("OddsPapi: %s", e)
        return data

    async def fetch_player_stats(self, player_name: str, team_name: str) -> PlayerContext | None:
        return None


# =============================================================================
# FBrefSource — xG via soccerdata (FBref scraping, nécessite accès réseau)
# =============================================================================


class FBrefSource(DataSource):
    """Source xG via soccerdata (scraping FBref).

    Nécessite : pip install soccerdata
    Bloqué si Cloudflare détecte le bot. Solution : VPN ou proxy.
    Alternative : Understat (ci-dessous) — moins protégé, mêmes données xG.
    """

    def __init__(self) -> None:
        self._connected = False
        try:
            import sys
            if "soccerdata" in sys.modules:
                self._connected = True
                return
            # Tenter l'import avec un timeout (thread) pour éviter de bloquer
            import threading
            result = {"done": False, "error": None}
            def _do_import():
                try:
                    import soccerdata  # noqa: F401
                    result["done"] = True
                except Exception as e:
                    result["error"] = str(e)
            t = threading.Thread(target=_do_import, daemon=True)
            t.start()
            t.join(timeout=5)  # 5s max pour l'import
            if result["done"]:
                self._connected = True
            elif t.is_alive():
                logger.warning("FBref: import soccerdata trop lent (>5s), désactivé")
            elif result["error"]:
                logger.warning("FBref: import soccerdata échoué (%s)", result["error"])
        except ImportError:
            pass
        except Exception as e:
            logger.warning("FBref: import soccerdata échoué (%s)", e)

    @property
    def source_name(self) -> str:
        return "fbref-xg"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        if not self._connected:
            raise EnrichmentError("soccerdata non disponible. pip install soccerdata")
        import uuid
        import asyncio

        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile, equipe_exterieur=equipe_exterieur,
            competition=competition, source="fbref-xg",
        )

        try:
            loop = asyncio.get_event_loop()
            result = await asyncio.wait_for(
                loop.run_in_executor(
                    None, self._fetch_fbref_sync, equipe_domicile, equipe_exterieur, competition
                ),
                timeout=20,
            )
            if result:
                data.forme_domicile = result.get("forme_domicile", TeamForm())
                data.forme_exterieur = result.get("forme_exterieur", TeamForm())
                data.complete = True
        except asyncio.TimeoutError:
            logger.warning("FBref timeout — probablement bloqué par Cloudflare")
            data.donnees_manquantes.append("FBref bloqué (Cloudflare)")
        except Exception as e:
            logger.warning("FBref: %s", e)

        return data

    def _fetch_fbref_sync(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str
    ) -> dict | None:
        try:
            import soccerdata as sd
            
            league_map = {
                "ligue 1": "FRA-Ligue 1", "premier league": "ENG-Premier League",
                "bundesliga": "GER-Bundesliga", "serie a": "ITA-Serie A",
                "la liga": "ESP-La Liga",
            }
            league_key = None
            for k, v in league_map.items():
                if k in competition.lower():
                    league_key = v
                    break
            if not league_key:
                return None

            fbref = sd.FBref(leagues=league_key, seasons=2025)
            stats = fbref.read_team_season_stats()
            if stats is None:
                return None

            result: dict = {}
            for side, team_name in [
                ("forme_domicile", equipe_domicile),
                ("forme_exterieur", equipe_exterieur),
            ]:
                matches = stats[stats["team"].str.contains(
                    team_name[:5], case=False, na=False
                )]
                if not matches.empty:
                    row = matches.iloc[0]
                    result[side] = TeamForm(
                        xG_moyen=round(float(row.get("xg_for", 0)) / 38, 2),
                        buts_marques_moyen=round(float(row.get("goals_for", 0)) / 38, 1),
                        buts_encaisses_moyen=round(float(row.get("goals_against", 0)) / 38, 1),
                    )
                else:
                    result[side] = TeamForm()
            return result
        except Exception as e:
            logger.warning("FBref sync: %s", e)
            return None

    async def fetch_player_stats(self, player_name: str, team_name: str) -> PlayerContext | None:
        return None


# =============================================================================
# UnderstatSource — xG en direct (JSON dans HTML, pas de blocage)
# =============================================================================


class UnderstatSource(DataSource):
    """Source xG via Understat (gratuit, pas de blocage).

    Parse le JSON embarqué dans le HTML d'Understat.
    """

    LEAGUE_SLUGS = {
        "ligue 1": "Ligue_1", "premier league": "EPL",
        "bundesliga": "Bundesliga", "serie a": "Serie_A",
        "la liga": "La_Liga",
    }

    def __init__(self) -> None:
        self._connected = True

    @property
    def source_name(self) -> str:
        return "understat-xg"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        import uuid, asyncio
        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile, equipe_exterieur=equipe_exterieur,
            competition=competition, source="understat-xg",
        )
        slug = None
        for k, v in self.LEAGUE_SLUGS.items():
            if k in competition.lower():
                slug = v; break
        if not slug:
            return data
        try:
            loop = asyncio.get_event_loop()
            result = await asyncio.wait_for(
                loop.run_in_executor(None, self._fetch_sync, slug, equipe_domicile, equipe_exterieur),
                timeout=20,
            )
            if result:
                data.forme_domicile = result.get("forme_domicile", TeamForm())
                data.forme_exterieur = result.get("forme_exterieur", TeamForm())
                data.complete = True
        except asyncio.TimeoutError:
            data.donnees_manquantes.append("Understat timeout")
        return data

    @staticmethod
    def _fetch_sync(slug, equipe_dom, equipe_ext):
        import json, re, requests as req
        try:
            resp = req.get(f"https://understat.com/league/{slug}/2024",
                           headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            if resp.status_code != 200:
                return None
            html = resp.text
            # Extraire teamsData
            m = re.search(r"var\s+teamsData\s*=\s*JSON\.parse\('([^']+)'\)", html)
            if not m:
                return None
            raw = m.group(1).encode().decode("unicode_escape")
            teams = json.loads(raw)
            team_ids = {}
            for tid, ti in teams.items():
                if equipe_dom.lower() in ti.get("title","").lower():
                    team_ids["dom"] = tid
                if equipe_ext.lower() in ti.get("title","").lower():
                    team_ids["ext"] = tid
            # Extraire datesData (matchs)
            m2 = re.search(r"var\s+datesData\s*=\s*JSON\.parse\('([^']+)'\)", html)
            result = {}
            if m2:
                raw2 = m2.group(1).encode().decode("unicode_escape")
                dates = json.loads(raw2)
                for side, tk in [("forme_domicile","dom"),("forme_exterieur","ext")]:
                    tid = team_ids.get(tk)
                    if not tid:
                        result[side] = TeamForm(); continue
                    mm = [d for d in dates if d.get("h",{}).get("id")==tid or d.get("a",{}).get("id")==tid]
                    records, txg = [], 0.0
                    for d in mm[-8:]:
                        is_h = d.get("h",{}).get("id")==tid
                        gf=int(d.get("goals",{}).get("h" if is_h else "a",0)or 0)
                        ga=int(d.get("goals",{}).get("a" if is_h else "h",0)or 0)
                        xg=float(d.get("xG",{}).get("h" if is_h else "a",0)or 0)
                        txg+=xg
                        r="V" if gf>ga else ("N" if gf==ga else "D")
                        records.append(MatchRecord(
                            date=d.get("datetime","")[:10],
                            adversaire=d.get("a" if is_h else "h",{}).get("title",""),
                            resultat=r,score=f"{gf}-{ga}",domicile=is_h,
                            buts_marques=gf,buts_encaisses=ga,xG=round(xg,2)))
                    if records:
                        result[side]=TeamForm(
                            derniers_matchs=records,
                            derniers_resultats=[r.resultat for r in records],
                            xG_moyen=round(txg/len(records),2),
                            buts_marques_moyen=round(sum(r.buts_marques for r in records)/len(records),1),
                            buts_encaisses_moyen=round(sum(r.buts_encaisses for r in records)/len(records),1),
                            nb_victoires=sum(1 for r in records if r.resultat=="V"),
                            nb_nuls=sum(1 for r in records if r.resultat=="N"),
                            nb_defaites=sum(1 for r in records if r.resultat=="D"))
                    else:
                        result[side]=TeamForm()
            return result
        except Exception as e:
            logger.warning("Understat: %s", e)
            return None

    async def fetch_player_stats(self, player_name, team_name):
        return None


# =============================================================================
# SofascoreSource — live scores, xG (API gratuite, pas de clé)
# =============================================================================


class SofascoreSource(DataSource):
    """Source via l'API Sofascore (gratuite, pas de clé).

    Données disponibles :
      - Derniers matchs (30 par équipe) avec scores
      - xG, possession, tirs, corners par match
      - H2H (confrontations directes)
      - Classements
      - Stats joueurs (titulaires, notes, xG individuels)
      - Événements live avec xG en direct

    API : https://api.sofascore.com/api/v1/
    Gratuit, pas de limite documentée.
    """

    BASE_URL = "https://api.sofascore.com/api/v1"
    HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}

    def __init__(self) -> None:
        self._connected = True

    @property
    def source_name(self) -> str:
        return "sofascore"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        import uuid, asyncio

        data = EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile, equipe_exterieur=equipe_exterieur,
            competition=competition, source="sofascore",
        )

        try:
            async with httpx.AsyncClient(timeout=15, headers=self.HEADERS) as client:
                # 1. Chercher les équipes dans les événements live
                dom_id, ext_id = await self._find_teams_live(
                    client, equipe_domicile, equipe_exterieur
                )

                # 2. Si pas trouvé en live, chercher par recherche
                if not dom_id:
                    dom_id = await self._search_team(client, equipe_domicile)
                if not ext_id:
                    ext_id = await self._search_team(client, equipe_exterieur)

                # 3. Récupérer les derniers matchs
                if dom_id:
                    await self._fetch_team_matches(client, dom_id, data, domicile=True)
                if ext_id:
                    await self._fetch_team_matches(client, ext_id, data, domicile=False)

                # 4. H2H via l'événement live si trouvé
                if dom_id and ext_id:
                    await self._fetch_h2h(client, equipe_domicile, equipe_exterieur, data)

                data.complete = len(data.forme_domicile.derniers_matchs) > 0

        except Exception as e:
            logger.warning("Sofascore: %s", e)

        return data

    async def _find_teams_live(
        self, client: httpx.AsyncClient, dom: str, ext: str
    ) -> tuple:
        """Cherche les IDs dans les événements live."""
        try:
            resp = await client.get(f"{self.BASE_URL}/sport/football/events/live")
            if resp.status_code != 200:
                return None, None
            for ev in resp.json().get("events", []):
                h_name = ev.get("homeTeam", {}).get("name", "")
                a_name = ev.get("awayTeam", {}).get("name", "")
                if dom.lower() in h_name.lower() and ext.lower() in a_name.lower():
                    return ev["homeTeam"]["id"], ev["awayTeam"]["id"]
        except Exception:
            pass
        return None, None

    async def _search_team(self, client: httpx.AsyncClient, name: str) -> int | None:
        """Recherche une équipe par nom."""
        try:
            resp = await client.get(
                f"{self.BASE_URL}/search/team",
                params={"q": name, "page": 0},
            )
            if resp.status_code == 200:
                results = resp.json().get("results", [])
                for r in results:
                    if name.lower() in r.get("name", "").lower():
                        return r["id"]
        except Exception:
            pass
        return None

    async def _fetch_team_matches(
        self, client: httpx.AsyncClient, team_id: int,
        data: EnrichedMatchData, domicile: bool,
    ) -> None:
        """Récupère les 8 derniers matchs avec scores et xG."""
        try:
            resp = await client.get(
                f"{self.BASE_URL}/team/{team_id}/events/last/0"
            )
            if resp.status_code != 200:
                return

            events = resp.json().get("events", [])
            records: list[MatchRecord] = []

            for ev in events[-8:]:
                home_name = ev.get("homeTeam", {}).get("name", "")
                away_name = ev.get("awayTeam", {}).get("name", "")
                home_id = ev.get("homeTeam", {}).get("id")
                is_home = home_id == team_id

                hs = ev.get("homeScore", {}).get("current", 0) or 0
                aws = ev.get("awayScore", {}).get("current", 0) or 0
                # Extraire xG si disponible (Sofascore fournit les stats dans l'événement)
                home_xg = ev.get("homeScore", {}).get("xG") or ev.get("xG", {}).get("home", 0) or 0
                away_xg = ev.get("awayScore", {}).get("xG") or ev.get("xG", {}).get("away", 0) or 0
                gf = hs if is_home else aws
                ga = aws if is_home else hs
                xg_for = home_xg if is_home else away_xg
                xg_against = away_xg if is_home else home_xg

                if gf > ga:
                    resultat = "V"
                elif gf == ga:
                    resultat = "N"
                else:
                    resultat = "D"

                # Récupérer le xG du match si disponible
                xg_val = 0.0
                try:
                    stat_resp = await client.get(
                        f"{self.BASE_URL}/event/{ev['id']}/statistics"
                    )
                    if stat_resp.status_code == 200:
                        for group in stat_resp.json().get("statistics", []):
                            for g in group.get("groups", []):
                                if g["groupName"] == "Match overview":
                                    for item in g.get("statisticsItems", []):
                                        if item["name"] == "Expected goals":
                                            vals = item.get("home", "0").split("-") if isinstance(item.get("home"), str) else ["0", "0"]
                                            xg_val = float(vals[0] if is_home else (vals[1] if len(vals) > 1 else vals[0]))
                except Exception:
                    pass

                records.append(MatchRecord(
                    date=datetime.fromtimestamp(
                        ev.get("startTimestamp", 0)
                    ).strftime("%Y-%m-%d"),
                    adversaire=away_name if is_home else home_name,
                    resultat=resultat,
                    score=f"{gf}-{ga}",
                    domicile=is_home,
                    buts_marques=int(gf),
                    buts_encaisses=int(ga),
                    xG=round(xg_val, 2),
                    competition=ev.get("tournament", {}).get("name", ""),
                ))

            form = TeamForm(
                derniers_matchs=records,
                derniers_resultats=[m.resultat for m in records],
                nb_victoires=sum(1 for m in records if m.resultat == "V"),
                nb_nuls=sum(1 for m in records if m.resultat == "N"),
                nb_defaites=sum(1 for m in records if m.resultat == "D"),
            )
            if records:
                form.xG_moyen = round(
                    sum(m.xG for m in records) / len(records), 2
                ) if any(m.xG > 0 for m in records) else 0.0
                form.buts_marques_moyen = round(
                    sum(m.buts_marques for m in records) / len(records), 1
                )
                form.buts_encaisses_moyen = round(
                    sum(m.buts_encaisses for m in records) / len(records), 1
                )

            if domicile:
                data.forme_domicile = form
            else:
                data.forme_exterieur = form

            logger.info(
                "Sofascore: %d matchs pour team %d (xG=%.2f)",
                len(records), team_id, form.xG_moyen,
            )

        except Exception as e:
            logger.warning("Sofascore: team matches %d: %s", team_id, e)

    async def _fetch_h2h(
        self, client: httpx.AsyncClient,
        equipe_dom: str, equipe_ext: str, data: EnrichedMatchData,
    ) -> None:
        """Récupère l'historique H2H via la recherche d'événements."""
        try:
            # Chercher via le search manager
            resp = await client.get(
                f"{self.BASE_URL}/search/event",
                params={"q": f"{equipe_dom} {equipe_ext}", "page": 0},
            )
            if resp.status_code != 200:
                return
            results = resp.json().get("results", [])
            for ev in results[:8]:
                h_name = ev.get("homeTeam", {}).get("name", "")
                a_name = ev.get("awayTeam", {}).get("name", "")
                hs = ev.get("homeScore", {}).get("current", 0) or 0
                aws = ev.get("awayScore", {}).get("current", 0) or 0
                data.h2h.append(H2HRecord(
                    date=datetime.fromtimestamp(
                        ev.get("startTimestamp", 0)
                    ).strftime("%Y-%m-%d"),
                    competition=ev.get("tournament", {}).get("name", ""),
                    score=f"{hs}-{aws}",
                    domicile=h_name,
                    buts_domicile=int(hs),
                    buts_exterieur=int(aws),
                ))
            logger.info("Sofascore: %d H2H trouvés", len(data.h2h))
        except Exception as e:
            logger.warning("Sofascore H2H: %s", e)

    async def fetch_player_stats(self, player_name, team_name):
        """Récupère les stats d'un joueur via les lineups Sofascore."""
        try:
            async with httpx.AsyncClient(timeout=15, headers=self.HEADERS) as client:
                resp = await client.get(f"{self.BASE_URL}/sport/football/events/live")
                if resp.status_code != 200:
                    return None
                for ev in resp.json().get("events", []):
                    home = ev.get("homeTeam", {}).get("name", "")
                    away = ev.get("awayTeam", {}).get("name", "")
                    if team_name.lower() not in home.lower() and team_name.lower() not in away.lower():
                        continue
                    lr = await client.get(f"{self.BASE_URL}/event/{ev['id']}/lineups")
                    if lr.status_code != 200:
                        continue
                    for side in ["home", "away"]:
                        for p in lr.json().get(side, {}).get("players", []):
                            pl = p.get("player", {})
                            if player_name.lower() in pl.get("name", "").lower():
                                st = p.get("statistics", {})
                                return PlayerContext(
                                    nom=pl.get("name", player_name),
                                    poste=pl.get("position", ""),
                                    titulaire_confirme=True,
                                )
        except Exception:
            pass
        return None


# =============================================================================
# FlashscoreSource — fixtures, résultats
# =============================================================================


class FlashscoreSource(DataSource):
    """Source via Flashscore (gratuit)."""

    def __init__(self) -> None:
        self._connected = True

    @property
    def source_name(self) -> str:
        return "flashscore"

    async def fetch_match_data(
        self, equipe_domicile: str, equipe_exterieur: str, competition: str = ""
    ) -> EnrichedMatchData:
        import uuid
        return EnrichedMatchData(
            match_id=str(uuid.uuid4())[:8],
            equipe_domicile=equipe_domicile, equipe_exterieur=equipe_exterieur,
            competition=competition, source="flashscore",
            donnees_manquantes=["Flashscore — parsing à implémenter"],
        )

    async def fetch_player_stats(self, player_name, team_name):
        return None


class EnrichmentAgent:
    """Agent collecteur — coordonne la récupération multi-sources.

    Deux aspects :
      1. Enrichissement match (historique 8 matchs, H2H, effectif, arbitre)
      2. Enrichissement joueur (stats individuelles, statut titulaire)
    """

    def __init__(self, sources: list[DataSource] | None = None) -> None:
        if sources is None or len(sources) == 0:
            raise EnrichmentError(
                "Aucune source d'enrichissement configurée. "
                "Définissez SPORTMONKS_API_TOKEN ou ENRICHMENT_API_KEY."
            )
        self._sources: list[DataSource] = sources

    @property
    def sources(self) -> list[str]:
        return [s.source_name for s in self._sources]

    async def enrich_match(
        self,
        equipe_domicile: str,
        equipe_exterieur: str,
        competition: str = "",
        match_id: str | None = None,
    ) -> EnrichedMatchData:
        """Enrichit un match (Aspect 1) — fusionne toutes les sources.

        Si aucune source ne produit de données, lève une exception
        plutôt que de fournir des données mockées.
        """
        merged: EnrichedMatchData | None = None
        errors: list[str] = []
        for source in self._sources:
            try:
                data = await source.fetch_match_data(equipe_domicile, equipe_exterieur, competition)
                if merged is None:
                    merged = data
                else:
                    # Fusionner : garder les champs non-vides de la nouvelle source
                    if data.enjeu and not merged.enjeu:
                        merged.enjeu = data.enjeu
                    if data.classement_domicile and not merged.classement_domicile:
                        merged.classement_domicile = data.classement_domicile
                    if data.classement_exterieur and not merged.classement_exterieur:
                        merged.classement_exterieur = data.classement_exterieur
                    if data.forme_domicile.derniers_matchs and not merged.forme_domicile.derniers_matchs:
                        merged.forme_domicile = data.forme_domicile
                    if data.forme_exterieur.derniers_matchs and not merged.forme_exterieur.derniers_matchs:
                        merged.forme_exterieur = data.forme_exterieur
                    if data.h2h and not merged.h2h:
                        merged.h2h = data.h2h
                    if data.arbitre.nom and not merged.arbitre.nom:
                        merged.arbitre = data.arbitre
                    if data.effectif_domicile.blessures and not merged.effectif_domicile.blessures:
                        merged.effectif_domicile = data.effectif_domicile
                    if data.effectif_exterieur.blessures and not merged.effectif_exterieur.blessures:
                        merged.effectif_exterieur = data.effectif_exterieur
                    merged.source = f"{merged.source}+{data.source}"
                logger.debug("Source %s OK pour %s", source.source_name, equipe_domicile)
            except Exception as e:
                errors.append(f"{source.source_name}: {e}")
                logger.warning("Source %s erreur : %s", source.source_name, e)

        if merged is None:
            raise EnrichmentError(
                f"Aucune source n'a pu enrichir {equipe_domicile} vs {equipe_exterieur}. "
                f"Erreurs : {'; '.join(errors) if errors else 'toutes les sources ont échoué'}"
            )

        if match_id:
            merged.match_id = match_id
        merged.source = merged.source or "aucune"
        merged.donnees_manquantes = errors
        logger.info("Match enrichi [%s] via %s", merged.match_id[:8], merged.source)
        return merged

    async def enrich_player(self, player_name: str, team_name: str) -> PlayerContext | None:
        """Enrichit un joueur (Aspect 2)."""
        for source in self._sources:
            try:
                stats = await source.fetch_player_stats(player_name, team_name)
                if stats:
                    return stats
            except Exception as e:
                logger.warning("Source %s erreur joueur : %s", source.source_name, e)
        return None

    async def enrich_match_full(
        self,
        equipe_domicile: str,
        equipe_exterieur: str,
        competition: str = "",
        joueurs_a_verifier: list[str] | None = None,
    ) -> EnrichedMatchData:
        """Enrichissement complet : Aspect 1 + Aspect 2."""
        data = await self.enrich_match(equipe_domicile, equipe_exterieur, competition)
        if joueurs_a_verifier:
            for joueur in joueurs_a_verifier:
                ctx = await self.enrich_player(joueur, equipe_domicile)
                if ctx:
                    data.joueurs_domicile.append(ctx)
                else:
                    ctx = await self.enrich_player(joueur, equipe_exterieur)
                    if ctx:
                        data.joueurs_exterieur.append(ctx)
        return data

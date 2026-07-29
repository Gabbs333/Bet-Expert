"""Contexte d'analyse — donnees transmises aux agents analystes.

Ce module definit le format standard des donnees de match
transmises aux analystes (principal et multi-marches).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AnalystInput:
    """Donnees d'entree standardisees pour les agents analystes.
    
    Combine les donnees d'enrichissement (APIs, Kalshi, web) 
    avec les stats uploadees par l'utilisateur (captures de stats).
    """
    
    equipe_domicile: str = ""
    equipe_exterieur: str = ""
    competition: str = ""
    date: str = ""
    match_id: str = ""
    
    # Qualite des donnees
    qualite_donnees: str = "pauvre"  # "bonne", "partielle", "pauvre"
    note_connaissances: str = ""
    
    # Forme recente
    forme_recente: dict[str, Any] = field(default_factory=dict)
    
    # Effectif
    effectif: dict[str, Any] = field(default_factory=dict)
    
    # Confrontations directes
    confrontations_directes: dict[str, Any] = field(default_factory=dict)
    
    # Enjeu et classement
    enjeu: str = ""
    classement: dict[str, int] = field(default_factory=dict)
    
    # Stats diverses
    stats_domicile_exterieur: dict[str, float] = field(default_factory=dict)
    
    # Arbitre
    arbitre: dict[str, Any] = field(default_factory=dict)
    
    # Marches predictifs (Kalshi)
    kalshi: dict[str, Any] | None = None
    
    # Comparaison cotes
    odds_comparison: dict[str, Any] = field(default_factory=dict)
    marges_marche: dict[str, float] = field(default_factory=dict)
    
    # Recherche web
    recherche_web: dict[str, Any] | None = None
    
    # Stats uploadees par l'utilisateur (captures de stats)
    stats_uploadees: dict[str, Any] | None = None
    
    def to_dict(self) -> dict[str, Any]:
        """Convertit en dictionnaire pour les agents LLM."""
        result = {
            "match_id": self.match_id,
            "equipe_domicile": self.equipe_domicile,
            "equipe_exterieur": self.equipe_exterieur,
            "competition": self.competition,
            "date": self.date,
            "qualite_donnees": self.qualite_donnees,
            "note_connaissances": self.note_connaissances,
            "forme_recente": self.forme_recente,
            "effectif": self.effectif,
            "confrontations_directes": self.confrontations_directes,
            "enjeu": self.enjeu,
            "classement": self.classement,
            "stats_domicile_exterieur": self.stats_domicile_exterieur,
            "arbitre": self.arbitre,
            "kalshi": self.kalshi,
            "odds_comparison": self.odds_comparison,
            "marges_marche": self.marges_marche,
            "recherche_web": self.recherche_web,
        }
        # Ajouter les stats uploadees si presentes
        if self.stats_uploadees:
            result["stats_uploadees"] = self.stats_uploadees
        
        return result

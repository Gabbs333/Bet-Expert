"""Modèles de données du SAF (Sportsbet Analytics Framework).

Tous les scores et indices propriétaires du framework.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Any


# =============================================================================
# Énumérations
# =============================================================================


class CompetitionType(str, Enum):
    CHAMPIONSHIP = "championnat"
    CUP = "coupe_nationale"
    EURO_QUALIF_1ST_LEG = "euro_aller"
    EURO_QUALIF_2ND_LEG = "euro_retour"
    FINAL = "finale"
    FRIENDLY = "amical"
    OTHER = "autre"


class ConfidenceLevel(str, Enum):
    HIGH = "eleve"
    MEDIUM = "moyen"
    LOW = "faible"
    UNKNOWN = "inconnu"


class SAFDecision(str, Enum):
    STRONG_SELECT = "selection_forte"      # SAF ≥ 80, SCI ≥ 85%
    SELECT = "selection"                    # SAF ≥ 65, SCI ≥ 70%
    WATCH = "surveillance"                  # SAF ≥ 50, SCI ≥ 50%
    SKIP = "exclusion"                      # SAF < 50 ou Red Flag majeur


# =============================================================================
# Red Flag System
# =============================================================================


@dataclass
class RedFlag:
    """Un signal d'alerte qui réduit la confiance dans le match."""
    category: str  # "rotation", "motivation", "meteo", "composition", "calendrier"
    severity: int  # 1 (mineur) à 10 (critique)
    description: str
    impact_score: int = 0  # Points SAF perdus


@dataclass
class RedFlagReport:
    """Rapport complet des Red Flags pour un match."""
    flags: list[RedFlag] = field(default_factory=list)
    total_severity: int = 0
    critical_flags: int = 0  # Nombre de flags de sévérité ≥ 8
    automatic_exclusion: bool = False  # Exclusion immédiate si true


# =============================================================================
# Context Score® (Chapitre 7 du SAF)
# =============================================================================


@dataclass
class ContextScore:
    """Évalue la qualité du contexte compétitif du match (0-100)."""
    # Sous-critères (pondération /20 dans le SAF Score)
    competition_type_score: float = 0.0     # /5 (nature de la compétition)
    stakes_score: float = 0.0               # /4 (enjeu sportif)
    motivation_score: float = 0.0           # /4 (motivation réelle)
    calendar_score: float = 0.0             # /3 (fatigue/calendrier)
    rotation_score: float = 0.0             # /2 (rotation probable)
    special_conditions_score: float = 0.0   # /2 (conditions particulières)
    
    total: float = 0.0  # /20 (pondération dans SAF Score)
    raw_total: float = 0.0  # /100 (score brut sur 100)
    
    # Métadonnées
    competition_type: CompetitionType = CompetitionType.OTHER
    competition_name: str = ""
    home_advantage_raw: float = 0.0  # /10 (avantage domicile brut)
    weather_impact: str = ""  # Description de l'impact météo


# =============================================================================
# SAF Score® (Chapitres 10-15 du SAF)
# =============================================================================


@dataclass
class SAFScore:
    """Le SAF Score® — indice synthétique 0-100 de qualité d'opportunité."""
    
    # Les 8 piliers
    context_score: float = 0.0        # /20
    form_score: float = 0.0           # /15
    advanced_stats_score: float = 0.0 # /15 (xG, xGA, PPDA...)
    squad_score: float = 0.0          # /10 (effectif, absences)
    home_away_score: float = 0.0      # /10
    h2h_score: float = 0.0            # /5
    value_market_score: float = 0.0   # /15
    risk_factor_score: float = 0.0    # /10
    
    total: float = 0.0  # /100
    
    # Bonus / Malus
    bonus_interaction: float = 0.0   # Bonus de convergence d'indices
    malus_red_flags: float = 0.0     # Pénalité Red Flags
    malus_data_quality: float = 0.0  # Pénalité données insuffisantes
    
    adjusted_total: float = 0.0  # Total ajusté (avec bonus/malus)
    
    # Méta
    decision: SAFDecision = SAFDecision.SKIP
    justification: str = ""
    missing_data: list[str] = field(default_factory=list)


# =============================================================================
# SCI — SAF Confidence Index (Chapitre 16)
# =============================================================================


@dataclass
class SAFConfidenceIndex:
    """Mesure la confiance dans notre analyse (0-100%)."""
    data_quality_pct: float = 0.0       # Qualité des données disponibles
    lineup_stability_pct: float = 0.0   # Stabilité des compositions
    indicator_coherence_pct: float = 0.0 # Cohérence des indicateurs
    red_flag_penalty_pct: float = 0.0   # Pénalité Red Flags
    
    total: float = 0.0  # 0-100%
    level: ConfidenceLevel = ConfidenceLevel.UNKNOWN


# =============================================================================
# CSI — Clarity Selection Index
# =============================================================================


@dataclass
class ClaritySelectionIndex:
    """Mesure la clarté d'un match pour l'analyse (0-85)."""
    level_gap: float = 0.0          # /15 (écart de niveau entre équipes)
    model_consensus: float = 0.0    # /10 (consensus des modèles prédictifs)
    credible_scenarios: float = 0.0 # /10 (nombre de scénarios crédibles)
    coc_score: float = 0.0          # /10 (Coût d'Opportunité du Capital)
    statistical_dominance: float = 0.0 # /10 (dominance statistique)
    market_reliability: float = 0.0 # /10 (fiabilité du marché choisi)
    residual_red_flags: float = 0.0 # /10 (Red Flag résiduel, inversé)
    asymmetric_motivation: float = 0.0 # /5 (motivation asymétrique)
    historical_variance: float = 0.0   # /5 (variance historique)
    real_value: float = 0.0         # /5 (value réelle)
    tactical_coherence: float = 0.0 # /5 (cohérence tactique)
    
    total: float = 0.0  # /85
    normalized: float = 0.0  # /100 (normalisé)
    
    qualification: str = ""  # "excellent", "bon", "acceptable", "insuffisant"


# =============================================================================
# VSI — Variance Screening Index
# =============================================================================


@dataclass
class VarianceScreeningIndex:
    """Dépiste les matchs à forte variance (0-100, bas = meilleur)."""
    score_variance: float = 0.0       # Variance des scores historiques
    market_volatility: float = 0.0    # Volatilité des cotes
    lineup_uncertainty: float = 0.0   # Incertitude sur les compos
    scenario_dispersion: float = 0.0  # Dispersion des scénarios possibles
    external_factors: float = 0.0     # Facteurs externes (météo, arbitre)
    
    total: float = 0.0  # 0-100 (bas = faible variance = bon)
    
    is_low_variance: bool = False  # VSI < 30 → match stable
    is_high_variance: bool = False  # VSI > 70 → exclure


# =============================================================================
# Data Quality Score (Chapitre 23)
# =============================================================================


@dataclass
class DataQualityScore:
    """Évalue la qualité des informations disponibles (0-100)."""
    stats_availability: float = 0.0      # /30 (dispo xG, forme, H2H)
    lineup_certainty: float = 0.0        # /25 (certitude sur les compos)
    odds_freshness: float = 0.0          # /15 (fraîcheur des cotes)
    news_recency: float = 0.0            # /15 (récence des actualités)
    source_diversity: float = 0.0        # /15 (diversité des sources)
    
    total: float = 0.0  # /100
    level: str = ""  # "excellent", "bon", "acceptable", "insuffisant"


# =============================================================================
# Match candidat SAF
# =============================================================================


@dataclass
class SAFMatchCandidate:
    """Un match candidat avec tous ses scores SAF."""
    match_id: str = ""
    home_team: str = ""
    away_team: str = ""
    competition: str = ""
    match_date: str = ""  # ISO date
    kickoff_time: str = ""  # HH:MM
    
    # Scores SAF
    context_score: ContextScore | None = None
    saf_score: SAFScore | None = None
    sci: SAFConfidenceIndex | None = None
    csi: ClaritySelectionIndex | None = None
    vsi: VarianceScreeningIndex | None = None
    data_quality: DataQualityScore | None = None
    
    # Filtres
    red_flags: RedFlagReport = field(default_factory=RedFlagReport)
    passed_pre_filter: bool = False
    passed_qualification: bool = False
    
    # Métadonnées
    odds_available: list[dict] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    discovery_timestamp: str = ""


# =============================================================================
# Requête de découverte de matchs
# =============================================================================


@dataclass
class MatchDiscoveryRequest:
    """Requête utilisateur pour découvrir des matchs."""
    date_from: str  # ISO date (YYYY-MM-DD)
    date_to: str    # ISO date
    competitions: list[str] = field(default_factory=list)  # Ligues spécifiques ou vide = toutes
    min_csi: float = 50.0  # Seuil CSI minimum
    max_vsi: float = 50.0  # Seuil VSI maximum
    max_matches: int = 20  # Nombre max de matchs à retourner
    
    # Préférences de l'utilisateur
    preferred_markets: list[str] = field(default_factory=list)
    risk_profile: str = "equilibre"  # "prudent", "equilibre", "audacieux"


@dataclass 
class MatchDiscoveryResult:
    """Résultat de la découverte de matchs."""
    request: MatchDiscoveryRequest
    total_discovered: int = 0
    after_pre_filter: int = 0
    after_qualification: int = 0
    candidates: list[SAFMatchCandidate] = field(default_factory=list)
    execution_time_seconds: float = 0.0
    errors: list[str] = field(default_factory=list)

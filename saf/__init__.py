"""SAF (Sportsbet Analytics Framework) — Package principal.

Framework propriétaire d'analyse, de sélection et de gestion des paris sportifs.
"""

from saf.models import (
    SAFScore, ContextScore, ClaritySelectionIndex, VarianceScreeningIndex,
    SAFConfidenceIndex, DataQualityScore, RedFlag, RedFlagReport,
    SAFMatchCandidate, MatchDiscoveryRequest, MatchDiscoveryResult,
    SAFDecision, CompetitionType, ConfidenceLevel,
)
from saf.knowledge_graph import KnowledgeGraph, GraphNode, GraphEdge, INTERACTION_RULES
from saf.score_calculator import SAFScoreCalculator, ScoreBreakdown
from saf.pipeline import SAFPipeline, SAFPipelineResult

__all__ = [
    # Modèles
    "SAFScore", "ContextScore", "ClaritySelectionIndex", "VarianceScreeningIndex",
    "SAFConfidenceIndex", "DataQualityScore", "RedFlag", "RedFlagReport",
    "SAFMatchCandidate", "MatchDiscoveryRequest", "MatchDiscoveryResult",
    "SAFDecision", "CompetitionType", "ConfidenceLevel",
    # Knowledge Graph
    "KnowledgeGraph", "GraphNode", "GraphEdge", "INTERACTION_RULES",
    # Calculateur
    "SAFScoreCalculator", "ScoreBreakdown",
    # Pipeline
    "SAFPipeline", "SAFPipelineResult",
]

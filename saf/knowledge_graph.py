"""Knowledge Graph SAF® — Modélisation des interactions entre variables.

Chapitres 29-30 du SAF : le football est un système complexe où chaque
variable influence les autres. Le Knowledge Graph modélise ces dépendances.

4 couches :
1. Fondamentales (contexte, effectif, calendrier)
2. Intermédiaires (xG attendu, probabilité de victoire, buts attendus)
3. Marché (cotes, value, opportunités)
4. Décision (SAF Score, CSI, recommandation finale)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable


# =============================================================================
# Nœuds et relations du Knowledge Graph
# =============================================================================


class NodeType(str, Enum):
    FUNDAMENTAL = "fondamentale"     # Couche 1
    INTERMEDIATE = "intermediaire"   # Couche 2
    MARKET = "marche"                # Couche 3
    DECISION = "decision"            # Couche 4


class RelationType(str, Enum):
    INCREASES = "augmente"           # A → B : A augmente B
    DECREASES = "diminue"            # A → B : A diminue B
    AMPLIFIES = "amplifie"          # A → B : A amplifie l'effet de B
    NEUTRALIZES = "neutralise"      # A → B : A neutralise l'effet de B
    CORRELATES = "correle"          # A ↔ B : corrélation bidirectionnelle


@dataclass
class GraphNode:
    """Un nœud dans le Knowledge Graph."""
    id: str
    name: str
    node_type: NodeType
    value: float = 0.0          # Valeur actuelle (normalisée 0-1)
    confidence: float = 1.0     # Confiance dans cette valeur (0-1)
    description: str = ""


@dataclass
class GraphEdge:
    """Une arête dirigée entre deux nœuds."""
    source_id: str
    target_id: str
    relation: RelationType
    weight: float = 1.0         # Force de l'influence (0-1)
    condition: str | None = None  # Condition d'activation (ex: "si rotation > 50%")
    description: str = ""


# =============================================================================
# Règles d'interaction entre critères SAF (Chapitre 17)
# =============================================================================

@dataclass
class InteractionRule:
    """Règle d'interaction entre critères du SAF Score."""
    name: str
    condition: str               # Description de la condition
    affected_criteria: list[str] # Critères affectés
    multiplier: float            # Multiplicateur appliqué (ex: 0.7 = -30%)
    description: str


# Règles d'interaction prédéfinies (Chapitre 17 du SAF)
INTERACTION_RULES: list[InteractionRule] = [
    InteractionRule(
        name="blessures_vs_forme",
        condition="3+ titulaires absents",
        affected_criteria=["form_score", "advanced_stats_score"],
        multiplier=0.6,
        description="Une excellente forme récente perd de sa valeur si l'effectif est décimé",
    ),
    InteractionRule(
        name="blessures_vs_offensive",
        condition="Meilleur buteur absent",
        affected_criteria=["advanced_stats_score"],
        multiplier=0.7,
        description="Les stats offensives historiques sont moins prédictives sans le meilleur buteur",
    ),
    InteractionRule(
        name="value_vs_redflags",
        condition="Red Flags >= 5",
        affected_criteria=["value_market_score"],
        multiplier=0.5,
        description="Une forte Value devient moins intéressante si le match a trop de Red Flags",
    ),
    InteractionRule(
        name="rotation_vs_forme",
        condition="Rotation probable > 70%",
        affected_criteria=["form_score", "home_away_score"],
        multiplier=0.5,
        description="La forme récente et l'avantage domicile sont moins fiables si l'équipe fait tourner",
    ),
    InteractionRule(
        name="finale_vs_stats",
        condition="competition_type == 'finale'",
        affected_criteria=["form_score", "h2h_score"],
        multiplier=0.7,
        description="En finale, l'historique et la forme comptent moins que la pression du moment",
    ),
    InteractionRule(
        name="meteo_vs_offensive",
        condition="Conditions météo défavorables (pluie, vent fort)",
        affected_criteria=["advanced_stats_score"],
        multiplier=0.8,
        description="Les stats offensives (xG, tirs) sont moins prédictives par mauvais temps",
    ),
    InteractionRule(
        name="derby_vs_classement",
        condition="Derby ou rivalité historique",
        affected_criteria=["form_score", "advanced_stats_score"],
        multiplier=0.6,
        description="Un derby annule en partie la logique du classement et des stats",
    ),
    InteractionRule(
        name="sans_enjeu_vs_motivation",
        condition="Match sans enjeu pour les deux équipes",
        affected_criteria=["form_score", "advanced_stats_score"],
        multiplier=0.5,
        description="Sans enjeu, les équipes jouent libérées — les stats habituelles sont moins fiables",
    ),
]


# =============================================================================
# Knowledge Graph Engine
# =============================================================================


class KnowledgeGraph:
    """Moteur du Knowledge Graph SAF.
    
    Modélise les dépendances entre variables et propage les effets
    des changements (ex: une blessure → impact sur xG attendu → impact sur les cotes).
    
    Usage:
        kg = KnowledgeGraph()
        kg.add_node(GraphNode("home_xg", "xG Domicile", NodeType.INTERMEDIATE, 1.8))
        kg.add_edge(GraphEdge("home_xg", "over25_proba", RelationType.INCREASES, 0.7))
        kg.propagate("home_injury_striker", -0.4)  # Le buteur est absent → baisse de 40%
        score = kg.evaluate_node("over25_proba")  # Score final après propagation
    """
    
    def __init__(self):
        self.nodes: dict[str, GraphNode] = {}
        self.edges: list[GraphEdge] = []
        self._propagation_log: list[str] = []
    
    def add_node(self, node: GraphNode) -> None:
        self.nodes[node.id] = node
    
    def add_edge(self, edge: GraphEdge) -> None:
        self.edges.append(edge)
    
    def get_node(self, node_id: str) -> GraphNode | None:
        return self.nodes.get(node_id)
    
    def set_node_value(self, node_id: str, value: float, confidence: float = 1.0) -> None:
        if node_id in self.nodes:
            self.nodes[node_id].value = max(0.0, min(1.0, value))
            self.nodes[node_id].confidence = confidence
    
    def propagate(self, source_id: str, delta: float) -> list[str]:
        """Propage un changement depuis un nœud source vers tous les nœuds connectés.
        
        Args:
            source_id: ID du nœud qui change
            delta: Variation (-1.0 à +1.0)
            
        Returns:
            Log des propagations effectuées
        """
        self._propagation_log = []
        visited = {source_id}
        queue = [(source_id, delta)]
        
        while queue:
            current_id, current_delta = queue.pop(0)
            
            for edge in self.edges:
                if edge.source_id != current_id:
                    continue
                
                target_id = edge.target_id
                if target_id in visited:
                    continue
                
                target = self.nodes.get(target_id)
                if not target:
                    continue
                
                # Calculer l'impact
                impact = current_delta * edge.weight
                
                if edge.relation == RelationType.INCREASES:
                    new_value = target.value + impact * 0.3  # Atténuation
                elif edge.relation == RelationType.DECREASES:
                    new_value = target.value - abs(impact) * 0.3
                elif edge.relation == RelationType.AMPLIFIES:
                    new_value = target.value * (1.0 + abs(impact))
                elif edge.relation == RelationType.NEUTRALIZES:
                    new_value = target.value * (1.0 - abs(impact))
                else:  # CORRELATES
                    new_value = target.value + impact * 0.15
                
                target.value = max(0.0, min(1.0, new_value))
                visited.add(target_id)
                queue.append((target_id, impact))
                
                self._propagation_log.append(
                    f"{edge.source_id} --[{edge.relation.value}]--> {edge.target_id}: "
                    f"{impact:+.3f} → valeur={target.value:.3f}"
                )
        
        return self._propagation_log
    
    def evaluate_node(self, node_id: str) -> float:
        """Évalue la valeur finale d'un nœud (0-1)."""
        node = self.nodes.get(node_id)
        return node.value if node else 0.0
    
    def build_match_graph(self, match_context: dict) -> None:
        """Construit le graphe pour un match spécifique.
        
        Crée les nœuds et arêtes standard pour l'analyse d'un match.
        """
        # Couche 1 : Fondamentales
        self.add_node(GraphNode("context", "Contexte du match", NodeType.FUNDAMENTAL,
                               match_context.get("context_score", 50) / 100))
        self.add_node(GraphNode("home_form", "Forme domicile", NodeType.FUNDAMENTAL,
                               match_context.get("form_score", 50) / 100))
        self.add_node(GraphNode("away_form", "Forme extérieur", NodeType.FUNDAMENTAL,
                               match_context.get("form_score", 50) / 100))
        self.add_node(GraphNode("injuries_home", "Blessures domicile", NodeType.FUNDAMENTAL,
                               match_context.get("injury_impact", 0.1)))
        self.add_node(GraphNode("injuries_away", "Blessures extérieur", NodeType.FUNDAMENTAL,
                               match_context.get("injury_impact", 0.1)))
        self.add_node(GraphNode("motivation", "Motivation", NodeType.FUNDAMENTAL,
                               match_context.get("motivation_score", 50) / 100))
        
        # Couche 2 : Intermédiaires
        self.add_node(GraphNode("home_xg", "xG Domicile attendu", NodeType.INTERMEDIATE, 0.5))
        self.add_node(GraphNode("away_xg", "xG Extérieur attendu", NodeType.INTERMEDIATE, 0.4))
        self.add_node(GraphNode("home_win_prob", "Probabilité victoire domicile", NodeType.INTERMEDIATE, 0.45))
        self.add_node(GraphNode("total_goals", "Total buts attendus", NodeType.INTERMEDIATE, 0.5))
        self.add_node(GraphNode("btts_prob", "Probabilité BTTS", NodeType.INTERMEDIATE, 0.5))
        
        # Couche 3 : Marché
        self.add_node(GraphNode("over25_value", "Value Over 2.5", NodeType.MARKET, 0.5))
        self.add_node(GraphNode("home_win_value", "Value victoire domicile", NodeType.MARKET, 0.5))
        self.add_node(GraphNode("btts_value", "Value BTTS", NodeType.MARKET, 0.5))
        
        # Couche 4 : Décision
        self.add_node(GraphNode("saf_score", "SAF Score", NodeType.DECISION, 0.5))
        self.add_node(GraphNode("csi", "CSI", NodeType.DECISION, 0.5))
        self.add_node(GraphNode("recommendation", "Recommandation", NodeType.DECISION, 0.5))
        
        # === Arêtes (influences) ===
        
        # Fondamentales → Intermédiaires
        self.add_edge(GraphEdge("home_form", "home_xg", RelationType.INCREASES, 0.6))
        self.add_edge(GraphEdge("away_form", "away_xg", RelationType.INCREASES, 0.4))
        self.add_edge(GraphEdge("injuries_home", "home_xg", RelationType.DECREASES, 0.7))
        self.add_edge(GraphEdge("injuries_away", "away_xg", RelationType.DECREASES, 0.7))
        self.add_edge(GraphEdge("context", "home_win_prob", RelationType.INCREASES, 0.3))
        self.add_edge(GraphEdge("motivation", "home_win_prob", RelationType.AMPLIFIES, 0.4))
        
        # Intermédiaires → Intermédiaires
        self.add_edge(GraphEdge("home_xg", "total_goals", RelationType.INCREASES, 0.5))
        self.add_edge(GraphEdge("away_xg", "total_goals", RelationType.INCREASES, 0.3))
        self.add_edge(GraphEdge("home_xg", "btts_prob", RelationType.CORRELATES, 0.4))
        self.add_edge(GraphEdge("away_xg", "btts_prob", RelationType.CORRELATES, 0.4))
        self.add_edge(GraphEdge("home_xg", "home_win_prob", RelationType.INCREASES, 0.6))
        
        # Intermédiaires → Marché
        self.add_edge(GraphEdge("total_goals", "over25_value", RelationType.INCREASES, 0.5))
        self.add_edge(GraphEdge("home_win_prob", "home_win_value", RelationType.INCREASES, 0.7))
        self.add_edge(GraphEdge("btts_prob", "btts_value", RelationType.INCREASES, 0.6))
        
        # Marché → Décision
        self.add_edge(GraphEdge("over25_value", "saf_score", RelationType.INCREASES, 0.3))
        self.add_edge(GraphEdge("home_win_value", "saf_score", RelationType.INCREASES, 0.3))
        self.add_edge(GraphEdge("saf_score", "recommendation", RelationType.INCREASES, 0.8))
        self.add_edge(GraphEdge("csi", "recommendation", RelationType.AMPLIFIES, 0.5))
    
    def apply_interaction_rules(self, match_data: dict) -> list[dict]:
        """Applique les règles d'interaction entre critères (Chapitre 17).
        
        Returns:
            Liste des règles activées avec leur impact
        """
        applied = []
        
        for rule in INTERACTION_RULES:
            if self._check_condition(rule.condition, match_data):
                applied.append({
                    "rule": rule.name,
                    "description": rule.description,
                    "affected": rule.affected_criteria,
                    "multiplier": rule.multiplier,
                })
        
        return applied
    
    def _check_condition(self, condition: str, match_data: dict) -> bool:
        """Vérifie si une condition d'interaction est remplie."""
        cond_lower = condition.lower()
        
        if "3+ titulaires absents" in cond_lower or "blessures" in cond_lower:
            return match_data.get("red_flags", 0) >= 3
        if "meilleur buteur absent" in cond_lower:
            return match_data.get("key_player_out", False)
        if "red flags >= 5" in cond_lower:
            return match_data.get("red_flags", 0) >= 5
        if "rotation probable > 70%" in cond_lower:
            return match_data.get("rotation_probability", 0) > 0.7
        if "finale" in cond_lower:
            return match_data.get("competition_type") == "finale"
        if "meteo" in cond_lower:
            return match_data.get("bad_weather", False)
        if "derby" in cond_lower:
            return match_data.get("is_derby", False)
        if "sans enjeu" in cond_lower:
            return match_data.get("no_stakes", False)
        
        return False
    
    def get_propagation_summary(self) -> dict:
        """Retourne un résumé de l'état du graphe."""
        summary = {}
        for layer in NodeType:
            nodes_in_layer = {
                nid: {"name": n.name, "value": round(n.value, 3), "confidence": round(n.confidence, 2)}
                for nid, n in self.nodes.items() if n.node_type == layer
            }
            if nodes_in_layer:
                summary[layer.value] = nodes_in_layer
        return summary

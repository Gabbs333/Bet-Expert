"""Schémas Pydantic v5 — validation des sorties d'agents LLM.

Référence : SPEC_TECHNIQUE_v5.md, sections 6.2, 6.3, 6.4
"""

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Agent d'extraction vision (v5 — nouveaux champs periode, cible)
# ---------------------------------------------------------------------------

NiveauConfianceExtraction = Literal["faible", "moyen", "eleve"]


class ExtractionVisionItem(BaseModel):
    """Une sélection extraite d'une capture d'écran (v5)."""

    equipe_domicile_texte_brut: str = Field(..., description="Nom brut de l'équipe à domicile")
    equipe_exterieure_texte_brut: str = Field(..., description="Nom brut de l'équipe à l'extérieur")
    competition_texte_brut: Optional[str] = Field(None, description="Compétition, ou null si non visible")
    marche: str = Field(..., description="Famille de marché (voir taxonomie 6.1)")
    periode: str = Field("fin_de_match", description="fin_de_match | 1ere_mi_temps | 2eme_mi_temps")
    cible: Optional[str] = Field(None, description="Équipe/joueur cible si marché spécifique, sinon null")
    selection: str = Field(..., description="victoire_domicile, plus_2.5_buts, nom du joueur...")
    cote_extraite: float = Field(..., gt=1.0, description="Cote décimale extraite")
    heure_coup_envoi_texte_brut: Optional[str] = Field(None, description="Heure du coup d'envoi")
    niveau_confiance_extraction: NiveauConfianceExtraction = Field(...)
    elements_illisibles: List[str] = Field(default_factory=list)


ExtractionVisionOutput = List[ExtractionVisionItem]


# ---------------------------------------------------------------------------
# Agent analyste principal — 1X2 (inchangé)
# ---------------------------------------------------------------------------

NiveauConfianceAnalyse = Literal["faible", "moyen", "eleve"]


class Probabilites1X2(BaseModel):
    victoire_domicile: float = Field(..., ge=0.0, le=1.0)
    nul: float = Field(..., ge=0.0, le=1.0)
    victoire_exterieur: float = Field(..., ge=0.0, le=1.0)


class AnalystePrincipalOutput(BaseModel):
    match_id: str
    probabilites: Probabilites1X2
    niveau_confiance: NiveauConfianceAnalyse
    facteurs_cles: List[str] = Field(default_factory=list)
    donnees_manquantes: List[str] = Field(default_factory=list)
    justification: str = Field(..., min_length=10)

    def validate_probabilities_sum(self) -> bool:
        total = self.probabilites.victoire_domicile + self.probabilites.nul + self.probabilites.victoire_exterieur
        return abs(total - 1.0) < 0.01


# ---------------------------------------------------------------------------
# Agent analyste multi-marchés (v5 — analyse dense, piloté par config)
# ---------------------------------------------------------------------------


class EstimationItem(BaseModel):
    """Une estimation pour une sélection dans une famille de marché."""

    famille: str = Field(..., description="Famille de marché")
    periode: str = Field("fin_de_match")
    cible: Optional[str] = Field(None)
    selection: str = Field("", description="La sélection évaluée")  # Accepte chaîne vide
    probabilite: float = Field(..., ge=0.0, le=1.0)
    niveau_confiance: NiveauConfianceAnalyse
    facteurs_cles: List[str] = Field(default_factory=list)
    donnees_manquantes: List[str] = Field(default_factory=list)
    justification: str = Field("", min_length=0)  # Plus tolérant


class AnalysteMultiDenseOutput(BaseModel):
    """Sortie de l'analyse dense multi-marchés (v5) — 1 appel par match."""

    match_id: str
    estimations: List[EstimationItem] = Field(..., min_length=1, description="Liste des estimations produites")


# Ancien format (gardé pour compatibilité)
MarcheMulti = Literal["buts", "cartons", "buteur_passeur"]


class AnalysteMultiOutput(BaseModel):
    """Ancien format (1 sélection par appel) — conservé pour rétrocompatibilité."""

    match_id: str
    marche: MarcheMulti
    selection_evaluee: str = ""
    probabilite: float = Field(..., ge=0.0, le=1.0)
    niveau_confiance: NiveauConfianceAnalyse
    facteurs_cles: List[str] = Field(default_factory=list)
    donnees_manquantes: List[str] = Field(default_factory=list)
    justification: str = Field(..., min_length=10)

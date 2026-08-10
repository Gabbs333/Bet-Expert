"""Agent analyste multi-marchés v5 — analyse dense pilotée par configuration.

Un seul appel par match couvre toutes les familles de marché de niveau 1
actives en configuration. La liste `marches_a_analyser` est construite
automatiquement à partir de `marches_niveau_1_actifs` et `marches_denses`.

Référence : SPEC_TECHNIQUE_v5.md, section 6.4
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel

from agents.base import BaseAgent, AgentExecutionError, AgentOutputValidationError
from agents.schemas import (
    AnalysteMultiDenseOutput,
    AnalysteMultiOutput,
    EstimationItem,
)
from config.llm_provider import BaseLLMProvider

logger = logging.getLogger(__name__)


class AnalysteMultiMarchesAgent(BaseAgent):
    """Agent multi-marchés v5 avec analyse dense (1 appel par match).

    Usage :
        agent = AnalysteMultiMarchesAgent(provider, config)
        result = await agent.analyze_dense(match_data)
        for est in result.estimations:
            print(est.famille, est.selection, est.probabilite)
    """

    PROMPT_FILE = "analyste_multi_marches.md"

    def __init__(self, provider: BaseLLMProvider, config=None, version: str = "5.0.0") -> None:
        super().__init__(provider, version)
        self._system_prompt = self._load_prompt()
        self._config = config  # Pour lire marches_niveau_1_actifs et marches_denses

    # ------------------------------------------------------------------
    # Interface publique — Analyse dense (v5, mode principal)
    # ------------------------------------------------------------------

    async def analyze_dense(
        self,
        match_data: Dict[str, Any],
        *,
        model: Optional[str] = None,
        marches_personnalisees: Optional[List[Dict[str, Any]]] = None,
    ) -> AnalysteMultiDenseOutput:
        """Analyse dense : toutes les familles niveau 1 en un seul appel.

        Args:
            match_data: Contexte enrichi du match (to_analyst_input()).
            model: Modèle à utiliser.
            marches_personnalisees: Si fourni, utilise cette liste au lieu
                de la construire depuis la config.

        Returns:
            AnalysteMultiDenseOutput avec toutes les estimations.
        """
        match_id = match_data.get("match_id", "?")
        logger.info("Analyse dense multi-marchés — match_id=%s", match_id)

        # Construire la liste des marchés à analyser
        marches = marches_personnalisees or self._build_marches_list(match_data)
        logger.info("  %d familles de marché à analyser", len(marches))

        input_data = {
            "match_id": match_id,
            "contexte_general": match_data,
            "marches_a_analyser": marches,
        }

        user_message = json.dumps(input_data, ensure_ascii=False, indent=2)

        try:
            response = await self.provider.generate_text(
                system_prompt=self._system_prompt,
                user_message=user_message,
                model=model,
                max_tokens=49152,  # 19 familles × sélections → espace large (384K dispo)
            )
        except Exception as e:
            raise AgentExecutionError(f"Échec analyse dense : {e}") from e

        return self._parse_dense_response(response.content)

    # ------------------------------------------------------------------
    # Interface publique — Analyse simple (rétrocompatibilité v2)
    # ------------------------------------------------------------------

    async def analyze(
        self, match_data: Dict[str, Any], *, model: Optional[str] = None
    ) -> AnalysteMultiOutput:
        """Analyse d'une sélection unique (mode rétrocompatible)."""
        logger.info("Analyse multi simple — match_id=%s", match_data.get("match_id", "?"))
        user_message = json.dumps(match_data, ensure_ascii=False, indent=2)

        try:
            response = await self.provider.generate_text(
                system_prompt=self._system_prompt, user_message=user_message, model=model,
            )
        except Exception as e:
            raise AgentExecutionError(f"Échec analyse multi : {e}") from e

        # Essayer d'abord le format dense, puis l'ancien format
        try:
            dense = self._parse_dense_response(response.content)
            if dense.estimations:
                first = dense.estimations[0]
                return AnalysteMultiOutput(
                    match_id=dense.match_id,
                    marche=first.famille,  # type: ignore
                    selection_evaluee=first.selection,
                    probabilite=first.probabilite,
                    niveau_confiance=first.niveau_confiance,
                    facteurs_cles=first.facteurs_cles,
                    donnees_manquantes=first.donnees_manquantes,
                    justification=first.justification,
                )
        except Exception:
            pass

        return self._parse_simple_response(response.content)

    # ------------------------------------------------------------------
    # Interface BaseAgent
    # ------------------------------------------------------------------

    async def execute(self, input_data: Dict[str, Any]) -> Dict[str, Any]:
        if "match_data" not in input_data:
            raise ValueError("input_data doit contenir 'match_data'")

        result = await self.analyze_dense(input_data["match_data"])
        return {"analysis": result.model_dump(), "agent_version": self.version}

    def get_output_schema(self) -> type[BaseModel]:
        return AnalysteMultiDenseOutput

    # ------------------------------------------------------------------
    # Construction de la liste des marchés (depuis la config)
    # ------------------------------------------------------------------

    def _build_marches_list(self, match_data: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Construit `marches_a_analyser` depuis `marches_niveau_1_actifs`."""
        if self._config is None:
            return self._default_marches()

        actives: List[Dict[str, Any]] = self._config.get("marches_niveau_1_actifs", default=[])
        if not actives:
            return self._default_marches()

        denses: Dict[str, Any] = self._config.get("marches_denses", default={})
        seuils_buts: List[float] = denses.get("buts_seuils_standards", [1.5, 2.5, 3.5])
        seuils_cartons: List[float] = denses.get("cartons_seuils_standards", [3.5, 4.5, 5.5])
        nb_buteurs: int = denses.get("nombre_candidats_buteurs", 6)

        marches: List[Dict[str, Any]] = []

        for entry in actives:
            famille = entry.get("famille", "")
            periodes = entry.get("periodes", ["fin_de_match"])
            par_equipe = entry.get("par_equipe", False)

            for periode in periodes:
                item = self._build_marche_item(famille, periode, seuils_buts, seuils_cartons, nb_buteurs, match_data)
                if item:
                    marches.append(item)

                # Si le marché peut être par équipe, ajouter les variantes
                if par_equipe:
                    for cible in ["equipe_domicile", "equipe_exterieur"]:
                        item_eq = self._build_marche_item(
                            famille, periode, seuils_buts, seuils_cartons, nb_buteurs, match_data, cible
                        )
                        if item_eq:
                            marches.append(item_eq)

        return marches

    def _build_marche_item(
        self,
        famille: str,
        periode: str,
        seuils_buts: List[float],
        seuils_cartons: List[float],
        nb_buteurs: int,
        match_data: Dict[str, Any],
        cible: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Construit un item `marches_a_analyser` pour une famille donnée."""
        item: Dict[str, Any] = {"famille": famille, "periode": periode}

        if cible:
            item["cible"] = cible

        # Déterminer les sélections selon la famille
        if famille == "resultat":
            item["selections"] = ["victoire_domicile", "nul", "victoire_exterieur"]

        elif famille == "double_chance":
            item["selections"] = ["1x", "12", "x2"]

        elif famille in ("handicap_3_choix", "handicap_asiatique"):
            # Lignes de handicap standards
            item["selections"] = ["domicile_-0.5", "exterieur_+0.5"]

        elif famille == "total_buts":
            # Seuils différents selon qu'on analyse le total ou par équipe
            # On ne demande que le "plus" — le "moins" = 1 - P(plus)
            if cible:
                seuils_eq = [0.5, 1.5, 2.5]
                item["selections"] = [f"plus_{s}" for s in seuils_eq]
            else:
                item["selections"] = [f"plus_{s}" for s in seuils_buts]
            item["note"] = "ne produire que les selections 'plus', les 'moins' s'en deduisent"

        elif famille == "btts":
            item["selections"] = ["oui", "non"]

        elif famille == "cartons":
            item["selections"] = [f"plus_{s}" for s in seuils_cartons]

        elif famille == "cage_inviolee":
            item["selections"] = ["oui", "non"]

        elif famille == "buteur_passeur":
            # Extraire les noms de joueurs du contexte
            joueurs = self._extract_player_names(match_data, nb_buteurs)
            if joueurs:
                item["candidats"] = joueurs
                item["selections"] = [f"{j} buteur" for j in joueurs]
            else:
                item["selections"] = []
                item["candidats"] = []

        # ── Marchés combinés (très populaires chez les bookmakers) ──

        elif famille == "resultat_et_buts":
            # 1X2 + Over 1.5, 1X2 + Over 2.5, 1X2 + Under 2.5
            combos = []
            for seuil in [1.5, 2.5]:
                for res in ["domicile", "nul", "exterieur"]:
                    combos.append(f"{res}_et_plus_{seuil}")
                for res in ["domicile", "nul", "exterieur"]:
                    combos.append(f"{res}_et_moins_{seuil}")
            item["selections"] = combos[:15]
            item["note"] = "Marché combiné 1X2+Buts. Probabilité = P(résultat) × P(seuil). Ajuster pour corrélation."

        elif famille == "resultat_et_btts":
            # 1X2 + BTTS Oui/Non
            combos = []
            for res in ["domicile", "nul", "exterieur"]:
                combos.append(f"{res}_et_btts_oui")
                combos.append(f"{res}_et_btts_non")
            item["selections"] = combos
            item["note"] = "Marché combiné 1X2+BTTS. Probabilité = P(résultat) × P(BTTS). Ajuster pour corrélation."

        elif famille == "double_chance_et_buts":
            combos = []
            for dc in ["1x", "12", "x2"]:
                for seuil in [1.5, 2.5]:
                    combos.append(f"{dc}_et_plus_{seuil}")
            item["selections"] = combos[:12]
            item["note"] = "Double Chance + Buts. Plus safe que 1X2+Buts."

        elif famille == "handicap_1up_2up":
            # 1X2 1up (Handicap 1:0) et 1X2 2up (Handicap 2:0) — spécifiques Afrique
            item["selections"] = [
                "domicile_1up", "nul_1up", "exterieur_1up",
                "domicile_2up", "nul_2up", "exterieur_2up",
            ]
            item["note"] = "Handicap 1:0 ou 2:0. Le favori doit gagner par 2 buts d'écart pour le 1up, 3 pour le 2up."

        elif famille == "equipe_marque_buts":
            item["selections"] = [
                "domicile_plus_0.5", "domicile_plus_1.5", "domicile_plus_2.5",
                "exterieur_plus_0.5", "exterieur_plus_1.5", "exterieur_plus_2.5",
            ]
            item["note"] = "Buts par équipe. Moins volatile que le total buts."

        elif famille == "gagne_sans_encaisser":
            item["selections"] = ["domicile_oui", "domicile_non", "exterieur_oui", "exterieur_non"]
            item["note"] = "Win to Nil. Combine victoire + clean sheet."

        elif famille == "mi_temps_resultat":
            # Résultat 1ère mi-temps uniquement (pas HT/FT complet)
            item["selections"] = ["victoire_domicile", "nul", "victoire_exterieur"]
            item["periode"] = "1ere_mi_temps"
            item["note"] = "Résultat à la mi-temps. Souvent plus serré que le résultat final."

        else:
            return None  # Famille non reconnue

        # Ne pas inclure les marchés sans sélections
        if not item.get("selections") and not item.get("candidats"):
            return None

        return item

    def _extract_player_names(self, match_data: Dict[str, Any], max_count: int) -> List[str]:
        """Extrait les noms des joueurs depuis le contexte enrichi."""
        joueurs: List[str] = []
        for side in ["joueurs_domicile", "joueurs_exterieur"]:
            for j in match_data.get(side, []):
                if isinstance(j, dict):
                    nom = j.get("nom", "")
                else:
                    nom = str(j)
                if nom:
                    joueurs.append(nom)
        return joueurs[:max_count]

    def _default_marches(self) -> List[Dict[str, Any]]:
        """Liste par défaut si pas de config."""
        return [
            {"famille": "resultat", "periode": "fin_de_match", "selections": ["victoire_domicile", "nul", "victoire_exterieur"]},
            {"famille": "double_chance", "periode": "fin_de_match", "selections": ["1x", "12", "x2"]},
            {"famille": "total_buts", "periode": "fin_de_match", "selections": ["plus_1.5", "plus_2.5", "plus_3.5"]},
            {"famille": "btts", "periode": "fin_de_match", "selections": ["oui", "non"]},
            {"famille": "resultat_et_buts", "periode": "fin_de_match", "selections": ["domicile_et_plus_1.5", "domicile_et_plus_2.5"]},
            {"famille": "resultat_et_btts", "periode": "fin_de_match", "selections": ["domicile_et_btts_oui", "exterieur_et_btts_non"]},
            {"famille": "handicap_1up_2up", "periode": "fin_de_match", "selections": ["domicile_1up", "nul_1up"]},
            {"famille": "equipe_marque_buts", "periode": "fin_de_match", "selections": ["domicile_plus_0.5", "exterieur_plus_0.5"]},
            {"famille": "cartons", "periode": "fin_de_match", "selections": ["plus_3.5", "plus_4.5"]},
        ]

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------

    def _parse_dense_response(self, raw_content: str) -> AnalysteMultiDenseOutput:
        content = raw_content.strip()
        if content.startswith("```"):
            lines = content.split("\n")
            content = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            raise AgentOutputValidationError(f"Analyse dense non JSON : {e}") from e
        try:
            result = AnalysteMultiDenseOutput.model_validate(data)
            # Filtrer les estimations sans sélection (buteur sans candidat, etc.)
            result.estimations = [e for e in result.estimations if e.selection and e.selection.strip()]
        except Exception as e:
            raise AgentOutputValidationError(f"Validation dense échouée : {e}") from e
        logger.info("Analyse dense OK — %d estimations produites", len(result.estimations))
        return result

    def _parse_simple_response(self, raw_content: str) -> AnalysteMultiOutput:
        content = raw_content.strip()
        if content.startswith("```"):
            lines = content.split("\n")
            content = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
        try:
            data = json.loads(content)
        except json.JSONDecodeError as e:
            raise AgentOutputValidationError(f"Analyse multi non JSON : {e}") from e
        try:
            result = AnalysteMultiOutput.model_validate(data)
        except Exception as e:
            raise AgentOutputValidationError(f"Validation simple échouée : {e}") from e
        logger.info("Analyse multi OK — %s proba=%.2f", result.marche, result.probabilite)
        return result

    # ------------------------------------------------------------------
    # Prompt
    # ------------------------------------------------------------------

    def _load_prompt(self) -> str:
        prompt_path = Path(__file__).parent / "prompts" / self.PROMPT_FILE
        if not prompt_path.exists():
            raise FileNotFoundError(f"Prompt introuvable : {prompt_path}")
        return prompt_path.read_text(encoding="utf-8")

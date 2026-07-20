"""Chargeur de configuration — Interface unifiée vers config.yaml.

Référence : REGLEMENT_DEVELOPPEMENT.md, section 7.2
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import yaml


class ConfigError(Exception):
    """Erreur de configuration (fichier manquant, clé invalide, etc.)."""


class Config:
    """Singleton de configuration chargé depuis config.yaml.

    Usage:
        config = Config()
        value_min = config.get("seuils_comparateur", "value_minimum", default=0.05)
    """

    _instance: Optional[Config] = None
    _data: dict[str, Any]

    def __new__(cls, config_path: Optional[str] = None) -> Config:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            path = Path(config_path) if config_path else Path(__file__).parent / "config.yaml"
            if not path.exists():
                raise ConfigError(f"Fichier de configuration introuvable : {path}")
            with open(path, encoding="utf-8") as f:
                cls._instance._data = yaml.safe_load(f) or {}
            cls._instance._validate()
        return cls._instance

    def _validate(self) -> None:
        """Valide les clés obligatoires de la configuration."""
        required_sections = [
            "seuils_comparateur",
            "risque_integrite",
            "coupon_builder",
            "llm",
        ]
        for section in required_sections:
            if section not in self._data:
                raise ConfigError(f"Section obligatoire manquante : '{section}'")

    def get(self, *keys: str, default: Any = None) -> Any:
        """Accès par chemin de clés hiérarchique.

        Args:
            *keys: Chemin de clés (ex: "seuils_comparateur", "value_minimum").
            default: Valeur par défaut si le chemin n'existe pas.

        Returns:
            La valeur trouvée, ou default.
        """
        value: Any = self._data
        for key in keys:
            if isinstance(value, dict):
                value = value.get(key)
                if value is None:
                    return default
            else:
                return default
        return value

    @classmethod
    def reset(cls) -> None:
        """Réinitialise le singleton (utile pour les tests)."""
        cls._instance = None

"""Agent d'extraction vision - lecture de captures d'ecran de paris sportifs.

Utilise le provider LLM vision (NVIDIA/Llama) pour extraire les donnees
structurees des captures via parsing multi-format.

v16 : Ajout du pipeline deux etapes (raw_lines Llama -> classification DeepSeek)
pour mieux gerer les marches combines.

Reference : UI_PRINCIPLES.md, SPEC_TECHNIQUE_v5.md
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from agents.base import AgentExecutionError, BaseAgent
from agents.schemas import ExtractionVisionItem, VisionSegmentationOutput
from config.llm_provider import BaseLLMProvider

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Sections interdites
# ---------------------------------------------------------------------------
FORBIDDEN_SECTIONS = {
    "head to head", "h2h", "form", "team stats", "matches", "standings",
    "lineup", "info", "odds", "player stats", "match stats",
    "head 2 head", "derniers matchs", "confrontations", "classement",
    "composition", "joueurs",
}

# En-tetes de colonnes typiques BetPawa
KNOWN_COLUMN_HEADERS = {"1", "x", "2", "1x", "12", "x2", "oui", "non", "yes", "no",
                         "over", "under", "home", "draw", "away"}


class VisionExtractionAgent(BaseAgent):
    """Agent d'extraction vision — multi-format parser + pipeline deux etapes (v16)."""

    PROMPT_FILE = "extraction_vision.md"

    def __init__(self, provider: BaseLLMProvider, version: str = "0.1.0",
                 classifier_provider: BaseLLMProvider | None = None) -> None:
        super().__init__(provider, version)
        self._system_prompt = self._load_prompt()
        self._classifier_provider = classifier_provider
        self._classification_agent = None  # Lazy init

    @property
    def classification_agent(self):
        """Acces lazy au ClassificationAgent (evite import circulaire)."""
        if self._classification_agent is None and self._classifier_provider is not None:
            from agents.classification_agent import ClassificationAgent
            self._classification_agent = ClassificationAgent(self._classifier_provider)
        return self._classification_agent

    # ------------------------------------------------------------------
    # Point d'entree principal
    # ------------------------------------------------------------------

    async def extract_simple(
        self, image: bytes | str | Path, *, model: str | None = None,
    ) -> list[ExtractionVisionItem]:
        """Extraction v19 : segmentation visuelle (market_blocks) -> classification DeepSeek."""
        logger.info("Extraction v19 (market_blocks)")

        segmentation = await self._segment_image(image, model=model)

        if segmentation and segmentation.market_blocks:
            if self.classification_agent is not None:
                try:
                    items = await self.classification_agent.classify_from_segmentation(segmentation)
                    if items:
                        logger.info("Pipeline v19: %d items", len(items))
                        return items
                except Exception as e:
                    logger.warning("Classification echouee, fallback: %s", e)
            else:
                logger.info("Pas de classifier, fallback legacy")
        else:
            logger.info("Segmentation vide, fallback legacy")

        return await self._extract_legacy(image, model=model)

    # ------------------------------------------------------------------
    # Parser principal — essaie 3 strategies
    # ------------------------------------------------------------------

    def _parse_canonical(self, raw_output: str) -> list[ExtractionVisionItem]:
        # 1. JSON
        items = self._parse_json(raw_output)
        if items:
            logger.info("JSON: %d items", len(items))
            return items
        # 2. Grille V5
        items = self._parse_grid_v5(raw_output)
        if items:
            logger.info("Grille V5: %d items", len(items))
            return items
        # 3. Markdown intelligent
        items = self._parse_markdown_smart(raw_output)
        logger.info("Markdown: %d items", len(items))
        return items

    # ------------------------------------------------------------------
    # 1. JSON parser
    # ------------------------------------------------------------------

    def _parse_json(self, raw: str) -> list[ExtractionVisionItem]:
        json_match = re.search(r'\[(?:[^\[\]]|(?:\{[^{}]*\}))*\]', raw, re.DOTALL)
        if not json_match:
            return []
        try:
            data = json.loads(json_match.group())
        except json.JSONDecodeError:
            return []
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list):
            return []

        items, seen = [], set()
        dom = ext = ""
        comp = "Non visible"
        heure = "Non visible"

        for obj in data:
            if not isinstance(obj, dict):
                continue
            ms = str(obj.get("match", ""))
            if ms and (" vs " in ms.lower() or " - " in ms):
                for s in (" vs ", " VS ", " - "):
                    if s in ms:
                        p = ms.split(s, 1)
                        dom, ext = p[0].strip(), p[1].strip()
                        break
            c = obj.get("competition")
            if c and c not in ("null", "None", None, ""):
                comp = str(c)
            h = obj.get("heure")
            if h and h not in ("null", "None", None, ""):
                heure = str(h)

            marche = str(obj.get("marche", ""))
            if not marche or any(f in marche.lower() for f in FORBIDDEN_SECTIONS):
                continue
            cible = obj.get("cible")
            cible = str(cible) if cible and cible not in ("null", "None", None, "") else None
            sel = str(obj.get("selection", ""))
            if not sel:
                continue
            try:
                cote = float(obj.get("cote", 0))
                if not (1.01 <= cote <= 100.0):
                    continue
            except (ValueError, TypeError):
                continue
            if self._is_header_data(sel) or (cible and self._is_header_data(cible)):
                continue
            dk = (marche, (cible or "").lower(), sel.lower(), round(cote, 2))
            if dk in seen:
                continue
            seen.add(dk)
            items.append(self._make_item(dom, ext, comp, heure, marche, cible, sel, cote))
        return items

    # ------------------------------------------------------------------
    # 2. Grille V5 parser
    # ------------------------------------------------------------------

    def _parse_grid_v5(self, raw: str) -> list[ExtractionVisionItem]:
        if "SECTION:" not in raw.upper() and "COLONNES:" not in raw.upper():
            return []

        dom = ext = ""
        comp = "Non visible"
        heure = "Non visible"
        section = ""
        columns: list[str] = []
        items, seen = [], set()

        for line in raw.split("\n"):
            s = line.strip()
            if not s:
                continue
            s = re.sub(r'\*\*(.+?)\*\*', r'\1', s).strip()
            if not s:
                continue

            if s.upper().startswith("MATCH:"):
                t = s.split(":", 1)[-1].strip() if ":" in s else ""
                for sep in (" vs ", " VS ", " - "):
                    if sep in t:
                        p = t.split(sep, 1)
                        dom, ext = p[0].strip().lower(), p[1].strip().split(",")[0].strip()
                        break
                continue
            if s.upper().startswith("COMPETITION:"):
                comp = s.split(":", 1)[-1].strip() if ":" in s else "Non visible"
                continue
            if s.upper().startswith("HEURE:"):
                heure = s.split(":", 1)[-1].strip() if ":" in s else "Non visible"
                continue
            if s.upper().startswith("SECTION:"):
                section = s.split(":", 1)[-1].strip() if ":" in s else ""
                section = re.split(r"\s*\|\s*", section)[0].strip()
                columns = []
                if any(f in section.lower() for f in FORBIDDEN_SECTIONS):
                    section = ""
                continue
            if s.upper().startswith("COLONNES:") or s.upper().startswith("COLUMNS:"):
                ct = s.split(":", 1)[-1].strip() if ":" in s else ""
                columns = [c.strip() for c in ct.split("|") if c.strip()]
                continue
            if not section:
                continue

            # Ligne N (label): cotes
            m = re.match(r"(?:ligne\s*\d+\s*)?\(?([^)]*)\)?\s*[:\\-]\s*(.+)", s, re.IGNORECASE)
            if m:
                rl = m.group(1).strip()
                rest = m.group(2).strip()
                cotes = [c.strip() for c in rest.split("|")]
                is_comb = " et " in section.lower() or " & " in section.lower()
                if columns:
                    for ci, cs in enumerate(cotes):
                        if ci >= len(columns):
                            break
                        try:
                            cote = float(cs)
                            if not (1.01 <= cote <= 100.0):
                                continue
                        except ValueError:
                            continue
                        cible = rl if (is_comb and rl and rl.lower() != "etiquette") else None
                        sel = columns[ci]
                        dk = (section, (cible or "").lower(), sel.lower(), round(cote, 2))
                        if dk in seen:
                            continue
                        seen.add(dk)
                        items.append(self._make_item(dom, ext, comp, heure, section, cible, sel, cote))
                else:
                    for cs in cotes:
                        try:
                            cote = float(cs)
                            if not (1.01 <= cote <= 100.0):
                                continue
                        except ValueError:
                            continue
                        sel = rl if rl else cs
                        dk = (section, sel.lower(), round(cote, 2))
                        if dk in seen:
                            continue
                        seen.add(dk)
                        items.append(self._make_item(dom, ext, comp, heure, section, None, sel, cote))
        return items

    # ------------------------------------------------------------------
    # 3. Markdown intelligent — gere le format reel de Llama
    # ------------------------------------------------------------------

    def _parse_markdown_smart(self, raw: str) -> list[ExtractionVisionItem]:
        """Parse le markdown que Llama produit reellement.

        Formats observes :
        1. **Section Name** puis *   **cote** : selection
        2. **Section Name** puis *   label - cote1 - cote2 - cote3
           ou la 1ere ligne est les colonnes (1 - X - 2)
        3. **Section Name** puis *   selection: cote
        """
        dom = ext = ""
        comp = "Non visible"
        heure = "Non visible"
        section = ""
        columns: list[str] = []
        items, seen = [], set()

        lines = raw.split("\n")
        i = 0
        while i < len(lines):
            s = lines[i].strip()
            i += 1
            if not s:
                continue

            # Enlever markdown inline
            clean = re.sub(r'\*\*(.+?)\*\*', r'\1', s)
            clean = re.sub(r'\*(.+?)\*', r'\1', clean)
            clean = clean.lstrip("- *\u2022 \t\u00b7").strip()
            if not clean:
                continue

            # --- MATCH ---
            if clean.upper().startswith("MATCH:"):
                t = clean.split(":", 1)[-1].strip() if ":" in clean else ""
                for sep in (" vs ", " VS ", " - "):
                    if sep in t:
                        p = t.split(sep, 1)
                        dom, ext = p[0].strip().lower(), p[1].strip().split(",")[0].strip()
                        break
                continue

            # --- SECTION explicite ---
            if clean.upper().startswith("SECTION:"):
                section = clean.split(":", 1)[-1].strip() if ":" in clean else ""
                section = re.split(r"\s*\|\s*", section)[0].strip()
                columns = []
                if any(f in section.lower() for f in FORBIDDEN_SECTIONS):
                    section = ""
                continue

            # --- Detection de titre de section (ligne sans deux-points, pas de chiffres) ---
            if ":" not in clean and "-" not in clean:
                # Verifier si c'est un titre de section
                has_digits = bool(re.search(r'\d+\.?\d*', clean))
                if not has_digits and len(clean) > 3:
                    candidate = re.split(r"\s*\|\s*", clean)[0].strip()
                    if candidate and not any(f in candidate.lower() for f in FORBIDDEN_SECTIONS):
                        # Nouvelle section
                        if section and items:
                            pass  # On continue avec la nouvelle section
                        section = candidate
                        columns = []
                        continue

            # --- Section avec deux-points mais le left est un nombre (cote inverse) ---
            # Format: **cote** : selection
            if ":" in clean:
                # Essayer de parser comme un titre (ex: "1X2 et Plus de/Moins de | Fin de Match")
                parts = clean.split(":")
                left = parts[0].strip()
                right = ":".join(parts[1:]).strip()

                # Si left est un nombre > 1, c'est le format inverse (cote: selection)
                try:
                    left_num = float(left)
                    if 1.01 <= left_num <= 100.0 and right and not any(
                        c.isdigit() for c in right if c not in ".: "
                    ):
                        # C'est une ligne de pari inversee: cote: selection
                        if section:
                            cote = left_num
                            sel = right.strip()
                            if not self._is_header_data(sel):
                                dk = (section, sel.lower(), round(cote, 2))
                                if dk not in seen:
                                    seen.add(dk)
                                    items.append(self._make_item(dom, ext, comp, heure, section, None, sel, cote))
                        continue
                except ValueError:
                    pass

                # Format normal: selection: cote
                try:
                    right_num = float(right)
                    if 1.01 <= right_num <= 100.0:
                        if section:
                            sel = left.strip()
                            if sel.lower() not in ("selection", "sélection", "cible", "match", "section"):
                                if not self._is_header_data(sel):
                                    dk = (section, sel.lower(), round(right_num, 2))
                                    if dk not in seen:
                                        seen.add(dk)
                                        items.append(self._make_item(dom, ext, comp, heure, section, None, sel, right_num))
                        continue
                except ValueError:
                    pass

                # Peut-etre un titre comme "Période La Plus Prolifique En Buts"
                # Si left n'est pas un nombre et right n'est pas un nombre
                if not any(c.isdigit() for c in clean.replace(".", "")):
                    candidate = re.split(r"\s*\|\s*", clean)[0].strip()
                    if candidate and len(candidate) > 3 and not any(
                        f in candidate.lower() for f in FORBIDDEN_SECTIONS
                    ):
                        section = candidate
                        columns = []
                    continue

            # --- Format dash-separe : label - cote1 - cote2 - cote3 ---
            if " - " in clean or " – " in clean or " — " in clean:
                sep = " – " if " – " in clean else (" — " if " — " in clean else " - ")
                parts = [p.strip() for p in clean.split(sep)]

                # Determiner si c'est une ligne de colonnes ou de donnees
                numeric_count = 0
                for p in parts:
                    try:
                        float(p)
                        numeric_count += 1
                    except ValueError:
                        pass

                if numeric_count >= len(parts) - 1:
                    # La plupart des parties sont des nombres → ligne de donnees
                    if section:
                        row_label = ""
                        cotes_list = []
                        for p in parts:
                            try:
                                cotes_list.append(float(p))
                            except ValueError:
                                row_label = p

                        if columns and len(cotes_list) <= len(columns):
                            for ci, cote in enumerate(cotes_list):
                                if ci >= len(columns):
                                    break
                                if not (1.01 <= cote <= 100.0):
                                    continue
                                cible = row_label if (" et " in section.lower() or " & " in section.lower()) else None
                                sel = columns[ci]
                                dk = (section, (cible or "").lower(), sel.lower(), round(cote, 2))
                                if dk in seen:
                                    continue
                                seen.add(dk)
                                items.append(self._make_item(dom, ext, comp, heure, section, cible, sel, cote))
                        elif not columns and len(cotes_list) >= 1:
                            # Pas de colonnes connues — traiter chaque cote comme une selection
                            for cote in cotes_list:
                                if not (1.01 <= cote <= 100.0):
                                    continue
                                sel = row_label if row_label else str(cote)
                                dk = (section, sel.lower(), round(cote, 2))
                                if dk in seen:
                                    continue
                                seen.add(dk)
                                items.append(self._make_item(dom, ext, comp, heure, section, None, sel, cote))
                elif numeric_count == 0:
                    # Aucun nombre → probablement des en-tetes de colonnes
                    all_short = all(len(p) <= 4 for p in parts)
                    if all_short:
                        columns = [p.lower() for p in parts]
                    # Sinon, ignorer (ligne de labels sans donnees)

        return items

    # ------------------------------------------------------------------
    # Segmentation visuelle (v19) + legacy fallback
    # ------------------------------------------------------------------

    def _parse_segmentation(self, raw: str) -> VisionSegmentationOutput | None:
        """Parse la reponse JSON de Llama en VisionSegmentationOutput."""
        content = raw.strip()
        if content.startswith("```"):
            lines = content.split("\n")
            content = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
            content = content.strip()

        # Essayer de parser directement
        try:
            data = json.loads(content)
        except json.JSONDecodeError:
            # Chercher le premier objet JSON avec market_blocks
            match = re.search(r'\{\s*"(?:bookmaker|market_blocks)"', raw)
            if match:
                start = match.start()
                depth = 0
                end = start
                for i, c in enumerate(raw[start:], start):
                    if c == '{':
                        depth += 1
                    elif c == '}':
                        depth -= 1
                        if depth == 0:
                            end = i + 1
                            break
                if end > start:
                    try:
                        data = json.loads(raw[start:end])
                    except json.JSONDecodeError:
                        return None
                else:
                    return None
            else:
                return None

        if isinstance(data, dict) and "market_blocks" in data:
            try:
                return VisionSegmentationOutput.model_validate(data)
            except Exception as e:
                logger.warning("Validation segmentation echouee: %s", e)
        return None

    async def _segment_image(
        self, image: bytes | str | Path, *, model: str | None = None,
    ) -> VisionSegmentationOutput | None:
        """Etape 1 v19 : segmentation visuelle en market_blocks via Llama Vision."""
        logger.info("Segmentation visuelle v19")
        image = self._resize_if_needed(image)

        system_prompt = (
            "You are an image-understanding model for bookmaker odds grids. "
            "Locate and transcribe market blocks with bounding boxes. "
            "Output strictly valid JSON only. No explanations."
        )

        user_text = (
            "Analyze this bookmaker odds screenshot.\n"
            "Return market_blocks with raw_lines (text + bbox + icons).\n\n"
            "JSON SCHEMA:\n"
            '{"bookmaker":"...","market_blocks":['
            '{"id":"b1","title":"...","bbox":[x,y,w,h],'
            '"raw_lines":[{"text":"...","bbox":[x,y,w,h],"icons":[],"confidence":0.95}]}'
            "]}\n\n"
            "RULES:\n"
            "- bbox = [x, y, width, height] in pixels\n"
            "- text = EXACT text as seen (label + odds together, do NOT split)\n"
            "- icons: detect flame/star/info icons, or empty []\n"
            "- confidence: 0.0-1.0 per line\n"
            "- Be EXHAUSTIVE: capture every block and every line\n"
            "- OUTPUT ONLY THE JSON"
        )

        try:
            response = await asyncio.wait_for(
                self.provider.generate_vision(
                    system_prompt=system_prompt, user_text=user_text,
                    images=[image], model=model, max_tokens=4096,
                ), timeout=180,
            )
            raw = response.content.strip()
            logger.info("Segmentation: %d chars", len(raw))
            result = self._parse_segmentation(raw)
            if result is None:
                logger.warning("Segmentation parsing failed. Raw: %s", raw[:300])
            return result
        except asyncio.TimeoutError:
            logger.error("Timeout segmentation (180s)")
            return None
        except Exception as e:
            logger.error("Echec segmentation: %s", e)
            return None

    async def _extract_legacy(
        self, image: bytes | str | Path, *, model: str | None = None,
    ) -> list[ExtractionVisionItem]:
        """Fallback : extraction classique mono-modele (v15)."""
        logger.info("Extraction legacy v15")
        image = self._resize_if_needed(image)

        system_prompt = (
            "Tu es un OCR BetPawa. Extrais UNIQUEMENT les paris. "
            "Format strict demande ci-dessous. Pas de markdown, pas de commentaires."
        )

        user_text = (
            "Extrais TOUS les paris de cette capture BetPawa.\n\n"
            "FORMAT STRICT :\n"
            "MATCH: EquipeA vs EquipeB\n"
            "SECTION: Nom exact du marche\n"
            "COLONNES: col1 | col2 | col3\n"
            "Ligne 1 (label): cote1 | cote2 | cote3\n"
            "Ligne 2 (label): cote1 | cote2 | cote3\n\n"
            "EXEMPLE CONCRET :\n"
            "MATCH: Barcelone vs Real Madrid\n"
            "SECTION: 1X2 et Plus de/Moins de\n"
            "COLONNES: 1 | X | 2\n"
            "Ligne 1 (Plus de 1.5): 1.40 | 7.49 | 14.12\n"
            "Ligne 2 (Moins de 1.5): 7.47 | 17.59 | 25.89\n"
            "Ligne 3 (Plus de 2.5): 1.71 | 22.64 | 18.03\n\n"
            "REGLES:\n"
            "- Plusieurs Ligne N sous la MEME section = un seul tableau\n"
            "- Remplace 'label' par le TEXTE REEL a gauche de chaque ligne\n"
            "- COLONNES = les entetes EN HAUT du tableau\n"
            "- IGNORE: Head to head, Form, Team stats, Matches\n"
            "- N'invente RIEN. Cotes entre 1.01 et 100.0\n"
            "- Sois EXHAUSTIF"
        )

        try:
            response = await asyncio.wait_for(
                self.provider.generate_vision(
                    system_prompt=system_prompt, user_text=user_text,
                    images=[image], model=model, max_tokens=6000,
                ), timeout=180,
            )
            raw = response.content.strip()
            logger.info("Legacy: %d caracteres", len(raw))
            items = self._parse_canonical(raw)
            logger.info("Legacy items: %d", len(items))
            return items
        except asyncio.TimeoutError:
            raise AgentExecutionError("Timeout extraction (180s)") from None
        except AgentExecutionError:
            raise
        except Exception as e:
            raise AgentExecutionError(f"Echec extraction: {e}") from e

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _make_item(self, dom: str, ext: str, comp: str, heure: str,
                   marche: str, cible: str | None, sel: str, cote: float) -> ExtractionVisionItem:
        return ExtractionVisionItem(
            equipe_domicile_texte_brut=dom,
            equipe_exterieure_texte_brut=ext,
            competition_texte_brut=comp if comp != "Non visible" else None,
            marche=marche,
            periode="fin_de_match",
            cible=cible,
            selection=sel,
            cote_extraite=cote,
            heure_coup_envoi_texte_brut=heure if heure != "Non visible" else None,
            niveau_confiance_extraction="eleve",
            elements_illisibles=[],
            combination_group=None,
            status=None,
        )

    @staticmethod
    def _is_header_data(text: str) -> bool:
        if not text:
            return False
        t = text.lower().strip()
        if re.match(r"^\d+[:\\-]\d+$", t):
            return True
        stat_kw = ["wins", "draws", "losses", "goals", "avg", "possession",
                    "shots", "corners", "fouls", "yellow", "red", "form",
                    "last 5", "last 6", "recent", "trend"]
        if any(kw in t for kw in stat_kw):
            return True
        return False

    # ------------------------------------------------------------------
    # Compatibilite BaseAgent
    # ------------------------------------------------------------------

    async def execute(self, input_data: dict[str, Any]) -> dict[str, Any]:
        if "images" in input_data:
            items = await self.extract_simple(input_data["images"][0])
        elif "image" in input_data:
            items = await self.extract_simple(input_data["image"])
        else:
            raise ValueError("input_data doit contenir 'image' ou 'images'")
        return {"extractions": [it.model_dump() for it in items], "agent_version": self.version}

    def get_output_schema(self) -> type[BaseModel]:
        return ExtractionVisionItem

    # ------------------------------------------------------------------
    # Utilitaires
    # ------------------------------------------------------------------

    def _load_prompt(self) -> str:
        p = Path(__file__).parent / "prompts" / self.PROMPT_FILE
        return p.read_text(encoding="utf-8") if p.exists() else ""

    @staticmethod
    def _resize_if_needed(image, max_dim=1200) -> bytes:
        try:
            from io import BytesIO
            from PIL import Image
            img = Image.open(image) if isinstance(image, (str, Path)) else Image.open(BytesIO(image))
            w, h = img.size
            if max(w, h) <= max_dim:
                buf = BytesIO()
                img.save(buf, format="PNG", optimize=True)
                return buf.getvalue()
            ratio = max_dim / max(w, h)
            img = img.resize((int(w * ratio), int(h * ratio)), Image.LANCZOS)
            buf = BytesIO()
            img.save(buf, format="PNG", optimize=True)
            return buf.getvalue()
        except Exception:
            if isinstance(image, (str, Path)):
                return Path(image).read_bytes()
            return image if isinstance(image, bytes) else image.encode()

    # Deprecated — compatibilite
    async def extract_two_step(self, image, *, model=None):
        return await self.extract_simple(image, model=model)

    async def extract_from_image(self, image, *, model=None):
        return await self.extract_simple(image, model=model)

    def _parse_grid_output(self, raw):
        return self._parse_canonical(raw)

    def _parse_response(self, raw):
        return self._parse_canonical(raw)

    @staticmethod
    def _parse_section_name(raw):
        return raw, "fin_de_match", None

    def _cross_reference(self, a, b):
        return a

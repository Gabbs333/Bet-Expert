"""Agent d'extraction vision - lecture de captures d'ecran de paris sportifs.

Utilise le provider LLM vision (NVIDIA/Llama) pour extraire les donnees
structurees des captures via parsing multi-format.

v21 : Pipeline deux etapes optimise — Llama Vision (canonique) -> DeepSeek (normalisation).
Prompt Llama enrichi avec le langage visuel BetPawa (UI_PRINCIPLES.md).
Le parser est la source de verite, DeepSeek normalise uniquement.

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

# Mots-cles de competition (a ne pas traiter comme titres de marche)
COMPETITION_KEYWORDS = {
    "league", "liga", "serie", "bundesliga", "championship",
    "premier", "division", "cup", "coupe", "super", "ligue",
    "europa", "champions", "conference", "world", "nation",
    "calcio", "eredivisie", "primeira", "trophy", "shield",
}

# Separateurs indiquant un marche combine
COMBINED_SEPARATORS = (" et ", " & ", " and ", " + ", " / ")


class VisionExtractionAgent(BaseAgent):
    """Agent d'extraction vision — pipeline deux etapes v21."""

    PROMPT_FILE = "extraction_vision.md"

    def __init__(self, provider: BaseLLMProvider, version: str = "0.1.0",
                 classifier_provider: BaseLLMProvider | None = None) -> None:
        super().__init__(provider, version)
        self._system_prompt = self._load_prompt()
        self._classifier_provider = classifier_provider
        self._classification_agent = None

    @property
    def classification_agent(self):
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
        """Extraction v21 : Llama Vision (canonique) -> parsing -> normalisation DeepSeek.

        Etape 1 : Llama Vision extrait le texte canonique
        Etape 2 : le parser transforme ce texte en ExtractionVisionItem
        Etape 3 : DeepSeek normalise les noms de marches (non destructif)
        """
        logger.info("Extraction v21 (canonique + normalisation)")

        image = self._resize_if_needed(image)
        canonical_text = await self._run_llama_vision(image, model=model)
        if not canonical_text:
            logger.warning("Llama n'a rien extrait")
            return []

        logger.info("Llama output: %d chars", len(canonical_text))

        items = self._parse_canonical(canonical_text)
        if not items:
            logger.warning("Parsing canonical: 0 items")
            return []

        logger.info("Parsing: %d items bruts", len(items))

        # Post-traitement: fusionner les marches combines eclates
        items = self._merge_split_combined_markets(items)
        logger.info("Apres merge: %d items", len(items))

        # Etape 3 : Normalisation DeepSeek (optionnelle, non destructive)
        if self.classification_agent is not None and len(items) > 0:
            try:
                normalized = await self.classification_agent.classify_from_canonical(
                    canonical_text, items
                )
                if normalized and len(normalized) >= len(items) * 0.7:
                    items = self._merge_normalizations(items, normalized)
                    logger.info("DeepSeek normalisation: %d items final", len(items))
                else:
                    logger.info(
                        "DeepSeek a produit moins d'items (%d vs %d), on garde le parsing",
                        len(normalized) if normalized else 0, len(items),
                    )
            except Exception as e:
                logger.warning("Normalisation DeepSeek echouee, on garde le parsing: %s", e)

        return items

    async def _run_llama_vision(
        self, image: bytes, *, model: str | None = None,
    ) -> str:
        system_prompt = (
            "You are an expert betting odds grid OCR. "
            "Extract ALL data exactly as instructed. No markdown, no explanations."
        )
        user_text = self._system_prompt
        try:
            response = await asyncio.wait_for(
                self.provider.generate_vision(
                    system_prompt=system_prompt, user_text=user_text,
                    images=[image], model=model, max_tokens=6000,
                ), timeout=180,
            )
            return response.content.strip()
        except asyncio.TimeoutError:
            logger.error("Timeout Llama Vision (180s)")
            return ""
        except Exception as e:
            logger.error("Echec Llama Vision: %s", e)
            return ""

    # ------------------------------------------------------------------
    # Parser principal
    # ------------------------------------------------------------------

    def _parse_canonical(self, raw_output: str) -> list[ExtractionVisionItem]:
        items = self._parse_grid_v5(raw_output)
        if items:
            logger.info("Grille V5: %d items", len(items))
            return items
        items = self._parse_json(raw_output)
        if items:
            logger.info("JSON: %d items", len(items))
            return items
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
    # 2. Grille V5 parser — format canonique enrichi
    # ------------------------------------------------------------------

    def _parse_grid_v5(self, raw: str) -> list[ExtractionVisionItem]:
        if "SECTION:" not in raw.upper():
            if "MATCH:" not in raw.upper() and "COMPETITION:" not in raw.upper():
                return []

        dom = ext = ""
        comp = "Non visible"
        heure = "Non visible"
        section = ""
        columns: list[str] = []
        items, seen = [], set()
        is_combined = False

        for line in raw.split("\n"):
            s = line.strip()
            if not s:
                continue
            s = re.sub(r'\*\*(.+?)\*\*', r'\1', s).strip()
            s = re.sub(r'\*(.+?)\*', r'\1', s).strip()
            if not s:
                continue

            if s.upper().startswith("MATCH:"):
                t = s.split(":", 1)[-1].strip() if ":" in s else ""
                for sep in (" vs ", " VS ", " - "):
                    if sep in t:
                        p = t.split(sep, 1)
                        dom, ext = p[0].strip().lower(), p[1].strip().split(",")[0].strip().lower()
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
                if self._is_competition_name(section):
                    logger.debug("Competition ignoree: %s", section)
                    section = ""
                    continue
                is_combined = any(sep in section.lower() for sep in COMBINED_SEPARATORS)
                continue

            if s.upper().startswith("COLONNES:") or s.upper().startswith("COLUMNS:"):
                ct = s.split(":", 1)[-1].strip() if ":" in s else ""
                columns = [c.strip() for c in ct.split("|") if c.strip()]
                continue

            if not section:
                continue

            clean = re.sub(r'^[-*\u2022\u00b7]\s*', '', s).strip()
            if not clean:
                continue

            # Format "Target, Selection: odds" (combine)
            cm = re.match(r'^(.+?)\s*,\s*(.+?)\s*:\s*([\d.]+)\s*$', clean)
            if cm:
                target = cm.group(1).strip()
                sel = cm.group(2).strip()
                try:
                    cote = float(cm.group(3))
                except ValueError:
                    continue
                if not (1.01 <= cote <= 100.0):
                    continue
                if self._is_header_data(sel) or self._is_header_data(target):
                    continue
                dk = (section, target.lower(), sel.lower(), round(cote, 2))
                if dk not in seen:
                    seen.add(dk)
                    items.append(self._make_item(dom, ext, comp, heure, section, target, sel, cote))
                continue

            # Format "Selection: odds" (simple)
            sm = re.match(r'^(.+?)\s*:\s*([\d.]+)\s*$', clean)
            if sm:
                sel = sm.group(1).strip()
                try:
                    cote = float(sm.group(2))
                except ValueError:
                    continue
                if not (1.01 <= cote <= 100.0):
                    continue
                if self._is_header_data(sel):
                    continue
                dk = (section, sel.lower(), round(cote, 2))
                if dk not in seen:
                    seen.add(dk)
                    items.append(self._make_item(dom, ext, comp, heure, section, None, sel, cote))
                continue

            # Format alternatif: colonnes + ligne(label): cote1 | cote2
            am = re.match(r"^(?:ligne\s*\d*\s*)?\(?([^)]*?)\)?\s*[:\\-]\s*(.+)", s, re.IGNORECASE)
            if am:
                rl = am.group(1).strip()
                rest = am.group(2).strip()
                cotes = [c.strip() for c in rest.split("|")]
                if columns and len(cotes) <= len(columns):
                    for ci, cs in enumerate(cotes):
                        if ci >= len(columns):
                            break
                        try:
                            cote = float(cs)
                            if not (1.01 <= cote <= 100.0):
                                continue
                        except ValueError:
                            continue
                        cible = rl if (is_combined and rl and rl.lower() != "etiquette") else None
                        sel = columns[ci]
                        dk = (section, (cible or "").lower(), sel.lower(), round(cote, 2))
                        if dk in seen:
                            continue
                        seen.add(dk)
                        items.append(self._make_item(dom, ext, comp, heure, section, cible, sel, cote))
                elif not columns and len(cotes) >= 1:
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

        if not items:
            items = self._detect_implicit_sections(raw, dom, ext, comp, heure, seen)

        return items

    # ------------------------------------------------------------------
    # Merge des marches combines eclates
    # ------------------------------------------------------------------

    def _merge_split_combined_markets(
        self, items: list[ExtractionVisionItem],
    ) -> list[ExtractionVisionItem]:
        """Fusionne les marches combines eclates + filtre les selections invalides."""
        if not items:
            return items

        # 1. Filtrer les selections invalides selon le type de marche
        items = self._filter_invalid_selections(items)

        # 2. Fusionner les fragments Over/Under
        items = self._do_merge_fragments(items)

        return items

    def _filter_invalid_selections(
        self, items: list[ExtractionVisionItem],
    ) -> list[ExtractionVisionItem]:
        """Supprime les items avec des selections visiblement hallucinees."""
        valid_1x2 = {"1", "x", "2"}
        valid_dc = {"1x", "12", "x2"}
        valid_btts = {"oui", "non", "yes", "no"}

        filtered = []
        removed = 0
        for item in items:
            marche_lower = item.marche.lower()
            sel_lower = item.selection.lower().strip()

            # Pour les marches bases 1X2, seules les selections 1/X/2 sont valides
            if any(kw in marche_lower for kw in ("1x2", "resultat", "full time result")):
                if sel_lower not in valid_1x2:
                    removed += 1
                    continue

            # Pour Double Chance
            if "double chance" in marche_lower or "dc" in marche_lower.split("_") if "_" in marche_lower else False:
                if sel_lower not in valid_dc and sel_lower not in valid_1x2:
                    removed += 1
                    continue

            # Pour BTTS
            if "btts" in marche_lower or "both teams" in marche_lower:
                if sel_lower not in valid_btts and sel_lower not in valid_1x2 and sel_lower not in valid_dc:
                    # Si c'est un marche combine 1X2_BTTS, les selections sont 1/X/2
                    pass  # On garde, car la selection peut etre le marche principal

            filtered.append(item)

        if removed > 0:
            logger.info("Filtrage: %d selections invalides supprimees (hallucinations)", removed)
        return filtered

    def _do_merge_fragments(
        self, items: list[ExtractionVisionItem],
    ) -> list[ExtractionVisionItem]:

        over_under_fragment = re.compile(
            r'^(plus\s+de|moins\s+de|over|under)\s+\d+[\.\,]?\d*$', re.IGNORECASE
        )

        # Separer fragments et sections normales
        fragments: list[ExtractionVisionItem] = []
        normals: list[ExtractionVisionItem] = []
        for item in items:
            if over_under_fragment.match(item.marche.strip()):
                fragments.append(item)
            else:
                normals.append(item)

        if not fragments:
            return items

        # Trouver le marche combine parent
        parent_marche = ""
        for item in normals:
            if any(sep in item.marche.lower() for sep in COMBINED_SEPARATORS):
                parent_marche = item.marche
                break

        if parent_marche:
            for item in fragments:
                item.marche = parent_marche
            logger.info("Merge: %d fragments -> %s", len(fragments), parent_marche)
        else:
            # Pas de parent, creer un nom standard
            for item in fragments:
                item.marche = "1X2 et Plus de/Moins de"
            logger.info("Merge: %d fragments -> nouveau combine", len(fragments))

        return normals + fragments

    def _detect_implicit_sections(
        self, raw: str, dom: str, ext: str, comp: str, heure: str, seen: set
    ) -> list[ExtractionVisionItem]:
        items = []
        section = ""
        for line in raw.split("\n"):
            s = line.strip()
            if not s:
                continue
            s = re.sub(r'\*\*(.+?)\*\*', r'\1', s).strip()
            if ":" not in s and not re.search(r'\d+\.?\d*', s) and len(s) > 3:
                if not self._is_competition_name(s) and not self._is_match_line(s):
                    if not any(f in s.lower() for f in FORBIDDEN_SECTIONS):
                        section = s
                        continue
            if ":" in s and section:
                parts = s.split(":", 1)
                left = parts[0].strip()
                right = parts[1].strip()
                try:
                    cote = float(right)
                    if 1.01 <= cote <= 100.0:
                        sel = left.strip()
                        dk = (section, sel.lower(), round(cote, 2))
                        if dk not in seen:
                            seen.add(dk)
                            items.append(self._make_item(dom, ext, comp, heure, section, None, sel, cote))
                except ValueError:
                    pass
        return items

    # ------------------------------------------------------------------
    # 3. Markdown intelligent (fallback)
    # ------------------------------------------------------------------

    def _parse_markdown_smart(self, raw: str) -> list[ExtractionVisionItem]:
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
            clean = re.sub(r'\*\*(.+?)\*\*', r'\1', s)
            clean = re.sub(r'\*(.+?)\*', r'\1', clean)
            clean = clean.lstrip("- *\u2022 \t\u00b7").strip()
            if not clean:
                continue

            if self._is_match_line(clean):
                for sep in (" vs ", " VS ", " - "):
                    if sep in clean:
                        parts = clean.split(sep, 1)
                        a, b = parts[0].strip(), parts[1].strip().split(",")[0].strip()
                        if len(a) >= 3 and len(b) >= 3:
                            dom, ext = a.lower(), b.lower()
                        break
                continue

            if clean.upper().startswith("MATCH:"):
                t = clean.split(":", 1)[-1].strip() if ":" in clean else ""
                for sep in (" vs ", " VS ", " - "):
                    if sep in t:
                        p = t.split(sep, 1)
                        dom, ext = p[0].strip().lower(), p[1].strip().split(",")[0].strip().lower()
                        break
                continue

            if clean.upper().startswith("COMPETITION:"):
                comp = clean.split(":", 1)[-1].strip() if ":" in clean else "Non visible"
                continue

            if clean.upper().startswith("HEURE:"):
                heure = clean.split(":", 1)[-1].strip() if ":" in clean else "Non visible"
                continue

            if clean.upper().startswith("SECTION:"):
                section = clean.split(":", 1)[-1].strip() if ":" in clean else ""
                section = re.split(r"\s*\|\s*", section)[0].strip()
                columns = []
                if any(f in section.lower() for f in FORBIDDEN_SECTIONS):
                    section = ""
                if self._is_competition_name(section):
                    section = ""
                continue

            if clean.upper().startswith("COLONNES:") or clean.upper().startswith("COLUMNS:"):
                ct = clean.split(":", 1)[-1].strip() if ":" in clean else ""
                columns = [c.strip() for c in ct.split("|") if c.strip()]
                continue

            if ":" not in clean and "-" not in clean:
                has_digits = bool(re.search(r'\d+\.?\d*', clean))
                is_ou = bool(re.match(r'(?:over|under|plus|moins)\s*\d+', clean, re.IGNORECASE))
                is_known = any(kw in clean.lower() for kw in (
                    "1x2", "resultat", "double chance", "btts", "handicap",
                    "cartons", "cage inviolee", "clean sheet", "buteur", "passeur",
                    "multiscores", "score exact", "rembourse", "draw no bet",
                    "pair/impair", "next goal", "les deux", "both teams",
                ))
                if (not has_digits or is_known) and not is_ou and len(clean) > 3:
                    if not self._is_competition_name(clean) and not any(
                        f in clean.lower() for f in FORBIDDEN_SECTIONS
                    ):
                        section = clean
                        columns = []
                    continue

            if not section:
                continue

            if ":" in clean:
                parts = clean.split(":")
                left = parts[0].strip()
                right = ":".join(parts[1:]).strip()
                try:
                    left_num = float(left)
                    if 1.01 <= left_num <= 100.0:
                        sel = right.strip()
                        dk = (section, sel.lower(), round(left_num, 2))
                        if dk not in seen:
                            seen.add(dk)
                            items.append(self._make_item(dom, ext, comp, heure, section, None, sel, left_num))
                        continue
                except ValueError:
                    pass
                try:
                    right_num = float(right)
                    if 1.01 <= right_num <= 100.0:
                        sel = left.strip()
                        if sel.lower() not in ("selection", "selection", "cible", "match", "section"):
                            dk = (section, sel.lower(), round(right_num, 2))
                            if dk not in seen:
                                seen.add(dk)
                                items.append(self._make_item(dom, ext, comp, heure, section, None, sel, right_num))
                        continue
                except ValueError:
                    pass

            if " - " in clean or " \u2013 " in clean or " \u2014 " in clean:
                sep = " \u2013 " if " \u2013 " in clean else (" \u2014 " if " \u2014 " in clean else " - ")
                parts = [p.strip() for p in clean.split(sep)]
                nc = sum(1 for p in parts if _try_float(p) is not None)
                if nc >= len(parts) - 1 and nc > 0:
                    rl = ""
                    cotes_list = []
                    for p in parts:
                        val = _try_float(p)
                        if val is not None and 1.01 <= val <= 100.0:
                            cotes_list.append(val)
                        else:
                            rl = p
                    is_comb = any(sep2 in section.lower() for sep2 in COMBINED_SEPARATORS)
                    if columns and len(cotes_list) <= len(columns):
                        for ci, cote in enumerate(cotes_list):
                            if ci >= len(columns):
                                break
                            cible = rl if (is_comb and rl and rl.lower() != "etiquette") else None
                            sel = columns[ci]
                            dk = (section, (cible or "").lower(), sel.lower(), round(cote, 2))
                            if dk not in seen:
                                seen.add(dk)
                                items.append(self._make_item(dom, ext, comp, heure, section, cible, sel, cote))
                    elif not columns and len(cotes_list) >= 1:
                        for cote in cotes_list:
                            sel = rl if rl else str(cote)
                            dk = (section, sel.lower(), round(cote, 2))
                            if dk not in seen:
                                seen.add(dk)
                                items.append(self._make_item(dom, ext, comp, heure, section, None, sel, cote))
                elif nc == 0:
                    if all(len(p) <= 4 for p in parts):
                        columns = [p.lower() for p in parts]

        return items

    # ------------------------------------------------------------------
    # Normalisation DeepSeek
    # ------------------------------------------------------------------

    def _merge_normalizations(
        self, parsed: list[ExtractionVisionItem], normalized: list[ExtractionVisionItem],
    ) -> list[ExtractionVisionItem]:
        """Fusionne les normalisations DeepSeek dans les items du parser."""
        norm_index: dict[tuple, ExtractionVisionItem] = {}
        for ni in normalized:
            key = (ni.selection.lower().strip(), round(ni.cote_extraite, 2))
            norm_index[key] = ni

        for item in parsed:
            key = (item.selection.lower().strip(), round(item.cote_extraite, 2))
            if key in norm_index:
                ni = norm_index[key]
                if ni.marche and "_" in ni.marche and ni.marche != item.marche:
                    parser_is_raw = any(sep in item.marche.lower() for sep in COMBINED_SEPARATORS)
                    if parser_is_raw:
                        item.marche = ni.marche
                if ni.cible and ni.cible != item.cible:
                    if item.cible and any(kw in str(item.cible).lower() for kw in ("plus", "moins")):
                        item.cible = ni.cible
        return parsed

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _make_item(self, dom: str, ext: str, comp: str, heure: str,
                   marche: str, cible: str | None, sel: str, cote: float) -> ExtractionVisionItem:
        # Nettoyer la cible : filtrer les periodes ("Fin de Match" n'est pas une cible)
        if cible:
            cible_lower = cible.lower().strip()
            periodes = {"fin de match", "full time", "1ere mi-temps", "1st half", "2eme mi-temps", "2nd half", "mi-temps", "fin du match"}
            if cible_lower in periodes:
                cible = None
            elif any(p in cible_lower for p in ["fin de", "mi-temps", "half", "full time"]):
                cible = None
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
        return any(kw in t for kw in stat_kw)

    @staticmethod
    def _is_competition_name(text: str) -> bool:
        t = text.lower().strip()
        return any(kw in t for kw in COMPETITION_KEYWORDS)

    @staticmethod
    def _is_match_line(text: str) -> bool:
        for sep in (" vs ", " VS ", " - "):
            if sep in text and len(text) > 10:
                parts = text.split(sep, 1)
                a, b = parts[0].strip(), parts[1].strip().split(",")[0].strip()
                return len(a) >= 3 and len(b) >= 3 and not a[0].isdigit() and not b[0].isdigit()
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

    # Deprecated compat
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


def _try_float(s: str) -> float | None:
    try:
        return float(s.strip())
    except (ValueError, TypeError):
        return None

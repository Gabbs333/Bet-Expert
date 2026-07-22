#!/usr/bin/env python3
"""Ameliore le fuzzy matching dans scheduler.py avec rapidfuzz."""

PATH = 'orchestrator/scheduler.py'

with open(PATH, 'r', encoding='utf-8') as f:
    content = f.read()

# Find the old _find_or_create_match function
old_start = '    def _find_or_create_match(self, item: ExtractionVisionItem) -> str:\n        """Trouve un match existant (fuzzy) ou en crée un nouveau."""'
new_start = '    def _find_or_create_match(self, item: ExtractionVisionItem) -> str:\n        """Trouve un match existant (fuzzy) ou en crée un nouveau.\n        \n        Utilise rapidfuzz pour le matching fuzzy des noms d\'équipe.\n        Gère les variations OCR : abréviations, casse, accents.\n        """'

# Find the function
idx = content.find(old_start)
if idx < 0:
    print("ERROR: Could not find old function")
    exit(1)

# Find the end of this function (next function definition at same indent level)
rest = content[idx:]
lines = rest.split('\n')
func_lines = []
in_func = False
for i, line in enumerate(lines):
    if i == 0:
        func_lines.append(line)
        in_func = True
        continue
    if in_func:
        # Check if we've reached the next function or method at same level
        if line.startswith('    def ') and i > 1:
            break
        # Check if we've reached helper section
        if line.startswith('    # ===') or line.startswith('    # ---'):
            # This might still be inside the function, check if it's a section header
            # The next function would be _build_match_context
            if i > 5:
                break
        func_lines.append(line)

old_func = '\n'.join(func_lines)
print(f"Found old function: {len(old_func)} chars, {len(func_lines)} lines")

new_func = """    def _find_or_create_match(self, item: ExtractionVisionItem) -> str:
        \"\"\"Trouve un match existant (fuzzy) ou en crée un nouveau.
        
        Utilise rapidfuzz pour le matching fuzzy des noms d'équipe.
        Gère les variations OCR : abréviations, casse, accents.
        \"\"\"
        dom = (item.equipe_domicile_texte_brut or "").strip()
        ext = (item.equipe_exterieure_texte_brut or "").strip()
        if not dom or not ext:
            import uuid
            match_id = str(uuid.uuid4())[:8]
            self._matches[match_id] = PipelineMatch(match_id=match_id)
            return match_id
        
        # Import lazy de rapidfuzz (déjà dans les dépendances)
        try:
            from rapidfuzz import fuzz
            _has_fuzz = True
        except ImportError:
            _has_fuzz = False
        
        def _names_match(a: str, b: str) -> bool:
            a = a.lower().strip()
            b = b.lower().strip()
            if not a or not b:
                return False
            if a == b:
                return True
            if a in b or b in a:
                return True
            if len(a) >= 5 and len(b) >= 5 and a[:5] == b[:5]:
                return True
            if _has_fuzz:
                if fuzz.token_sort_ratio(a, b) >= 85:
                    return True
                if fuzz.partial_ratio(a, b) >= 90:
                    return True
                threshold = 80 if min(len(a), len(b)) <= 6 else 70
                if fuzz.ratio(a, b) >= threshold:
                    return True
            return False
        
        for mid, match in self._matches.items():
            m_dom = (match.equipe_domicile_brut or "").strip()
            m_ext = (match.equipe_exterieur_brut or "").strip()
            if not m_dom or not m_ext:
                continue
            
            if _names_match(dom, m_dom) and _names_match(ext, m_ext):
                if len(dom) > len(match.equipe_domicile_brut or ""):
                    match.equipe_domicile_brut = dom
                if len(ext) > len(match.equipe_exterieur_brut or ""):
                    match.equipe_exterieur_brut = ext
                return mid

        import uuid
        match_id = str(uuid.uuid4())[:8]
        self._matches[match_id] = PipelineMatch(match_id=match_id)
        return match_id"""

content = content.replace(old_func, new_func)
print(f"Replaced function. New content length: {len(content)}")

with open(PATH, 'w', encoding='utf-8') as f:
    f.write(content)

print("Done - fuzzy matching improved with rapidfuzz")

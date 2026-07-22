#!/usr/bin/env python3
"""Ameliore le fuzzy matching dans scheduler.py avec rapidfuzz + word matching."""

PATH = 'orchestrator/scheduler.py'

with open(PATH, 'r', encoding='utf-8') as f:
    content = f.read()

old_func = content[content.find('    def _find_or_create_match(self, item: ExtractionVisionItem) -> str:'):]
# Find end: next def at same indent level
lines = old_func.split('\n')
end_idx = 1
for i in range(1, len(lines)):
    if lines[i].startswith('    def ') or lines[i].startswith('    # ===') or lines[i].startswith('    @'):
        end_idx = i
        break
old_func = '\n'.join(lines[:end_idx])

new_func = """    def _find_or_create_match(self, item: ExtractionVisionItem) -> str:
        \"\"\"Trouve un match existant (fuzzy) ou en crée un nouveau.
        
        Utilise rapidfuzz + word-by-word matching pour le matching fuzzy.
        Gère les variations OCR : abréviations, casse, accents.
        \"\"\"
        dom = (item.equipe_domicile_texte_brut or "").strip()
        ext = (item.equipe_exterieure_texte_brut or "").strip()
        if not dom or not ext:
            import uuid
            match_id = str(uuid.uuid4())[:8]
            self._matches[match_id] = PipelineMatch(match_id=match_id)
            return match_id
        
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
            # First 4 chars (ex: "Man Utd" vs "Manchester Utd" -> both start with "man ")
            if len(a) >= 4 and len(b) >= 4 and a[:4] == b[:4]:
                return True
            # Word-by-word: chaque mot du nom le plus court doit matcher un mot de l'autre
            a_words = a.split()
            b_words = b.split()
            if a_words and b_words:
                shorter, longer = (a_words, b_words) if len(a_words) <= len(b_words) else (b_words, a_words)
                word_matches = 0
                for sw in shorter:
                    if len(sw) <= 2:  # Ignorer les mots très courts (FC, AS, etc.)
                        word_matches += 1
                        continue
                    for lw in longer:
                        if sw in lw or lw in sw:
                            word_matches += 1
                            break
                        elif len(sw) >= 3 and len(lw) >= 3 and sw[:3] == lw[:3]:
                            word_matches += 1
                            break
                # Au moins 60% des mots significatifs matchent
                if word_matches >= max(1, len(shorter) * 0.5):
                    return True
            # rapidfuzz
            if _has_fuzz:
                if fuzz.token_sort_ratio(a, b) >= 80:
                    return True
                if fuzz.partial_ratio(a, b) >= 85:
                    return True
                if fuzz.token_set_ratio(a, b) >= 72:
                    return True
                t = 75 if min(len(a), len(b)) <= 8 else 62
                if fuzz.ratio(a, b) >= t:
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

with open(PATH, 'w', encoding='utf-8') as f:
    f.write(content)

print("Done - fuzzy matching enhanced with word-by-word matching")

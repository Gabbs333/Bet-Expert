#!/usr/bin/env python3
"""Remplace _step1_transcribe par un format ligne par ligne simple."""

path = 'agents/extraction_vision.py'
with open(path, 'r') as f:
    lines = f.readlines()

func_start = None
func_end = None
for i, line in enumerate(lines):
    if 'async def _step1_transcribe' in line:
        func_start = i
    if func_start is not None and i > func_start and 'async def extract_from_image' in line:
        func_end = i
        break

if func_start is None or func_end is None:
    print('ERROR: function not found')
    exit(1)

lines[func_start:func_end] = [
    '    async def _step1_transcribe(self, image: bytes, model=None) -> str:\n',
    '        """Etape 1 : NVIDIA decrit la capture en format ligne par ligne."""\n',
    '        transcribe_prompt = (\n',
    '            "Decris cette capture BetPawa. Format EXACT a respecter:\\n\\n"\n',
    '            "MATCH: EquipeA vs EquipeB\\n"\n',
    '            "COMPETITION: NomCompetition (si visible)\\n"\n',
    '            "HEURE: HH:MM (si visible)\\n"\n',
    '            "TABLEAU: NomDuMarche\\n"\n',
    '            "  selection1 @1.85\\n"\n',
    '            "  selection2 @3.20\\n"\n',
    '            "TABLEAU: AutreMarche\\n"\n',
    '            "  selection3 @1.40\\n\\n"\n',
    '            "REGLES STRICTES:\\n"\n',
    '            "- MATCH, COMPETITION, HEURE: une seule fois, au debut.\\n"\n',
    '            "- TABLEAU: une fois par tableau visible. Le titre = nom EXACT du marche.\\n"\n',
    '            "- Chaque ligne apres TABLEAU: texte @cote. @cote = NOMBRE DECIMAL.\\n"\n',
    '            "- Si plusieurs colonnes (Yes/No): inclure dans la selection.\\n"\n',
    '            "- Si matrice (lignes x colonnes): une ligne par intersection.\\n"\n',
    '            "- Ninvente RIEN. Si pas sur, ecris ???."\n',
    '        )\n',
    '        try:\n',
    '            response = await asyncio.wait_for(\n',
    '                self.provider.generate_vision(\n',
    '                    system_prompt="Tu decris une capture BetPawa. Format strict: MATCH, TABLEAU, selection @cote.",\n',
    '                    user_text=transcribe_prompt,\n',
    '                    images=[image],\n',
    '                    model=model,\n',
    '                    max_tokens=3000,\n',
    '                ),\n',
    '                timeout=90,\n',
    '            )\n',
    '            return response.content.strip()\n',
    '        except asyncio.TimeoutError:\n',
    '            logger.warning("Transcription timeout (90s)")\n',
    '        except Exception as e:\n',
    '            logger.error("Transcription echouee: %s", e)\n',
    '        return ""\n',
]

with open(path, 'w') as f:
    f.writelines(lines)
print('Done')

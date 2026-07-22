#!/usr/bin/env python3
"""Remplace le prompt OCR par une sortie JSON structurée (tableaux, pas texte)."""

path = 'agents/extraction_vision.py'
with open(path, 'r') as f:
    c = f.read()

old_marker = '        transcribe_prompt = (\n            "Decris TOUT'
end_marker = "        try:\n            response = await asyncio.wait_for("

idx_start = c.find(old_marker)
idx_end = c.find(end_marker, idx_start)

if idx_start >= 0 and idx_end > idx_start:
    new_block = (
        '        transcribe_prompt = (\n'
        '            "Tu analyses une capture BetPawa. Retourne UNIQUEMENT un JSON structuré.\\n\\n"\n'
        '            "FORMAT DE SORTIE STRICT :\\n"\n'
        '            "{\\n"\n'
        '            "  \\"match\\": {\\"domicile\\": \\"nom\\", \\"exterieur\\": \\"nom\\", \\"competition\\": \\"nom ou null\\", \\"heure\\": \\"hh:mm ou null\\"},\\n"\n'
        '            "  \\"tableaux\\": [\\n"\n'
        '            "    {\\n"\n'
        '            "      \\"titre\\": \\"nom du marché (ex: 1X2, Plus/Moins, Double Chance)\\",\\n"\n'
        '            "      \\"lignes\\": [\\n"\n'
        '            "        {\\"selection\\": \\"texte\\", \\"cote\\": 1.85},\\n"\n'
        '            "        {\\"selection\\": \\"texte\\", \\"cote\\": 3.20}\\n"\n'
        '            "      ]\\n"\n'
        '            "    }\\n"\n'
        '            "  ]\\n"\n'
        '            "}\\n\\n"\n'
        '            "RÈGLES :\\n"\n'
        '            "- Chaque TABLEAU visible -> un élément dans la liste tableaux.\\n"\n'
        '            "- Chaque CELLULE du tableau -> une ligne avec selection + cote.\\n"\n'
        '            "- SI colonnes multiples (Yes/No) -> chaque colonne = une ligne séparée.\\n"\n'
        '            "- SI matrice (lignes x colonnes) -> chaque intersection = une ligne.\\n"\n'
        '            "- Les cotes sont des nombres décimaux. Ne pas les inventer.\\n"\n'
        '            "- L\\'en-tête (équipes, compétition) -> dans \\"match\\". PAS dans les tableaux.\\n"\n'
        '            "- Retourne UNIQUEMENT le JSON. Pas de texte avant/après."\n'
        '        )\n'
        '        try:\n'
        '            response = await asyncio.wait_for('
    )
    c = c[:idx_start] + new_block + c[idx_end + len(end_marker):]
    print('1. Prompt OCR -> sortie JSON structurée (tableaux)')
else:
    print('1. ERREUR')

with open(path, 'w') as f:
    f.write(c)
print('2. Fichier sauvegardé')

#!/usr/bin/env python3
"""Simplifie les prompts OCR et classification."""

# 1. OCR NVIDIA - remplacer le prompt transcribe
path = 'agents/extraction_vision.py'
with open(path, 'r') as f:
    c = f.read()

old_marker = '        transcribe_prompt = (\n            "Tu regardes une capture'
end_marker = "        try:\n            response = await asyncio.wait_for("

idx_start = c.find(old_marker)
idx_end = c.find(end_marker, idx_start)

if idx_start >= 0 and idx_end > idx_start:
    new_block = (
        '        transcribe_prompt = (\n'
        '            "Decris TOUT ce que tu vois sur cette capture BetPawa. "\n'
        '            "Sois EXHAUSTIF. Decris CHAQUE element textuel visible.\\n\\n"\n'
        '            "1. En-tete: equipes, competition, heure.\\n"\n'
        '            "2. Tableaux: pour chaque tableau, decris son TITRE puis CHAQUE cellule avec son contenu (texte + cote).\\n"\n'
        '            "   Ex: Tableau 1X2. Cellule: 1 @1.85. Cellule: X @3.20. Cellule: 2 @4.50.\\n"\n'
        '            "3. Chaque nombre decimal (1.85, 3.20) = COTE. Associe-le a sa cellule.\\n"\n'
        '            "4. Plusieurs tableaux = decris-les TOUS.\\n"\n'
        '            "5. Ninvente RIEN. Si pas sur, dis-le."\n'
        '        )\n'
        '        try:\n'
        '            response = await asyncio.wait_for('
    )
    c = c[:idx_start] + new_block + c[idx_end + len(end_marker):]
    print('1. Prompt OCR remplace')
else:
    print('1. ERREUR OCR')

c = c.replace(
    '"Tu es un outil de transcription specialise dans les interfaces BetPawa. Tu transcris fidellement le texte en preservant la structure visuelle (sections, tableaux, grilles, colonnes)."',
    '"Tu analyses une capture BetPawa. Decris chaque element visible. Ninvente rien."'
)

with open(path, 'w') as f:
    f.write(c)
print('2. System prompt OCR mis a jour')

# 2. Classification DeepSeek
classif = """# Classification de transcriptions BetPawa

Tu recois la transcription d'une capture BetPawa. Tu es un EXPERT en paris sportifs.
Tache: identifier MARCHES, SELECTIONS et COTES.

## REGLES ADAPTATIVES
1. L'en-tete (equipes, competition, heure) n'est PAS un marche. IGNORE-LE.
2. Un MARCHE = un TABLEAU avec un TITRE (ex: "1X2", "Double Chance").
3. Dans chaque cellule: le TEXTE = selection, le NOMBRE = cote.
4. Tableau a colonnes (Yes/No): chaque colonne = une selection distincte.
5. Matrice (lignes x colonnes): la selection combine ligne + colonne.
6. Si incertain -> confiance=faible.
7. Si l'element vient de l'en-tete -> NE PAS LE CLASSER.

## FORMAT DE SORTIE (JSON UNIQUEMENT)
```json
[{
  "equipe_domicile_texte_brut": "Nom gauche",
  "equipe_exterieure_texte_brut": "Nom droite",
  "competition_texte_brut": "Competition ou null",
  "marche": "resultat|double_chance|handicap_asiatique|handicap_3_choix|total_buts|btts|cartons|buteur_passeur|cage_inviolee|marche_combine|multiscores|score_exact",
  "periode": "fin_de_match|1ere_mi_temps|2eme_mi_temps|intervalle_10min",
  "cible": null,
  "selection": "description normalisee",
  "cote_extraite": 1.85,
  "heure_coup_envoi_texte_brut": "heure ou null",
  "niveau_confiance_extraction": "eleve|moyen|faible",
  "elements_illisibles": []
}]
```
"""

with open('agents/prompts/classification_paris.md', 'w') as f:
    f.write(classif)
print('3. Prompt classification simplifie')

print('Fait.')

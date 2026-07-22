import { ExtractionItem, MatchGroup, MarketGroup } from './types';

export function groupItems(items: ExtractionItem[]): MatchGroup[] {
  const byMatchId = new Map<string, ExtractionItem[]>();
  
  for (const item of items) {
    const mid = item.match_id || `${item.equipe_domicile}||${item.equipe_exterieur}`;
    if (!byMatchId.has(mid)) byMatchId.set(mid, []);
    byMatchId.get(mid)!.push(item);
  }

  const matches: MatchGroup[] = [];

  for (const [match_id, matchItems] of byMatchId) {
    const first = matchItems[0];
    const byMarche = new Map<string, ExtractionItem[]>();
    
    for (const item of matchItems) {
      const m = item.marche || 'Autre';
      if (!byMarche.has(m)) byMarche.set(m, []);
      byMarche.get(m)!.push(item);
    }

    const markets: MarketGroup[] = [];
    for (const [marche, mItems] of byMarche) {
      // Determiner si c'est un marche combine (cible significative, pas juste "-" ou "N/A")
      const hasCible = mItems.some(it =>
        it.cible && it.cible.length > 0 && it.cible !== '-' && it.cible !== 'N/A' && it.cible !== 'null'
      );
      
      if (hasCible) {
        // Marche combiné : structurer en grille avec colonnes et lignes
        const columns = [...new Set(mItems.map(it => it.selection))];
        const rows = [...new Set(mItems.map(it => it.cible || '-'))];
        
        // Pour chaque cible, creer une ligne avec les cellules dans l'ordre des colonnes
        const gridRows = rows.map(cible => {
          const cells = columns.map(sel => {
            const match = mItems.find(it => it.cible === cible && it.selection === sel);
            return match ? {
              selection: sel,
              cote: match.cote,
              uid: match.uid,
              included: match.included,
            } : {
              selection: sel,
              cote: 0,
              uid: '',
              included: false,
            };
          }).filter(c => c.uid !== ''); // Enlever les cellules vides
          
          // Si on a des cellules, les retourner
          return { cible, cells };
        }).filter(r => r.cells.length > 0);
        
        markets.push({
          marche,
          isCombined: true,
          columns: columns,
          rows: gridRows,
        });
      } else {
        // Marche simple : liste plate
        markets.push({
          marche,
          isCombined: false,
          columns: [],
          rows: [{
            cible: '-',
            cells: mItems.map(it => ({
              selection: it.selection,
              cote: it.cote,
              uid: it.uid,
              included: it.included,
            })),
          }],
        });
      }
    }

    matches.push({
      match_id,
      dom: first.equipe_domicile,
      ext: first.equipe_exterieur,
      competition: first.competition || 'Non visible',
      coup_envoi: first.coup_envoi || 'Non visible',
      markets,
    });
  }

  return matches;
}

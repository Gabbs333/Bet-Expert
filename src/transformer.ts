import { ExtractionItem, MatchGroup, MarketGroup } from './types';

/**
 * Detecte si un titre de marche contient un separateur de marche combine.
 */
function hasCombinedSeparator(title: string): boolean {
  const lower = title.toLowerCase();
  return lower.includes(' et ') || lower.includes(' & ') || lower.includes(' and ')
      || lower.includes(' + ') || lower.includes(' / ');
}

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
      // Detection du type de marche:
      // 1. Le titre contient un separateur de combine -> combine
      // 2. Sinon, on regarde si les items ont des cibles significatives
      const titleSaysCombined = hasCombinedSeparator(marche);
      
      // Verifier si des items ont une cible significative
      const itemsWithCible = mItems.filter(it => {
        if (!it.cible) return false;
        const c = it.cible;
        // Filtrer les valeurs non significatives
        if (c === '-' || c === 'N/A' || c === 'null' || c === 'None' || c === '') return false;
        // Filtrer les noms d'equipe (contiennent " vs " - c'est une erreur de parsing)
        if (c.includes(' vs ') || c.includes(' VS ')) return false;
        return c.length > 0;
      });
      
      const isCombined = titleSaysCombined || itemsWithCible.length > 0;
      
      if (isCombined) {
        // Marche combiné : structurer en grille avec colonnes et lignes
        const selections = [...new Set(mItems.map(it => it.selection))];
        
        // Determiner les cibles : priorité aux items qui ont une cible explicite
        const cibles = [...new Set(mItems.map(it => it.cible || '-'))];
        
        // Filtrer les cibles non significatives
        const significantCibles = cibles.filter(c => 
          c !== '-' && c !== 'N/A' && c !== 'null' && c !== 'None' && c !== ''
        );
        
        // Si pas de cibles significatives, c'est un marche simple deguise
        if (significantCibles.length === 0) {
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
          continue;
        }
        
        // Utiliser les cibles significatives pour construire les lignes
        const columns = selections;
        const gridRows = significantCibles.map(cible => {
          const cells = columns.map(sel => {
            const match = mItems.find(it => 
              (it.cible === cible || it.cible === null) && it.selection === sel
            );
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
          
          return { cible, cells };
        }).filter(r => r.cells.length > 0);
        
        if (gridRows.length === 0) {
          // Fallback: traiter comme marche simple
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
        } else {
          markets.push({
            marche,
            isCombined: true,
            columns: columns,
            rows: gridRows,
          });
        }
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

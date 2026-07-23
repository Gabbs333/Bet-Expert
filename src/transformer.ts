import { ExtractionItem, MatchGroup, MarketGroup } from './types';

/**
 * Detecte si un titre de marche est combine.
 */
function isCombinedMarket(marche: string): boolean {
  const lower = marche.toLowerCase();
  if (lower.includes(' et ') || lower.includes(' & ') || lower.includes(' and ')
      || lower.includes(' + ') || lower.includes(' / ')) {
    return true;
  }
  const combinedNormalized = [
    '1x2_overunder', '1x2_btts', 'dc_btts', 'dc_overunder',
    '1x2_handicap', '1x2_dc', 'btts_overunder',
  ];
  return combinedNormalized.some(n => lower.includes(n));
}

/** Selections valides pour les marches 1X2 (anti-hallucination) */
const VALID_1X2_SELECTIONS = new Set(['1', 'x', '2', '1x', '12', 'x2', 'oui', 'non', 'yes', 'no']);

export function groupItems(items: ExtractionItem[]): MatchGroup[] {
  // Filtrer les selections hallucinees (ex: "3", "4", "5" au lieu de 1/X/2)
  items = items.filter(it => {
    const m = (it.marche || '').toLowerCase();
    const s = it.selection.toLowerCase().trim();
    if (m.includes('1x2') || m.includes('resultat')) {
      if (/^\d+$/.test(s) && !VALID_1X2_SELECTIONS.has(s)) return false;
    }
    return true;
  });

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
      const combined = isCombinedMarket(marche);
      
      const itemsWithCible = mItems.filter(it => {
        if (!it.cible) return false;
        const c = it.cible;
        if (c === '-' || c === 'N/A' || c === 'null' || c === 'None' || c === '') return false;
        if (c.includes(' vs ') || c.includes(' VS ')) return false;
        return c.length > 0;
      });
      
      const hasRealCibles = itemsWithCible.length > 0;
      const isCombined = combined || hasRealCibles;
      
      if (isCombined && hasRealCibles) {
        const selections = [...new Set(mItems.map(it => it.selection))].sort();
        const cibles = [...new Set(itemsWithCible.map(it => it.cible!))].sort();
        
        const columns = selections;
        const gridRows = cibles.map(cible => {
          const cells = columns.map(sel => {
            const match = mItems.find(it => 
              it.cible === cible && it.selection === sel
            );
            return match ? {
              selection: sel,
              cote: match.cote,
              uid: match.uid,
              included: match.included,
            } : null;
          }).filter((c): c is NonNullable<typeof c> => c !== null);
          
          return { cible, cells };
        }).filter(r => r.cells.length > 0);
        
        markets.push({
          marche,
          isCombined: true,
          columns,
          rows: gridRows,
        });
      } else {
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

export interface ExtractionItem {
  uid: string;
  match_id: string;
  equipe_domicile: string;
  equipe_exterieur: string;
  competition: string;
  marche: string;
  periode: string;
  cible: string | null;
  selection: string;
  cote: number;
  coup_envoi: string;
  confiance: string;
  included: boolean;
}

export interface MarketGroup {
  marche: string;
  isCombined: boolean;
  columns: string[];
  rows: MarketRow[];
}

export interface MarketRow {
  cible: string;
  cells: MarketCell[];
}

export interface MarketCell {
  selection: string;
  cote: number;
  uid: string;
  included: boolean;
}

export interface MatchGroup {
  match_id: string;
  dom: string;
  ext: string;
  competition: string;
  coup_envoi: string;
  markets: MarketGroup[];
}

// Analysis & Coupons
export interface CouponSelection {
  match: string;
  marche: string;
  selection: string;
  cible: string | null;
  cote: number;
}

export interface CouponResponse {
  profil: string;
  cote_combinee: number;
  probabilite_combinee: number;
  value_coupon: number;
  nb_selections: number;
  avertissement_proba: boolean;
  message_avertissement: string;
  selections: CouponSelection[];
}

export interface Analyse1X2Item {
  match: string;
  victoire_domicile: number;
  nul: number;
  victoire_exterieur: number;
  confiance: string;
  justification: string;
}

export interface AnalyseMultiItem {
  match: string;
  famille: string;
  periode: string;
  cible: string | null;
  selection: string;
  probabilite: number;
  confiance: string;
  justification: string;
}

export interface AnalyseResponse {
  analyses_1x2: Analyse1X2Item[];
  analyses_multi: AnalyseMultiItem[];
  coupons: CouponResponse[];
  builder_source: string;
}

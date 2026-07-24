import React from 'react';

interface Props {
  nbSelections: number;
  nbAnalyses: number;
  nbCoupons: number;
  targetOddsEnabled: boolean;
  targetOddsValue: number;
  multiSelParMatch: boolean;
  matchFilter: string;
  onMatchFilter: (v: string) => void;
  onTargetOddsToggle: (v: boolean) => void;
  onTargetOddsValue: (v: number) => void;
  onMultiSelToggle: (v: boolean) => void;
  onAddCaptures: () => void;
  onFullReset: () => void;
  hasExistingItems: boolean;
}

export const Sidebar: React.FC<Props> = ({
  nbSelections, nbAnalyses, nbCoupons,
  targetOddsEnabled, targetOddsValue,
  multiSelParMatch,
  matchFilter, onMatchFilter,
  onTargetOddsToggle, onTargetOddsValue, onMultiSelToggle,
  onAddCaptures, onFullReset,
  hasExistingItems,
}) => {
  return (
    <aside className="sidebar">
      <div className="sidebar-brand">
        <h2>⚽ Le Parieur de Luxe</h2>
        {hasExistingItems && (
          <span className="sidebar-subtitle">Cycle en cours — {nbSelections} selections</span>
        )}
      </div>

      <div className="sidebar-stats">
        <div className="sidebar-stat">
          <span className="sidebar-stat-value">{nbSelections}</span>
          <span className="sidebar-stat-label">Selections</span>
        </div>
        <div className="sidebar-stat">
          <span className="sidebar-stat-value">{nbAnalyses}</span>
          <span className="sidebar-stat-label">Analyses</span>
        </div>
        <div className="sidebar-stat">
          <span className="sidebar-stat-value">{nbCoupons}</span>
          <span className="sidebar-stat-label">Coupons</span>
        </div>
      </div>

      {hasExistingItems && (
        <div className="sidebar-section">
          <h3>🔍 Rechercher un match</h3>
          <input
            className="sidebar-search-input"
            type="text"
            placeholder="Équipe, compétition..."
            value={matchFilter}
            onChange={(e) => onMatchFilter(e.target.value)}
            style={{
              width: '100%',
              padding: '10px 12px',
              border: '1px solid #333',
              borderRadius: '6px',
              backgroundColor: '#1a1a1a',
              color: '#fff',
              fontSize: '14px',
              outline: 'none',
              boxSizing: 'border-box'
            }}
          />
        </div>
      )}

      <div className="sidebar-section">
        <h3>🎯 Cote cible</h3>
        <label className="sidebar-checkbox">
          <input
            type="checkbox"
            checked={targetOddsEnabled}
            onChange={(e) => onTargetOddsToggle(e.target.checked)}
          />
          Activer
        </label>
        {targetOddsEnabled && (
          <div className="sidebar-target-value">
            <input
              type="number"
              min={1.5}
              max={50}
              step={0.5}
              value={targetOddsValue}
              onChange={(e) => onTargetOddsValue(parseFloat(e.target.value) || 5)}
            />
            <span className="sidebar-hint">Objectif ~{targetOddsValue}</span>
          </div>
        )}
      </div>

      <div className="sidebar-section">
        <h3>🔄 Options coupon</h3>
        <label className="sidebar-checkbox">
          <input
            type="checkbox"
            checked={multiSelParMatch}
            onChange={(e) => onMultiSelToggle(e.target.checked)}
          />
          Plusieurs selections par match
        </label>
        {multiSelParMatch && (
          <span className="sidebar-hint warning">
            ⚠️ Mode exploration — les coupons peuvent contenir plusieurs selections du meme match.
          </span>
        )}
      </div>

      <div className="sidebar-actions">
        <button className="sidebar-btn-add-captures" onClick={onAddCaptures}>
          📤 Ajouter des captures
        </button>
        {hasExistingItems && (
          <button className="sidebar-btn-reset" onClick={onFullReset}>
            🗑️ Tout effacer
          </button>
        )}
      </div>
    </aside>
  );
};

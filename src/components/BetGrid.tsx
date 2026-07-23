import React, { useState } from 'react';
import { MarketGroup, MarketRow } from '../types';
import './BetGrid.css';

interface Props {
  market: MarketGroup;
  onCoteChange: (uid: string, newCote: number) => void;
  onToggle: (uid: string) => void;
}

/**
 * Cellule de pari individuelle optimisée (React.memo).
 */
const BetCell = React.memo(({ cell, onCoteChange, onToggle }: {
  cell: { selection: string; cote: number; uid: string; included: boolean };
  onCoteChange: (uid: string, newCote: number) => void;
  onToggle: (uid: string) => void;
}) => {
  const [editing, setEditing] = useState(false);
  const [editValue, setEditValue] = useState('');

  const startEdit = () => {
    setEditing(true);
    setEditValue(cell.cote.toString());
  };

  const commitEdit = () => {
    const val = parseFloat(editValue);
    if (!isNaN(val) && val >= 1.01 && val <= 100) {
      onCoteChange(cell.uid, val);
    }
    setEditing(false);
  };

  return (
    <div
      className={`bet-cell ${cell.included ? '' : 'excluded'}`}
      onClick={() => !editing && startEdit()}
    >
      <span
        className="bet-toggle"
        onClick={(e) => { e.stopPropagation(); onToggle(cell.uid); }}
      >
        {cell.included ? '✓' : '✗'}
      </span>
      <span className="bet-sel-label">{cell.selection}</span>
      {editing ? (
        <input
          className="bet-cote-input"
          type="number"
          step="0.01"
          min="1.01"
          max="100"
          value={editValue}
          onChange={(e) => setEditValue(e.target.value)}
          onBlur={commitEdit}
          onKeyDown={(e) => {
            if (e.key === 'Enter') commitEdit();
            if (e.key === 'Escape') setEditing(false);
          }}
          autoFocus
        />
      ) : (
        <span className="bet-cote-value" title="Cliquer pour editer">
          {cell.cote.toFixed(2)}
        </span>
      )}
    </div>
  );
});

BetCell.displayName = 'BetCell';

/**
 * Grille de paris — supporte les marches simples ET combines.
 */
export const BetGrid: React.FC<Props> = ({ market, onCoteChange, onToggle }) => {
  // Pour les marches combines avec colonnes, afficher en grille
  if (market.isCombined && market.columns.length > 0) {
    return (
      <div className="bet-market-card">
        <div className="bet-market-title">{market.marche}</div>

        <div className="bet-combined-grid-wrapper">
          <table className="bet-combined-table">
            <thead>
              <tr>
                <th className="bet-corner-cell">Cible</th>
                {market.columns.map((col, ci) => (
                  <th key={ci} className="bet-col-header">{col}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {market.rows.map((row, ri) => (
                <tr key={ri}>
                  <td className="bet-row-label">{row.cible}</td>
                  {market.columns.map((col, ci) => {
                    const cell = row.cells.find(c => c.selection === col);
                    return (
                      <td key={ci} className={cell && cell.uid ? 'bet-grid-cell' : 'bet-empty-cell'}>
                        {cell && cell.uid ? (
                          <BetCell cell={cell} onCoteChange={onCoteChange} onToggle={onToggle} />
                        ) : (
                          <span className="bet-empty-text">—</span>
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    );
  }

  // Marche simple : affichage en liste plate
  const allCells = market.rows.flatMap(r => r.cells);

  return (
    <div className="bet-market-card">
      <div className="bet-market-title">{market.marche}</div>

      <div className="bet-flat-list">
        {allCells.map(cell => (
          <BetCell
            key={cell.uid}
            cell={cell}
            onCoteChange={onCoteChange}
            onToggle={onToggle}
          />
        ))}
      </div>
    </div>
  );
};

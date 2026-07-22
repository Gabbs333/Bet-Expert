import React from 'react';
import { Analyse1X2Item, AnalyseMultiItem } from '../types';

interface Props {
  analyses1x2: Analyse1X2Item[];
  analysesMulti: AnalyseMultiItem[];
}

function confianceColor(c: string): string {
  if (c === 'eleve') return '#2e7d32';
  if (c === 'moyen') return '#f9a825';
  return '#c62828';
}

export const AnalysisPanel: React.FC<Props> = ({ analyses1x2, analysesMulti }) => {
  if (analyses1x2.length === 0 && analysesMulti.length === 0) return null;

  return (
    <div className="analysis-panel">
      {/* 1X2 */}
      {analyses1x2.length > 0 && (
        <div className="analysis-section">
          <h3>📈 Resultat 1X2</h3>
          {analyses1x2.map((a, i) => (
            <div key={i} className="analysis-1x2-card">
              <div className="analysis-match-name">{a.match}</div>
              <div className="analysis-1x2-probs">
                <div className="analysis-prob">
                  <span className="analysis-prob-label">1</span>
                  <span className="analysis-prob-value">{(a.victoire_domicile * 100).toFixed(0)}%</span>
                </div>
                <div className="analysis-prob">
                  <span className="analysis-prob-label">X</span>
                  <span className="analysis-prob-value">{(a.nul * 100).toFixed(0)}%</span>
                </div>
                <div className="analysis-prob">
                  <span className="analysis-prob-label">2</span>
                  <span className="analysis-prob-value">{(a.victoire_exterieur * 100).toFixed(0)}%</span>
                </div>
                <div className="analysis-prob">
                  <span className="analysis-prob-label" style={{ color: confianceColor(a.confiance) }}>
                    {a.confiance}
                  </span>
                </div>
              </div>
              <details className="analysis-justification">
                <summary>Justification</summary>
                <p>{a.justification}</p>
              </details>
            </div>
          ))}
        </div>
      )}

      {/* Multi-marches */}
      {analysesMulti.length > 0 && (
        <div className="analysis-section">
          <h3>📊 Analyse dense multi-marches</h3>
          {Object.entries(
            analysesMulti.reduce((acc, a) => {
              if (!acc[a.match]) acc[a.match] = {};
              if (!acc[a.match][a.famille]) acc[a.match][a.famille] = [];
              acc[a.match][a.famille].push(a);
              return acc;
            }, {} as Record<string, Record<string, AnalyseMultiItem[]>>)
          ).map(([match, familles]) => (
            <div key={match} className="analysis-match-group">
              <h4>{match}</h4>
              {Object.entries(familles).map(([famille, items]) => (
                <details key={famille} className="analysis-famille">
                  <summary>{famille} — {items.length} estimations</summary>
                  <div className="analysis-multi-grid">
                    {items.map((item, i) => (
                      <div key={i} className="analysis-multi-item">
                        <span className="analysis-multi-label">
                          {item.selection}
                          {item.cible ? ` (${item.cible})` : ''}
                        </span>
                        <span className="analysis-multi-proba">
                          {(item.probabilite * 100).toFixed(0)}%
                        </span>
                      </div>
                    ))}
                  </div>
                </details>
              ))}
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

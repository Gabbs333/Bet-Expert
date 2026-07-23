import React from 'react';
import { CouponResponse } from '../types';

interface Props {
  coupons: CouponResponse[];
  builderSource: string;
}

const profilEmoji: Record<string, string> = {
  prudent: '🛡️',
  equilibre: '⚖️',
  audacieux: '🚀',
};

export const CouponList: React.FC<Props> = ({ coupons, builderSource }) => {
  if (coupons.length === 0) return null;

  return (
    <div className="coupon-section">
      <h3>🎫 Coupons proposes</h3>
      <span className="coupon-builder-source">🤖 {builderSource}</span>

      {coupons.map((c, i) => (
        <div key={i} className="coupon-card">
          <h4>{profilEmoji[c.profil] || ''} Coupon {i + 1} — <strong>{c.profil}</strong></h4>

          {c.avertissement_proba && (
            <div className="coupon-warning">{c.message_avertissement}</div>
          )}

          <div className="coupon-stats">
            <div className="coupon-stat">
              <span className="coupon-stat-label">Cote combinee</span>
              <span className="coupon-stat-value">{c.cote_combinee.toFixed(2)}</span>
            </div>
            <div className="coupon-stat">
              <span className="coupon-stat-label">Probabilite combinee</span>
              <span className="coupon-stat-value">{(c.probabilite_combinee * 100).toFixed(1)}%</span>
            </div>
            <div className="coupon-stat">
              <span className="coupon-stat-label">Value attendue</span>
              <span className="coupon-stat-value">{c.value_coupon.toFixed(3)}</span>
            </div>
            <div className="coupon-stat">
              <span className="coupon-stat-label">Selections</span>
              <span className="coupon-stat-value">{c.nb_selections}</span>
            </div>
          </div>

          <ul className="coupon-selections">
            {c.selections.map((s, si) => (
              <li key={si}>
                <strong>{s.match}</strong>{' '}
                — <span className="coupon-marche">{s.marche}</span>
                {s.cible ? <span className="coupon-cible"> [{s.cible}]</span> : ''}
                : <span className="coupon-selection">{s.selection}</span>
                {' '}@<span className="coupon-cote">{s.cote.toFixed(2)}</span>
              </li>
            ))}
          </ul>
        </div>
      ))}

      <div className="coupon-disclaimer">
        💡 Verifiez ces coupons sur betpawa avant de miser. L'application ne mise jamais automatiquement.
      </div>
    </div>
  );
};

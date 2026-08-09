import React, { useState, useEffect, useRef, useMemo } from 'react';
import { BetGrid } from './components/BetGrid';
import { Sidebar } from './components/Sidebar';
import { AnalysisPanel } from './components/AnalysisPanel';
import { CouponList } from './components/CouponList';
import { ExtractionItem, MatchGroup, AnalyseResponse, DiscoveredMatch, SAFAnalyzeResponse } from './types';
import { groupItems } from './transformer';
import './App.css';

const API_URL = 'http://localhost:8501';
const PAGE_SIZE = 30;

export default function App() {
  // --- Extraction state ---
  const [items, setItems] = useState<ExtractionItem[]>([]);
  const [matches, setMatches] = useState<MatchGroup[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadingDone, setLoadingDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dragOver, setDragOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const statsInputRef = useRef<HTMLInputElement>(null);

  // --- Progression (polling) ---
  const [progress, setProgress] = useState({ processed: 0, total: 0, status: 'idle' as string });
  const progressIntervalRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // --- Analysis state ---
  const [analysing, setAnalysing] = useState(false);
  const [analyseResult, setAnalyseResult] = useState<AnalyseResponse | null>(null);

  // --- Sidebar options ---
  const [targetOddsEnabled, setTargetOddsEnabled] = useState(false);
  const [targetOddsValue, setTargetOddsValue] = useState(5.0);
  const [multiSelParMatch, setMultiSelParMatch] = useState(false);

  // --- Active tab ---
  const [activeTab, setActiveTab] = useState<'confirm' | 'results'>('confirm');

  // --- Pagination ---
  const [page, setPage] = useState(0);
  const [showAll, setShowAll] = useState(false);

  // --- Raw JSON view ---
  const [showRawJson, setShowRawJson] = useState(false);

  // --- Mode ajout de captures ---
  const [addingCaptures, setAddingCaptures] = useState(false);

  // --- Filtering ---
  const [filtering, setFiltering] = useState(false);
  const [matchFilter, setMatchFilter] = useState('');

  // --- SAF State ---
  const [safMode, setSafMode] = useState(false);
  const [safDatePreset, setSafDatePreset] = useState('today');
  const [safRiskProfile, setSafRiskProfile] = useState('equilibre');
  const [safTimezone, setSafTimezone] = useState('Europe/Paris');
  const [safDiscovering, setSafDiscovering] = useState(false);
  const [safAnalyzing, setSafAnalyzing] = useState(false);
  const [safMatchs, setSafMatchs] = useState<DiscoveredMatch[]>([]);
  const [safTimezoneUsed, setSafTimezoneUsed] = useState('Europe/Paris');
  const [safResult, setSafResult] = useState<SAFAnalyzeResponse | null>(null);
  const [safError, setSafError] = useState<string | null>(null);

  // ================================================================
  // Polling de progression pendant l'extraction
  // ================================================================
  useEffect(() => {
    if (loading && !loadingDone) {
      // Demarrer le polling
      const poll = async () => {
        try {
          const resp = await fetch(`${API_URL}/api/extract/progress`);
          if (resp.ok) {
            const p = await resp.json();
            setProgress(p);
            if (p.status === 'done') {
              // Arreter le polling quand c'est fini
              if (progressIntervalRef.current) {
                clearInterval(progressIntervalRef.current);
                progressIntervalRef.current = null;
              }
            }
          }
        } catch {
          // Ignorer les erreurs de polling
        }
      };
      poll(); // Premier appel immediat
      progressIntervalRef.current = setInterval(poll, 800);
    } else {
      // Arreter le polling
      if (progressIntervalRef.current) {
        clearInterval(progressIntervalRef.current);
        progressIntervalRef.current = null;
      }
    }
    return () => {
      if (progressIntervalRef.current) {
        clearInterval(progressIntervalRef.current);
        progressIntervalRef.current = null;
      }
    };
  }, [loading, loadingDone]);

  // ================================================================
  // Propagation & Edition Manuelle
  // ================================================================
  const handleCoteChange = (uid: string, newCote: number) => {
    setItems(prev => prev.map(it => it.uid === uid ? { ...it, cote: newCote } : it));
  };

  const handleToggle = (uid: string) => {
    setItems(prev => prev.map(it => it.uid === uid ? { ...it, included: !it.included } : it));
  };

  const handleDomicileChange = (matchId: string, newDom: string) => {
    setItems(prev => prev.map(it => it.match_id === matchId ? { ...it, equipe_domicile: newDom } : it));
  };

  const handleExterieurChange = (matchId: string, newExt: string) => {
    setItems(prev => prev.map(it => it.match_id === matchId ? { ...it, equipe_exterieur: newExt } : it));
  };

  const handleCompetitionChange = (matchId: string, newComp: string) => {
    setItems(prev => prev.map(it => it.match_id === matchId ? { ...it, competition: newComp } : it));
  };

  useEffect(() => {
    setMatches(groupItems(items));
    if (page * PAGE_SIZE >= matches.length && matches.length > 0) {
      setPage(0);
    }
  }, [items]);

  // --- Paginated matches ---
  const paginatedMatches = useMemo(() => {
    let filtered = matches;
    if (matchFilter) {
      const q = matchFilter.toLowerCase();
      filtered = filtered.filter(m => 
        m.dom.toLowerCase().includes(q) || 
        m.ext.toLowerCase().includes(q) || 
        m.competition.toLowerCase().includes(q)
      );
    }
    if (showAll) return filtered;
    const start = page * PAGE_SIZE;
    return filtered.slice(start, start + PAGE_SIZE);
  }, [matches, page, showAll, matchFilter]);

  const totalPages = Math.max(1, Math.ceil(matches.length / PAGE_SIZE));

  // ================================================================
  // Upload + extraction
  // ================================================================
  const uploadFiles = async (fileList: FileList | File[]) => {
    if (fileList.length === 0) return;
    setLoading(true);
    setLoadingDone(false);
    setError(null);
    setShowRawJson(false);
    setActiveTab('confirm');
    setProgress({ processed: 0, total: fileList.length, status: 'extracting' });

    try {
      const formData = new FormData();
      for (const file of fileList) formData.append('files', file);
      const resp = await fetch(`${API_URL}/api/extract`, { method: 'POST', body: formData });
      if (!resp.ok) throw new Error((await resp.text()) || `Erreur ${resp.status}`);
      const data = await resp.json();
      const extracted: ExtractionItem[] = (data.items || []).map((it: any) => ({ ...it, included: true }));

      // Accumuler avec les items existants (cycles incrementaux)
      setItems(prev => {
        const existingUids = new Set(prev.map(p => p.uid));
        const newItems = extracted.filter((it: ExtractionItem) => !existingUids.has(it.uid));
        return [...prev, ...newItems];
      });
      setLoadingDone(true);
      setAddingCaptures(false);
      setTimeout(() => {
        setLoading(false);
      }, 600);
    } catch (e: any) {
      setError(e.message || 'Erreur extraction');
      setLoading(false);
    }
  };

  // ================================================================
  // Supprimer invalides
  // ================================================================
  const handleFilterInvalid = async () => {
    const includedItems = items.filter(it => it.included);
    if (includedItems.length === 0) return;
    setFiltering(true);
    setError(null);
    try {
      const resp = await fetch(`${API_URL}/api/filter-invalid`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ items: includedItems }),
      });
      if (!resp.ok) throw new Error((await resp.text()) || `Erreur ${resp.status}`);
      const data = await resp.json();
      const acceptedUids = new Set((data.items || []).map((it: any) => it.uid));
      const removedCount = includedItems.length - acceptedUids.size;
      setItems(prev => prev.filter(it => !it.included || acceptedUids.has(it.uid)));
      if (removedCount > 0) {
        setError(`🧹 ${removedCount} item(s) invalide(s) supprime(s)`);
      } else {
        setError('✅ Aucun item invalide detecte.');
      }
    } catch (e: any) {
      setError(e.message || 'Erreur filtrage');
    } finally {
      setFiltering(false);
    }
  };

  // ================================================================
  // Drag & drop
  // ================================================================
  const handleDragOver = (e: React.DragEvent) => { e.preventDefault(); setDragOver(true); };
  const handleDragLeave = (e: React.DragEvent) => { e.preventDefault(); setDragOver(false); };
  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault(); setDragOver(false);
    if (e.dataTransfer.files.length > 0) uploadFiles(e.dataTransfer.files);
  };
  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files?.length) { uploadFiles(e.target.files); e.target.value = ''; }
  };

  // --- Upload stats ---
  const [statsUploading, setStatsUploading] = useState(false);
  const handleStatsUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    if (!e.target.files?.length) return;
    setStatsUploading(true);
    try {
      const formData = new FormData();
      for (const file of e.target.files) formData.append('files', file);
      const resp = await fetch(`${API_URL}/api/stats`, { method: 'POST', body: formData });
      if (resp.ok) {
        const data = await resp.json();
        setError(`📊 ${data.length} stats enregistrées. Lancez l'analyse.`);
      } else {
        setError('Erreur extraction stats');
      }
    } catch {
      setError('Erreur upload stats');
    } finally {
      setStatsUploading(false);
      e.target.value = '';
    }
  };

  // ================================================================
  // Analyse
  // ================================================================
  const handleAnalyse = async () => {
    const includedItems = items.filter(it => it.included);
    if (includedItems.length === 0) { setError('Aucune selection active.'); return; }
    setAnalysing(true); setError(null);
    try {
      const resp = await fetch(`${API_URL}/api/analyze`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ items: includedItems, target_odds_enabled: targetOddsEnabled, target_odds_value: targetOddsValue, multi_sel_par_match: multiSelParMatch }),
      });
      if (!resp.ok) throw new Error((await resp.text()) || `Erreur ${resp.status}`);
      setAnalyseResult(await resp.json());
      setActiveTab('results');
    } catch (e: any) {
      setError(e.message || 'Erreur analyse');
    } finally { setAnalysing(false); }
  };

  const handleAddCaptures = () => {
    setAddingCaptures(true);
    setActiveTab('confirm');
    setPage(0);
    setShowAll(false);
    setShowRawJson(false);
    setError(null);
    // Si le drop zone est deja visible (matches.length === 0), cliquer sur l'input file
    setTimeout(() => {
      fileInputRef.current?.click();
    }, 150);
  };

  const handleFullReset = async () => {
    setItems([]); setMatches([]); setAnalyseResult(null); setError(null);
    setActiveTab('confirm'); setPage(0); setShowAll(false); setShowRawJson(false);
    setProgress({ processed: 0, total: 0, status: 'idle' });
    setAddingCaptures(false);
    setLoading(false);
    setLoadingDone(false);
    // Reinitialiser le backend — attendre la confirmation
    try {
      await fetch(`${API_URL}/api/reset`, { method: 'POST' });
    } catch { /* ignore */ }
  };

  // Reset backend au chargement de la page
  useEffect(() => {
    handleFullReset();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const nbSelections = items.filter(i => i.included).length;
  const nbTotal = items.length;
  const nbAnalyses = (analyseResult?.analyses_1x2.length || 0) + (analyseResult?.analyses_multi.length || 0);
  const nbCoupons = analyseResult?.coupons.length || 0;

  // ================================================================
  // SAF — Discovery & Analyse
  // ================================================================
  const handleSAFDiscover = async () => {
    setSafDiscovering(true); setSafError(null); setSafMatchs([]); setSafResult(null);
    try {
      const resp = await fetch(`${API_URL}/api/discover`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ date_preset: safDatePreset, max_matches: 100, timezone: safTimezone }),
      });
      if (!resp.ok) throw new Error((await resp.json()).detail || 'Erreur découverte');
      const data = await resp.json();
      setSafMatchs(data.matches || []);
      setSafTimezoneUsed(data.timezone || safTimezone);
    } catch (e: any) {
      setSafError(e.message);
    } finally {
      setSafDiscovering(false);
    }
  };

  const handleSAFAnalyze = async () => {
    if (safMatchs.length === 0) return;
    setSafAnalyzing(true); setSafError(null);
    try {
      const resp = await fetch(`${API_URL}/api/analyze-saf`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          matches: safMatchs,
          target_odds_enabled: targetOddsEnabled,
          target_odds_value: targetOddsValue,
          risk_profile: safRiskProfile,
        }),
      });
      if (!resp.ok) throw new Error((await resp.json()).detail || 'Erreur analyse SAF');
      const data: SAFAnalyzeResponse = await resp.json();
      setSafResult(data);
      setActiveTab('results');
    } catch (e: any) {
      setSafError(e.message);
    } finally {
      setSafAnalyzing(false);
    }
  };

  return (
    <div className="app-layout">
      <Sidebar
        nbSelections={nbSelections} nbAnalyses={nbAnalyses} nbCoupons={nbCoupons}
        targetOddsEnabled={targetOddsEnabled} targetOddsValue={targetOddsValue}
        multiSelParMatch={multiSelParMatch}
        matchFilter={matchFilter}
        onMatchFilter={setMatchFilter}
        onTargetOddsToggle={setTargetOddsEnabled} onTargetOddsValue={setTargetOddsValue}
        onMultiSelToggle={setMultiSelParMatch}
        onAddCaptures={handleAddCaptures} onFullReset={handleFullReset}
        hasExistingItems={items.length > 0}
      />

      <div className="app-main-area">
        <header className="app-header">
          <h1>⚽ Le Parieur de Luxe</h1>
          <div className="app-header-actions">
            <div className="app-tabs">
              <button className={`app-tab ${activeTab === 'confirm' ? 'active' : ''}`} onClick={() => setActiveTab('confirm')}>📋 Confirmation</button>
              <button className={`app-tab ${activeTab === 'results' ? 'active' : ''}`} onClick={() => setActiveTab('results')} disabled={!analyseResult}>📊 Resultats</button>
            </div>
            <button className="btn-upload" onClick={() => fileInputRef.current?.click()} disabled={loading}>
              {loading ? '⏳ Extraction en cours...' : '📤 Upload captures'}
            </button>
            <button className="btn-upload btn-stats" onClick={() => statsInputRef.current?.click()} disabled={statsUploading}>
              {statsUploading ? '⏳ Stats...' : '📊 Stats'}
            </button>
            <input ref={fileInputRef} type="file" accept="image/*" multiple style={{ display: 'none' }} onChange={handleFileSelect} />
            <input ref={statsInputRef} type="file" accept="image/*" multiple style={{ display: 'none' }} onChange={handleStatsUpload} />
          </div>
        </header>

        {/* Barre de progression avec pourcentage et compteur */}
        {loading && (
          <div className="global-progress-bar">
            <div className={`progress-bar ${loadingDone ? 'done' : ''}`}>
              <div
                className="progress-fill"
                style={{
                  width: progress.total > 0
                    ? `${Math.round((progress.processed / progress.total) * 100)}%`
                    : '0%',
                }}
              />
            </div>
            <span className="global-progress-text">
              {loadingDone
                ? `✅ Extraction terminee ! ${progress.processed}/${progress.total} images`
                : progress.total > 0
                  ? `🔍 Extraction en cours... ${progress.processed}/${progress.total} images (${Math.round((progress.processed / progress.total) * 100)}%)`
                  : '🔍 Extraction en cours... Analyse des images par l\'IA...'}
            </span>
          </div>
        )}

        {error && <div className="error-banner" onClick={() => setError(null)}>{error} (cliquer pour fermer)</div>}

        {/* SAF — Mode découverte automatique */}
        <div className="saf-toggle-bar">
          <button 
            className={`btn-mode ${safMode ? 'active' : ''}`}
            onClick={() => { setSafMode(!safMode); if (!safMode) setActiveTab('confirm'); }}
          >
            {safMode ? '📸 Mode Capture (BetPawa)' : '🔍 Mode Découverte SAF'}
          </button>
          {safMode && <span className="saf-badge">Nouveau — Analyse automatique</span>}
        </div>

        {safMode && (
          <div className="saf-panel">
            <div className="saf-controls">
              <div className="saf-control-group">
                <label>📅 Période</label>
                <select value={safDatePreset} onChange={e => setSafDatePreset(e.target.value)}>
                  <option value="today">Aujourd'hui</option>
                  <option value="tomorrow">Demain</option>
                  <option value="week">Cette semaine</option>
                  <option value="weekend">Ce week-end</option>
                </select>
              </div>
              <div className="saf-control-group">
                <label>🕐 Fuseau horaire</label>
                <select value={safTimezone} onChange={e => setSafTimezone(e.target.value)}>
                  <option value="Europe/Paris">🇫🇷 Paris (UTC+2)</option>
                  <option value="Africa/Douala">🇨🇲 Douala (UTC+1)</option>
                  <option value="Africa/Lagos">🇳🇬 Lagos (UTC+1)</option>
                  <option value="Africa/Abidjan">🇨🇮 Abidjan (UTC+0)</option>
                  <option value="Africa/Nairobi">🇰🇪 Nairobi (UTC+3)</option>
                  <option value="Europe/London">🇬🇧 Londres (UTC+1)</option>
                </select>
              </div>
              <div className="saf-control-group">
                <label>🎯 Profil de risque</label>
                <select value={safRiskProfile} onChange={e => setSafRiskProfile(e.target.value)}>
                  <option value="prudent">🛡️ Prudent (CSI &gt; 79)</option>
                  <option value="equilibre">⚖️ Équilibré (CSI &gt; 60)</option>
                  <option value="audacieux">🚀 Audacieux (CSI &gt; 60)</option>
                </select>
              </div>
              <button 
                className="btn-saf-discover" 
                onClick={handleSAFDiscover}
                disabled={safDiscovering}
              >
                {safDiscovering ? '🔍 Recherche en cours...' : '🔍 Découvrir les matchs'}
              </button>
            </div>

            {safError && <div className="error-banner" onClick={() => setSafError(null)}>{safError} (cliquer pour fermer)</div>}

            {safMatchs.length > 0 && (
              <>
                <div className="saf-matches-header">
                  <span><strong>{safMatchs.length}</strong> matchs découverts · 🕐 {safTimezoneUsed}</span>
                  <button 
                    className="btn-analyse saf-analyse-btn" 
                    onClick={handleSAFAnalyze} 
                    disabled={safAnalyzing}
                  >
                    {safAnalyzing ? '⏳ Analyse SAF en cours...' : `🚀 Lancer l'analyse SAF (${safMatchs.length} matchs)`}
                  </button>
                </div>
                <div className="saf-matches-grid">
                  {safMatchs.map((m, i) => (
                    <div key={i} className="saf-match-card">
                      <div className="saf-match-teams">
                        <span className="saf-team home">{m.equipe_domicile}</span>
                        <span className="saf-vs">vs</span>
                        <span className="saf-team away">{m.equipe_exterieur}</span>
                      </div>
                      <div className="saf-match-meta">
                        <span>🏆 {m.competition || '?'}</span>
                        <span>🕐 {m.coup_envoi || m.date}</span>
                      </div>
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>
        )}

        {/* Tab: Confirmation */}
        {activeTab === 'confirm' && (
          <div className="tab-content">
            {/* Drop zone visible quand pas de matchs OU en mode ajout (mais pas pendant l'extraction) */}
            {(matches.length === 0 || addingCaptures) && !loading && (
              <div className={`drop-zone ${dragOver ? 'drag-over' : ''}`} onDragOver={handleDragOver} onDragLeave={handleDragLeave} onDrop={handleDrop} onClick={(e) => { e.stopPropagation(); fileInputRef.current?.click(); }}>
                <div className="drop-zone-content">
                  <span className="drop-zone-icon">📸</span>
                  <p>{addingCaptures ? 'Ajoutez des captures supplementaires' : 'Glissez vos captures BetPawa ici'}</p>
                  <p className="drop-zone-hint">ou cliquez pour parcourir (PNG, JPEG)</p>
                </div>
              </div>
            )}
            {/* Upload button toujours visible quand on est en mode ajout et que le drop zone est masque par loading=false */}
            {addingCaptures && loading && (
              <div style={{ textAlign: 'center', padding: '12px', color: '#888' }}>
                ⏳ Extraction en cours, vous pourrez ajouter plus de captures apres...
              </div>
            )}

            {matches.length > 0 && (
              <>
                <div className="stats-bar">
                  <span><strong>{matches.length}</strong> match(s)</span>
                  <span><strong>{nbSelections}</strong> / {nbTotal} selections actives</span>
                  {totalPages > 1 && !showAll && (
                    <span style={{ color: '#e65100', fontWeight: 600 }}>
                      ⚠️ Page {page + 1}/{totalPages} — {matches.length} matchs au total
                    </span>
                  )}
                  <span style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
                    {totalPages > 1 && (
                      <button className="btn-sm" onClick={() => setShowAll(!showAll)}>
                        {showAll ? '📄 Paginer' : '📋 Tout afficher'}
                      </button>
                    )}
                    <button className="btn-sm" onClick={handleFilterInvalid} disabled={filtering}>
                      {filtering ? '⏳ Filtrage...' : '🧹 Supprimer invalides'}
                    </button>
                    <button className="btn-sm" onClick={() => setShowRawJson(!showRawJson)}>
                      {showRawJson ? '📋 Vue grille' : '{ } JSON brut'}
                    </button>
                  </span>
                </div>

                {/* Notification de pagination */}
                {!showAll && totalPages > 1 && (
                  <div className="pagination-notice">
                    📋 {matches.length} matchs extraits — Affichage page {page + 1}/{totalPages} ({paginatedMatches.length} matchs visibles).
                    <button className="btn-link" onClick={() => setShowAll(true)}>Tout afficher</button>
                  </div>
                )}

                {/* Raw JSON view */}
                {showRawJson && (
                  <div className="raw-json-panel">
                    <pre>{JSON.stringify(items.filter(i => i.included), null, 2)}</pre>
                  </div>
                )}

                {/* Grid view */}
                {!showRawJson && (
                  <main className="app-main">
                    {paginatedMatches.map(match => (
                      <div key={match.match_id} className="match-section">
                        {/* Match header editeur */}
                        <div className="match-header edit-mode">
                          <div className="match-title-inputs">
                            <input
                              className="match-edit-input"
                              type="text"
                              value={match.dom}
                              onChange={(e) => handleDomicileChange(match.match_id, e.target.value)}
                              placeholder="Equipe Domicile"
                              title="Modifier l'equipe domicile"
                            />
                            <span className="match-vs-sep">vs</span>
                            <input
                              className="match-edit-input"
                              type="text"
                              value={match.ext}
                              onChange={(e) => handleExterieurChange(match.match_id, e.target.value)}
                              placeholder="Equipe Exterieure"
                              title="Modifier l'equipe exterieure"
                            />
                          </div>
                          
                          <div className="match-meta-inputs">
                            <span className="match-meta-label">🏆 Competition :</span>
                            <input
                              className="match-competition-input"
                              type="text"
                              value={match.competition === 'Non visible' ? '' : match.competition}
                              onChange={(e) => handleCompetitionChange(match.match_id, e.target.value)}
                              placeholder="Inserer la competition (ex: Premier League)"
                              title="Saisir la competition manuellement (Tres essentiel)"
                            />
                            {match.coup_envoi && match.coup_envoi !== 'Non visible' && (
                              <span className="match-meta">🕐 {match.coup_envoi}</span>
                            )}
                          </div>
                        </div>
                        
                        {match.markets.map((market, mi) => (
                          <BetGrid key={mi} market={market} onCoteChange={handleCoteChange} onToggle={handleToggle} />
                        ))}
                      </div>
                    ))}

                    {/* Pagination */}
                    {!showAll && totalPages > 1 && (
                      <div className="pagination">
                        <button disabled={page === 0} onClick={() => setPage(p => p - 1)}>◀ Precedent</button>
                        <span>Page {page + 1} / {totalPages} ({matches.length} matchs)</span>
                        <button disabled={page >= totalPages - 1} onClick={() => setPage(p => p + 1)}>Suivant ▶</button>
                      </div>
                    )}
                  </main>
                )}

                <div className="analyse-bar">
                  <button className="btn-analyse" onClick={handleAnalyse} disabled={analysing || nbSelections === 0}>
                    {analysing ? '⏳ Analyse en cours...' : `✅ Confirmer & Lancer l'analyse (${nbSelections} selections)`}
                  </button>
                </div>
              </>
            )}
          </div>
        )}

        {/* Tab: Results */}
        {activeTab === 'results' && (analyseResult || safResult) && (
          <div className="tab-content">
            {/* === SAF Scores (SAF mode uniquement) === */}
            {safResult?.saf_scores && safResult.saf_scores.length > 0 && (
              <div className="saf-scores-panel">
                <h3>🧬 Scores SAF — Sportsbet Analytics Framework</h3>
                <p className="saf-scores-subtitle">
                  CSI (Clarity Selection Index) /85 · SAF Score® /100 · SCI (Confidence) · VSI (Variance) · Contexte
                </p>
                <div className="saf-scores-grid">
                  {safResult.saf_scores.map((s, i) => {
                    const safVal = s.saf_score || 0;
                    const csiVal = s.csi || 0;
                    const tier = safVal >= 80 ? 'premium' : safVal >= 65 ? 'good' : 'watch';
                    const decisionLabel = s.saf_decision === 'selection_forte' ? '⭐ FORTE' :
                      s.saf_decision === 'selection' ? '✅ SELECT' :
                      s.saf_decision === 'surveillance' ? '👁 WATCH' : '❌ SKIP';
                    return (
                    <div key={i} className={`saf-score-card ${tier}`}>
                      <div className="saf-score-match">{s.match}</div>
                      <div className="saf-score-values">
                        <div className="saf-score-main">
                          <span className="saf-score-big">{safVal.toFixed(0)}</span>
                          <span className="saf-score-label">SAF Score®</span>
                        </div>
                        <div className="saf-score-details">
                          <div className="saf-detail-row">
                            <span className="saf-detail-label">CSI</span>
                            <span className="saf-detail-val">{csiVal.toFixed(0)}/85</span>
                          </div>
                          <div className="saf-detail-row">
                            <span className="saf-detail-label">SCI</span>
                            <span className="saf-detail-val">{s.sci?.toFixed(0) || '-'}%</span>
                          </div>
                          <div className="saf-detail-row">
                            <span className="saf-detail-label">Contexte</span>
                            <span className="saf-detail-val">{s.context_score?.toFixed(0) || '-'}</span>
                          </div>
                          <div className="saf-detail-row">
                            <span className="saf-detail-label">VSI</span>
                            <span className="saf-detail-val">{s.vsi?.toFixed(0) || '-'}</span>
                          </div>
                          <div className="saf-detail-row">
                            <span className="saf-detail-label">Données</span>
                            <span className="saf-detail-val">{s.data_quality?.toFixed(0) || '-'}/100</span>
                          </div>
                        </div>
                      </div>
                      <div className={`saf-decision-badge ${tier}`}>{decisionLabel}</div>
                    </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* === Analyses (visibles pour les deux modes) === */}
            <AnalysisPanel
              analyses1x2={safResult?.analyses_1x2 || analyseResult?.analyses_1x2 || []}
              analysesMulti={safResult?.analyses_multi || analyseResult?.analyses_multi || []}
            />

            {/* === Coupons (visibles pour les deux modes) === */}
            <CouponList
              coupons={safResult?.coupons || analyseResult?.coupons || []}
              builderSource={safResult?.builder_source || analyseResult?.builder_source || ''}
            />
          </div>
        )}
        {activeTab === 'results' && !analyseResult && !safResult && (
          <div className="tab-content"><div className="empty-state"><p>Aucun resultat. Lancez l'analyse depuis l'onglet Confirmation.</p></div></div>
        )}
      </div>
    </div>
  );
}

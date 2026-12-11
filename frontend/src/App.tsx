import React, { useEffect, useState } from 'react';
import { api } from './api';
import { BacktestLabView } from './components/BacktestLabView';
import { JarvisNucleusShieldView } from './components/JarvisNucleusShieldView';
import { PortfolioExitCenter } from './components/PortfolioExitCenter';
import { ScreenerView } from './components/ScreenerView';
import { StockDeepDiveView } from './components/StockDeepDiveView';
import type { EngineMode, OverviewResponse, ScreenerRow, ValuePreset } from './types';

type ActiveTab = 'screener' | 'deepdive' | 'portfolio' | 'backtest' | 'nucleus';

export function App() {
  const [tab, setTab] = useState<ActiveTab>('screener');
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [asOfDate, setAsOfDate] = useState<string>('');

  // Screener Filters
  const [mode, setMode] = useState<EngineMode>('resonance');
  const [preset, setPreset] = useState<ValuePreset>('COMPOSITE_ALPHA');
  const [sector, setSector] = useState<string>('ALL');
  const [onlyForensicPass, setOnlyForensicPass] = useState<boolean>(false);
  const [onlyActionable, setOnlyActionable] = useState<boolean>(false);
  const [minMarketCap, setMinMarketCap] = useState<number>(200_000_000);
  const [minDollarVol, setMinDollarVol] = useState<number>(1_000_000);
  const [rows, setRows] = useState<ScreenerRow[]>([]);
  const [screenerLoading, setScreenerLoading] = useState<boolean>(true);
  const [selectedTicker, setSelectedTicker] = useState<string>('KLAC');

  // Live Fetch State
  const [fetchBusy, setFetchBusy] = useState(false);
  const [fetchMessage, setFetchMessage] = useState<string | null>(null);

  // Settings Modal State
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [provMode, setProvMode] = useState('seed_and_yfinance');
  const [equityInput, setEquityInput] = useState(100000);
  const [fmpKey, setFmpKey] = useState('');
  const [eodhdKey, setEodhdKey] = useState('');
  const [polyKey, setPolyKey] = useState('');
  const [configuredKeys, setConfiguredKeys] = useState<Record<string, string>>({});

  const refreshOverview = async (targetDate?: string) => {
    const ov = await api.getOverview(targetDate);
    setOverview(ov);
    if (!targetDate && !asOfDate) {
      setAsOfDate(ov.as_of_date);
    }
    return ov;
  };

  const refreshScreener = async (targetDate?: string) => {
    setScreenerLoading(true);
    try {
      const res = await api.getScreener({
        mode,
        preset,
        sector,
        as_of_date: targetDate ?? (asOfDate || undefined),
        only_forensic_pass: onlyForensicPass,
        only_actionable: onlyActionable,
        min_market_cap: minMarketCap,
        min_dollar_vol: minDollarVol,
      });
      setRows(res.rows);
      if (res.rows.length > 0 && !res.rows.some((r) => r.ticker === selectedTicker)) {
        setSelectedTicker(res.rows[0].ticker);
      }
    } finally {
      setScreenerLoading(false);
    }
  };

  useEffect(() => {
    refreshOverview().then((ov) => {
      setAsOfDate(ov.as_of_date);
      setEquityInput(ov.risk_manager.account_equity);
    });
  }, []);

  useEffect(() => {
    if (!asOfDate) return;
    refreshOverview(asOfDate).catch(() => {});
    refreshScreener(asOfDate).catch(() => {});
  }, [mode, preset, sector, asOfDate, onlyForensicPass, onlyActionable, minMarketCap, minDollarVol]);

  const handleSelectTicker = (ticker: string) => {
    setSelectedTicker(ticker);
    setTab('deepdive');
  };

  const handleFetchTickers = async (tickers: string[]) => {
    setFetchBusy(true);
    setFetchMessage(null);
    try {
      const res = await api.fetchLiveTickers(tickers);
      const summary = (res.results || [])
        .map((r: any) => `${r.ticker}: ${r.success ? '✓' : '✗'} ${r.message}`)
        .join(' | ');
      setFetchMessage(summary);
      const ov = await refreshOverview();
      setAsOfDate(ov.as_of_date);
      await refreshScreener(ov.as_of_date);
    } catch (e: any) {
      setFetchMessage(`即時抓取失敗：${e.message}`);
    } finally {
      setFetchBusy(false);
    }
  };

  const handleOpenSettings = async () => {
    const cfg = await api.getProviderSettings();
    setProvMode(cfg.active_provider || 'seed_and_yfinance');
    setEquityInput(cfg.account_equity || 100000);
    setConfiguredKeys(cfg.configured_keys || {});
    setSettingsOpen(true);
  };

  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    await api.saveProviderSettings({
      active_provider: provMode,
      account_equity: equityInput,
      api_keys: { fmp: fmpKey, eodhd: eodhdKey, polygon: polyKey },
    });
    setSettingsOpen(false);
    await refreshOverview(asOfDate || undefined);
    await refreshScreener(asOfDate || undefined);
  };

  const allTickers = rows.length > 0 ? rows.map((r) => r.ticker) : [selectedTicker];

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-block">
          <div className="brand-mark">QDE</div>
          <div>
            <div className="brand-title">Quant Dual-Engine</div>
            <div className="brand-subtitle">Empirical Value × Superperformance MM VCP</div>
          </div>
        </div>

        <nav className="main-nav" aria-label="主功能導覽">
          <button
            id="nav-tab-nucleus"
            type="button"
            className={`nav-tab ${tab === 'nucleus' ? 'active' : ''}`}
            onClick={() => setTab('nucleus')}
          >
            J.A.R.V.I.S. 掃描 &amp; 風控
          </button>
          <button
            id="nav-tab-screener"
            type="button"
            className={`nav-tab ${tab === 'screener' ? 'active' : ''}`}
            onClick={() => setTab('screener')}
          >
            雙引擎選股矩陣
          </button>
          <button
            id="nav-tab-deepdive"
            type="button"
            className={`nav-tab ${tab === 'deepdive' ? 'active' : ''}`}
            onClick={() => setTab('deepdive')}
          >
            單股估值與 VCP 分析 ({selectedTicker})
          </button>
          <button
            id="nav-tab-portfolio"
            type="button"
            className={`nav-tab ${tab === 'portfolio' ? 'active' : ''}`}
            onClick={() => setTab('portfolio')}
          >
            持倉與出貨監控
            {overview && overview.unacknowledged_alerts_count > 0 && (
              <span className="nav-count">{overview.unacknowledged_alerts_count}</span>
            )}
          </button>
          <button
            id="nav-tab-backtest"
            type="button"
            className={`nav-tab ${tab === 'backtest' ? 'active' : ''}`}
            onClick={() => setTab('backtest')}
          >
            Walk-Forward 回測實驗室
          </button>
        </nav>

        {overview && (
          <div className="topbar-meta">
            <div className="meta-pill">
              <span>PIT Date</span>
              <strong>{overview.as_of_date}</strong>
            </div>
            <div className="meta-pill">
              <span>Equity</span>
              <strong>${overview.risk_manager.account_equity.toLocaleString()}</strong>
            </div>
            <div className="meta-pill">
              <span>MM Risk Tier</span>
              <strong className="text-sapphire">{overview.risk_manager.risk_tier_pct}%</strong>
            </div>
          </div>
        )}
      </header>

      <main className="main-content">
        {tab === 'screener' && overview && (
          <div className="kpi-strip">
            <div className="kpi-card">
              <div className="kpi-label">雙引擎共振 (Prime Resonance)</div>
              <div className="kpi-value text-jade">{overview.prime_resonance_count}</div>
              <div className="kpi-sub">通過法證排雷 + 折價 + Stage 2 + VCP</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">價值買入區 (Actionable Value)</div>
              <div className="kpi-value text-sapphire">{overview.value_actionable_count}</div>
              <div className="kpi-sub">現價 ≤ IV_Base × (1 − MoS)</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">MM 突破就緒 (Stage 2 + VCP)</div>
              <div className="kpi-value">{overview.mm_vcp_ready_count}</div>
              <div className="kpi-sub">8 項均線多頭 + RS ≥ 70 + VCP ≥ 60</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">法證硬性否決 (Traps Vetoed)</div>
              <div className="kpi-value text-crimson">{overview.forensic_rejected_count}</div>
              <div className="kpi-sub">M-Score / Altman Z / Sloan 攔截</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">行業專用分流 (Sector Routed)</div>
              <div className="kpi-value" style={{ color: 'var(--accent-cyan)' }}>{overview.sector_routed_count}</div>
              <div className="kpi-sub">Financials / REITs / Utilities</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">待確認出貨警報</div>
              <div className={`kpi-value ${overview.unacknowledged_alerts_count > 0 ? 'text-amber' : 'text-jade'}`}>
                {overview.unacknowledged_alerts_count}
              </div>
              <div className="kpi-sub">共 {overview.open_positions_count} 筆監控持倉</div>
            </div>
          </div>
        )}

        {tab === 'screener' && (
          <ScreenerView
            mode={mode}
            onModeChange={setMode}
            preset={preset}
            onPresetChange={setPreset}
            sector={sector}
            onSectorChange={setSector}
            asOfDate={asOfDate}
            availableDates={overview?.available_dates || []}
            onAsOfDateChange={setAsOfDate}
            onlyForensicPass={onlyForensicPass}
            onOnlyForensicPassChange={setOnlyForensicPass}
            onlyActionable={onlyActionable}
            onOnlyActionableChange={setOnlyActionable}
            minMarketCap={minMarketCap}
            onMinMarketCapChange={setMinMarketCap}
            minDollarVol={minDollarVol}
            onMinDollarVolChange={setMinDollarVol}
            rows={rows}
            loading={screenerLoading}
            onSelectTicker={handleSelectTicker}
            onFetchTickers={handleFetchTickers}
            fetchBusy={fetchBusy}
            fetchMessage={fetchMessage}
            onOpenSettings={handleOpenSettings}
          />
        )}

        {tab === 'deepdive' && (
          <StockDeepDiveView
            ticker={selectedTicker}
            availableTickers={allTickers}
            asOfDate={asOfDate}
            defaultEquity={overview?.risk_manager.account_equity || 100000}
            defaultRiskTier={overview?.risk_manager.current_risk_tier || 0.01}
            onSelectTicker={setSelectedTicker}
            onBackToScreener={() => setTab('screener')}
            onPositionAdded={async () => {
              await refreshOverview(asOfDate || undefined);
            }}
          />
        )}

        {tab === 'portfolio' && (
          <PortfolioExitCenter
            onSelectTicker={handleSelectTicker}
            onPortfolioChanged={async () => {
              await refreshOverview(asOfDate || undefined);
            }}
          />
        )}

        {tab === 'backtest' && <BacktestLabView />}

        {tab === 'nucleus' && (
          <JarvisNucleusShieldView
            onSelectTicker={handleSelectTicker}
            onDataRefreshed={async () => {
              await refreshOverview(asOfDate || undefined);
              await refreshScreener(asOfDate || undefined);
            }}
          />
        )}
      </main>

      {settingsOpen && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="資料供應商與帳戶設定">
          <form className="modal-card" onSubmit={handleSaveSettings}>
            <div className="panel-header">
              <h2 className="panel-title">資料介接層（MarketDataProvider）與帳戶淨值設定</h2>
              <button type="button" className="btn" onClick={() => setSettingsOpen(false)}>
                關閉
              </button>
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div>
                <label htmlFor="cfg-provider" className="kpi-label" style={{ display: 'block' }}>
                  資料供應商模式
                </label>
                <select
                  id="cfg-provider"
                  className="select"
                  style={{ width: '100%' }}
                  value={provMode}
                  onChange={(e) => setProvMode(e.target.value)}
                >
                  <option value="seed_and_yfinance">免 API Key 開箱即用（Yahoo Finance + 本地 PIT 驗證庫）</option>
                  <option value="fmp">Financial Modeling Prep (FMP PIT 財報公開日)</option>
                  <option value="eodhd">EODHD Fundamentals &amp; EOD</option>
                  <option value="polygon">Polygon.io Equities</option>
                </select>
              </div>
              <div>
                <label htmlFor="cfg-equity" className="kpi-label" style={{ display: 'block' }}>
                  帳戶基準淨值 (USD)
                </label>
                <input
                  id="cfg-equity"
                  type="number"
                  className="input mono"
                  style={{ width: '100%' }}
                  value={equityInput}
                  onChange={(e) => setEquityInput(Number(e.target.value) || 100000)}
                />
              </div>
              <div>
                <label htmlFor="cfg-fmp" className="kpi-label" style={{ display: 'block' }}>
                  FMP API Key ({configuredKeys.fmp || '未設定'})
                </label>
                <input
                  id="cfg-fmp"
                  type="password"
                  className="input mono"
                  style={{ width: '100%' }}
                  placeholder="可留空"
                  value={fmpKey}
                  onChange={(e) => setFmpKey(e.target.value)}
                />
              </div>
              <div>
                <label htmlFor="cfg-eodhd" className="kpi-label" style={{ display: 'block' }}>
                  EODHD API Key ({configuredKeys.eodhd || '未設定'})
                </label>
                <input
                  id="cfg-eodhd"
                  type="password"
                  className="input mono"
                  style={{ width: '100%' }}
                  placeholder="可留空"
                  value={eodhdKey}
                  onChange={(e) => setEodhdKey(e.target.value)}
                />
              </div>
              <div>
                <label htmlFor="cfg-poly" className="kpi-label" style={{ display: 'block' }}>
                  Polygon API Key ({configuredKeys.polygon || '未設定'})
                </label>
                <input
                  id="cfg-poly"
                  type="password"
                  className="input mono"
                  style={{ width: '100%' }}
                  placeholder="可留空"
                  value={polyKey}
                  onChange={(e) => setPolyKey(e.target.value)}
                />
              </div>
            </div>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 18 }}>
              <button type="button" className="btn" onClick={() => setSettingsOpen(false)}>
                取消
              </button>
              <button id="btn-save-settings" type="submit" className="btn btn-primary">
                儲存設定並重算評分
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}

export default App;

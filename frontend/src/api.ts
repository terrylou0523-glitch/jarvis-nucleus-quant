import type {
  BacktestResponse,
  EngineMode,
  OverviewResponse,
  PortfolioResponse,
  ScreenerRow,
  StockDeepDiveResponse,
  ValuePreset,
} from './types';

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json', ...(options?.headers || {}) },
    ...options,
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || `HTTP ${res.status}`);
  }
  return res.json();
}

export const api = {
  getOverview: (asOfDate?: string) =>
    request<OverviewResponse>(`/api/overview${asOfDate ? `?as_of_date=${encodeURIComponent(asOfDate)}` : ''}`),

  getScreener: (params: {
    mode: EngineMode;
    preset: ValuePreset;
    sector: string;
    as_of_date?: string;
    only_forensic_pass: boolean;
    only_actionable: boolean;
    min_market_cap: number;
    min_dollar_vol: number;
  }) => {
    const q = new URLSearchParams({
      mode: params.mode,
      preset: params.preset,
      sector: params.sector,
      only_forensic_pass: String(params.only_forensic_pass),
      only_actionable: String(params.only_actionable),
      min_market_cap: String(params.min_market_cap),
      min_dollar_vol: String(params.min_dollar_vol),
    });
    if (params.as_of_date) q.set('as_of_date', params.as_of_date);
    return request<{ as_of_date: string; count: number; rows: ScreenerRow[] }>(`/api/screener?${q.toString()}`);
  },

  getStockDeepDive: (ticker: string, asOfDate?: string) =>
    request<StockDeepDiveResponse>(
      `/api/stocks/${encodeURIComponent(ticker)}${asOfDate ? `?as_of_date=${encodeURIComponent(asOfDate)}` : ''}`
    ),

  simulateValuation: (payload: {
    ticker: string;
    as_of_date?: string;
    hurdle_rate: number;
    terminal_g: number;
    mos: number;
    custom_price?: number;
  }) => request<Record<string, any>>('/api/valuation/simulate', { method: 'POST', body: JSON.stringify(payload) }),

  computeTradePlan: (payload: {
    equity: number;
    pivot: number;
    last_low: number;
    atr14: number;
    risk_tier: number;
    entry_price?: number;
  }) => request<Record<string, any>>('/api/mm/trade-plan', { method: 'POST', body: JSON.stringify(payload) }),

  getPortfolio: () => request<PortfolioResponse>('/api/portfolio'),

  addPosition: (payload: {
    ticker: string;
    engine_type: 'VALUE' | 'MM_VCP' | 'RESONANCE';
    strategy_tag: string;
    shares: number;
    entry_price: number;
    stop_loss?: number | null;
  }) => request<Record<string, any>>('/api/portfolio/positions', { method: 'POST', body: JSON.stringify(payload) }),

  simulateBar: (payload: {
    position_id: number;
    open: number;
    high: number;
    low: number;
    close: number;
    volume_mult: number;
    days_to_earnings: number | null;
    apply: boolean;
  }) => request<Record<string, any>>('/api/portfolio/simulate-bar', { method: 'POST', body: JSON.stringify(payload) }),

  actOnAlert: (alertId: number, action: 'execute' | 'acknowledge', reason?: string) =>
    request<Record<string, any>>(`/api/portfolio/alerts/${alertId}/action`, {
      method: 'POST',
      body: JSON.stringify({ action, reason }),
    }),

  fetchLiveTickers: (tickers: string[]) =>
    request<Record<string, any>>('/api/tickers/fetch', {
      method: 'POST',
      body: JSON.stringify({ tickers }),
    }),

  getProviderSettings: () => request<Record<string, any>>('/api/settings/provider'),

  saveProviderSettings: (payload: {
    active_provider: string;
    account_equity?: number;
    api_keys?: Record<string, string>;
  }) => request<Record<string, any>>('/api/settings/provider', { method: 'POST', body: JSON.stringify(payload) }),

  runBacktest: (payload: { slippage_bps: number; lookback_days: number; n_monte_carlo: number }) =>
    request<BacktestResponse>('/api/backtest/run', { method: 'POST', body: JSON.stringify(payload) }),

  getScannerStatus: (liveRegime = false) =>
    request<import('./types').ScannerStatusResponse>(`/api/scanner/status?live_regime=${liveRegime}`),

  runMarketScan: (payload: { scope: string; batch_limit: number; live_network: boolean }) =>
    request<Record<string, any>>('/api/scanner/run', { method: 'POST', body: JSON.stringify(payload) }),

  saveScanSchedule: (payload: {
    enabled: boolean;
    frequency_mode: 'DAILY_CLOSE' | 'TWICE_DAILY' | 'EVERY_6H';
    preferred_utc_hour: number;
    preferred_utc_minute: number;
  }) => request<import('./types').ScannerStatusResponse>('/api/scanner/schedule', { method: 'POST', body: JSON.stringify(payload) }),

  getRiskDashboard: (liveRegime = false) =>
    request<import('./types').RiskDashboardResponse>(`/api/risk/dashboard?live_regime=${liveRegime}`),

  saveRiskPolicy: (payload: {
    max_portfolio_heat_pct: number;
    max_single_position_pct: number;
    max_sector_exposure_pct: number;
    drawdown_halt_pct: number;
    regime_override: string | null;
  }) => request<import('./types').RiskDashboardResponse>('/api/risk/policy', { method: 'POST', body: JSON.stringify(payload) }),

  gatekeepOrder: (payload: {
    ticker: string;
    sector: string;
    entry_price: number;
    stop_loss: number;
    requested_shares?: number;
  }) => request<Record<string, any>>('/api/risk/gatekeep', { method: 'POST', body: JSON.stringify(payload) }),

  autoDerisk: () => request<Record<string, any>>('/api/risk/auto-derisk', { method: 'POST' }),

  updatePosition: (positionId: number, payload: { shares_held: number; avg_cost_basis: number; current_stop_loss?: number | null; strategy_tag?: string }) =>
    request<Record<string, any>>(`/api/portfolio/positions/${positionId}`, { method: 'PUT', body: JSON.stringify(payload) }),

  deletePosition: (positionId: number) =>
    request<Record<string, any>>(`/api/portfolio/positions/${positionId}`, { method: 'DELETE' }),

  getSystemPortfolio: () => request<Record<string, any>>('/api/system-portfolio'),

  rebalanceSystemPortfolio: (payload: { strategy_mode: 'RESONANCE' | 'VALUE' | 'MM_VCP'; lookback_days?: number; initial_capital?: number }) =>
    request<Record<string, any>>('/api/system-portfolio/rebalance', { method: 'POST', body: JSON.stringify(payload) }),

  getAiStockMemo: (ticker: string, asOfDate?: string) =>
    request<Record<string, any>>('/api/ai/stock-memo', { method: 'POST', body: JSON.stringify({ ticker, as_of_date: asOfDate }) }),

  getMacroOverview: (liveNetwork = true) =>
    request<Record<string, any>>(`/api/macro/overview?live_network=${liveNetwork}`),

  getAiMacroBrief: (liveNetwork = false) =>
    request<Record<string, any>>('/api/ai/macro-brief', { method: 'POST', body: JSON.stringify({ live_network: liveNetwork }) }),
};

export type EngineMode = 'resonance' | 'value' | 'mm';

export type ValuePreset =
  | 'COMPOSITE_ALPHA'
  | 'MAGIC_FORMULA'
  | 'ACQUIRERS_MULTIPLE'
  | 'TRENDING_VALUE'
  | 'QUALITY_COMPOUNDER'
  | 'DEEP_VALUE_NETNET';

export interface OverviewResponse {
  as_of_date: string;
  available_dates: string[];
  universe_count: number;
  prime_resonance_count: number;
  value_actionable_count: number;
  mm_vcp_ready_count: number;
  forensic_rejected_count: number;
  sector_routed_count: number;
  open_positions_count: number;
  unacknowledged_alerts_count: number;
  risk_manager: {
    account_equity: number;
    current_risk_tier: number;
    risk_tier_pct: number;
    consecutive_wins: number;
    consecutive_losses: number;
    active_provider: string;
  };
}

export interface ScreenerRow {
  ticker: string;
  company_name: string;
  exchange: string;
  gics_sector: string;
  gics_industry: string;
  is_cyclical: boolean;
  is_active: boolean;
  close_price: number;
  market_cap: number;
  avg_daily_vol_30d_usd: number;
  beta_2y: number;
  gate_status: 'PASS' | 'REJECTED_TRAP' | 'EXCLUDED_LIQUIDITY' | 'SECTOR_ROUTED';
  gate_flags: string[];
  beneish_m_score: number | null;
  altman_z_score: number | null;
  sloan_accruals: number | null;
  ev_ebit: number | null;
  ev_ebitda: number | null;
  fcf_ev: number | null;
  shareholder_yield: number | null;
  roic_5y_median: number | null;
  wacc_est: number | null;
  piotroski_f_score: number;
  routed_metric_name: string | null;
  routed_metric_value: number | null;
  val_score: number;
  qual_score: number;
  safety_score: number;
  total_score: number;
  iv_dcf: number | null;
  iv_multiple: number | null;
  iv_fcf: number | null;
  iv_base: number | null;
  fcf_cagr_5y: number | null;
  reverse_dcf_implied_g: number | null;
  mos_required: number | null;
  buy_ceiling_price: number | null;
  strong_buy_price: number | null;
  price_to_iv_ratio: number | null;
  action_signal: string;
  rs_rank: number | null;
  trend_template_pass: boolean;
  vcp_score_100: number;
  vcp_pass: boolean;
  pivot_price: number | null;
  last_low: number | null;
  buy_zone_low: number | null;
  buy_zone_high: number | null;
  stop_loss: number | null;
  stop_pct_at_pivot: number | null;
  recommended_shares: number | null;
  position_weight_pct: number | null;
  r2_target: number | null;
  gain_pct_to_2r: number | null;
  loose_base_warning: boolean;
  days_to_earnings: number | null;
  quadrant: string;
  resonance_score: number;
}

export interface StockDeepDiveResponse {
  ticker: string;
  as_of_date: string;
  security: Record<string, any>;
  valuation: Record<string, any>;
  mm_signal: Record<string, any>;
  resonance: { quadrant: string; resonance_score: number };
  pit_financials: Array<Record<string, any>>;
  price_history: Array<{
    trade_date: string;
    open_price: number;
    high_price: number;
    low_price: number;
    close_price: number;
    volume: number;
    sma50: number | null;
    sma150: number | null;
    sma200: number | null;
    ema21: number | null;
  }>;
  beneish_breakdown: {
    m_score: number | null;
    status: string;
    components: Record<string, number>;
  };
  trade_plan: Record<string, any>;
}

export interface PortfolioResponse {
  risk_manager: {
    account_equity: number;
    current_risk_tier: number;
    risk_tier_pct: number;
    consecutive_wins: number;
    consecutive_losses: number;
    closed_trades: Array<{ ticker: string; realized_r: number; closed_date: string; risk_tier_after: number }>;
  };
  positions: Array<Record<string, any>>;
  alerts: Array<Record<string, any>>;
}

export interface BacktestResponse {
  strategies: Record<string, any>;
  expectancy_matrices: {
    avg_wins: number[];
    ideal_1_0r: Array<{ win_rate_pct: number; cells: Array<{ avg_win_r: number; expectancy_r: number; positive: boolean }> }>;
    slippage_1_35r: Array<{ win_rate_pct: number; cells: Array<{ avg_win_r: number; expectancy_r: number; positive: boolean }> }>;
  };
  markov_monte_carlo: {
    n_paths: number;
    n_trades: number;
    fixed: Record<string, any>;
    progressive: Record<string, any>;
  };
}

export interface ScannerStatusResponse {
  schedule: {
    enabled: boolean;
    frequency_mode: 'DAILY_CLOSE' | 'TWICE_DAILY' | 'EVERY_6H';
    min_scans_per_day: number;
    preferred_utc_hour: number;
    preferred_utc_minute: number;
    universe_scope: string;
    last_scan_date: string | null;
    last_scan_at: string | null;
    next_scan_at: string | null;
    scans_completed_today: number;
    daily_quota_met: boolean;
  };
  sec_universe: {
    source: string;
    all_filers: number;
    total_listed: number;
    exchanges: Record<string, number>;
  };
  regime: Record<string, any>;
  latest_run: Record<string, any> | null;
  recent_runs: Array<Record<string, any>>;
}

export interface RiskDashboardResponse {
  shield_status: string;
  account_equity: number;
  peak_equity: number;
  invested_value: number;
  cash_value: number;
  gross_exposure_pct: number;
  current_drawdown_pct: number;
  drawdown_state: string;
  drawdown_multiplier: number;
  policy: {
    max_portfolio_heat_pct: number;
    max_single_position_pct: number;
    max_sector_exposure_pct: number;
    drawdown_halve_pct: number;
    drawdown_halt_pct: number;
    regime_override: string | null;
  };
  regime: Record<string, any>;
  portfolio_heat: {
    open_risk_usd: number;
    open_heat_pct: number;
    principal_risk_usd: number;
    principal_heat_pct: number;
    remaining_heat_pct: number;
    free_rolled_count: number;
    total_open_positions: number;
  };
  progressive_ladder: {
    base_risk_tier: number;
    base_risk_tier_pct: number;
    effective_risk_tier: number;
    effective_risk_tier_pct: number;
    consecutive_wins: number;
    consecutive_losses: number;
  };
  var_and_stress: {
    portfolio_beta: number;
    var_95_1d_usd: number;
    var_95_1d_pct: number;
    var_99_1d_usd: number;
    all_stops_1_0r_usd: number;
    overnight_gap_1_35r_usd: number;
    black_swan_shock_usd: number;
    black_swan_shock_pct: number;
  };
  sector_exposure: Array<{
    sector: string;
    value_usd: number;
    weight_pct: number;
    cap_pct: number;
    breached: boolean;
  }>;
  position_breaches: string[];
  sector_breaches: string[];
  critical_alerts_count: number;
  unacknowledged_alerts_count: number;
  positions: Array<Record<string, any>>;
}


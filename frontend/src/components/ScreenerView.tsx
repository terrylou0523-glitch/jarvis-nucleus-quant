import React, { useMemo, useState } from 'react';
import type { EngineMode, ScreenerRow, ValuePreset } from '../types';

interface ScreenerViewProps {
  mode: EngineMode;
  onModeChange: (m: EngineMode) => void;
  preset: ValuePreset;
  onPresetChange: (p: ValuePreset) => void;
  sector: string;
  onSectorChange: (s: string) => void;
  asOfDate: string;
  availableDates: string[];
  onAsOfDateChange: (d: string) => void;
  onlyForensicPass: boolean;
  onOnlyForensicPassChange: (v: boolean) => void;
  onlyActionable: boolean;
  onOnlyActionableChange: (v: boolean) => void;
  minMarketCap: number;
  onMinMarketCapChange: (v: number) => void;
  minDollarVol: number;
  onMinDollarVolChange: (v: number) => void;
  rows: ScreenerRow[];
  loading: boolean;
  onSelectTicker: (ticker: string) => void;
  onFetchTickers: (tickers: string[]) => Promise<void>;
  fetchBusy: boolean;
  fetchMessage: string | null;
  onOpenSettings: () => void;
}

const PRESETS: { id: ValuePreset; label: string; desc: string }[] = [
  { id: 'COMPOSITE_ALPHA', label: 'Composite Alpha', desc: '40% 估值 + 30% ROIC質素 + 15% F-Score + 15% 安全' },
  { id: 'MAGIC_FORMULA', label: 'Magic Formula', desc: 'EBIT/EV + 有形資本回報率雙因子排名（剔除金融公用）' },
  { id: 'ACQUIRERS_MULTIPLE', label: "Acquirer's Multiple", desc: '純深度價值：最低 EV/EBIT（配合排雷濾網）' },
  { id: 'TRENDING_VALUE', label: 'Trending Value', desc: '6因子便宜前排 + 6個月價格動能強化' },
  { id: 'QUALITY_COMPOUNDER', label: 'Quality Compounder', desc: 'ROIC≥15%, F-Score≥7, 低負債複利護城河' },
  { id: 'DEEP_VALUE_NETNET', label: 'Net-Net (NCAV)', desc: '市值 < 2/3 × (流動資產 − 總負債) 且 CFO > 0' },
];

const SECTORS = [
  'ALL',
  'Information Technology',
  'Industrials',
  'Consumer Discretionary',
  'Materials',
  'Financials',
  'Real Estate',
  'Utilities',
  'Energy',
  'Health Care',
];

function fmtUsd(val: number | null | undefined, compact = false): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  if (compact) {
    const abs = Math.abs(val);
    if (abs >= 1e12) return `$${(val / 1e12).toFixed(2)}T`;
    if (abs >= 1e9) return `$${(val / 1e9).toFixed(2)}B`;
    if (abs >= 1e6) return `$${(val / 1e6).toFixed(1)}M`;
  }
  return `$${val.toFixed(2)}`;
}

function fmtPct(val: number | null | undefined, mult100 = true): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  const v = mult100 ? val * 100 : val;
  return `${v.toFixed(1)}%`;
}

function gateBadge(status: ScreenerRow['gate_status']) {
  if (status === 'PASS') return <span className="badge badge-jade">PASS</span>;
  if (status === 'SECTOR_ROUTED') return <span className="badge badge-cyan">ROUTED</span>;
  if (status === 'REJECTED_TRAP') return <span className="badge badge-crimson">TRAP VETO</span>;
  return <span className="badge badge-muted">ILLIQUID</span>;
}

function quadrantBadge(q: string) {
  if (q === 'PRIME_RESONANCE') return <span className="badge badge-jade">PRIME RESONANCE</span>;
  if (q === 'VALUE_BUY_ZONE') return <span className="badge badge-sapphire">VALUE BUY</span>;
  if (q === 'MOMENTUM_VCP_READY') return <span className="badge badge-amber">MM VCP READY</span>;
  if (q === 'FORENSIC_VETO') return <span className="badge badge-crimson">FORENSIC VETO</span>;
  return <span className="badge badge-muted">{q}</span>;
}

function signalBadge(sig: string) {
  if (sig === 'STRONG_BUY') return <span className="badge badge-jade">STRONG BUY</span>;
  if (sig === 'ACTIONABLE_BUY') return <span className="badge badge-sapphire">BUY ZONE</span>;
  if (sig === 'WAIT_FOR_BASE') return <span className="badge badge-amber">WAIT BASE</span>;
  if (sig === 'TRIM_50_PERCENT') return <span className="badge badge-amber">TRIM 50%</span>;
  if (sig === 'EXIT_OVERVALUED_FULL' || sig === 'EXIT_FUNDAMENTAL_BREAK')
    return <span className="badge badge-crimson">{sig.replace(/_/g, ' ')}</span>;
  return <span className="badge badge-muted">HOLD</span>;
}

export const ScreenerView: React.FC<ScreenerViewProps> = ({
  mode,
  onModeChange,
  preset,
  onPresetChange,
  sector,
  onSectorChange,
  asOfDate,
  availableDates,
  onAsOfDateChange,
  onlyForensicPass,
  onOnlyForensicPassChange,
  onlyActionable,
  onOnlyActionableChange,
  minMarketCap,
  onMinMarketCapChange,
  minDollarVol,
  onMinDollarVolChange,
  rows,
  loading,
  onSelectTicker,
  onFetchTickers,
  fetchBusy,
  fetchMessage,
  onOpenSettings,
}) => {
  const [tickerInput, setTickerInput] = useState('AAPL, MSFT, NVDA');
  const [sortKey, setSortKey] = useState<string>('default');
  const [sortAsc, setSortAsc] = useState<boolean>(false);

  const sortedRows = useMemo(() => {
    if (sortKey === 'default') return rows;
    const copy = [...rows];
    copy.sort((a: any, b: any) => {
      const av = a[sortKey];
      const bv = b[sortKey];
      if (av == null && bv == null) return 0;
      if (av == null) return 1;
      if (bv == null) return -1;
      if (typeof av === 'string') return sortAsc ? av.localeCompare(bv) : bv.localeCompare(av);
      return sortAsc ? Number(av) - Number(bv) : Number(bv) - Number(av);
    });
    return copy;
  }, [rows, sortKey, sortAsc]);

  const handleSort = (key: string) => {
    if (sortKey === key) {
      setSortAsc(!sortAsc);
    } else {
      setSortKey(key);
      setSortAsc(false);
    }
  };

  const handleFetchSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const list = tickerInput
      .split(/[\s,;]+/)
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);
    if (list.length > 0) {
      await onFetchTickers(list);
    }
  };

  return (
    <section aria-label="多策略雙引擎選股矩陣">
      <div className="page-header">
        <div>
          <h1>雙引擎量化選股矩陣（Dual-Engine Screener）</h1>
          <p>
            嚴格執行 Point-in-Time 財報延遲（防前視偏差）、行業分流（銀行/REITs/公用事業）、法證排雷閘門與 MM Stage-2 VCP 雙軌偵測。
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <form onSubmit={handleFetchSubmit} style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
            <input
              id="live-ticker-input"
              className="input mono"
              style={{ width: 195 }}
              value={tickerInput}
              onChange={(e) => setTickerInput(e.target.value)}
              placeholder="輸入美股代號如 AAPL, NVDA"
              aria-label="Live Yahoo Finance US Tickers"
            />
            <button id="btn-fetch-live" type="submit" className="btn btn-primary" disabled={fetchBusy}>
              {fetchBusy ? '抓取運算中…' : '即時抓取美股'}
            </button>
          </form>
          <button id="btn-open-settings" type="button" className="btn" onClick={onOpenSettings}>
            API / 帳戶設定
          </button>
        </div>
      </div>

      {fetchMessage && (
        <div className="notice-banner notice-cyan" role="status">
          <span>{fetchMessage}</span>
        </div>
      )}

      <div className="panel">
        <div className="control-bar">
          <div className="segmented-group" role="tablist" aria-label="選股引擎模式">
            <button
              id="mode-resonance"
              type="button"
              className={`seg-btn ${mode === 'resonance' ? 'active' : ''}`}
              onClick={() => {
                setSortKey('default');
                onModeChange('resonance');
              }}
            >
              雙引擎共振 (Value × VCP)
            </button>
            <button
              id="mode-value"
              type="button"
              className={`seg-btn ${mode === 'value' ? 'active' : ''}`}
              onClick={() => {
                setSortKey('default');
                onModeChange('value');
              }}
            >
              實證量化價值 (6 大策略)
            </button>
            <button
              id="mode-mm"
              type="button"
              className={`seg-btn ${mode === 'mm' ? 'active' : ''}`}
              onClick={() => {
                setSortKey('default');
                onModeChange('mm');
              }}
            >
              MM 超級績效動能 (Stage 2 + VCP)
            </button>
          </div>

          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <label htmlFor="select-asof-date" className="text-muted" style={{ fontSize: 12 }}>
              PIT 時點：
            </label>
            <select
              id="select-asof-date"
              className="select mono"
              value={asOfDate}
              onChange={(e) => onAsOfDateChange(e.target.value)}
            >
              {availableDates.map((dt) => (
                <option key={dt} value={dt}>
                  {dt}
                </option>
              ))}
            </select>

            <select
              id="select-sector"
              className="select"
              value={sector}
              onChange={(e) => onSectorChange(e.target.value)}
              aria-label="行業篩選"
            >
              {SECTORS.map((s) => (
                <option key={s} value={s}>
                  {s === 'ALL' ? '全部行業 (All Sectors)' : s}
                </option>
              ))}
            </select>

            <select
              id="select-min-mcap"
              className="select mono"
              value={String(minMarketCap)}
              onChange={(e) => onMinMarketCapChange(Number(e.target.value))}
              aria-label="最低市值門檻"
            >
              <option value="0">市值不限 (顯示微型股)</option>
              <option value="200000000">市值 ≥ $200M (預設防微盤陷阱)</option>
              <option value="1000000000">市值 ≥ $1B</option>
              <option value="10000000000">市值 ≥ $10B</option>
            </select>

            <select
              id="select-min-vol"
              className="select mono"
              value={String(minDollarVol)}
              onChange={(e) => onMinDollarVolChange(Number(e.target.value))}
              aria-label="最低日均成交額"
            >
              <option value="0">日成交額不限</option>
              <option value="1000000">30D 成交額 ≥ $1M</option>
              <option value="10000000">30D 成交額 ≥ $10M</option>
            </select>
          </div>
        </div>

        {mode === 'value' && (
          <div style={{ marginBottom: 14 }}>
            <div className="segmented-group" role="group" aria-label="實證價值策略預設">
              {PRESETS.map((p) => (
                <button
                  key={p.id}
                  id={`preset-${p.id}`}
                  type="button"
                  className={`seg-btn ${preset === p.id ? 'active' : ''}`}
                  title={p.desc}
                  onClick={() => onPresetChange(p.id)}
                >
                  {p.label}
                </button>
              ))}
            </div>
            <div className="panel-subtitle" style={{ marginTop: 6 }}>
              {PRESETS.find((p) => p.id === preset)?.desc}
            </div>
          </div>
        )}

        <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginBottom: 14, flexWrap: 'wrap' }}>
          <label className="toggle-chip">
            <input
              id="toggle-forensic-pass"
              type="checkbox"
              checked={onlyForensicPass}
              onChange={(e) => onOnlyForensicPassChange(e.target.checked)}
            />
            只看通過法證排雷 (PASS / SECTOR_ROUTED)
          </label>
          <label className="toggle-chip">
            <input
              id="toggle-only-actionable"
              type="checkbox"
              checked={onlyActionable}
              onChange={(e) => onOnlyActionableChange(e.target.checked)}
            />
            只看可行動買入區 / VCP 就緒標的
          </label>
          <span className="text-muted mono" style={{ fontSize: 12, marginLeft: 'auto' }}>
            {loading ? '載入中…' : `顯示 ${sortedRows.length} 檔美股`}
          </span>
        </div>

        <div className="table-wrap">
          <table className="quant-table">
            <thead>
              <tr>
                <th onClick={() => handleSort('ticker')}>代號 / 公司</th>
                <th onClick={() => handleSort('gics_sector')}>GICS 行業</th>
                <th className="num" onClick={() => handleSort('close_price')}>現價</th>
                <th className="num" onClick={() => handleSort('market_cap')}>市值</th>
                <th onClick={() => handleSort('gate_status')}>法證 / 分流</th>
                {mode !== 'mm' && (
                  <>
                    <th className="num" onClick={() => handleSort('iv_base')}>IV_Base</th>
                    <th className="num" onClick={() => handleSort('price_to_iv_ratio')}>Price/IV</th>
                    <th className="num" onClick={() => handleSort('ev_ebit')}>EV/EBIT or 指標</th>
                    <th className="num" onClick={() => handleSort('roic_5y_median')}>ROIC 5Y</th>
                    <th className="num" onClick={() => handleSort('piotroski_f_score')}>F-Score</th>
                    <th className="num" onClick={() => handleSort('total_score')}>Value 分數</th>
                    <th onClick={() => handleSort('action_signal')}>價值行動訊號</th>
                  </>
                )}
                {mode !== 'value' && (
                  <>
                    <th className="num" onClick={() => handleSort('rs_rank')}>RS Rank</th>
                    <th onClick={() => handleSort('trend_template_pass')}>Stage 2</th>
                    <th className="num" onClick={() => handleSort('vcp_score_100')}>VCP 分數</th>
                    <th className="num" onClick={() => handleSort('buy_zone_low')}>買入區間</th>
                    <th className="num" onClick={() => handleSort('stop_loss')}>停損 / %</th>
                    <th className="num" onClick={() => handleSort('gain_pct_to_2r')}>+2R 漲幅</th>
                  </>
                )}
                {mode === 'resonance' && (
                  <>
                    <th onClick={() => handleSort('quadrant')}>雙引擎象限</th>
                    <th className="num" onClick={() => handleSort('resonance_score')}>共振總分</th>
                  </>
                )}
              </tr>
            </thead>
            <tbody>
              {sortedRows.map((row) => (
                <tr key={row.ticker}>
                  <td>
                    <button
                      type="button"
                      className="ticker-link"
                      id={`row-ticker-${row.ticker}`}
                      onClick={() => onSelectTicker(row.ticker)}
                    >
                      {row.ticker}
                    </button>
                    <div style={{ fontSize: 11, color: 'var(--text-secondary)', maxWidth: 185, overflow: 'hidden', textOverflow: 'ellipsis' }}>
                      {row.company_name}
                    </div>
                  </td>
                  <td>
                    <div>{row.gics_sector}</div>
                    {row.is_cyclical && <span className="badge badge-amber">週期股</span>}
                  </td>
                  <td className="num">{fmtUsd(row.close_price)}</td>
                  <td className="num">{fmtUsd(row.market_cap, true)}</td>
                  <td>{gateBadge(row.gate_status)}</td>

                  {mode !== 'mm' && (
                    <>
                      <td className="num">{fmtUsd(row.iv_base)}</td>
                      <td className="num">
                        <span
                          className={
                            row.price_to_iv_ratio != null && row.price_to_iv_ratio <= 0.85
                              ? 'text-jade'
                              : row.price_to_iv_ratio != null && row.price_to_iv_ratio >= 1.25
                                ? 'text-crimson'
                                : ''
                          }
                        >
                          {row.price_to_iv_ratio != null ? `${row.price_to_iv_ratio.toFixed(2)}x` : '—'}
                        </span>
                      </td>
                      <td className="num">
                        {row.routed_metric_name
                          ? `${row.routed_metric_name}: ${row.routed_metric_value?.toFixed(2)}`
                          : row.ev_ebit != null
                            ? `${row.ev_ebit.toFixed(1)}x`
                            : '—'}
                      </td>
                      <td className="num">{fmtPct(row.roic_5y_median)}</td>
                      <td className="num">
                        <span className={row.piotroski_f_score >= 7 ? 'text-jade' : row.piotroski_f_score <= 3 ? 'text-crimson' : ''}>
                          {row.piotroski_f_score}/9
                        </span>
                      </td>
                      <td className="num">{row.total_score?.toFixed(1)}</td>
                      <td>{signalBadge(row.action_signal)}</td>
                    </>
                  )}

                  {mode !== 'value' && (
                    <>
                      <td className="num">
                        <span className={(row.rs_rank ?? 0) >= 70 ? 'text-jade' : 'text-muted'}>
                          {row.rs_rank ?? '—'}
                        </span>
                      </td>
                      <td>
                        {row.trend_template_pass ? (
                          <span className="badge badge-jade">PASS 8/8</span>
                        ) : (
                          <span className="badge badge-muted">NO</span>
                        )}
                      </td>
                      <td className="num">
                        <span className={row.vcp_pass ? 'text-jade' : 'text-muted'}>
                          {row.vcp_score_100?.toFixed(0)} {row.vcp_pass ? '✓' : ''}
                        </span>
                      </td>
                      <td className="num">
                        {row.buy_zone_low != null && row.buy_zone_high != null
                          ? `${row.buy_zone_low.toFixed(2)}–${row.buy_zone_high.toFixed(2)}`
                          : '—'}
                      </td>
                      <td className="num">
                        {row.stop_loss != null ? (
                          <>
                            {row.stop_loss.toFixed(2)}{' '}
                            <span className={row.loose_base_warning ? 'text-amber' : 'text-muted'}>
                              ({row.stop_pct_at_pivot?.toFixed(1)}%)
                            </span>
                          </>
                        ) : (
                          '—'
                        )}
                      </td>
                      <td className="num">{row.gain_pct_to_2r != null ? `+${row.gain_pct_to_2r.toFixed(1)}%` : '—'}</td>
                    </>
                  )}

                  {mode === 'resonance' && (
                    <>
                      <td>{quadrantBadge(row.quadrant)}</td>
                      <td className="num" style={{ fontWeight: 700 }}>
                        {row.resonance_score.toFixed(1)}
                      </td>
                    </>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
};

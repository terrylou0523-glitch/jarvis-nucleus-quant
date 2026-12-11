import React, { useEffect, useMemo, useState } from 'react';
import { api } from '../api';
import type { StockDeepDiveResponse } from '../types';

interface StockDeepDiveViewProps {
  ticker: string;
  availableTickers: string[];
  asOfDate: string;
  defaultEquity: number;
  defaultRiskTier: number;
  onSelectTicker: (ticker: string) => void;
  onBackToScreener: () => void;
  onPositionAdded: () => Promise<void>;
}

function fmtUsd(v: number | null | undefined, compact = false): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '—';
  if (compact) {
    const abs = Math.abs(v);
    if (abs >= 1e9) return `$${(v / 1e9).toFixed(2)}B`;
    if (abs >= 1e6) return `$${(v / 1e6).toFixed(1)}M`;
  }
  return `$${Number(v).toFixed(2)}`;
}

export const StockDeepDiveView: React.FC<StockDeepDiveViewProps> = ({
  ticker,
  availableTickers,
  asOfDate,
  defaultEquity,
  defaultRiskTier,
  onSelectTicker,
  onBackToScreener,
  onPositionAdded,
}) => {
  const [data, setData] = useState<StockDeepDiveResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showFScoreDetails, setShowFScoreDetails] = useState(true);
  const [showBeneishDetails, setShowBeneishDetails] = useState(false);

  // Interactive DCF / Reverse DCF controls
  const [hurdleRate, setHurdleRate] = useState(0.10);
  const [terminalG, setTerminalG] = useState(0.025);
  const [mos, setMos] = useState(0.25);
  const [valSim, setValSim] = useState<Record<string, any> | null>(null);

  // Interactive MM Trade Plan controls
  const [equity, setEquity] = useState(defaultEquity);
  const [riskTier, setRiskTier] = useState(defaultRiskTier);
  const [pivotInput, setPivotInput] = useState(50);
  const [lastLowInput, setLastLowInput] = useState(47);
  const [atrInput, setAtrInput] = useState(1.3);
  const [entryInput, setEntryInput] = useState<number | undefined>(undefined);
  const [planSim, setPlanSim] = useState<Record<string, any> | null>(null);
  const [addBusy, setAddBusy] = useState(false);
  const [addMsg, setAddMsg] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    setAddMsg(null);
    api
      .getStockDeepDive(ticker, asOfDate)
      .then((res) => {
        if (!active) return;
        setData(res);
        const defaultMos = Number(res.valuation?.mos_required ?? 0.35);
        setMos(defaultMos);
        setValSim(null);
        const tp = res.trade_plan || {};
        setPivotInput(Number(tp.pivot ?? 50));
        setLastLowInput(Number(tp.last_low ?? 47));
        setAtrInput(Number(tp.atr14 ?? 1.2));
        setEntryInput(undefined);
        setPlanSim(tp);
      })
      .catch((e) => {
        if (active) setError(e.message || '載入個股資料失敗');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [ticker, asOfDate]);

  useEffect(() => {
    if (!data) return;
    const timer = setTimeout(() => {
      api
        .simulateValuation({
          ticker,
          as_of_date: asOfDate,
          hurdle_rate: hurdleRate,
          terminal_g: terminalG,
          mos,
        })
        .then(setValSim)
        .catch(() => {});
    }, 120);
    return () => clearTimeout(timer);
  }, [ticker, asOfDate, hurdleRate, terminalG, mos, data]);

  useEffect(() => {
    if (!data || pivotInput <= 0 || lastLowInput <= 0) return;
    const timer = setTimeout(() => {
      api
        .computeTradePlan({
          equity,
          pivot: pivotInput,
          last_low: lastLowInput,
          atr14: atrInput,
          risk_tier: riskTier,
          entry_price: entryInput,
        })
        .then(setPlanSim)
        .catch(() => {});
    }, 120);
    return () => clearTimeout(timer);
  }, [equity, riskTier, pivotInput, lastLowInput, atrInput, entryInput, data]);

  const chartSvg = useMemo(() => {
    if (!data || !data.price_history || data.price_history.length < 10) return null;
    const bars = data.price_history.slice(-150);
    const W = 820;
    const H = 300;
    const padL = 54;
    const padR = 16;
    const padT = 16;
    const padB = 56;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const prices = bars.flatMap((b) => [
      b.high_price,
      b.low_price,
      b.sma50 ?? b.close_price,
      b.sma150 ?? b.close_price,
      b.sma200 ?? b.close_price,
    ]);
    const activePlan = planSim || data.trade_plan || {};
    if (activePlan.stop_loss) prices.push(activePlan.stop_loss);
    if (activePlan.buy_zone_high) prices.push(activePlan.buy_zone_high);

    const minP = Math.min(...prices) * 0.97;
    const maxP = Math.max(...prices) * 1.02;
    const spanP = Math.max(0.01, maxP - minP);
    const maxV = Math.max(...bars.map((b) => b.volume || 1), 1);

    const xAt = (i: number) => padL + (i / Math.max(1, bars.length - 1)) * plotW;
    const yAt = (p: number) => padT + ((maxP - p) / spanP) * plotH;

    const linePath = (getter: (b: typeof bars[0]) => number | null) => {
      let d = '';
      bars.forEach((b, i) => {
        const val = getter(b);
        if (val == null) return;
        d += `${d === '' ? 'M' : 'L'}${xAt(i).toFixed(1)},${yAt(val).toFixed(1)} `;
      });
      return d;
    };

    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((t) => maxP - t * spanP);
    const pivotY = activePlan.pivot ? yAt(activePlan.pivot) : null;
    const highY = activePlan.buy_zone_high ? yAt(activePlan.buy_zone_high) : null;
    const stopY = activePlan.stop_loss ? yAt(activePlan.stop_loss) : null;

    return (
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', height: 'auto', display: 'block' }}>
        {yTicks.map((val, idx) => (
          <g key={idx}>
            <line x1={padL} x2={W - padR} y1={yAt(val)} y2={yAt(val)} stroke="hsl(220,16%,20%)" strokeDasharray="3 3" />
            <text x={padL - 8} y={yAt(val) + 4} textAnchor="end" fill="hsl(215,14%,62%)" fontSize="10" fontFamily="JetBrains Mono">
              ${val.toFixed(1)}
            </text>
          </g>
        ))}

        {/* Buy Zone shading */}
        {pivotY != null && highY != null && (
          <rect
            x={padL}
            y={Math.min(pivotY, highY)}
            width={plotW}
            height={Math.max(2, Math.abs(pivotY - highY))}
            fill="hsla(154,64%,44%,0.12)"
          />
        )}

        {/* Volume bars at bottom */}
        {bars.map((b, i) => {
          const vh = ((b.volume || 0) / maxV) * 34;
          const isUp = b.close_price >= b.open_price;
          return (
            <rect
              key={b.trade_date}
              x={xAt(i) - 1.5}
              y={H - 14 - vh}
              width={Math.max(1.8, plotW / bars.length - 0.8)}
              height={vh}
              fill={isUp ? 'hsla(154,64%,44%,0.32)' : 'hsla(356,75%,56%,0.32)'}
            />
          );
        })}

        {/* Moving Averages */}
        <path d={linePath((b) => b.sma200)} fill="none" stroke="hsl(215,14%,55%)" strokeWidth="1.4" />
        <path d={linePath((b) => b.sma150)} fill="none" stroke="hsl(192,74%,48%)" strokeWidth="1.3" />
        <path d={linePath((b) => b.sma50)} fill="none" stroke="hsl(38,90%,55%)" strokeWidth="1.4" />
        <path d={linePath((b) => b.ema21)} fill="none" stroke="hsl(212,82%,64%)" strokeWidth="1.1" strokeDasharray="3 2" />
        <path d={linePath((b) => b.close_price)} fill="none" stroke="hsl(210,25%,96%)" strokeWidth="2" />

        {/* Pivot & Stop Loss Lines */}
        {pivotY != null && (
          <line x1={padL} x2={W - padR} y1={pivotY} y2={pivotY} stroke="hsl(154,64%,44%)" strokeWidth="1.2" strokeDasharray="5 3" />
        )}
        {stopY != null && (
          <line x1={padL} x2={W - padR} y1={stopY} y2={stopY} stroke="hsl(356,75%,56%)" strokeWidth="1.2" strokeDasharray="5 3" />
        )}

        <text x={padL} y={H - 2} fill="hsl(215,14%,62%)" fontSize="10" fontFamily="JetBrains Mono">
          {bars[0].trade_date}
        </text>
        <text x={W - padR} y={H - 2} textAnchor="end" fill="hsl(215,14%,62%)" fontSize="10" fontFamily="JetBrains Mono">
          {bars[bars.length - 1].trade_date}
        </text>
      </svg>
    );
  }, [data, planSim]);

  if (loading) {
    return (
      <div className="panel">
        <p className="text-muted">載入 {ticker} 深度量化報告中…</p>
      </div>
    );
  }
  if (error || !data) {
    return (
      <div className="panel">
        <p className="text-crimson">{error || '無資料'}</p>
        <button type="button" className="btn" onClick={onBackToScreener}>
          返回選股矩陣
        </button>
      </div>
    );
  }

  const val = data.valuation;
  const mm = data.mm_signal || {};
  const sec = data.security;
  const latestPrice = data.price_history[data.price_history.length - 1]?.close_price ?? 0;

  const activeVal = valSim || {
    price: latestPrice,
    iv_dcf: val.iv_dcf,
    iv_multiple: val.iv_multiple,
    iv_fcf: val.iv_fcf,
    iv_base: val.iv_base,
    buy_ceiling_price: val.buy_ceiling_price,
    strong_buy_price: val.strong_buy_price,
    trim_50_price: val.iv_base ? val.iv_base * 1.2 : null,
    exit_full_price: val.iv_base ? val.iv_base * 1.35 : null,
    price_to_iv_ratio: val.price_to_iv_ratio,
    reverse_dcf_implied_g: val.reverse_dcf_implied_g,
    fcf_cagr_5y: val.fcf_cagr_5y,
  };

  const activePlan = planSim || data.trade_plan || {};
  const ivBase = Number(activeVal.iv_base || latestPrice || 1);
  const gaugeMax = ivBase * 1.5;
  const pinPct = Math.max(2, Math.min(98, (latestPrice / Math.max(gaugeMax, 0.01)) * 100));
  const fDetails = val.piotroski_details || {};
  const trendChecks = mm.trend_checks || {};
  const vcpComp = mm.vcp_components || {};
  const swingWaves: Array<Record<string, any>> = mm.swing_waves || [];

  const handleAddPosition = async () => {
    setAddBusy(true);
    setAddMsg(null);
    try {
      const shares = Math.max(1, Number(activePlan.shares || 100));
      const entryPx = Number(activePlan.entry_price || latestPrice);
      const stopPx = activePlan.stop_loss ? Number(activePlan.stop_loss) : null;
      const eng =
        data.resonance.quadrant === 'PRIME_RESONANCE'
          ? 'RESONANCE'
          : mm.trend_template_pass && mm.vcp_pass
            ? 'MM_VCP'
            : 'VALUE';
      await api.addPosition({
        ticker: data.ticker,
        engine_type: eng,
        strategy_tag: eng,
        shares,
        entry_price: entryPx,
        stop_loss: stopPx,
      });
      await onPositionAdded();
      setAddMsg(`已加入模擬持倉：${data.ticker} ${shares} 股 @ $${entryPx.toFixed(2)}（停損 $${stopPx?.toFixed(2) ?? 'N/A'}）`);
    } catch (e: any) {
      setAddMsg(`加入失敗：${e.message}`);
    } finally {
      setAddBusy(false);
    }
  };

  return (
    <section aria-label="單股深度量化體檢與交易計劃">
      <div className="page-header">
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <button id="btn-back-screener" type="button" className="btn" onClick={onBackToScreener}>
              ← 返回選股矩陣
            </button>
            <select
              id="select-deepdive-ticker"
              className="select mono"
              value={ticker}
              onChange={(e) => onSelectTicker(e.target.value)}
              aria-label="切換分析股票"
            >
              {availableTickers.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
            <h1>
              {data.ticker} — {sec.company_name}
            </h1>
            <span className="badge badge-sapphire">{sec.gics_sector}</span>
            {sec.is_cyclical ? <span className="badge badge-amber">週期股 (Normalized EBIT)</span> : null}
          </div>
          <p>
            PIT 基準日 <span className="mono">{data.as_of_date}</span> · 現價{' '}
            <strong className="mono">{fmtUsd(latestPrice)}</strong> · 共振象限{' '}
            <strong className="mono">{data.resonance.quadrant}</strong>（總分 {data.resonance.resonance_score}）
          </p>
        </div>
        <button id="btn-add-to-portfolio" type="button" className="btn btn-primary" onClick={handleAddPosition} disabled={addBusy}>
          {addBusy ? '建倉寫入中…' : '+ 加入持倉與出貨監控'}
        </button>
      </div>

      {addMsg && (
        <div className="notice-banner notice-jade" role="status">
          <span>{addMsg}</span>
        </div>
      )}

      {/* Panel 1: Forensic Hard Gate & Piotroski F-Score / Sector Routing */}
      <div className="panel">
        <div className="panel-header">
          <div>
            <h2 className="panel-title">一、法證排雷閘門、行業專用分流與 Piotroski F-Score 體檢</h2>
            <div className="panel-subtitle">
              閘門狀態：<strong className="mono">{val.gate_status}</strong>{' '}
              {(val.gate_flags || []).length > 0 && `— ${(val.gate_flags || []).join(' | ')}`}
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            {val.gate_status !== 'SECTOR_ROUTED' && (
              <button
                id="btn-toggle-beneish"
                type="button"
                className="btn"
                onClick={() => setShowBeneishDetails(!showBeneishDetails)}
              >
                {showBeneishDetails ? '收合 Beneish 8 因子' : '展開 Beneish 8 因子'}
              </button>
            )}
            <button
              id="btn-toggle-fscore"
              type="button"
              className="btn"
              onClick={() => setShowFScoreDetails(!showFScoreDetails)}
            >
              {showFScoreDetails ? '收合 F-Score 9 項' : '展開 F-Score 9 項'}
            </button>
          </div>
        </div>

        {val.gate_status === 'SECTOR_ROUTED' ? (
          <div className="notice-banner notice-cyan">
            <span>
              <strong>強制行業分流 ({sec.gics_sector})</strong>：已自動繞過一般非金融股 EV/EBIT 與 Altman Z-Score 管線（防止銀行存款／REITs 槓桿誤判破產），改用專用模型指標{' '}
              <strong className="mono">
                {val.routed_metric_name} = {val.routed_metric_value}
              </strong>
              。
            </span>
          </div>
        ) : (
          <div className="grid-3">
            <div className="kpi-card">
              <div className="kpi-label">Beneish M-Score（&gt; -1.78 硬性否決）</div>
              <div
                className={`kpi-value ${
                  val.beneish_m_score != null && val.beneish_m_score > -1.78
                    ? 'text-crimson'
                    : val.beneish_m_score != null && val.beneish_m_score >= -2.22
                      ? 'text-amber'
                      : 'text-jade'
                }`}
              >
                {val.beneish_m_score != null ? val.beneish_m_score.toFixed(3) : '—'}
              </div>
              <div className="kpi-sub">狀態：{data.beneish_breakdown?.status || '—'}</div>
            </div>

            <div className="kpi-card">
              <div className="kpi-label">Altman Z-Score（&lt; 1.81 硬性否決）</div>
              <div
                className={`kpi-value ${
                  val.altman_z_score != null && val.altman_z_score < 1.81
                    ? 'text-crimson'
                    : val.altman_z_score != null && val.altman_z_score <= 2.99
                      ? 'text-amber'
                      : 'text-jade'
                }`}
              >
                {val.altman_z_score != null ? val.altman_z_score.toFixed(3) : '—'}
              </div>
              <div className="kpi-sub">&gt; 2.99 安全區 · 1.81–2.99 灰區</div>
            </div>

            <div className="kpi-card">
              <div className="kpi-label">Sloan Accruals（&gt; 0.12 硬性否決）</div>
              <div
                className={`kpi-value ${
                  val.sloan_accruals != null && val.sloan_accruals > 0.12
                    ? 'text-crimson'
                    : val.sloan_accruals != null && val.sloan_accruals > 0.1
                      ? 'text-amber'
                      : 'text-jade'
                }`}
              >
                {val.sloan_accruals != null ? val.sloan_accruals.toFixed(4) : '—'}
              </div>
              <div className="kpi-sub">≤ 0.05 代表盈利含金量優良</div>
            </div>
          </div>
        )}

        {showBeneishDetails && data.beneish_breakdown?.components && (
          <div style={{ marginTop: 12 }}>
            <div className="panel-subtitle" style={{ marginBottom: 8 }}>
              Beneish M-Score 8 項會計操縱因子明細
            </div>
            <div className="check-grid">
              {Object.entries(data.beneish_breakdown.components).map(([k, v]) => (
                <div key={k} className="check-item">
                  <span>{k}</span>
                  <strong className="mono">{Number(v).toFixed(4)}</strong>
                </div>
              ))}
            </div>
          </div>
        )}

        {showFScoreDetails && Object.keys(fDetails).length > 0 && (
          <div style={{ marginTop: 14 }}>
            <div className="panel-subtitle" style={{ marginBottom: 8 }}>
              Piotroski F-Score（總分 <strong className="mono">{val.piotroski_f_score} / 9</strong>）
            </div>
            <div className="check-grid">
              {Object.entries(fDetails).map(([code, item]: [string, any]) => (
                <div key={code} className="check-item">
                  <span>
                    <strong className="mono">{code}</strong> {item.label}
                  </span>
                  <span className={`badge ${item.pass ? 'badge-jade' : 'badge-crimson'}`}>
                    {item.pass ? '1' : '0'}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Panel 2: Valuation Band Bar + Interactive DCF & Reverse DCF */}
      <div className="panel">
        <div className="panel-header">
          <div>
            <h2 className="panel-title">二、三重內在價值估值尺（Valuation Band Bar）與互動式 Reverse DCF</h2>
            <div className="panel-subtitle">
              45% 保守業主盈餘 DCF + 35% 正常化 EV/EBIT 倍數 + 20% 正常化 FCF Yield
            </div>
          </div>
          <span className="badge badge-sapphire mono">
            Price / IV = {Number(activeVal.price_to_iv_ratio || 0).toFixed(2)}x
          </span>
        </div>

        <div className="gauge-track" aria-label="內在價值與買賣區間尺">
          <div className="gauge-zone" style={{ width: '37%', background: 'hsla(154,64%,44%,0.28)' }}>
            強力買入 ≤{fmtUsd(activeVal.strong_buy_price)}
          </div>
          <div className="gauge-zone" style={{ width: '13%', background: 'hsla(212,82%,56%,0.25)' }}>
            買入上限 {fmtUsd(activeVal.buy_ceiling_price)}
          </div>
          <div className="gauge-zone" style={{ width: '30%', background: 'hsla(215,14%,50%,0.18)' }}>
            合理持有 ({fmtUsd(ivBase)} = 100% IV)
          </div>
          <div className="gauge-zone" style={{ width: '10%', background: 'hsla(38,90%,55%,0.28)' }}>
            減倉 50%
          </div>
          <div className="gauge-zone" style={{ width: '10%', background: 'hsla(356,75%,56%,0.30)' }}>
            清倉
          </div>
          <div className="gauge-pin" style={{ left: `${pinPct}%` }} title={`現價 ${fmtUsd(latestPrice)}`} />
        </div>
        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--text-secondary)' }} className="mono">
          <span>$0</span>
          <span>現價標記：{fmtUsd(latestPrice)}</span>
          <span>120% IV: {fmtUsd(activeVal.trim_50_price)} · 135% IV: {fmtUsd(activeVal.exit_full_price)}</span>
        </div>

        <div className="grid-2" style={{ marginTop: 16 }}>
          <div>
            <div className="grid-2" style={{ gap: 10 }}>
              <div className="kpi-card">
                <div className="kpi-label">IV_Base（合成中樞）</div>
                <div className="kpi-value text-sapphire">{fmtUsd(activeVal.iv_base)}</div>
                <div className="kpi-sub">
                  DCF {fmtUsd(activeVal.iv_dcf)} · Mult {fmtUsd(activeVal.iv_multiple)} · FCF {fmtUsd(activeVal.iv_fcf)}
                </div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Reverse DCF 市場隱含增長率</div>
                <div className="kpi-value">
                  {activeVal.reverse_dcf_implied_g != null
                    ? `${(activeVal.reverse_dcf_implied_g * 100).toFixed(2)}%`
                    : 'N/A (負 FCF)'}
                </div>
                <div className="kpi-sub">
                  過去 5Y FCF CAGR：<strong className="mono">{((activeVal.fcf_cagr_5y || 0) * 100).toFixed(1)}%</strong>
                </div>
              </div>
            </div>
            <div style={{ marginTop: 10, fontSize: 12, color: 'var(--text-secondary)' }} className="mono">
              清算底價 NCAV/股：{fmtUsd(val.ncav_per_share)} · 買入上限：{fmtUsd(activeVal.buy_ceiling_price)} · 強力買入：{fmtUsd(activeVal.strong_buy_price)}
            </div>
          </div>

          <div>
            <div className="slider-row">
              <div className="slider-label">
                <span>要求折現率 Hurdle Rate</span>
                <strong>{(hurdleRate * 100).toFixed(1)}%</strong>
              </div>
              <input
                id="slider-hurdle-rate"
                type="range"
                min="0.08"
                max="0.16"
                step="0.005"
                value={hurdleRate}
                onChange={(e) => setHurdleRate(Number(e.target.value))}
              />
            </div>
            <div className="slider-row">
              <div className="slider-label">
                <span>永續增長率 Terminal Growth</span>
                <strong>{(terminalG * 100).toFixed(2)}%</strong>
              </div>
              <input
                id="slider-terminal-g"
                type="range"
                min="0.01"
                max="0.04"
                step="0.0025"
                value={terminalG}
                onChange={(e) => setTerminalG(Number(e.target.value))}
              />
            </div>
            <div className="slider-row">
              <div className="slider-label">
                <span>安全邊際 Margin of Safety (MoS)</span>
                <strong>{(mos * 100).toFixed(0)}%</strong>
              </div>
              <input
                id="slider-mos"
                type="range"
                min="0.15"
                max="0.50"
                step="0.05"
                value={mos}
                onChange={(e) => setMos(Number(e.target.value))}
              />
            </div>
          </div>
        </div>
      </div>

      {/* Panel 3: 252-Day Chart + Moving Averages + VCP Contraction */}
      <div className="panel">
        <div className="panel-header">
          <div>
            <h2 className="panel-title">三、價格結構、均線多頭排列與 VCP 波動收縮走勢</h2>
            <div className="panel-subtitle">
              白線 Close · 藍虛 EMA21 · 黃線 SMA50 · 青線 SMA150 · 灰線 SMA200 · 綠虛 Pivot / 買入區 · 紅虛停損 S
            </div>
          </div>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <span className={`badge ${mm.trend_template_pass ? 'badge-jade' : 'badge-muted'}`}>
              Stage 2: {mm.trend_template_pass ? 'PASS' : 'NO'}
            </span>
            <span className={`badge ${(mm.rs_rank ?? 0) >= 70 ? 'badge-jade' : 'badge-muted'}`}>
              RS Rank: {mm.rs_rank ?? '—'}
            </span>
            <span className={`badge ${mm.vcp_pass ? 'badge-jade' : 'badge-muted'}`}>
              VCP Score: {mm.vcp_score_100 ?? 0}/100
            </span>
          </div>
        </div>

        {chartSvg}

        {swingWaves.length > 0 && (
          <div style={{ display: 'flex', gap: 8, marginTop: 10, flexWrap: 'wrap', alignItems: 'center' }}>
            <span className="text-muted" style={{ fontSize: 12 }}>
              Swing-Wave 極值收縮波段：
            </span>
            {swingWaves.map((w) => (
              <span key={w.wave_num} className="badge badge-sapphire mono">
                Wave {w.wave_num}: {w.depth_pct}% ({fmtUsd(w.peak_price)} → {fmtUsd(w.trough_price)})
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Panel 4: Stage 2 Checklist + VCP Components + Interactive MM Trade Plan Calculator */}
      <div className="grid-2" style={{ marginTop: 16 }}>
        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">四、Stage 2 趨勢模板（8 項）與 75 日 VCP 評分明細</h2>
          </div>
          <div className="check-grid" style={{ marginBottom: 14 }}>
            {Object.entries(trendChecks).map(([k, v]) => (
              <div key={k} className="check-item">
                <span className="mono" style={{ fontSize: 11.5 }}>{k}</span>
                <span className={`badge ${v === true ? 'badge-jade' : v === false ? 'badge-crimson' : 'badge-muted'}`}>
                  {v === true ? 'PASS' : v === false ? 'FAIL' : 'N/A'}
                </span>
              </div>
            ))}
          </div>
          <div className="panel-subtitle" style={{ marginBottom: 8 }}>
            75 日混合量化 VCP 得分明細（門檻 ≥ 60 且末段深度 ≤ 8%）
          </div>
          <div className="check-grid">
            {Object.entries(vcpComp).map(([k, v]) => (
              <div key={k} className="check-item">
                <span className="mono" style={{ fontSize: 11.5 }}>{k}</span>
                <strong className="mono">{String(v)}</strong>
              </div>
            ))}
          </div>
        </div>

        <div className="panel">
          <div className="panel-header">
            <h2 className="panel-title">五、MM 買入區間、停損界線與動態倉位計算器</h2>
          </div>

          {activePlan.loose_base_warning && (
            <div className="notice-banner notice-amber">
              <span>
                <strong>鬆散基底警告（Loose Base Warning）</strong>：基底深度{' '}
                <strong className="mono">{activePlan.raw_base_depth_pct}%</strong> &gt; 8% 上限，停損已強制夾緊於 8%（建議略過或等待更緊密收縮）。
              </span>
            </div>
          )}

          <div className="grid-3" style={{ gap: 8, marginBottom: 12 }}>
            <div>
              <label htmlFor="tp-equity" className="kpi-label" style={{ display: 'block' }}>帳戶淨值 ($)</label>
              <input
                id="tp-equity"
                type="number"
                className="input mono"
                style={{ width: '100%' }}
                value={equity}
                onChange={(e) => setEquity(Number(e.target.value) || 100000)}
              />
            </div>
            <div>
              <label htmlFor="tp-risk" className="kpi-label" style={{ display: 'block' }}>風險檔位 (r_tier)</label>
              <select
                id="tp-risk"
                className="select mono"
                style={{ width: '100%' }}
                value={String(riskTier)}
                onChange={(e) => setRiskTier(Number(e.target.value))}
              >
                <option value="0.0025">0.25%</option>
                <option value="0.005">0.50%</option>
                <option value="0.0075">0.75%</option>
                <option value="0.01">1.00%</option>
                <option value="0.015">1.50%</option>
              </select>
            </div>
            <div>
              <label htmlFor="tp-entry" className="kpi-label" style={{ display: 'block' }}>自訂進場價 (可選)</label>
              <input
                id="tp-entry"
                type="number"
                step="0.01"
                className="input mono"
                style={{ width: '100%' }}
                value={entryInput ?? ''}
                placeholder={String(pivotInput)}
                onChange={(e) => setEntryInput(e.target.value ? Number(e.target.value) : undefined)}
              />
            </div>
            <div>
              <label htmlFor="tp-pivot" className="kpi-label" style={{ display: 'block' }}>突破樞軸價 P</label>
              <input
                id="tp-pivot"
                type="number"
                step="0.01"
                className="input mono"
                style={{ width: '100%' }}
                value={pivotInput}
                onChange={(e) => setPivotInput(Number(e.target.value) || 1)}
              />
            </div>
            <div>
              <label htmlFor="tp-last-low" className="kpi-label" style={{ display: 'block' }}>末段低點 L_last</label>
              <input
                id="tp-last-low"
                type="number"
                step="0.01"
                className="input mono"
                style={{ width: '100%' }}
                value={lastLowInput}
                onChange={(e) => setLastLowInput(Number(e.target.value) || 1)}
              />
            </div>
            <div>
              <label htmlFor="tp-atr14" className="kpi-label" style={{ display: 'block' }}>ATR14</label>
              <input
                id="tp-atr14"
                type="number"
                step="0.01"
                className="input mono"
                style={{ width: '100%' }}
                value={atrInput}
                onChange={(e) => setAtrInput(Number(e.target.value) || 0)}
              />
            </div>
          </div>

          <div className="grid-2" style={{ gap: 10 }}>
            <div className="kpi-card">
              <div className="kpi-label">買入區間 / 最終停損 S</div>
              <div className="kpi-value" style={{ fontSize: 17 }}>
                {fmtUsd(activePlan.buy_zone_low)}–{fmtUsd(activePlan.buy_zone_high)}{' '}
                <span className="text-crimson">/ {fmtUsd(activePlan.stop_loss)}</span>
              </div>
              <div className="kpi-sub">
                樞軸風險 {activePlan.pivot_stop_pct}% · 上限追價風險 {activePlan.max_chase_stop_pct}%
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">建議股數 / 倉位權重 / 帳戶風險</div>
              <div className="kpi-value text-jade" style={{ fontSize: 17 }}>
                {activePlan.shares} 股 ({activePlan.position_weight_pct}%)
              </div>
              <div className="kpi-sub">
                實承擔風險 {activePlan.account_risk_pct}% · +2R 需漲 +{activePlan.gain_pct_to_2r}%
              </div>
            </div>
          </div>
          <div style={{ marginTop: 10, fontSize: 12, color: 'var(--text-secondary)' }} className="mono">
            目標位：1R 免賠價 {fmtUsd(activePlan.r1_breakeven)} · 2R {fmtUsd(activePlan.r2_target)} · 3R {fmtUsd(activePlan.r3_target)}
          </div>
        </div>
      </div>

      {/* Panel 5: Point-in-Time Financial History */}
      <div className="panel" style={{ marginTop: 16 }}>
        <div className="panel-header">
          <h2 className="panel-title">六、Point-in-Time 歷史財報紀錄（嚴格按 available_date ≤ {data.as_of_date} 過濾）</h2>
        </div>
        <div className="table-wrap">
          <table className="quant-table">
            <thead>
              <tr>
                <th>期間類型</th>
                <th>結算日</th>
                <th>公開可用日 (Available)</th>
                <th className="num">營收</th>
                <th className="num">毛利</th>
                <th className="num">EBIT</th>
                <th className="num">淨利</th>
                <th className="num">營運現金流 CFO</th>
                <th className="num">資本開支 CapEx</th>
                <th className="num">總債務</th>
                <th className="num">現金</th>
              </tr>
            </thead>
            <tbody>
              {data.pit_financials.map((f, idx) => (
                <tr key={`${f.period_type}-${f.period_end_date}-${idx}`}>
                  <td>
                    <span className="badge badge-sapphire">{f.period_type}</span>
                  </td>
                  <td className="mono">{f.period_end_date}</td>
                  <td className="mono text-jade">{f.available_date}</td>
                  <td className="num">{fmtUsd(f.revenue, true)}</td>
                  <td className="num">{fmtUsd(f.gross_profit, true)}</td>
                  <td className="num">{fmtUsd(f.ebit, true)}</td>
                  <td className="num">{fmtUsd(f.net_income, true)}</td>
                  <td className="num">{fmtUsd(f.cfo, true)}</td>
                  <td className="num">{fmtUsd(f.capex, true)}</td>
                  <td className="num">{fmtUsd(f.total_debt, true)}</td>
                  <td className="num">{fmtUsd(f.cash_and_equiv, true)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
};

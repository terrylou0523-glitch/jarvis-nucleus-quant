import React, { useEffect, useMemo, useState } from 'react';
import { api } from '../api';
import type { BacktestResponse } from '../types';

const STRATEGY_ORDER = ['RESONANCE', 'MM_PROGRESSIVE', 'MM_FIXED_1PCT', 'VALUE_COMPOSITE'];
const STRATEGY_COLORS: Record<string, string> = {
  RESONANCE: 'hsl(154,64%,48%)',
  MM_PROGRESSIVE: 'hsl(212,82%,58%)',
  MM_FIXED_1PCT: 'hsl(38,90%,55%)',
  VALUE_COMPOSITE: 'hsl(192,74%,48%)',
};

const STRATEGY_LABELS: Record<string, string> = {
  RESONANCE: '雙引擎共振 (Progressive)',
  MM_PROGRESSIVE: 'MM 漸進式曝險 (0.25%-1.5%)',
  MM_FIXED_1PCT: 'MM 固定 1.0% 風險基準',
  VALUE_COMPOSITE: '實證價值 Composite Alpha',
};

export const BacktestLabView: React.FC = () => {
  const [slippageBps, setSlippageBps] = useState(10);
  const [lookbackDays, setLookbackDays] = useState(65);
  const [nMonteCarlo, setNMonteCarlo] = useState(1000);
  const [data, setData] = useState<BacktestResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedTradeStrategy, setSelectedTradeStrategy] = useState<string>('MM_PROGRESSIVE');

  const runSimulation = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.runBacktest({
        slippage_bps: slippageBps,
        lookback_days: lookbackDays,
        n_monte_carlo: nMonteCarlo,
      });
      setData(res);
    } catch (e: any) {
      setError(e.message || '回測執行失敗');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    runSimulation();
  }, []);

  const equitySvg = useMemo(() => {
    if (!data) return null;
    const curves = STRATEGY_ORDER.map((k) => ({
      key: k,
      points: data.strategies[k]?.equity_curve || [],
    })).filter((c) => c.points.length > 1);

    if (curves.length === 0) return null;
    const W = 820;
    const H = 260;
    const padL = 64;
    const padR = 16;
    const padT = 16;
    const padB = 30;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const allVals = curves.flatMap((c) => c.points.map((p: any) => Number(p.equity)));
    const minE = Math.min(...allVals) * 0.99;
    const maxE = Math.max(...allVals) * 1.01;
    const spanE = Math.max(100, maxE - minE);
    const nPts = Math.max(...curves.map((c) => c.points.length));

    const xAt = (i: number) => padL + (i / Math.max(1, nPts - 1)) * plotW;
    const yAt = (e: number) => padT + ((maxE - e) / spanE) * plotH;

    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((t) => maxE - t * spanE);
    const baseDates = curves[0].points;

    return (
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', height: 'auto', display: 'block' }}>
        {yTicks.map((v, i) => (
          <g key={i}>
            <line x1={padL} x2={W - padR} y1={yAt(v)} y2={yAt(v)} stroke="hsl(220,16%,20%)" strokeDasharray="3 3" />
            <text x={padL - 8} y={yAt(v) + 4} textAnchor="end" fill="hsl(215,14%,62%)" fontSize="10" fontFamily="JetBrains Mono">
              ${Math.round(v).toLocaleString()}
            </text>
          </g>
        ))}

        {curves.map((c) => {
          const d = c.points
            .map((p: any, idx: number) => `${idx === 0 ? 'M' : 'L'}${xAt(idx).toFixed(1)},${yAt(p.equity).toFixed(1)}`)
            .join(' ');
          return <path key={c.key} d={d} fill="none" stroke={STRATEGY_COLORS[c.key]} strokeWidth="2.1" />;
        })}

        <text x={padL} y={H - 6} fill="hsl(215,14%,62%)" fontSize="10" fontFamily="JetBrains Mono">
          {baseDates[0]?.date}
        </text>
        <text x={W - padR} y={H - 6} textAnchor="end" fill="hsl(215,14%,62%)" fontSize="10" fontFamily="JetBrains Mono">
          {baseDates[baseDates.length - 1]?.date}
        </text>
      </svg>
    );
  }, [data]);

  const trades = data?.strategies?.[selectedTradeStrategy]?.closed_trades || [];
  const delistedIncluded = data?.strategies?.MM_PROGRESSIVE?.delisted_tickers_included || [];

  return (
    <section aria-label="無偏差回測與期望值蒙地卡羅實驗室">
      <div className="page-header">
        <div>
          <h1>Walk-Forward 無偏差回測與期望值／滑價實驗室</h1>
          <p>
            強制納入已退市股票（消除倖存者偏差）、嚴格按 available_date 對齊財報（零前視偏差）、隔日開盤跳空穿價撮合與 Markov 多空切換蒙地卡羅驗證。
          </p>
        </div>
      </div>

      <div className="panel">
        <div className="control-bar" style={{ marginBottom: 0 }}>
          <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
            <div>
              <label htmlFor="bt-slippage" className="kpi-label" style={{ display: 'block' }}>撮合滑價 (bps)</label>
              <input
                id="bt-slippage"
                type="number"
                className="input mono"
                style={{ width: 95 }}
                value={slippageBps}
                onChange={(e) => setSlippageBps(Number(e.target.value) || 0)}
              />
            </div>
            <div>
              <label htmlFor="bt-lookback" className="kpi-label" style={{ display: 'block' }}>滾動視窗 (交易日)</label>
              <input
                id="bt-lookback"
                type="number"
                className="input mono"
                style={{ width: 105 }}
                value={lookbackDays}
                onChange={(e) => setLookbackDays(Math.max(20, Number(e.target.value) || 65))}
              />
            </div>
            <div>
              <label htmlFor="bt-mc" className="kpi-label" style={{ display: 'block' }}>蒙地卡羅路徑數</label>
              <input
                id="bt-mc"
                type="number"
                className="input mono"
                style={{ width: 115 }}
                value={nMonteCarlo}
                onChange={(e) => setNMonteCarlo(Math.max(200, Number(e.target.value) || 1000))}
              />
            </div>
          </div>
          <button id="btn-run-backtest" type="button" className="btn btn-primary" onClick={runSimulation} disabled={loading}>
            {loading ? '正在執行 Walk-Forward 回測…' : '重新執行回測與蒙地卡羅'}
          </button>
        </div>
      </div>

      {error && (
        <div className="notice-banner notice-crimson" style={{ marginTop: 12 }}>
          <span>{error}</span>
        </div>
      )}

      {data && (
        <>
          {/* Walk-Forward Summary Table */}
          <div className="panel" style={{ marginTop: 16 }}>
            <div className="panel-header">
              <div>
                <h2 className="panel-title">一、Walk-Forward 實盤級撮合績效比較（含跳空穿價與退市股清算）</h2>
                <div className="panel-subtitle">
                  已納入歷史退市股（零倖存者偏差）：<strong className="mono">{delistedIncluded.join(', ') || 'None'}</strong>
                </div>
              </div>
            </div>

            <div className="table-wrap">
              <table className="quant-table">
                <thead>
                  <tr>
                    <th>策略模型</th>
                    <th className="num">期末淨值</th>
                    <th className="num">總報酬 %</th>
                    <th className="num">最大回撤 MaxDD</th>
                    <th className="num">成交筆數</th>
                    <th className="num">勝率 %</th>
                    <th className="num">平均獲利 R</th>
                    <th className="num">真實平均虧損 R (警戒 -1.35R)</th>
                    <th className="num">期望值 E(R)</th>
                    <th className="num">Profit Factor</th>
                  </tr>
                </thead>
                <tbody>
                  {STRATEGY_ORDER.map((k) => {
                    const s = data.strategies[k];
                    if (!s) return null;
                    return (
                      <tr key={k}>
                        <td>
                          <span
                            style={{
                              display: 'inline-block',
                              width: 10,
                              height: 10,
                              borderRadius: 2,
                              background: STRATEGY_COLORS[k],
                              marginRight: 8,
                            }}
                          />
                          <strong>{STRATEGY_LABELS[k]}</strong>
                        </td>
                        <td className="num">${Number(s.final_equity).toLocaleString()}</td>
                        <td className="num">
                          <span className={s.total_return_pct >= 0 ? 'text-jade' : 'text-crimson'}>
                            {s.total_return_pct >= 0 ? '+' : ''}
                            {s.total_return_pct}%
                          </span>
                        </td>
                        <td className="num text-amber">{s.max_drawdown_pct}%</td>
                        <td className="num">{s.trade_count}</td>
                        <td className="num">{s.win_rate_pct}%</td>
                        <td className="num text-jade">+{s.avg_win_r}R</td>
                        <td className="num">
                          <span className={s.slippage_danger_flag ? 'text-crimson' : 'text-jade'}>
                            {s.avg_loss_r}R {s.slippage_danger_flag ? '⚠ 接近 -1.35R' : '✓ 安全'}
                          </span>
                        </td>
                        <td className="num">
                          <span className={s.expectancy_r >= 0 ? 'text-jade' : 'text-crimson'}>
                            {s.expectancy_r >= 0 ? '+' : ''}
                            {s.expectancy_r}R
                          </span>
                        </td>
                        <td className="num">{s.profit_factor}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div style={{ marginTop: 16 }}>{equitySvg}</div>
          </div>

          {/* Expectancy & Slippage Sensitivity Matrices */}
          <div className="panel" style={{ marginTop: 16 }}>
            <div className="panel-header">
              <div>
                <h2 className="panel-title">二、期望值 E = W·R_win − (1−W)·R_loss 與跳空滑價敏感度矩陣</h2>
                <div className="panel-subtitle">
                  對比理想停損（-1.0R）與流動性跳空惡化 35%（-1.35R）：唯有平均獲利 ≥ 2.5R 或勝率 ≥ 45% + 2.0R 方具抗滑價韌性。
                </div>
              </div>
            </div>

            <div className="grid-2">
              {[
                { title: '理想停損場景 (Avg Loss = -1.00R)', rows: data.expectancy_matrices.ideal_1_0r },
                { title: '跳空與滑價摩擦場景 (Avg Loss = -1.35R)', rows: data.expectancy_matrices.slippage_1_35r },
              ].map((mat) => (
                <div key={mat.title} className="table-wrap">
                  <div style={{ padding: '8px 12px', background: 'var(--bg-inset)', fontWeight: 600, fontSize: 12 }}>
                    {mat.title}
                  </div>
                  <table className="quant-table">
                    <thead>
                      <tr>
                        <th>勝率 \ 獲利</th>
                        {data.expectancy_matrices.avg_wins.map((w) => (
                          <th key={w} className="num">{w.toFixed(1)}R</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {mat.rows.map((r) => (
                        <tr key={r.win_rate_pct}>
                          <td className="mono">{r.win_rate_pct}%</td>
                          {r.cells.map((c) => (
                            <td key={c.avg_win_r} className="num">
                              <span className={c.positive ? 'text-jade' : 'text-crimson'}>
                                {c.expectancy_r >= 0 ? '+' : ''}
                                {c.expectancy_r.toFixed(3)}R
                              </span>
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ))}
            </div>
          </div>

          {/* Markov Regime-Switching Monte Carlo */}
          <div className="panel" style={{ marginTop: 16 }}>
            <div className="panel-header">
              <div>
                <h2 className="panel-title">
                  三、Markov 多空狀態切換蒙地卡羅模擬（{data.markov_monte_carlo.n_paths} 條路徑 × {data.markov_monte_carlo.n_trades} 筆交易）
                </h2>
                <div className="panel-subtitle">
                  驗證「漸進式曝險 (0.25%–1.50%)」在 65% 多頭趨勢 / 35% 震盪空頭輪動下，如何在不依賴宏觀預測的情況下壓低 MaxDD 並提升報酬回撤比。
                </div>
              </div>
            </div>

            <div className="table-wrap">
              <table className="quant-table">
                <thead>
                  <tr>
                    <th>資金管理策略</th>
                    <th className="num">中位數總報酬</th>
                    <th className="num">平均總報酬</th>
                    <th className="num">中位數 MaxDD</th>
                    <th className="num">95 分位極端 MaxDD</th>
                    <th className="num">報酬 / 回撤比</th>
                  </tr>
                </thead>
                <tbody>
                  {[data.markov_monte_carlo.fixed, data.markov_monte_carlo.progressive].map((mc: any) => (
                    <tr key={mc.strategy}>
                      <td><strong>{mc.strategy}</strong></td>
                      <td className="num text-jade">+{mc.median_return_pct}%</td>
                      <td className="num">+{mc.mean_return_pct}%</td>
                      <td className="num text-amber">{mc.median_max_dd_pct}%</td>
                      <td className="num text-crimson">{mc.p95_max_dd_pct}%</td>
                      <td className="num" style={{ fontWeight: 700 }}>{mc.return_to_dd_ratio}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Closed Trades Log */}
          <div className="panel" style={{ marginTop: 16 }}>
            <div className="panel-header">
              <h2 className="panel-title">四、Walk-Forward 模擬成交明細（含開盤跳空穿價檢核）</h2>
              <select
                id="select-trade-log-strategy"
                className="select"
                value={selectedTradeStrategy}
                onChange={(e) => setSelectedTradeStrategy(e.target.value)}
              >
                {STRATEGY_ORDER.map((k) => (
                  <option key={k} value={k}>
                    {STRATEGY_LABELS[k]}
                  </option>
                ))}
              </select>
            </div>
            <div className="table-wrap">
              <table className="quant-table">
                <thead>
                  <tr>
                    <th>代號</th>
                    <th>進場日</th>
                    <th>出場日</th>
                    <th className="num">進場開盤價</th>
                    <th className="num">出場價</th>
                    <th className="num">股數</th>
                    <th className="num">實現 R 值</th>
                    <th className="num">損益 USD</th>
                    <th>出場機制 / 跳空標記</th>
                  </tr>
                </thead>
                <tbody>
                  {trades.length === 0 ? (
                    <tr>
                      <td colSpan={9} className="text-muted">
                        此視窗內無平倉交易。
                      </td>
                    </tr>
                  ) : (
                    trades.map((tr: any, i: number) => (
                      <tr key={`${tr.ticker}-${i}`}>
                        <td className="mono">{tr.ticker}</td>
                        <td className="mono">{tr.entry_date}</td>
                        <td className="mono">{tr.exit_date}</td>
                        <td className="num">${Number(tr.entry_price).toFixed(2)}</td>
                        <td className="num">${Number(tr.exit_price).toFixed(2)}</td>
                        <td className="num">{tr.shares}</td>
                        <td className="num">
                          <span className={tr.realized_r >= 0 ? 'text-jade' : 'text-crimson'}>
                            {tr.realized_r >= 0 ? '+' : ''}
                            {tr.realized_r}R
                          </span>
                        </td>
                        <td className="num">
                          <span className={tr.pnl_usd >= 0 ? 'text-jade' : 'text-crimson'}>
                            ${Number(tr.pnl_usd).toFixed(2)}
                          </span>
                        </td>
                        <td>
                          <span className={`badge ${tr.gap_down_fill ? 'badge-crimson' : 'badge-muted'}`}>
                            {tr.exit_reason}
                          </span>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </section>
  );
};

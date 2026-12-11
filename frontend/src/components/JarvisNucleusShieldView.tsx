import React, { useEffect, useRef, useState } from 'react';
import { api } from '../api';
import type { RiskDashboardResponse, ScannerStatusResponse } from '../types';

interface Props {
  onSelectTicker: (ticker: string) => void;
  onDataRefreshed: () => Promise<void>;
}

export const JarvisNucleusShieldView: React.FC<Props> = ({ onSelectTicker, onDataRefreshed }) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [scanner, setScanner] = useState<ScannerStatusResponse | null>(null);
  const [risk, setRisk] = useState<RiskDashboardResponse | null>(null);
  const [scanning, setScanning] = useState(false);
  const [deriskBusy, setDeriskBusy] = useState(false);
  const [banner, setBanner] = useState<string | null>(null);
  const [errMsg, setErrMsg] = useState<string | null>(null);
  const [lockedTicker, setLockedTicker] = useState<string>('MLI');

  const loadAll = async () => {
    setErrMsg(null);
    try {
      const [sc, rk] = await Promise.all([api.getScannerStatus(false), api.getRiskDashboard(false)]);
      setScanner(sc);
      setRisk(rk);
      const top = sc.latest_run?.top_candidates || [];
      if (top.length > 0) setLockedTicker(top[0].ticker);
    } catch (e: any) {
      setErrMsg(e.message || '載入 J.A.R.V.I.S. 中樞失敗');
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    let raf = 0;
    let angle = 0.4;
    const pts: Array<{ x: number; y: number; z: number; gold: boolean }> = [];
    const golden = Math.PI * (3 - Math.sqrt(5));
    for (let i = 0; i < 120; i++) {
      const y = 1 - (i / 119) * 2;
      const r = Math.sqrt(1 - y * y);
      const th = golden * i;
      const shell = i % 3 === 0 ? 0.56 : 0.94;
      pts.push({ x: Math.cos(th) * r * shell, y: y * shell, z: Math.sin(th) * r * shell, gold: shell < 0.7 });
    }

    const draw = () => {
      angle += 0.006;
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      const cx = canvas.width / 2;
      const cy = canvas.height / 2;
      const R = 82;

      const grad = ctx.createRadialGradient(cx, cy, 4, cx, cy, R * 1.2);
      grad.addColorStop(0, 'rgba(255, 176, 32, 0.36)');
      grad.addColorStop(0.45, 'rgba(0, 229, 255, 0.14)');
      grad.addColorStop(1, 'rgba(0, 229, 255, 0)');
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(cx, cy, R * 1.2, 0, Math.PI * 2);
      ctx.fill();

      ctx.strokeStyle = 'rgba(0, 229, 255, 0.3)';
      ctx.beginPath();
      ctx.arc(cx, cy, R * 1.15, 0, Math.PI * 2);
      ctx.stroke();

      const cosA = Math.cos(angle);
      const sinA = Math.sin(angle);
      pts.forEach((p) => {
        const x1 = p.x * cosA - p.z * sinA;
        const z1 = p.x * sinA + p.z * cosA;
        const k = 3.2 / (3.2 - z1);
        const sx = cx + x1 * R * k;
        const sy = cy + p.y * R * k;
        ctx.fillStyle = p.gold ? 'rgba(255, 176, 32, 0.85)' : 'rgba(0, 229, 255, 0.78)';
        ctx.beginPath();
        ctx.arc(sx, sy, p.gold ? 2.1 : 1.5, 0, Math.PI * 2);
        ctx.fill();
      });
      raf = requestAnimationFrame(draw);
    };
    draw();
    return () => cancelAnimationFrame(raf);
  }, []);

  const handleRunScan = async (live: boolean) => {
    setScanning(true);
    setBanner(null);
    setErrMsg(null);
    try {
      const res = await api.runMarketScan({ scope: 'US_FULL_MARKET', batch_limit: 40, live_network: live });
      setBanner(
        `全市場掃描完成（${res.trigger_type}）：SEC ${res.funnel.sec_exchange_total} 檔 → 分析 ${res.funnel.scanned_universe_count} 檔 → 共振 ${res.funnel.prime_resonance_count} 檔`
      );
      await loadAll();
      await onDataRefreshed();
    } catch (e: any) {
      setErrMsg(`掃描失敗：${e.message}`);
    } finally {
      setScanning(false);
    }
  };

  const handleFreqChange = async (freq: 'DAILY_CLOSE' | 'TWICE_DAILY' | 'EVERY_6H') => {
    if (!scanner) return;
    const upd = await api.saveScanSchedule({
      enabled: scanner.schedule.enabled,
      frequency_mode: freq,
      preferred_utc_hour: scanner.schedule.preferred_utc_hour,
      preferred_utc_minute: scanner.schedule.preferred_utc_minute,
    });
    setScanner(upd);
  };

  const handleRegimeOverride = async (override: string | null) => {
    if (!risk) return;
    const upd = await api.saveRiskPolicy({
      max_portfolio_heat_pct: risk.policy.max_portfolio_heat_pct,
      max_single_position_pct: risk.policy.max_single_position_pct,
      max_sector_exposure_pct: risk.policy.max_sector_exposure_pct,
      drawdown_halt_pct: risk.policy.drawdown_halt_pct,
      regime_override: override,
    });
    setRisk(upd);
  };

  const handleAutoDerisk = async () => {
    setDeriskBusy(true);
    setBanner(null);
    try {
      const res = await api.autoDerisk();
      setRisk(res.risk_dashboard);
      setBanner(
        `自動風控完成：平倉 ${(res.closed_tickers || []).join(', ') || '無'} · 保本上移 ${(res.breakeven_upgraded_tickers || []).join(', ') || '無'} · 本金熱度 ${res.heat_before_pct}% → ${res.heat_after_pct}%`
      );
      await onDataRefreshed();
    } finally {
      setDeriskBusy(false);
    }
  };

  const latest = scanner?.latest_run;
  const topCandidates: Array<Record<string, any>> = latest?.top_candidates || [];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      {banner && (
        <div className="panel" style={{ borderColor: 'var(--accent-jade)', color: 'var(--accent-jade)' }}>
          {banner}
        </div>
      )}
      {errMsg && (
        <div className="panel" style={{ borderColor: 'var(--accent-crimson)', color: 'var(--accent-crimson)' }}>
          {errMsg}
        </div>
      )}

      <div className="jarvis-hud-grid">
        {/* J.A.R.V.I.S. Nucleus & Full Market Scanner */}
        <section className="panel">
          <div className="panel-header">
            <h2 className="panel-title">J.A.R.V.I.S. NUCLEUS 全市場掃描 &amp; 每日自動排程</h2>
            <span className="mono text-jade">
              {scanner?.schedule.daily_quota_met ? '每日任務已達標 ≥1 次' : '待掃描'}
            </span>
          </div>

          <div className="jarvis-core-box" style={{ marginBottom: 14 }}>
            <canvas ref={canvasRef} width={240} height={240} />
            <div className="mono text-muted" style={{ fontSize: 12, marginTop: 6 }}>
              目標鎖定：<strong className="text-amber">{lockedTicker}</strong> ·{' '}
              <button type="button" className="btn" onClick={() => onSelectTicker(lockedTicker)}>
                深入分析 {lockedTicker} →
              </button>
            </div>
          </div>

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 14 }}>
            <button
              id="btn-jarvis-sweep-offline"
              type="button"
              className="btn btn-primary"
              disabled={scanning}
              onClick={() => handleRunScan(false)}
            >
              {scanning ? '掃描中...' : '⚡ 立即全池掃描 (SQLite)'}
            </button>
            <button
              id="btn-jarvis-sweep-live"
              type="button"
              className="btn"
              disabled={scanning}
              onClick={() => handleRunScan(true)}
            >
              {scanning ? '連線擷取中...' : '🌐 實盤更新掃描 (SEC + Yahoo)'}
            </button>
            <select
              className="select"
              value={scanner?.schedule.frequency_mode || 'DAILY_CLOSE'}
              onChange={(e) => handleFreqChange(e.target.value as any)}
            >
              <option value="DAILY_CLOSE">每日 1 次（收盤強制執行）</option>
              <option value="TWICE_DAILY">每日 2 次（盤前＋盤後）</option>
              <option value="EVERY_6H">每 6 小時全自動掃描</option>
            </select>
          </div>

          {latest && (
            <div className="jarvis-funnel" style={{ marginBottom: 12 }}>
              <div className="jarvis-funnel-step mono">
                <div className="kpi-label">SEC 美股</div>
                <strong>{latest.sec_exchange_total}</strong>
              </div>
              <div className="jarvis-funnel-step mono">
                <div className="kpi-label">流動性池</div>
                <strong className="text-sapphire">{latest.liquid_universe_count}</strong>
              </div>
              <div className="jarvis-funnel-step mono">
                <div className="kpi-label">Stage 2</div>
                <strong className="text-sapphire">{latest.stage2_pass_count}</strong>
              </div>
              <div className="jarvis-funnel-step mono">
                <div className="kpi-label">法證過關</div>
                <strong className="text-amber">{latest.forensic_pass_count}</strong>
              </div>
              <div className="jarvis-funnel-step mono">
                <div className="kpi-label">雙引擎共振</div>
                <strong className="text-jade">{latest.prime_resonance_count}</strong>
              </div>
            </div>
          )}

          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            {topCandidates.slice(0, 8).map((c) => (
              <button
                key={c.ticker}
                type="button"
                className="btn mono"
                onClick={() => {
                  setLockedTicker(c.ticker);
                  onSelectTicker(c.ticker);
                }}
              >
                {c.ticker} ({c.resonance_score})
              </button>
            ))}
          </div>
        </section>

        {/* 5-Layer Risk Control Center */}
        <section className="panel">
          <div className="panel-header">
            <h2 className="panel-title">SHIELD 五層機構級量化風控中樞</h2>
            <span className={`mono ${risk?.shield_status === 'SHIELD_NOMINAL' ? 'text-jade' : 'text-crimson'}`}>
              {risk?.shield_status || 'LOADING'}
            </span>
          </div>

          {risk && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div className="kpi-strip" style={{ marginBottom: 0 }}>
                <div className="kpi-card">
                  <div className="kpi-label">本金熱度 (Principal Heat)</div>
                  <div className="kpi-value mono">
                    {risk.portfolio_heat.principal_heat_pct}% / {risk.policy.max_portfolio_heat_pct}%
                  </div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-label">1D 95% VaR / -1.35R 跳空</div>
                  <div className="kpi-value mono text-amber">
                    -${risk.var_and_stress.var_95_1d_usd.toLocaleString()} / -$
                    {risk.var_and_stress.overnight_gap_1_35r_usd.toLocaleString()}
                  </div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-label">大盤市況 ({risk.regime.regime})</div>
                  <div className="kpi-value mono">{risk.regime.risk_multiplier}x 配額</div>
                </div>
              </div>

              <div className="jarvis-meter-track">
                <div
                  className="jarvis-meter-fill"
                  style={{
                    width: `${Math.min(100, (risk.portfolio_heat.principal_heat_pct / Math.max(1, risk.policy.max_portfolio_heat_pct)) * 100)}%`,
                    background:
                      risk.portfolio_heat.principal_heat_pct >= risk.policy.max_portfolio_heat_pct
                        ? 'var(--accent-crimson)'
                        : 'var(--accent-jade)',
                  }}
                />
              </div>

              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                {[
                  [null, '實盤自適應 (AUTO)'],
                  ['BULL_CONFIRMED', '多頭全額'],
                  ['VOLATILE_CAUTION', '警戒減半'],
                  ['BEAR_LOCKDOWN', '空頭封鎖 (禁止開倉)'],
                ].map(([ov, label]) => (
                  <button
                    key={String(ov)}
                    type="button"
                    className={`btn ${(risk.policy.regime_override ?? null) === ov ? 'btn-primary' : ''}`}
                    onClick={() => handleRegimeOverride(ov as string | null)}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <div>
                <button
                  id="btn-vite-auto-derisk"
                  type="button"
                  className="btn"
                  style={{ borderColor: 'var(--accent-crimson)', color: 'var(--accent-crimson)' }}
                  disabled={deriskBusy}
                  onClick={handleAutoDerisk}
                >
                  {deriskBusy ? '執行減倉中...' : '🛡️ 一鍵自動風控減倉 & 贏家保本上移'}
                </button>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
};

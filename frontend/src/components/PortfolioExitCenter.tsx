import React, { useEffect, useState } from 'react';
import { api } from '../api';
import type { PortfolioResponse } from '../types';

interface PortfolioExitCenterProps {
  onSelectTicker: (ticker: string) => void;
  onPortfolioChanged: () => Promise<void>;
}

function severityBadge(sev: string) {
  if (sev === 'CRITICAL') return <span className="badge badge-crimson">CRITICAL</span>;
  if (sev === 'HIGH') return <span className="badge badge-amber">HIGH</span>;
  if (sev === 'MEDIUM' || sev === 'RISK_CAP') return <span className="badge badge-sapphire">{sev}</span>;
  if (sev === 'SCHEDULED') return <span className="badge badge-cyan">SCHEDULED</span>;
  return <span className="badge badge-jade">INFO</span>;
}

export const PortfolioExitCenter: React.FC<PortfolioExitCenterProps> = ({
  onSelectTicker,
  onPortfolioChanged,
}) => {
  const [data, setData] = useState<PortfolioResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Next-Bar Simulator State
  const [simPosId, setSimPosId] = useState<number | ''>('');
  const [simOpen, setSimOpen] = useState(56.5);
  const [simHigh, setSimHigh] = useState(58.5);
  const [simLow, setSimLow] = useState(56.0);
  const [simClose, setSimClose] = useState(57.8);
  const [simVolMult, setSimVolMult] = useState(1.4);
  const [simDte, setSimDte] = useState<string>('2');
  const [simResult, setSimResult] = useState<Record<string, any> | null>(null);

  const loadPortfolio = async () => {
    setLoading(true);
    try {
      const res = await api.getPortfolio();
      setData(res);
      const openPos = res.positions.filter((p) => p.is_open === 1);
      if (openPos.length > 0 && simPosId === '') {
        const first = openPos[0];
        setSimPosId(first.position_id);
        setSimOpen(Number(first.current_price));
        setSimHigh(Number((first.current_price * 1.02).toFixed(2)));
        setSimLow(Number((first.current_price * 0.985).toFixed(2)));
        setSimClose(Number(first.current_price));
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadPortfolio();
  }, []);

  const handleAlertAction = async (alertId: number, action: 'execute' | 'acknowledge') => {
    setBusyId(alertId);
    setStatusMsg(null);
    try {
      const res = await api.actOnAlert(
        alertId,
        action,
        action === 'acknowledge' ? '用戶手動覆核並記錄' : undefined
      );
      setStatusMsg(
        action === 'execute'
          ? `已執行 ${res.ticker} (${res.rule_code})：剩餘 ${res.shares_remaining} 股，停損 ${res.new_stop_loss ?? '—'}`
          : `已標記警報 #${alertId} 為已讀`
      );
      await loadPortfolio();
      await onPortfolioChanged();
    } catch (e: any) {
      setStatusMsg(`操作失敗：${e.message}`);
    } finally {
      setBusyId(null);
    }
  };

  const handleSelectSimPos = (pid: number) => {
    setSimPosId(pid);
    setSimResult(null);
    const pos = data?.positions.find((p) => p.position_id === pid);
    if (pos) {
      const px = Number(pos.current_price);
      setSimOpen(px);
      setSimHigh(Number((px * 1.02).toFixed(2)));
      setSimLow(Number((px * 0.985).toFixed(2)));
      setSimClose(px);
    }
  };

  const handleRunSim = async (apply: boolean) => {
    if (!simPosId) return;
    const res = await api.simulateBar({
      position_id: Number(simPosId),
      open: simOpen,
      high: simHigh,
      low: simLow,
      close: simClose,
      volume_mult: simVolMult,
      days_to_earnings: simDte.trim() === '' ? null : Number(simDte),
      apply,
    });
    setSimResult(res);
    if (apply) {
      await loadPortfolio();
      await onPortfolioChanged();
    }
  };

  if (loading && !data) {
    return (
      <div className="panel">
        <p className="text-muted">載入持倉與出貨狀態機中…</p>
      </div>
    );
  }
  if (!data) return null;

  const rm = data.risk_manager;
  const openPositions = data.positions.filter((p) => p.is_open === 1);
  const closedPositions = data.positions.filter((p) => p.is_open === 0);
  const activeAlerts = data.alerts.filter((a) => a.acknowledged === 0);

  return (
    <section aria-label="持倉與雙軌出貨監控中心">
      <div className="page-header">
        <div>
          <h1>持倉與雙軌出貨狀態機中心（Portfolio &amp; Exit Engine）</h1>
          <p>
            整合價值投資五大剛性賣出規則（EXIT-01 至 EXIT-05）與 MM 動能七階段追蹤狀態機（保本棘輪、2.5R 強勢減半、50SMA 破線與財報跳空防護）。
          </p>
        </div>
      </div>

      {statusMsg && (
        <div className="notice-banner notice-jade" role="status">
          <span>{statusMsg}</span>
        </div>
      )}

      {/* Progressive Exposure State Strip */}
      <div className="kpi-strip">
        <div className="kpi-card">
          <div className="kpi-label">帳戶總淨值 (Account Equity)</div>
          <div className="kpi-value">${rm.account_equity.toLocaleString()}</div>
          <div className="kpi-sub">單筆倉位上限 25% (MM) / 15% (Value)</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">漸進式風險檔位 (Risk Tier)</div>
          <div className="kpi-value text-sapphire">{rm.risk_tier_pct}%</div>
          <div className="kpi-sub">動態範圍：0.25% – 1.50%（僅於全平倉結算時切換）</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">連勝 / 連敗紀錄</div>
          <div className="kpi-value">
            <span className="text-jade">{rm.consecutive_wins}W</span> /{' '}
            <span className="text-crimson">{rm.consecutive_losses}L</span>
          </div>
          <div className="kpi-sub">連虧 ≥ 2 筆減半 · 連勝 ≥ 2 筆升檔 1.5×</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">待處理出貨警報</div>
          <div className={`kpi-value ${activeAlerts.length > 0 ? 'text-crimson' : 'text-jade'}`}>
            {activeAlerts.length}
          </div>
          <div className="kpi-sub">EXIT-01 與 Hard Stop 嚴格最高優先級</div>
        </div>
      </div>

      {/* Prioritized Alerts Panel */}
      <div className="panel">
        <div className="panel-header">
          <div>
            <h2 className="panel-title">主動出貨警報佇列（按優先級排序）</h2>
            <div className="panel-subtitle">
              一鍵執行建議指令將即時更新持倉股數、單向調升停損棘輪，並於全額平倉後回饋至漸進式風險管理器。
            </div>
          </div>
        </div>

        {activeAlerts.length === 0 ? (
          <div className="notice-banner notice-jade">
            <span>目前所有進行中持倉均無未確認之出貨警報。</span>
          </div>
        ) : (
          <div className="table-wrap">
            <table className="quant-table">
              <thead>
                <tr>
                  <th>優先級 / 嚴重度</th>
                  <th>引擎</th>
                  <th>代號</th>
                  <th>規則代碼</th>
                  <th>建議賣出比例</th>
                  <th>觸發原因與系統行動建議</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {activeAlerts.map((a) => (
                  <tr key={a.alert_id}>
                    <td>{severityBadge(a.severity)}</td>
                    <td>
                      <span className="badge badge-sapphire">{a.engine_type}</span>
                    </td>
                    <td>
                      <button type="button" className="ticker-link" onClick={() => onSelectTicker(a.ticker)}>
                        {a.ticker}
                      </button>
                    </td>
                    <td className="mono">{a.rule_code}</td>
                    <td className="mono">{(Number(a.sell_pct) * 100).toFixed(0)}%</td>
                    <td style={{ whiteSpace: 'normal', maxWidth: 420 }}>{a.recommended_action}</td>
                    <td>
                      <div style={{ display: 'flex', gap: 6 }}>
                        <button
                          id={`btn-exec-alert-${a.alert_id}`}
                          type="button"
                          className={`btn ${a.severity === 'CRITICAL' ? 'btn-danger' : 'btn-primary'}`}
                          disabled={busyId === a.alert_id}
                          onClick={() => handleAlertAction(a.alert_id, 'execute')}
                        >
                          執行動作
                        </button>
                        <button
                          id={`btn-ack-alert-${a.alert_id}`}
                          type="button"
                          className="btn"
                          disabled={busyId === a.alert_id}
                          onClick={() => handleAlertAction(a.alert_id, 'acknowledge')}
                        >
                          忽略
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Open Positions */}
      <div className="panel" style={{ marginTop: 16 }}>
        <div className="panel-header">
          <h2 className="panel-title">進行中持倉監控表（{openPositions.length} 筆）</h2>
        </div>
        <div className="table-wrap">
          <table className="quant-table">
            <thead>
              <tr>
                <th>代號</th>
                <th>引擎 / 策略</th>
                <th className="num">持股數</th>
                <th className="num">成本均價</th>
                <th className="num">現價</th>
                <th className="num">浮動損益</th>
                <th className="num">權重 %</th>
                <th className="num">Price/IV</th>
                <th className="num">F-Score</th>
                <th className="num">當前停損</th>
                <th className="num">R 倍數</th>
                <th>MM 保護狀態</th>
              </tr>
            </thead>
            <tbody>
              {openPositions.map((p) => (
                <tr key={p.position_id}>
                  <td>
                    <button type="button" className="ticker-link" onClick={() => onSelectTicker(p.ticker)}>
                      {p.ticker}
                    </button>
                  </td>
                  <td>
                    <span className="badge badge-sapphire">{p.engine_type}</span>{' '}
                    <span className="text-muted" style={{ fontSize: 11 }}>{p.strategy_tag}</span>
                  </td>
                  <td className="num">{p.shares_held}</td>
                  <td className="num">${Number(p.avg_cost_basis).toFixed(2)}</td>
                  <td className="num">${Number(p.current_price).toFixed(2)}</td>
                  <td className="num">
                    <span className={p.unrealized_pnl_pct >= 0 ? 'text-jade' : 'text-crimson'}>
                      {p.unrealized_pnl_pct >= 0 ? '+' : ''}
                      {p.unrealized_pnl_pct}%
                    </span>
                  </td>
                  <td className="num">
                    <span className={p.weight_pct > 15 ? 'text-amber' : ''}>{p.weight_pct}%</span>
                  </td>
                  <td className="num">{p.price_to_iv_ratio != null ? `${p.price_to_iv_ratio.toFixed(2)}x` : '—'}</td>
                  <td className="num">{p.piotroski_f_score ?? '—'}/9</td>
                  <td className="num">
                    {p.current_stop_loss != null ? `$${Number(p.current_stop_loss).toFixed(2)}` : '基本面停損'}
                  </td>
                  <td className="num">
                    {p.current_r_multiple != null ? (
                      <span className={p.current_r_multiple >= 1.5 ? 'text-jade' : ''}>
                        {p.current_r_multiple.toFixed(2)}R
                      </span>
                    ) : (
                      '—'
                    )}
                  </td>
                  <td>
                    {p.free_roll_active === 1 && <span className="badge badge-jade">FREE ROLL</span>}{' '}
                    {p.partial_sold_2r === 1 && <span className="badge badge-cyan">2.5R LOCKED</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {/* Interactive Next-Bar Exit State Machine Simulator */}
      <div className="panel" style={{ marginTop: 16 }}>
        <div className="panel-header">
          <div>
            <h2 className="panel-title">次日 K 棒壓力測試與 7 階段狀態機沙盒模擬器</h2>
            <div className="panel-subtitle">
              測試任意開高低收、爆量破線或財報倒數情景，即時驗證硬停損、Squat 減碼、1.5R 保本、2.5R 分批、高潮見頂與財報跳空防護。
            </div>
          </div>
        </div>

        <div className="grid-3" style={{ gap: 10, marginBottom: 12 }}>
          <div>
            <label htmlFor="sim-pos-select" className="kpi-label" style={{ display: 'block' }}>選擇模擬持倉</label>
            <select
              id="sim-pos-select"
              className="select mono"
              style={{ width: '100%' }}
              value={String(simPosId)}
              onChange={(e) => handleSelectSimPos(Number(e.target.value))}
            >
              {openPositions.map((p) => (
                <option key={p.position_id} value={p.position_id}>
                  {p.ticker} ({p.shares_held}sh @ ${p.avg_cost_basis}, Stop ${p.current_stop_loss ?? 'N/A'})
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="sim-open" className="kpi-label" style={{ display: 'block' }}>Open ($)</label>
            <input id="sim-open" type="number" step="0.01" className="input mono" style={{ width: '100%' }} value={simOpen} onChange={(e) => setSimOpen(Number(e.target.value))} />
          </div>
          <div>
            <label htmlFor="sim-high" className="kpi-label" style={{ display: 'block' }}>High ($)</label>
            <input id="sim-high" type="number" step="0.01" className="input mono" style={{ width: '100%' }} value={simHigh} onChange={(e) => setSimHigh(Number(e.target.value))} />
          </div>
          <div>
            <label htmlFor="sim-low" className="kpi-label" style={{ display: 'block' }}>Low ($)</label>
            <input id="sim-low" type="number" step="0.01" className="input mono" style={{ width: '100%' }} value={simLow} onChange={(e) => setSimLow(Number(e.target.value))} />
          </div>
          <div>
            <label htmlFor="sim-close" className="kpi-label" style={{ display: 'block' }}>Close ($)</label>
            <input id="sim-close" type="number" step="0.01" className="input mono" style={{ width: '100%' }} value={simClose} onChange={(e) => setSimClose(Number(e.target.value))} />
          </div>
          <div className="grid-2" style={{ gap: 8 }}>
            <div>
              <label htmlFor="sim-vol" className="kpi-label" style={{ display: 'block' }}>量能倍數 (×50D)</label>
              <input id="sim-vol" type="number" step="0.1" className="input mono" style={{ width: '100%' }} value={simVolMult} onChange={(e) => setSimVolMult(Number(e.target.value))} />
            </div>
            <div>
              <label htmlFor="sim-dte" className="kpi-label" style={{ display: 'block' }}>距財報日數</label>
              <input id="sim-dte" type="text" className="input mono" style={{ width: '100%' }} value={simDte} placeholder="空=無" onChange={(e) => setSimDte(e.target.value)} />
            </div>
          </div>
        </div>

        <div style={{ display: 'flex', gap: 10 }}>
          <button id="btn-sim-preview" type="button" className="btn btn-primary" onClick={() => handleRunSim(false)} disabled={!simPosId}>
            預覽狀態機觸發訊號
          </button>
          <button id="btn-sim-apply" type="button" className="btn btn-danger" onClick={() => handleRunSim(true)} disabled={!simPosId}>
            套用 K 棒並更新持倉狀態
          </button>
        </div>

        {simResult && (
          <div style={{ marginTop: 12 }}>
            {simResult.signals.length === 0 ? (
              <div className="notice-banner notice-jade">
                <span>模擬結果：無任何賣出或停損異動訊號，繼續持有。</span>
              </div>
            ) : (
              <div className="notice-banner notice-amber" style={{ flexDirection: 'column', alignItems: 'flex-start' }}>
                <div>
                  <strong>觸發 {simResult.signals.length} 項狀態機訊號</strong>（預估賣出 {simResult.execution_preview.shares_sold} 股 · 剩餘 {simResult.execution_preview.shares_rem} 股 · 新停損 ${simResult.execution_preview.stop_loss}）
                </div>
                {simResult.signals.map((s: any, idx: number) => (
                  <div key={idx} className="mono" style={{ fontSize: 12 }}>
                    Stage {s.stage} [{s.action}] ({(s.sell_pct * 100).toFixed(0)}%): {s.reason}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Closed Trades Log */}
      {closedPositions.length > 0 && (
        <div className="panel" style={{ marginTop: 16 }}>
          <div className="panel-header">
            <h2 className="panel-title">已平倉歷史與實現 R 倍數回饋紀錄</h2>
          </div>
          <div className="table-wrap">
            <table className="quant-table">
              <thead>
                <tr>
                  <th>代號</th>
                  <th>引擎</th>
                  <th>建倉日</th>
                  <th>平倉日</th>
                  <th className="num">成本均價</th>
                  <th className="num">實現 R 倍數</th>
                  <th>平倉原因</th>
                </tr>
              </thead>
              <tbody>
                {closedPositions.map((p) => (
                  <tr key={p.position_id}>
                    <td className="mono">{p.ticker}</td>
                    <td>{p.engine_type}</td>
                    <td className="mono">{p.entry_date}</td>
                    <td className="mono">{p.closed_date}</td>
                    <td className="num">${Number(p.avg_cost_basis).toFixed(2)}</td>
                    <td className="num">
                      {p.realized_r_multiple != null ? (
                        <span className={p.realized_r_multiple >= 0 ? 'text-jade' : 'text-crimson'}>
                          {p.realized_r_multiple.toFixed(2)}R
                        </span>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td className="mono">{p.close_reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
};

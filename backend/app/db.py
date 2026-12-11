from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "quant_dual_engine.db"


def get_db_path(db_path: str | Path | None = None) -> Path:
    if db_path is not None:
        return Path(db_path)
    env_path = os.environ.get("QUANT_DB_PATH")
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


def compute_available_date(period_end_date: str, filing_date: str | None) -> str:
    """Enforce zero look-ahead bias: use filing_date if present, else period_end_date + 90 days."""
    if filing_date and str(filing_date).strip():
        return str(filing_date).strip()[:10]
    dt = datetime.strptime(str(period_end_date).strip()[:10], "%Y-%m-%d")
    return (dt + timedelta(days=90)).strftime("%Y-%m-%d")


@contextmanager
def get_connection(db_path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    path = get_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS securities (
    ticker              TEXT PRIMARY KEY,
    company_name        TEXT NOT NULL,
    exchange            TEXT NOT NULL,
    currency            TEXT NOT NULL DEFAULT 'USD',
    gics_sector         TEXT NOT NULL,
    gics_industry       TEXT,
    is_cyclical         INTEGER NOT NULL DEFAULT 0,
    is_active           INTEGER NOT NULL DEFAULT 1,
    delisted_date       TEXT,
    updated_at          TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS financial_statements_pit (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker                  TEXT NOT NULL REFERENCES securities(ticker) ON DELETE CASCADE,
    period_type             TEXT NOT NULL CHECK (period_type IN ('FY', 'Q1', 'Q2', 'Q3', 'Q4', 'TTM')),
    period_end_date         TEXT NOT NULL,
    filing_date             TEXT,
    available_date          TEXT NOT NULL,

    -- Income Statement
    revenue                 REAL,
    cost_of_revenue         REAL,
    gross_profit            REAL,
    sga_expense             REAL,
    depreciation_amort      REAL,
    ebit                    REAL,
    ebitda                  REAL,
    interest_expense        REAL,
    tax_expense             REAL,
    pretax_income           REAL,
    net_income              REAL,

    -- Cash Flow Statement
    cfo                     REAL,
    capex                   REAL,
    stock_based_comp        REAL,
    dividends_paid          REAL,
    share_repurchases       REAL,
    ffo                     REAL,

    -- Balance Sheet
    cash_and_equiv          REAL,
    accounts_receivable     REAL,
    current_assets          REAL,
    ppe_net                 REAL,
    total_assets            REAL,
    current_liabilities     REAL,
    short_term_debt         REAL,
    long_term_debt          REAL,
    total_debt              REAL,
    total_liabilities       REAL,
    retained_earnings       REAL,
    preferred_stock         REAL DEFAULT 0,
    minority_interest       REAL DEFAULT 0,
    shareholders_equity     REAL,
    tangible_book_value     REAL,
    shares_diluted          REAL,

    UNIQUE (ticker, period_type, period_end_date)
);

CREATE INDEX IF NOT EXISTS idx_fin_pit_lookup
    ON financial_statements_pit (ticker, period_type, available_date DESC);

CREATE TABLE IF NOT EXISTS daily_market_data (
    ticker                  TEXT NOT NULL REFERENCES securities(ticker) ON DELETE CASCADE,
    trade_date              TEXT NOT NULL,
    open_price              REAL NOT NULL,
    high_price              REAL NOT NULL,
    low_price               REAL NOT NULL,
    close_price             REAL NOT NULL,
    adj_close               REAL NOT NULL,
    volume                  INTEGER,
    market_cap              REAL,
    avg_daily_vol_30d_usd   REAL,
    sma_200                 REAL,
    momentum_6m             REAL,
    momentum_6m_pct_rank    REAL,
    beta_2y                 REAL,
    days_to_earnings        INTEGER,
    PRIMARY KEY (ticker, trade_date)
);

CREATE INDEX IF NOT EXISTS idx_daily_market_date
    ON daily_market_data (trade_date, ticker);

CREATE TABLE IF NOT EXISTS valuation_and_scores (
    ticker                  TEXT NOT NULL REFERENCES securities(ticker) ON DELETE CASCADE,
    as_of_date              TEXT NOT NULL,
    gate_status             TEXT NOT NULL CHECK (gate_status IN ('DATA_PENDING', 'PASS', 'REJECTED_TRAP', 'EXCLUDED_LIQUIDITY', 'SECTOR_ROUTED')),
    gate_flags_json         TEXT,

    beneish_m_score         REAL,
    altman_z_score          REAL,
    sloan_accruals          REAL,

    enterprise_value        REAL,
    ev_ebit                 REAL,
    ev_ebitda               REAL,
    fcf_ev                  REAL,
    shareholder_yield       REAL,
    roic_5y_median          REAL,
    wacc_est                REAL,
    gp_to_assets            REAL,
    piotroski_f_score       INTEGER CHECK (piotroski_f_score BETWEEN 0 AND 9),
    piotroski_details_json  TEXT,
    net_debt_to_ebitda      REAL,
    interest_coverage       REAL,
    asset_growth_yoy        REAL,
    routed_metric_name      TEXT,
    routed_metric_value     REAL,

    val_score               REAL,
    qual_score              REAL,
    safety_score            REAL,
    total_score             REAL,

    iv_dcf                  REAL,
    iv_multiple             REAL,
    iv_fcf                  REAL,
    iv_base                 REAL,
    fcf_cagr_5y             REAL,
    reverse_dcf_implied_g   REAL,
    mos_required            REAL,
    buy_ceiling_price       REAL,
    strong_buy_price        REAL,
    price_to_iv_ratio       REAL,
    ncav_per_share          REAL,

    action_signal           TEXT NOT NULL CHECK (
        action_signal IN (
            'STRONG_BUY',
            'ACTIONABLE_BUY',
            'WAIT_FOR_BASE',
            'HOLD_MONITOR',
            'TRIM_50_PERCENT',
            'EXIT_OVERVALUED_FULL',
            'EXIT_FUNDAMENTAL_BREAK'
        )
    ),
    PRIMARY KEY (ticker, as_of_date)
);

CREATE TABLE IF NOT EXISTS mm_signals (
    ticker                  TEXT NOT NULL REFERENCES securities(ticker) ON DELETE CASCADE,
    as_of_date              TEXT NOT NULL,
    rs_raw                  REAL,
    rs_rank                 INTEGER,
    trend_template_pass     INTEGER,
    trend_checks_json       TEXT,
    vcp_score_100           REAL,
    vcp_pass                INTEGER,
    vcp_components_json     TEXT,
    swing_waves_json        TEXT,
    pivot_price             REAL,
    last_low                REAL,
    atr14                   REAL,
    avg_vol50               REAL,
    loose_base_warning      INTEGER,
    buy_zone_low            REAL,
    buy_zone_high           REAL,
    stop_loss               REAL,
    stop_pct_at_pivot       REAL,
    recommended_shares      INTEGER,
    position_weight_pct     REAL,
    r1_breakeven            REAL,
    r2_target               REAL,
    r3_target               REAL,
    gain_pct_to_2r          REAL,
    days_to_earnings        INTEGER,
    PRIMARY KEY (ticker, as_of_date)
);

CREATE TABLE IF NOT EXISTS portfolio_positions (
    position_id             INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker                  TEXT NOT NULL REFERENCES securities(ticker) ON DELETE CASCADE,
    engine_type             TEXT NOT NULL CHECK (engine_type IN ('VALUE', 'MM_VCP', 'RESONANCE')),
    strategy_tag            TEXT NOT NULL,
    entry_date              TEXT NOT NULL,
    shares_initial          REAL NOT NULL,
    shares_held             REAL NOT NULL,
    avg_cost_basis          REAL NOT NULL,
    initial_stop_loss       REAL,
    current_stop_loss       REAL,
    free_roll_active        INTEGER NOT NULL DEFAULT 0,
    partial_sold_2r         INTEGER NOT NULL DEFAULT 0,
    target_weight_pct       REAL DEFAULT 5.0,
    is_open                 INTEGER NOT NULL DEFAULT 1,
    closed_date             TEXT,
    close_reason            TEXT,
    realized_r_multiple     REAL
);

CREATE TABLE IF NOT EXISTS exit_alerts (
    alert_id                INTEGER PRIMARY KEY AUTOINCREMENT,
    position_id             INTEGER NOT NULL REFERENCES portfolio_positions(position_id) ON DELETE CASCADE,
    ticker                  TEXT NOT NULL,
    engine_type             TEXT NOT NULL,
    triggered_at            TEXT DEFAULT CURRENT_TIMESTAMP,
    rule_code               TEXT NOT NULL,
    severity                TEXT NOT NULL CHECK (severity IN ('CRITICAL', 'HIGH', 'SCHEDULED', 'MEDIUM', 'RISK_CAP', 'INFO')),
    sell_pct                REAL NOT NULL DEFAULT 0,
    recommended_action      TEXT NOT NULL,
    trigger_snapshot_json   TEXT NOT NULL,
    acknowledged            INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS risk_manager_state (
    id                      INTEGER PRIMARY KEY CHECK (id = 1),
    account_equity          REAL NOT NULL DEFAULT 100000.0,
    current_risk_tier       REAL NOT NULL DEFAULT 0.01,
    consecutive_wins        INTEGER NOT NULL DEFAULT 0,
    consecutive_losses      INTEGER NOT NULL DEFAULT 0,
    closed_trades_json      TEXT NOT NULL DEFAULT '[]',
    active_provider         TEXT NOT NULL DEFAULT 'seed_and_yfinance',
    api_keys_json           TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS scan_schedule_config (
    id                      INTEGER PRIMARY KEY CHECK (id = 1),
    enabled                 INTEGER NOT NULL DEFAULT 1,
    frequency_mode          TEXT NOT NULL DEFAULT 'DAILY_CLOSE',
    min_scans_per_day       INTEGER NOT NULL DEFAULT 1,
    preferred_utc_hour      INTEGER NOT NULL DEFAULT 21,
    preferred_utc_minute    INTEGER NOT NULL DEFAULT 30,
    universe_scope          TEXT NOT NULL DEFAULT 'US_FULL_MARKET',
    last_scan_date          TEXT,
    last_scan_at            TEXT,
    next_scan_at            TEXT
);

CREATE TABLE IF NOT EXISTS session_entry_policy (
    trade_date TEXT PRIMARY KEY,
    allow_entries INTEGER NOT NULL,
    approved_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS market_scan_runs (
    scan_id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_date               TEXT NOT NULL,
    started_at              TEXT NOT NULL,
    completed_at            TEXT NOT NULL,
    trigger_type            TEXT NOT NULL,
    universe_scope          TEXT NOT NULL,
    sec_exchange_total      INTEGER NOT NULL,
    liquid_universe_count   INTEGER NOT NULL,
    stage2_pass_count       INTEGER NOT NULL,
    vcp_ready_count         INTEGER NOT NULL,
    forensic_pass_count     INTEGER NOT NULL,
    value_buy_count         INTEGER NOT NULL,
    prime_resonance_count   INTEGER NOT NULL,
    market_regime           TEXT NOT NULL,
    regime_snapshot_json    TEXT NOT NULL,
    top_candidates_json     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS risk_control_policy (
    id                      INTEGER PRIMARY KEY CHECK (id = 1),
    max_portfolio_heat_pct  REAL NOT NULL DEFAULT 6.0,
    max_single_position_pct REAL NOT NULL DEFAULT 20.0,
    max_sector_exposure_pct REAL NOT NULL DEFAULT 35.0,
    drawdown_halve_pct      REAL NOT NULL DEFAULT 5.0,
    drawdown_halt_pct       REAL NOT NULL DEFAULT 8.0,
    peak_equity             REAL NOT NULL DEFAULT 100000.0,
    regime_override         TEXT
);

CREATE TABLE IF NOT EXISTS system_portfolio_state (
    id                      INTEGER PRIMARY KEY CHECK (id = 1),
    strategy_mode           TEXT NOT NULL DEFAULT 'RESONANCE',
    initial_capital         REAL NOT NULL DEFAULT 100000.0,
    cash_balance            REAL NOT NULL DEFAULT 100000.0,
    equity_mtm              REAL NOT NULL DEFAULT 100000.0,
    realized_pnl            REAL NOT NULL DEFAULT 0.0,
    unrealized_pnl          REAL NOT NULL DEFAULT 0.0,
    max_drawdown_pct        REAL NOT NULL DEFAULT 0.0,
    win_rate_pct            REAL NOT NULL DEFAULT 0.0,
    profit_factor           REAL NOT NULL DEFAULT 0.0,
    current_risk_tier       REAL NOT NULL DEFAULT 0.01,
    start_date              TEXT,
    last_rebalance_date     TEXT,
    equity_curve_json       TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS system_positions (
    sys_pos_id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker                  TEXT NOT NULL REFERENCES securities(ticker) ON DELETE CASCADE,
    gics_sector             TEXT NOT NULL,
    strategy_mode           TEXT NOT NULL,
    entry_date              TEXT NOT NULL,
    entry_price             REAL NOT NULL,
    shares_initial          REAL NOT NULL,
    shares_held             REAL NOT NULL,
    initial_stop            REAL NOT NULL,
    current_stop            REAL NOT NULL,
    free_roll_active        INTEGER NOT NULL DEFAULT 0,
    partial_sold_2r         INTEGER NOT NULL DEFAULT 0,
    current_price           REAL NOT NULL,
    unrealized_pnl_usd      REAL NOT NULL DEFAULT 0.0,
    unrealized_pnl_pct      REAL NOT NULL DEFAULT 0.0,
    current_r_multiple      REAL NOT NULL DEFAULT 0.0,
    weight_pct              REAL NOT NULL DEFAULT 0.0,
    entry_reason            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS system_trades (
    trade_id                INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date              TEXT NOT NULL,
    ticker                  TEXT NOT NULL,
    action                  TEXT NOT NULL CHECK (action IN ('BUY', 'PARTIAL_SELL', 'SELL_EXIT', 'BREAKEVEN_LOCK')),
    shares                  REAL NOT NULL,
    fill_price              REAL NOT NULL,
    notional_usd            REAL NOT NULL,
    pnl_usd                 REAL,
    realized_r              REAL,
    strategy_mode           TEXT NOT NULL,
    reason                  TEXT NOT NULL
);
"""


def init_db(db_path: str | Path | None = None) -> Path:
    path = get_db_path(db_path)
    with get_connection(path) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            """
            INSERT OR IGNORE INTO risk_manager_state
            (id, account_equity, current_risk_tier, consecutive_wins, consecutive_losses, closed_trades_json, active_provider, api_keys_json)
            VALUES (1, 100000.0, 0.01, 0, 0, '[]', 'seed_and_yfinance', '{}')
            """
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO scan_schedule_config
            (id, enabled, frequency_mode, min_scans_per_day, preferred_utc_hour, preferred_utc_minute, universe_scope)
            VALUES (1, 1, 'DAILY_CLOSE', 1, 21, 30, 'US_FULL_MARKET')
            """
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO risk_control_policy
            (id, max_portfolio_heat_pct, max_single_position_pct, max_sector_exposure_pct, drawdown_halve_pct, drawdown_halt_pct, peak_equity, regime_override)
            VALUES (1, 6.0, 20.0, 35.0, 5.0, 8.0, 100000.0, NULL)
            """
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO system_portfolio_state
            (id, strategy_mode, initial_capital, cash_balance, equity_mtm)
            VALUES (1, 'RESONANCE', 100000.0, 100000.0, 100000.0)
            """
        )
    return path


def query_pit_financials(
    conn: sqlite3.Connection,
    ticker: str,
    as_of_date: str,
    period_types: tuple[str, ...] = ("FY", "TTM"),
) -> list[dict]:
    """Query Point-in-Time financials strictly enforcing available_date <= as_of_date."""
    placeholders = ",".join("?" for _ in period_types)
    rows = conn.execute(
        f"""
        SELECT *
        FROM financial_statements_pit
        WHERE ticker = ?
          AND period_type IN ({placeholders})
          AND available_date <= ?
        ORDER BY period_end_date DESC, available_date DESC
        """,
        (ticker, *period_types, as_of_date),
    ).fetchall()
    return [dict(r) for r in rows]

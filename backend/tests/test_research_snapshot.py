import io
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.ai_analyst import _research_call
from app.stock_research import build_stock_research_dossier
from app.value_core import dcf_cash_flow, solve_reverse_dcf, two_stage_dcf_per_share


def test_enterprise_flow_and_terminal_value():
    stmt = dict(cfo=100, capex=20, stock_based_comp=10, interest_expense=10,
                tax_expense=20, pretax_income=100)
    assert dcf_cash_flow(stmt, [], False, 10) == pytest.approx(7.8)
    assert two_stage_dcf_per_share(2, 0.025) == pytest.approx(2 * 1.025 / (0.10 - 0.025))
    assert solve_reverse_dcf(100000, 1, 0) is None


def test_sector_template_needs_company_evidence():
    data = build_stock_research_dossier({"ticker": "TEST", "gics_sector": "Industrials"},
                                        {"roic_5y_median": 0.35}, None, {}, {})
    assert data["moat"]["rating"] == "UNVERIFIED"


@pytest.mark.parametrize("provider", ["openai", "anthropic", "xai"])
def test_optional_research_provider(monkeypatch, provider):
    def reply(request, timeout):
        assert json.loads(request.data)["model"] == "test-model"
        response = ({"content": [{"type": "text", "text": "report"}]} if provider == "anthropic"
                    else {"choices": [{"message": {"content": "report"}}]})
        return io.BytesIO(json.dumps(response).encode())

    monkeypatch.setattr("urllib.request.urlopen", reply)
    assert _research_call("stock brief", provider, "dummy", "test-model") == ("report", "test-model")


def test_trailing_cash_flow_requires_four_consecutive_quarters():
    import pandas as pd
    from types import SimpleNamespace
    from app.providers.yfinance_provider import _trailing_statements

    dates = pd.to_datetime(["2026-07-31", "2026-04-30", "2026-01-31", "2025-10-31"])
    ticker = SimpleNamespace(
        quarterly_balance_sheet=pd.DataFrame([[20] * 4], columns=dates),
        ttm_income_stmt=pd.DataFrame(), ttm_cash_flow=pd.DataFrame(),
        quarterly_income_stmt=pd.DataFrame([[100] * 4, [10] * 4], columns=dates,
                                           index=["Total Revenue", "Diluted Average Shares"]),
        quarterly_cashflow=pd.DataFrame([[8, 7, 6, 5]], columns=dates, index=["Operating Cash Flow"]),
    )
    inc, _, cf = _trailing_statements(ticker)
    assert inc.loc["Total Revenue", dates[0]] == 400
    assert inc.loc["Diluted Average Shares", dates[0]] == 10
    assert cf.loc["Operating Cash Flow", dates[0]] == 26
    ticker.quarterly_cashflow = ticker.quarterly_cashflow.drop(columns=dates[1])
    assert _trailing_statements(ticker)[0].empty


def test_public_report_gates_do_not_mutate_the_underlying_research_signal():
    from copy import deepcopy
    from app.stock_research import gate_public_reports
    from scripts.build_pages_pwa import finalize_public_entries

    day = "2026-12-24"
    audit = dict(session_confirmed=True, ranking_ready=True, entry_ready=True, quote_reference_session=day)
    signal = dict(day=day, side="BULL", rule="E", close=105, sma200=100)
    audit.update(market_side="BULL", market_signal=signal)
    meta = dict(as_of_date=day, full_market_audit=audit,
                scan_health=dict(ready=True, entry_ready=True),
                risk_dashboard=dict(regime=dict(regime_verified=True, new_entries_allowed=True,
                                                signal=signal, market_side="BULL", natural_regime="BULL_CONFIRMED")))
    original = dict(
        row=dict(ticker="X", quote_date=day, price=100, stop=92, action="STRONG_BUY", quad="VALUE_BUY_ZONE", gate="PASS",
                 quote_hold=False, financial_hold=False, trade_hold=False, regime_hold=False,
                 spread_verified=True, cost_source="TIMED"),
        res=dict(steps=["sample"], inv="sell", hhd="test", rsk=["issuer warning"]),
    )
    for patch in [
        {}, dict(quote_hold=True), dict(quote_date="2026-12-23"), dict(financial_hold=True),
        dict(trade_hold=True), dict(stop=101), dict(spread_verified=False), dict(cost_source="ASSUMPTION"),
        dict(regime_hold=True), dict(supplement=True), dict(action="TRIM_50_PERCENT"),
        dict(gate="REJECTED_TRAP", action="EXIT_FUNDAMENTAL_BREAK", quad="FORENSIC_VETO"),
    ]:
        item = deepcopy(original)
        row = item["row"]
        row.update(patch)
        batch = deepcopy(meta)
        finalize_public_entries(batch, {"X": item})
        for output in [batch["scan_health"], batch["full_market_audit"]]:
            assert output["eligible_reports"] == int(not patch)
            assert output["entry_ready"] is (not patch)
        assert batch["scan_health"]["ready"] and batch["full_market_audit"]["ranking_ready"]
        if not patch:
            assert original == item
            continue
        assert row["execution_hold"] and row["action"] == "HOLD_MONITOR"
        assert row["research_action"] == patch.get("action", "STRONG_BUY")
        assert item["res"]["steps"] == [] and not item["res"]["inv"]
        assert item["res"]["rsk"] == ["issuer warning"]
        if row["gate"] == "REJECTED_TRAP":
            assert row["quad"] == "FORENSIC_VETO"
    for key in ["session_confirmed", "ranking_ready", "entry_ready"]:
        batch = deepcopy(meta)
        del batch["full_market_audit"][key]
        stock = deepcopy(original)
        gate_public_reports(batch, {"X": stock})
        assert stock["row"]["execution_hold"] and not stock["res"]["steps"]


def test_fundamental_warning_is_not_a_personal_liquidation_order():
    for gate in ["REJECTED_TRAP", "DATA_PENDING"]:
        data = build_stock_research_dossier({"ticker": "NVDA"}, {"gate_status": gate},
                                            None, {}, {"shares": 40})
        plan = data["playbook"]
        assert plan["allocation"]["approved_shares"] == 0
        assert not plan["targets"] and plan["entry_zone"] is None
        assert "清倉" not in str(plan)


def test_macro_and_stock_briefs_never_promote_legacy_exposure_instructions(monkeypatch):
    from app import ai_analyst as ai
    monkeypatch.setattr(ai, "_research_model", lambda task: ("gemini", "mock", "model"))
    monkeypatch.setattr(ai, "_research_call", lambda *args: ("市場寬度收窄。\n立即清倉。", "mock"))
    macro = dict(macro_verdict="震盪 · 減半倉位", macro_action="啟動 SHIELD 20%")
    assert ai.generate_macro_ai_brief(macro)["brief_markdown"] == "市場寬度收窄。"
    monkeypatch.setattr(ai, "_research_call", lambda *args: ("加碼科技股。", "mock"))
    brief = ai.generate_macro_ai_brief(macro)
    assert brief["status"] == "RESEARCH_FILTERED"
    assert not any(t in brief["brief_markdown"] for t in ("SHIELD", "加碼", "減半"))
    assert ai._role_text("立即清倉") == "待核實"

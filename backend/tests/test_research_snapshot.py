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

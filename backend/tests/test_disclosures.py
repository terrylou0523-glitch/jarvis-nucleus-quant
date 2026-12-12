from datetime import datetime, timezone
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.disclosures import eligible, load_pack, fund_facts, fund_score
from app.market_policy import coverage
from app.forward_research import ranked_candidates
from scripts.import_disclosures import match, conversion


def test_fund_risk_is_dated_and_not_a_company():
    item = dict(
        end="2026-09-30", filed="2026-11-18", form="NPORT-P", cik=47, accession="abc"
    )
    xml = """<doc><submissionType>NPORT-P</submissionType><regCik>47</regCik><repPdDate>2026-09-30</repPdDate>
    <totAssets>120</totAssets><totLiabs>20</totLiabs><netAssets>100</netAssets>
    <monthlyTotReturn rtn1="1" rtn2="2" rtn3="-3"/><invstOrSec><valUSD>90</valUSD></invstOrSec>
    </doc>"""
    with pytest.raises(ValueError):
        fund_facts(xml, dict(item, cik=42))
    with pytest.raises(ValueError):
        fund_facts(xml.replace(">100<", ">110<"), item)
    facts = fund_facts(xml, item)
    assert facts["quarter"] == pytest.approx(1.01 * 1.02 * 0.97 - 1)
    quote = dict(
        currency="USD",
        quote_time=datetime(2026, 12, 11, 21, tzinfo=timezone.utc).timestamp(),
        price=8,
        sma50=9,
        sma200=10,
        high52=10,
        volume_3m=1000000,
        prev_close=8,
    )
    assert not fund_score(facts, quote, "2026-12-10")
    assert not fund_score(dict(facts, filed="2026-12-12"), quote, "2026-12-11")
    assert not fund_score(facts, dict(quote, price=4), "2026-12-11")
    assert fund_score(facts, quote, "2026-12-11")["score"] == 54


def test_funds_do_not_mask_company_shortfall():
    audit = dict(
        decisions={
            str(i): dict(
                model="NPORT" if i >= 5 else None,
                deep_status="SCORED" if i else "DATA_PENDING",
            )
            for i in range(10)
        },
        discovered_candidates=[
            dict(ticker=str(i), tag="VALUE_DISCOVERY") for i in range(10)
        ],
    )
    g = coverage(audit)["VALUE_DISCOVERY"]
    assert g["count"] == 10 and g["fraction"] == 0.9 and g["company_fraction"] == 0.8
    assert (
        ranked_candidates([dict(gate="PASS", supplement={"form": "6-K"})], "VALUE")
        == []
    )


def test_issuer_period_and_revision_guard():
    day = "2026-12-11"
    companies, funds = load_pack(day, {})
    assert "CHKP" in companies and "ADX" in funds
    assert not load_pack("2026-12-10", {})[0]
    assert "CHKP" not in load_pack(day, {"CHKP": 1})[0]
    item = companies["CHKP"]
    issuer = dict(cik=item["cik"], checked="2026-12-14", events=[])
    assert eligible(item, issuer, "2026-12-14")
    assert not eligible(
        item, dict(issuer, events=[["2026-12-14", "6-K"]]), "2026-12-14"
    )
    assert not eligible(item, dict(issuer, checked=day), "2026-12-14")
    assert not eligible(item, dict(issuer, reports=[["2026-11-30", day, "10-Q"]]), day)
    assert not eligible(item, dict(issuer, cik=99), day)
    for ticker, info in companies.items():
        assert all(
            r["ticker"] == ticker
            and r["available_date"] == day
            and r["filing_date"] <= day
            for r in info["rows"]
        )
        assert info["rows"][0]["period_end_date"] == info["end"]
        assert info["flow_fx"] > 0 and info["spot_fx"] > 0


def test_non_period_6k_needs_period_and_results(tmp_path):
    doc = tmp_path / "proof" / "abc"
    doc.parent.mkdir()
    event = dict(form="6-K", end="2026-11-02", filed="2026-11-02", accession="abc")

    def find():
        return match([event], "2026-09-30", "2026-11-02", tmp_path)

    assert not find()
    doc.write_text("Quarterly results dated June 30, 2026")
    assert not find()
    doc.write_text("Consolidated financial results for September 30, 2026")
    assert find()["filed"] == "2026-11-02" and find()["end"] == "2026-09-30"
    with pytest.raises(ValueError):
        conversion({}, "2026-09-30", "JPY")


def test_alternative_fx_direction_and_weekend():
    from scripts.import_disclosures import add_secondary_rates

    rows = [
        dict(quote="TWD", base="USD", date="2026-12-11", rate=32),
        dict(quote="TWD", base="USD", date="2026-12-12", rate=30),
        dict(quote="EUR", base="USD", date="2026-12-11", rate=2),
        dict(quote="PEN", base="EUR", date="2026-12-11", rate=3),
    ]
    table = {}
    add_secondary_rates(table, rows)
    assert table == {"2026-12-11": {"TWD": 1 / 32}}

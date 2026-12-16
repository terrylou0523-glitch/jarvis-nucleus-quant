"""Cross-check distinct exchange issues and their US quote-provider spellings."""

import io

import pytest

from app.listing_directory import listed_equities, listing_aliases
from app.market_scanner import _screen_panel


def load_roster(monkeypatch, *other, nasdaq="TESTW|Test Warrants|N|N"):
    def read(url, timeout):
        if "nasdaqlisted" in url:
            body = "Symbol|Security Name|Test Issue|ETF\n" + nasdaq
        else:
            body = (
                "ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Test Issue|NASDAQ Symbol\n"
                + "\n".join(other)
            )
        return io.BytesIO((body + "\nFile Creation Time: 1215202621:31").encode())

    monkeypatch.setattr("urllib.request.urlopen", read)
    return listed_equities()


def test_one_decision_per_security_keeps_native_ids_and_does_not_fill_stale_quotes(
    monkeypatch,
):
    roster = load_roster(
        monkeypatch,
        "NEW|New Co common stock|N|NEW|N|N|NEW",
        "NEW.W|New Co warrants|N|NEW.WS|N|N|NEW+",
        "NEW.A|New Co tranche 2 warrants|N|NEW.WS.A|N|N|NEW+A",
        "NEW.U|New Co units, each containing one warrant|N|NEW.U|N|N|NEW=",
        "NEW.R|New Co rights|A|NEWr|N|N|NEW^",
        "BRK.B|Common stock class B|N|BRK.B|N|N|BRK.B",
        "XYZ$H|Preferred stock|N|XYZpH|N|N|XYZ-H",
    )
    assert set(roster) == {
        "TESTW",
        "NEW",
        "NEW-WT",
        "NEW-WTA",
        "NEW-UN",
        "NEW-RI",
        "BRK-B",
        "XYZ-PH",
    }
    assert roster["NEW-WT"]["cqs_symbol"] == "NEW.WS"
    assert roster["NEW-WTA"]["nasdaq_symbol"] == "NEW+A"
    assert roster["NEW-UN"]["listing_symbol"] == "NEW.U"
    quotes = {
        ticker: {
            "symbol": ticker,
            "regularMarketTime": when,
            "regularMarketPrice": 10,
            "marketCap": 1_000_000,
        }
        for ticker, when in (
            ("NEW", 1797368400),
            ("NEW-WT", 1797368400),
            ("NEW-UN", 1797282000),
            ("OTHER", 1797368400),
        )
    }
    panel = _screen_panel(roster, quotes, "2026-12-15", {}, 0, 1, len(quotes), None)
    decisions = panel["decisions"]
    assert set(decisions) == set(roster) | {"OTHER"}
    assert panel["directory_count"] == 8 and panel["total_exchange_equities"] == 9
    assert panel["tickers_actually_evaluated"] == 3
    assert decisions["NEW-WT"]["status"] == "BELOW_LIQUIDITY"
    assert (
        decisions["NEW-WT"]["in_directory"] and not decisions["OTHER"]["in_directory"]
    )
    assert decisions["NEW-UN"]["status"] == "STALE_QUOTE"
    assert decisions["NEW-RI"]["status"] == "MISSING_QUOTE"
    aliases = panel["listing_aliases"]
    assert aliases["NEW.U"] == aliases["NEW-U"] == "NEW-UN"
    assert aliases["NEW.W"] == aliases["NEW-W"] == "NEW-WT"
    assert aliases["NEW.R"] == aliases["NEW-R"] == "NEW-RI"
    assert aliases["NEW.A"] == aliases["NEW-A"] == "NEW-WTA"
    assert aliases["BRK.B"] == "BRK-B" and aliases["XYZ$H"] == "XYZ-PH"
    assert not set(aliases).intersection(decisions)
    assert set(aliases.values()).issubset(decisions)
    assert "NEW-W" not in listing_aliases(roster, decisions | {"NEW-W": {}})


def test_unconfirmed_suffixes_do_not_change_share_classes(monkeypatch):
    roster = load_roster(
        monkeypatch,
        "ONE.A|Class A common stock|N|ONE.A|N|N|ONE.A",
        "TWO.W|Warrant|A|TWO.WS|N|N|TWO.W",
        "THREE.R|Rights|N|OTHERr|N|N|THREE^",
        "FOUR.U|Class U common stock|N|FOUR.U|N|N|FOUR=",
        "FIVE.W|Warrants|X|FIVE.WS|N|N|FIVE+",
        "SIX.W|Warrants|A|SIX.WS|Y|N|SIX+",
        "SEVEN.U|Units|N|SEVEN.U|N|Y|SEVEN=",
    )
    assert set(roster) == {"TESTW", "ONE-A", "TWO-W", "THREE-R", "FOUR-U", "FIVE-W"}


def test_conflicting_exchange_listings_are_not_silently_overwritten(monkeypatch):
    with pytest.raises(ValueError, match="Two different listings"):
        load_roster(
            monkeypatch,
            "NEW.W|Warrants|N|NEW.WS|N|N|NEW+",
            nasdaq="NEW-WT|Different Co|N|N",
        )

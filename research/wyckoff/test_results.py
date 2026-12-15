"""Check the committed evidence without downloading licensed data or calling the study scorer."""

import csv
import json
from collections import defaultdict
from pathlib import Path
from statistics import fmean

import numpy as np
import pytest

from history import aggregate

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"


def read(key):
    with (OUT / f"{key}.csv").open(encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


@pytest.mark.parametrize("case", ["main", "replication", "extension"])
def test_returns_from_exported_individual_pairs(case):
    rows = read(case + "_sos")
    declared = (
        read("extension")[0]
        if case == "extension"
        else next(
            r
            for r in read("primary")
            if r["period"] == "all" and r["source"] == case and r["fee"] == "10"
        )
    )
    assert len(rows) == int(declared["signals"])
    assert len({(x["symbol"], x["start"]) for x in rows}) == len(rows)
    pairs = defaultdict(list)
    returns = 0
    for x in rows:
        peers = x["controls"].split()
        assert x["event"] == "SOS" and x["date"] > x["start"]
        assert len(set(peers)) == 5 and x["symbol"] not in peers
        if not x["raw20"]:
            continue
        assert x["horizon20"] > x["date"]
        returns += 1
        gross = float(x["exit"]) / float(x["next"])
        assert gross - 1 == pytest.approx(float(x["raw20"]), abs=2e-8)
        controls = [x[f"p{i}"] for i in range(5)]
        if not all(controls):
            assert x["peer20"] == ""
            continue
        benchmark = fmean(map(float, controls))
        assert benchmark == pytest.approx(float(x["peer20"]), abs=2e-9)
        pairs[x["date"]].append((gross - 1 - benchmark) * 999 / 1001)
    assert returns == int(declared["returns"])
    assert len(pairs) == int(declared["days"])
    assert sum(map(len, pairs.values())) == int(declared["paired"])
    assert fmean(map(fmean, pairs.values())) == pytest.approx(
        float(declared["pair"]), abs=1e-8
    )
    groups = defaultdict(list)
    for day, values in sorted(pairs.items()):
        groups[(day[:4], (int(day[5:7]) - 1) // 3)].append(fmean(values))
    blocks = list(groups.values())
    assert len(blocks) == int(declared["quarters"])
    picks = np.random.default_rng(221215).integers(
        len(blocks), size=(5000, len(blocks))
    )
    boot = [fmean(v for i in draw for v in blocks[i]) for draw in picks]
    assert np.percentile(boot, [2.5, 97.5]) == pytest.approx(
        [float(declared[k]) for k in ("ci_lo", "ci_hi")], abs=1e-8
    )


def test_live_reference_is_generated_from_the_published_tables():

    from data import ROOT as repo
    from data import wyckoff

    live = json.loads((repo / "backend/app/wyckoff_history.json").read_text())
    assert live == aggregate(OUT)
    assert live["version"] == wyckoff.VERSION
    assert (
        sum(v["paired"] for v in live["conditional"].values()) == live["sos"]["paired"]
    )
    assert live["sos"]["ci_lo"] < 0 < live["sos"]["ci_hi"]
    assert sum(v["SOS"]["seen"] for v in live["market"].values()) == 3
    assert live["held"] > live["loss"] > 0
    assert live["follow"]["SC"]["hit"] == 5553
    sos = live["follow"]["SOS"]
    assert sos["n"] == 360 and sos["hit"] == 210
    assert sos["failed"] == 179 and sos["still_held"] == 136
    for code, record in live["follow"].items():
        row = next(
            x for x in read("transitions")
            if (x["source"], x["event"], x["target"])
            == ("main", code, record["target"])
        )
        assert record["n"] == int(row["complete"])
        assert record["hit"] == int(row["reached"])
        assert record["failed"] == int(row["lost"]) + int(row["false_break"])


def test_adjustment_takes_effect_before_ex_date_and_does_not_patch_a_gap():
    from data import event_adjust

    fields = np.array(
        [
            [100, 102, 98, 100, 50, 1, 0],
            [50, 51, 49, 50, 100, 2, 0],
            [49, 51, 47, 49, 105, 1, 1],
            [np.nan] * 7,
            [49, 49, 49, 49, 50, 1, 0],
        ],
        dtype=float,
    )
    v = event_adjust(fields)
    assert np.allclose(v[:3, 3], [49, 49, 49])
    assert np.allclose(v[:3, 4], [100, 100, 105])
    assert np.isnan(v[3]).all()
    assert v[4, 3] == 49
    fields[-1, -1] = 1
    assert np.isnan(event_adjust(fields)[-1]).all()


def test_membership_and_holding_window_use_different_dates():
    import pandas as pd

    from study import features, match, measure, paths

    data = np.full((90, 8, 5), 100.0)
    data[:, :, 1] = 109
    data[:, :, 2] = 91
    data[51, 0, 0] = 96
    data[70, 0, 3] = 108
    data[71, 0, 3] = 92
    valid = np.ones((90, 8), bool)
    advanced = np.zeros_like(valid)
    advanced[50, 1] = True
    valid[51:, 0] = False
    names = [f"AAA{k}" for k in range(8)]
    events = pd.DataFrame([{"i": 50, "j": 0}])

    def controls():
        return match(events, names, valid, advanced, features(data, valid))[0][
            0
        ].tolist()

    peers = controls()
    assert peers == [2, 3, 4, 5, 6]
    # The preselected control loses its quote, the seventh name is not substituted.
    data[68, 2] = np.nan
    assert controls() == peers
    ok, cut = paths(data)
    assert measure(data, 50, 0, 20, ok, cut) == pytest.approx(0.125)
    assert np.isnan(measure(data, 50, 2, 20, ok, cut))
    assert np.isnan(measure(data, 70, 0, 20, ok, cut))


def test_transitions_use_initial_eligible_event_and_keep_the_complete_denominator():
    from transitions import TARGETS

    initial = {
        (row["source"], row["event"]): row
        for row in read("events")
        if row["horizon"] == "20"
    }
    initial.update({(row["symbol"], row["event"]): row for row in read("etfs")})
    rows = read("transitions")
    by_key = {(x["source"], x["event"], x["target"]): x for x in rows}
    assert len(rows) == len(by_key) == 6 * sum(map(len, TARGETS.values()))
    for k, x in by_key.items():
        source, code, target = k
        assert target in TARGETS[code]
        n = int(x["complete"])
        assert n + int(x["missing"]) == int(x["signals"])
        assert n == sum(
            int(x[t]) for t in ("active", "ended", "lost", "false_break", "unreadable")
        )
        assert int(x["unreadable"]) == 0
        assert int(x["failed_after_target"]) <= int(x["reached"]) <= n
        assert int(x["failed_but_held"]) <= min(int(x["held"]), int(x["false_break"]))
        if x["median_days"]:
            upper = (
                {"SC": 12, "SPRING": 10}.get(code, 20)
                if target in ("AR", "TEST")
                else 20
            )
            assert 1 <= float(x["median_days"]) <= upper
        if source == "bridge":
            if code != "SOS":
                continue
            reference = read("bridge")[0]
        else:
            reference = initial[(source, code)]
        assert int(reference.get("signals", reference.get("observations"))) == int(
            x["signals"]
        )
        assert n == int(reference["returns"])
        if n:
            assert int(x["held"]) / n == pytest.approx(
                float(reference["held"]), abs=1e-9
            )
    for source in {k[0] for k in by_key}:
        series = [by_key[source, "SC", target] for target in TARGETS["SC"]]
        assert len({x["complete"] for x in series}) == 1
        hits = [int(x["reached"]) for x in series]
        assert hits == sorted(hits, reverse=True)
    main = by_key["main", "SOS", "MARKUP"]
    assert int(main["lost"]) + int(main["false_break"]) == 179
    assert int(main["failed_but_held"]) == 136

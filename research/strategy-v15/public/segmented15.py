"""Check filed units and recover listed classes, without using later corrections."""

import json
import re

import numpy as np
import pandas as pd
from months15 import D

# Listed voting and non-voting classes. Defaults apply only to an explicit Class A designation.
CLASS = {
    "REGN": "COMMON",
    "CNK": "TOTAL",
    "GOOG": "C",
    "GOOGL": "A",
    "FOXA": "A",
    "FOX": "B",
    "NWSA": "A",
    "NWS": "B",
    "NKE": "B",
    "UPS": "B",
    "BRK-B": "B",
    "BRK-A": "A",
    "LEN-B": "B",
    "BF-B": "NV",
    "BF-A": "A",
    "UAA": "A",
    "UA": "C",
    "HEI-A": "A",
    "HEI": "COMMON",
    "F": "COMMON",
    "HRL": "COMMON",
    "HSY": "COMMON",
    "WSO": "COMMON",
    "MKC": "NV",
    "MKC-V": "COMMON",
    "FWONK": "C",
    "FWONA": "A",
    "LBRDK": "C",
    "LBRDA": "A",
    "DISCK": "C",
    "UHAL-B": "NV",
    "BIO-B": "B",
    "FCNCB": "B",
}


def identify(segment):
    s = segment.replace("Member", "").replace("SubsequentEvent", "").strip()
    if not s:
        return "TOTAL"
    if " " in s and "=" not in s:
        return ""
    if s.startswith("Liberty") and "FormulaOne" not in s:
        return ""
    if "LibertyFormulaOneGroupCommonClass" in s:
        return "C" if "ClassC" in s else "A" if s.endswith("Class") else ""
    if s.startswith("ClassOfStock="):
        s = s.split(";")[0].split("=")[1]
    if s in (
        "CommonStock",
        "VotingCommonStock",
        "HeicoCommonStock",
        "OrdinaryShares",
        "CapitalStock",
    ):
        return "COMMON"
    if s in ("NonvotingCommonStock", "NonVotingCommonStock", "NonVotingCommonShares"):
        return "NV"
    if "Class" in s:
        m = re.search(r"Class([A-Z])(?:$|Common|Capital|Stock|NonVoting)", s)
        if m:
            return m[1]
    return ""


def class_facts():
    rows = []
    for path in sorted((D / "covers").glob("*.json")):
        item = json.loads(path.read_text())
        for f in item["facts"]:
            if f["end"] <= item["filed"]:
                rows.append(
                    dict(
                        cik=item["cik"],
                        accession=item["accession"],
                        filed=item["filed"],
                        end=f["end"],
                        shares=f["shares"],
                        segment=f["class_key"],
                        tag="cover",
                        prefer=0,
                    )
                )
    q = pd.concat(
        [
            pd.read_csv(f, keep_default_na=False)
            for f in sorted((D / "segmented").glob("*.csv.gz"))
        ],
        ignore_index=True,
    )
    for k in ["filed", "end"]:
        q[k] = pd.to_datetime(q[k].astype(str), format="%Y%m%d").dt.strftime("%Y-%m-%d")
    q = q[q.segment.ne("")].copy()
    q["prefer"] = 3
    q["tag"] = "segment"
    facts = pd.concat([q, pd.DataFrame(rows)], ignore_index=True)
    facts["kind"] = facts.segment.map(identify)
    facts = (
        facts[facts.kind.ne("")]
        .drop_duplicates(["cik", "end", "filed", "kind", "shares", "prefer"])
        .copy()
    )
    facts = facts.drop_duplicates(["cik", "end", "filed", "kind", "prefer"], keep=False)
    return facts.sort_values(["end", "prefer", "filed"], ascending=[False, True, True])


def merge(members, base, facts, low, d):
    panel = members.copy()
    hist = facts[(facts.filed < d) & (facts.end >= low)].drop_duplicates(
        ["cik", "kind"]
    )
    primary = base[(base.filed < d) & (base.end >= low)]
    # Drop an implausible 1000-fold scale (e.g. cover page in units tagged as thousands).
    # Recheck against another timely fact before imputing anything.
    units = (members.weight / members["quote"]).groupby(members.cik).max()
    suspicious = (primary.shares > 1e9) & (
        primary.cik.map(units) < primary.shares / 10000
    )
    primary = primary[~suspicious].drop_duplicates("cik")
    lookup = {(v.cik, v.kind): v for v in hist.itertuples()}
    firm = dict(zip(primary.cik, primary.itertuples()))
    entries = []
    for r in panel.itertuples():
        wanted = CLASS.get(r.asset, "A")
        v = lookup.get((r.cik, wanted))
        if v is None and r.asset not in CLASS:
            v = lookup.get((r.cik, "COMMON"))
        # A non-class-specific fact never overrides a newer unsegmented cover.
        full = firm.get(r.cik)
        if (
            full
            and v is not None
            and v.kind == "COMMON"
            and v.tag == "segment"
            and v.end <= full.end
        ):
            v = None
        if v is None:
            v = lookup.get((r.cik, "TOTAL")) or firm.get(r.cik)
        if v is not None and (
            v.shares < 1000
            or v.shares > 1.0e11
            or (v.shares > 1.0e9 and r.weight / r.quote < v.shares / 10000)
        ):
            v = full
        if v is None:
            entries.append([None, None, np.nan, None, None])
            continue
        entries.append([v.filed, v.end, v.shares, v.tag, v.accession])
    panel[["filed", "end", "shares", "tag", "accession"]] = pd.DataFrame(
        entries, index=members.index
    )
    return panel


def scale_review(panel):
    return (panel.shares > 1e9) & (panel.weight / panel["quote"] < panel.shares / 10000)

"""Reprice each dated conversion from nominal prices. Unresolved values remain missing."""

import os

import duckdb
import numpy as np
import pandas as pd
from evaluate import tag
from size14 import BASE


def build():
    terms = pd.read_csv(BASE / "manual.csv", keep_default_na=False)
    docs = pd.read_csv(BASE / "evidence.csv").set_index("key")
    assert terms.asset.is_unique and docs.index.is_unique
    orders = []
    ids = {tag(i): i for i in range(10000, 200000)}
    for row in terms.itertuples():
        orders.append(
            dict(asset=row.asset, id=ids[row.asset], day=row.last_session, nominal=True)
        )
        if row.ratio:
            orders.append(
                dict(
                    asset=row.asset,
                    id=ids[row.security],
                    day=row.last_session,
                    nominal=False,
                )
            )
    q = duckdb.connect(config={"threads": "2", "memory_limit": "760MB"})
    q.register("tasks", pd.DataFrame(orders))
    path = os.environ["TAPE"]
    other = os.environ["OTHER_TYPES"]
    readings = q.sql(f"""select w.asset,w.nominal,z.price,z.d from tasks w join
   (select id,d,price from '{path}' union all select id,d,price from '{other}')z on w.id=z.id
   and ((w.nominal and w.day::date=z.d) or(not w.nominal and z.d between w.day::date+1 and w.day::date+8))and z.price>0 qualify row_number()over(partition by w.asset,w.nominal order by z.d)=1""").df()
    assert len(readings) == len(orders)
    ends = readings[readings.nominal].set_index("asset")
    conversion = readings[~readings.nominal].set_index("asset")
    rows = []
    for r in terms.itertuples():
        source = r.source.split()
        last = ends.at[r.asset, "price"]
        by = max((docs.at[k, "public"] for k in source), default="")
        amount = r.cash_usd
        data = ""
        if r.ratio:
            amount += r.ratio * conversion.at[r.asset, "price"]
            data = conversion.at[r.asset, "d"].date().isoformat()
        assert by < r.release and data < r.release
        gross = amount / last if source else np.nan
        if source:
            assert 0.45 < gross < 1.5, (r.asset, gross)
        rows.append(
            dict(
                key=r.key,
                asset=r.asset,
                issuer=r.issuer,
                last_session=r.last_session,
                release=r.release,
                evidence="filings" if source else "incomplete",
                evidence_by=by,
                cash_usd=r.cash_usd,
                stock=r.stock,
                ratio=r.ratio,
                quote_by=data,
                gross_recovery=gross,
                source=r.source,
                note=r.note,
            )
        )
    result = pd.DataFrame(rows)
    result.to_csv(BASE / "additional.csv", index=False, float_format="%.13g")
    print(
        "confirmed",
        result.gross_recovery.notna().sum(),
        "missing",
        result.gross_recovery.isna().sum(),
    )


if __name__ == "__main__":
    build()

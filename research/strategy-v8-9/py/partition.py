"""Partition only by calendar year, no signal or holding selection."""

from pathlib import Path

import duckdb

root = Path("in")
db = duckdb.connect(
    config={
        "threads": "2",
        "memory_limit": "1250MB",
        "preserve_insertion_order": "false",
    }
)
db.execute("set partitioned_write_max_open_files=64")
if not (root / "daily").exists():
    db.sql("""COPY (SELECT year(d) AS y,id,d,ret,price,shares,vw FROM 'in/tape.parquet')
 TO 'in/daily' (FORMAT PARQUET, PARTITION_BY(y), COMPRESSION ZSTD, ROW_GROUP_SIZE 122880)""")
vars = ["REV6", "EarningsSurprise", "RevenueSurprise", "IndMom", "DelBreadth", "roaq"]
if not (root / "signals").exists():
    db.sql(
        "COPY (select (yyyymm//100)::int AS y,permno::int AS id,yyyymm::int AS ym,"
        + ",".join(vars)
        + " from 'in/predictors.parquet' where yyyymm between 196801 and 202412) to 'in/signals' (format parquet,partition_by(y),compression zstd,row_group_size 122880)"
    )
for n, cols in [
    ("daily", "id,d,ret,price,shares,vw"),
    ("signals", "id,ym," + ",".join(vars)),
]:
    print(
        n,
        db.sql(
            f"""SELECT count(*), min(y),max(y),bit_xor(hash({cols})) FROM 'in/{n}/*/*.parquet'"""
        ).fetchall(),
    )
print(
    "vendor",
    db.sql(
        """SELECT count(*),bit_xor(hash(id,d,ret,price,shares,vw)) FROM 'in/tape.parquet'"""
    ).fetchall(),
)
full = [
    "NumEarnIncrease",
    "GP",
    "OperProf",
    "AnnouncementReturn",
    "REV6",
    "EarningsSurprise",
    "RevenueSurprise",
    "IndMom",
    "DelBreadth",
    "roaq",
    "ResidualMomentum",
    "AssetGrowth",
    "DolVol",
    "FEPS",
]
if not (root / "extended").exists():
    db.sql(
        "copy (select permno::int as id,yyyymm::int as ym,(yyyymm//100)::int as y,"
        + ",".join(full)
        + " from 'in/predictors.parquet' where yyyymm between 196801 and 202412) to 'in/extended' (format parquet,compression zstd,partition_by(y))"
    )

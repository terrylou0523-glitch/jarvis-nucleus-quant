"""Extract an unranked historical common stock tape from the public archive."""

import sys
from pathlib import Path

import duckdb

src = Path(sys.argv[1])
dest = Path(sys.argv[2])
assert not dest.exists()
db = duckdb.connect(
    config={
        "threads": "2",
        "memory_limit": "1050MB",
        "preserve_insertion_order": "false",
    }
)
db.sql(f"""COPY (
SELECT PERMNO AS id, date AS d, SHRCD::tinyint AS sh, EXCHCD::tinyint AS ex, PRC AS price, TRY_CAST(RET AS FLOAT) AS ret, SHROUT AS shares, vwretd AS vw
FROM read_csv('{src}', header=true, columns={{'PERMNO':'INTEGER','date':'DATE','SHRCD':'SMALLINT','EXCHCD':'SMALLINT','PRC':'REAL','RET':'VARCHAR','SHROUT':'REAL','vwretd':'DOUBLE'}})
WHERE shrcd IN (10,11) AND exchcd IN (1,2,3)) TO '{dest}' (FORMAT PARQUET, COMPRESSION ZSTD)""")
print(dest, dest.stat().st_size)
print(
    db.sql(
        f"select count(*) n,min(d),max(d),count(distinct id) securities,min(ret), max(ret),count(price),count(shares),count(ret),count(vw) from '{dest}'"
    )
    .df()
    .to_string(index=False)
)

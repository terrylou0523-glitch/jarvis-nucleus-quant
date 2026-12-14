"""Build local compact archive. Raw trades and events are kept separate."""

import sys
from pathlib import Path

import duckdb as db

p = Path("in/prices_raw.parquet")
db.execute(
    "set threads = 2;set memory_limit='1400MB'; set preserve_insertion_order=false;"
)
if not p.exists():
    raw = Path(sys.argv[1])
    db.execute(
        f"""COPY (SELECT date,act_symbol as ticker,open,high, low,close,volume FROM read_csv('{raw}',header=true,columns={{'date':'DATE','act_symbol':'VARCHAR','open':'DECIMAL(14,4)','high':'DECIMAL(14,4)','low':'DECIMAL(14,4)','close':'DECIMAL(14,4)','volume':'BIGINT'}}) order by ticker,date) TO '{p}' (FORMAT PARQUET,COMPRESSION ZSTD,ROW_GROUP_SIZE 50000)"""
    )
db.execute(f"CREATE VIEW p AS FROM '{p}'")
print(
    db.sql(
        "select year(date) y,count(*) n,count(distinct ticker) t,count(distinct date) d,count_if(close=0) zero from p group by y order by y"
    ).fetchall()
)
print(
    db.sql(
        "select ticker,min(date),max(date),count(*) n from p where ticker in ('AAPL','MSFT','TWTR','WFM','DD','BBT','P','FTI','ABC','FB','META','IR','YHOO','AABA','HES','AGN','FRC','BRK.B','BRK-B','BRK/B','NVDA','ATVI','SIVB','GOOG') group by ticker order by ticker"
    )
    .df()
    .to_string(index=False)
)
print(
    db.sql(
        "select * from p where ticker = 'NVDA' and date in ('2024-06-07','2024-06-10','2021-07-19','2021-07-20')"
    )
    .df()
    .to_string(index=False)
)

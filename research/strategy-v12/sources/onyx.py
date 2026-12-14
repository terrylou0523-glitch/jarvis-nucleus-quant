import hashlib
import html
import json
import re

import pandas as pd
from sec12 import get

j = json.loads(get("https://data.sec.gov/submissions/CIK0001012140.json", "ONYX"))
x = pd.DataFrame(j["filings"]["recent"])
x = x[(x.form == "8-K") & x.filingDate.between("2013-06-27", "2013-07-04")]
print(x[["accessionNumber", "filingDate", "reportDate", "primaryDocument"]])
for r in x.itertuples():
    url = (
        "https://www.sec.gov/Archives/edgar/data/1012140/" + r.accessionNumber + ".txt"
    )
    data = get(url, r.accessionNumber)
    text = " ".join(
        html.unescape(re.sub("<[^>]+>", " ", data.decode("latin-1"))).split()
    )
    print(
        url,
        hashlib.sha256(data).hexdigest(),
        re.findall(r"(?i).{45}(?:\$[0-9]{2,3}|June 30, 2013).{75}", text)[:4],
    )

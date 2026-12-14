"""Restore frozen security-identifier lookup files. No manager weights are used."""
import csv
import hashlib
import json
import os
import time
import urllib.request
from pathlib import Path

out = Path('crosswalk')
out.mkdir(exist_ok=True)
refs = json.loads(Path('sources.json').read_text())['crosswalk']
if len(refs) != 51:
    raise ValueError('Expected 51 fixed State Street crosswalks')
for row in refs:
    acc = row['acc']
    url = 'https://13f.info/data/13f/' + acc
    if not (acc.isdigit() and len(acc) == 18 and row['url'] == url):
        raise ValueError('Invalid 13F reference')
    path = out / (acc + '.json')
    if not path.exists():
        time.sleep(1)
        req = urllib.request.Request(url, headers={'User-Agent': os.environ['SEC_USER_AGENT']})
        with urllib.request.urlopen(req, timeout=45) as response:
            data = response.read()
    else:
        data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != row['sha256']:
        raise ValueError('Crosswalk changed. Revalidate ticker identities before using ' + url)
    if not path.exists():
        path.write_bytes(data)
with open('crosswalk.csv', 'w', newline='') as f:
    writer = csv.DictWriter(f, fieldnames=list(refs[0]))
    writer.writeheader()
    writer.writerows(refs)

"""Restore the two-tag extract without making web requests."""
from pathlib import Path
import json,gzip
Path('cache').mkdir(exist_ok=True)
with gzip.open('raw.jsonl.gz','rb') as records:
    for line in records:
        cik=int(json.loads(line)['cik'])
        Path(f'cache/{cik}.json').write_bytes(line.rstrip(b'\n'))

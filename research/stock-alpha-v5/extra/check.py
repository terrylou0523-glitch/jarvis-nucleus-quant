from harvest import *
from collections import defaultdict
by_id=defaultdict(list)
for path in sorted(Path('index').glob('*.json')):
 for item in json.loads(path.read_text())['rows']:
  by_id[item['cik']].append(item)

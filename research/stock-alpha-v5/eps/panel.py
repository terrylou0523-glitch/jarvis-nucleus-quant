import httpx,hashlib,pathlib
url='https://huggingface.co/datasets/siddharthmb/stocks-earnings-eps_estimate/resolve/ca2ee315ce1cf7f9743cb36b7e849e031a084b0a/eps_estimate.csv'
p=pathlib.Path('eps_estimate.csv')
h=hashlib.sha256()
with httpx.stream('GET',url,follow_redirects=True,timeout=60) as s, p.open('xb') as f:
 s.raise_for_status()
 for x in s.iter_bytes(2**18):h.update(x);f.write(x)
assert h.hexdigest()=='95f3f496be079f750de6a03c7b6bf68646f8a40e053cd9564f3883f681016ed5'

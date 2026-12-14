import prices, time, httpx, hashlib, pathlib

for t in "XLB XLE XLF XLI XLK XLP XLU XLV XLY VNQ IYZ".split():
    print(t, prices.get(t), flush=True)
    if prices.halt.is_set():
        break
    time.sleep(1.8)
url = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/49_Industry_Portfolios_CSV.zip"
data = httpx.get(url, timeout=20).raise_for_status()
pathlib.Path("49.zip").write_bytes(data.content)
print(hashlib.sha256(data.content).hexdigest())

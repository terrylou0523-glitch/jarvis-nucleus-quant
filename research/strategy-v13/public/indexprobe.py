import struct

import httpx

url = "https://www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip"
ua = "Jarvis public equity research (github.com/terrylou0523-glitch/jarvis-nucleus-quant)"
if __name__ == "__main__":
    with httpx.stream(
        "GET",
        url,
        headers={"User-Agent": ua, "Range": "bytes=-65536"},
        timeout=60,
        follow_redirects=True,
    ) as r:
        print(
            r.status_code,
            r.headers.get("Content-Range"),
            r.headers.get("Content-Length"),
        )
        if r.status_code == 206:
            tail = r.read()
            pos = tail.rfind(b"PK\x05\x06")
            print(len(tail), pos)
            if pos >= 0:
                print(struct.unpack_from("<4s4HIIH", tail, pos))
            pos64 = tail.rfind(b"PK\x06\x06")
            if pos64 >= 0:
                print("64", struct.unpack_from("<4sQ2H2I4Q", tail, pos64))
            open("in/tail.bin", "wb").write(tail)

import yfinance as yf

for sym in ("^GSPC", "SPY", "QQQ"):
    dest = "in/" + sym.replace("^", "") + ".csv"
    x = yf.Ticker(sym).history(
        start="1967-01-01", end="2025-01-01", auto_adjust=False, timeout=22
    )
    assert x.index.is_unique and len(x) > 5900
    x.index = x.index.strftime("%Y-%m-%d")
    a = x[["Close", "Adj Close"]].rename(
        columns={"Close": "close", "Adj Close": "adj_close"}
    )
    a.to_csv(dest, index_label="date")
    print(sym, a.index[0], a.index[-1], len(a))

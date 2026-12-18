from pathlib import Path
import subprocess, shutil, hashlib
import argparse, concurrent.futures, datetime as dt, html, io, json, os, sqlite3, urllib.request, zipfile
from zoneinfo import ZoneInfo
import pandas as pd
import numpy as np

ET=ZoneInfo('America/New_York')
SOURCES={f+'.csv':'https://fred.stlouisfed.org/graph/fredgraph.csv?id='+f for f in ('SP500','VIXCLS','BAMLH0A0HYM2','DGS10')}
for name,sym in [('SPYM','SPYM'),('QQQM','QQQM'),('VIX','%5EVIX'),('%5EGSPC','%5EGSPC')]:
    SOURCES[name+'.json']='https://query1.finance.yahoo.com/v8/finance/chart/'+sym+'?range=10y&interval=1d'
SOURCES['breadth_detail.csv']='https://tradermonty.github.io/market-breadth-analysis/market_breadth_data.csv'
SOURCES['history.json']='https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC?period1=820454400&period2=1735689600&interval=1d'
SOURCES['archive.csv']='https://raw.githubusercontent.com/SimoneFarinelli10/hierarchical-copula-aggregation/main/BAMLH0A0HYM2.csv'
PIN='51b546aaa3718ef0d477d57467c80e307e1294102f59cad808e8cd224c6fb1b3'
def merge_credit(o,raw):
    if hashlib.sha256(raw).hexdigest()!=PIN:raise ValueError('OAS digest')
    a=pd.read_csv(io.BytesIO(raw),index_col=0,parse_dates=True,na_values='.').BAMLH0A0HYM2.dropna()
    diff=(a-o).abs().dropna()
    if len(diff)<20 or diff.max()>.0001:raise ValueError('OAS overlap')
    return o.combine_first(a),len(diff)
def download(k):
    try:
        req=urllib.request.Request(SOURCES[k],headers={'User-Agent':'Mozilla/5.0 (V6 public research)'})
        if shutil.which("curl") and "fred.stlouisfed.org" in SOURCES[k]:
            raw=subprocess.check_output(["curl","-q","--proto","=https","-fsSL","--retry","1","--max-time","38",SOURCES[k]],timeout=85)
        else:
            with urllib.request.urlopen(req,timeout=42) as r: raw=r.read(15000000)
        if k=='archive.csv':
            if hashlib.sha256(raw).hexdigest()!=PIN:raise ValueError('OAS digest')
        elif k.endswith('.json'):
            assert len(json.loads(raw)['chart']['result'][0]['timestamp'])>200
        else:
            tab=pd.read_csv(io.BytesIO(raw))
            assert len(tab)>200 and ('Breadth_Index_Raw' if k.startswith('breadth') else k[:-4]) in tab
        tmp=Path('cache',k+'.part');tmp.write_bytes(raw);tmp.replace(Path('cache',k))
    except Exception as e: return k+' 更新失敗，檢查緩存日期 '+str(e)
def quote(k):
    a=json.loads(Path('cache',k+'.json').read_bytes())['chart']['result'][0]
    ix=pd.to_datetime(a['timestamp'],unit='s',utc=True).tz_convert(ET).tz_localize(None).normalize()
    t=pd.DataFrame(a['indicators']['quote'][0],index=ix)
    return t.loc[~t.index.duplicated(keep='last')].sort_index().dropna(subset=['close'])
def fred(k):
    return pd.read_csv(Path('cache',k+'.csv'),index_col=0,parse_dates=True)[k].dropna().sort_index()
def regime(g,end):
    # Only fully elapsed calendar months, unless caller verifies final session.
    m=g.groupby(g.index.to_period('M')).last()
    if not end:m=m.iloc[:-1]
    u=m/m.rolling(10).mean()-1
    a=(u>0).astype(float).where(u.abs()>.015).ffill()
    return str(m.index[-1]),round(float(m.iloc[-1]),2),round(float(m.tail(10).mean()),2),('未定' if pd.isna(a.iloc[-1]) else '牛' if a.iloc[-1] else '熊')
def inputs(g,v,o,r):
    def lag(s):return s.reindex(g.index,method='ffill',tolerance=pd.Timedelta('6D')).shift(3)
    h=lag(o)
    return pd.DataFrame(dict(vix=np.log(v.reindex(g.index)),vol=np.log(g.pct_change().rolling(21).std()),
         m63=g.pct_change(63),m5=g.pct_change(5),oas=np.log(h),spread=h.diff(21),yield10=lag(r).diff(21))).replace([np.inf,-np.inf],np.nan)
def fit(g,x):
    f=g.shift(-1).iloc[::-1].rolling(21).min().iloc[::-1]/g-1
    y=(f<=-.05).astype(float).where(f.notna())
    t=x.dropna().index
    pred=pd.Series(np.nan,index=g.index)
    sizes={}
    for year in range(max(2005,t.min().year+1),g.index[-1].year+1):
        first=np.flatnonzero(g.index.year==year)[0]
        train=x.iloc[:max(0,first-21)].dropna()
        if len(train)<400:continue
        sizes[year]=len(train)
        Z=((x-train.mean())/train.std()).clip(-4,4)
        A=np.column_stack([np.ones(len(train)),Z.loc[train.index]])
        b=np.zeros(A.shape[1]);pen=np.diag([0]+[len(train)*.03]*len(x.columns))
        for _ in range(10):
            p=1/(1+np.exp(-A@b))
            b+=np.linalg.solve((A.T*(p*(1-p)))@A+pen,A.T@(y.loc[train.index].values-p)-pen@b)
        ix=Z.index.year==year
        pred.loc[ix]=1/(1+np.exp(-b[0]-Z.loc[ix].values@b[1:]))
    return pred,y,sizes
def model(g,v,o,r,weekend):
    x=inputs(g,v,o,r)
    if len(x.dropna())<401:return {'狀態':'樣本不足'}
    pred,y,sizes=fit(g,x)
    w=~g.index.to_period('W-FRI').duplicated(keep='last')
    if not weekend:w[-1]=False
    w=pred.loc[w]
    if len(w)<5 or w.tail(5).isna().any():return {'狀態':'週資料不足，暫停模型'}
    test=pd.concat([w.rename('p'),y.rename('y')],axis=1).dropna()
    prob=float(w.iloc[-1]);drop=float(w.tail(5).max()-prob)
    longest=x.dropna().index.to_series().diff().max()
    return {'狀態':'短樣本模擬' if x.dropna().index.min().year>1998 or longest>pd.Timedelta('14D') else '長樣本研究',
            '週末':str(w.index[-1].date()),'訓練筆數':sizes[w.index[-1].year],
            '21日風險%':round(prob*100,2),'較五週峰值回落百分點':round(drop*100,2),
            '警報':prob>=.3,'緩和':drop>=.05,'歷史已到期週數':len(test),
            '歷史Brier':round(float(((test.p-test.y)**2).mean()),4) if len(test) else None}
def tech(t):
    c=t.close
    last=t.iloc[-1]
    trend='高低位上移' if (t.high.diff().iloc[-1]>0 and t.low.diff().iloc[-1]>0) else '高低位下移' if (t.high.diff().iloc[-1]<0 and t.low.diff().iloc[-1]<0) else '交錯'
    win=t.tail(63);h=win.high.max();l=win.low.min();up=win.high.idxmax()>win.low.idxmin()
    return {'日期':str(t.index[-1].date()),'收市':round(float(last.close),2),
            'MA20/50/200':[round(float(c.tail(k).mean()),2) for k in (20,50,200)],
            '價格行為':trend,'63日高低點':[str(win.high.idxmax().date()),str(win.low.idxmin().date())],
            'Fibo 38.2/50/61.8':[round(float(h-(h-l)*k if up else l+(h-l)*k),2) for k in (.382,.5,.618)]}


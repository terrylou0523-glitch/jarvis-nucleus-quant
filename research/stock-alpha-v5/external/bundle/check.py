"""Descriptive cross-check on historical monthly spreads only. No re-selection."""
import csv
import json
import math
from statistics import mean

def summary(rows, key):
    x = [float(r[key]) for r in rows]
    n = len(x)
    avg = mean(x)
    def nw(lag):
        y = [v-avg for v in x]
        s = sum(v*v for v in y)
        for j in range(1, lag+1):
            s += 2 * (1-j/(lag+1)) * sum(a*b for a,b in zip(y[j:],y))
        err = math.sqrt(s)/n
        return dict(lag=lag,monthly_se=err,t=avg/err,normal95=[avg-1.96*err,avg+1.96*err])
    years = {}
    for row,value in zip(rows,x):
        y = row["date"][:4]
        years.setdefault(y,[]).append(value)
    yearly = {k:sum(v) for k,v in years.items() if len(v)==12}
    return dict(n=n,mean_monthly=avg,annual_arithmetic=12*avg,positive_months=sum(v>0 for v in x),positive_full_years=sum(v>0 for v in yearly.values()),n_full_years=len(yearly),nw3=nw(3),nw6=nw(6),nw12=nw(12),mean_high=mean(float(r[key+"_high"]) for r in rows),mean_low=mean(float(r[key+"_low"]) for r in rows))
out = {}
for name, first, publication in [("rev6",1976,1996), ("delbreadth",1980,2002), ("indmom",1926,1999)]:
    with open(name+".csv") as f:
        rows = list(csv.DictReader(f))
    out[name] = {}
    for lo,hi in ((first,2013),(first,publication),(publication+1,2013)):
        block = [r for r in rows if lo<=int(r["date"][:4])<=hi]
        part = {k:summary(block,k) for k in ["ew","vw"]}
        out[name][f"{lo}-{hi}"]=part
        for key,x in part.items():
            print(name,lo,hi,key,x['n'],'mean %',round(x['mean_monthly']*100,4),'t6',round(x["nw6"]["t"],3),'positive months and years',x['positive_months'],x['positive_full_years'],x['n_full_years'])
with open("crosscheck.json","w") as f:
    json.dump(out,f,indent=2)

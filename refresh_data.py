#!/usr/bin/env python3
"""Incremental database exports through an existing authorized SSH route."""
import argparse, os, subprocess, shlex
from pathlib import Path
import pandas as pd

START=pd.Timestamp("2020-12-01",tz="UTC")
def load(path):
    f=pd.read_csv(path)
    f["ts"]=pd.to_datetime(f.ts,utc=True)
    return f
def fetch(cache,kind,start,end):
    script=Path(__file__).with_name("export_live.py")
    cmd=shlex.join(["python3","-",kind,"--gzip","--start",str(start),"--end",str(end)])
    tmp=cache/("fetch-"+kind+".csv.gz")
    with script.open("rb") as src,tmp.open("wb") as dst:
        subprocess.run(["ssh","-o","IPQoS=throughput","-o","BatchMode=yes","-o","ConnectTimeout=20","merah",cmd],stdin=src,stdout=dst,check=True,timeout=750)
    df=load(tmp)
    tmp.unlink()
    return df
def save(f,path):
    f=f.drop_duplicates("ts",keep="last").sort_values("ts")
    tmp=path.with_suffix(".pending")
    f.to_csv(tmp,index=False)
    if tmp.stat().st_size<15: raise ValueError("empty export")
    os.replace(tmp,path)
    print(path.name,len(f),f.ts.min(),f.ts.max(),flush=True)
def main():
    p=argparse.ArgumentParser(); p.add_argument("--cache",type=Path,required=True)
    a=p.parse_args(); c=a.cache; os.umask(0o077); c.mkdir(mode=0o700,parents=True,exist_ok=True)
    # Exclude live partial five-minute and weather hour bins.
    end=pd.Timestamp.now(tz="UTC").floor("h")
    r=c/"rounded.csv"; w=c/"weather.csv"; t=c/"tail.csv"
    for path,kind in [(r,"rounded"),(w,"weather")]:
        old=load(path) if path.exists() else None
        start=max(START,old.ts.max().floor("D")-pd.Timedelta(days=2)) if old is not None else START
        fresh=fetch(c,kind,start,end)
        if fresh.empty: raise ValueError(f"{kind} export empty")
        if old is not None:
            # Unexpectedly stale/truncated response must not silently discard cached rows.
            if fresh.ts.max()<old.ts.max():
                raise ValueError(f"{kind} source went backwards; keeping current cache")
            old_overlap=old[old.ts>=start]
            if len(old_overlap)>20 and len(fresh)<.8*len(old_overlap):
                raise ValueError(f"{kind} overlapping export lost substantial coverage")
            fresh=pd.concat([old[old.ts<start],fresh])
        save(fresh,path)
    cutoff=load(r).ts.max()
    # Materialized snapshot can be stale; reuse an earlier raw tail, retaining safe overlap.
    old=load(t) if t.exists() else None
    start=cutoff.floor("D")-pd.Timedelta(days=1)
    if old is not None:
        start=max(start,old.ts.max().floor("D")-pd.Timedelta(days=2))
    fresh=fetch(c,"production",start,end)
    # No partial bin from exact query bound.
    fresh=fresh[(fresh.ts>start)&(fresh.ts<end)]
    if old is not None:
        old=old[(old.ts<=start)&(old.ts>cutoff)]
        fresh=pd.concat([old,fresh])
    if fresh.empty: raise ValueError("No recent raw production; keeping current site")
    if fresh.ts.max()<end-pd.Timedelta(days=2): raise ValueError("Production source stale; keeping current site")
    save(fresh,t)
if __name__=="__main__":main()

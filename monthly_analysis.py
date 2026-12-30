#!/usr/bin/env python3
"""Publish only aggregate astronomy results, never time series or location."""
import argparse, json, html
from pathlib import Path
from datetime import datetime, timezone
import numpy as np
import pandas as pd
import ephem
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.stats import t

TZ="Australia/Sydney"

def ephemerides(times):
    # Approximate suburb centroid, inherited from moonpos.py (not roof coordinates).
    o=ephem.Observer(); o.lat="-33.7580"; o.lon="151.0582"; o.pressure=0
    sun=ephem.Sun(); moon=ephem.Moon()
    out=np.empty((len(times),5))
    for i,ts in enumerate(times):
        o.date=ts.to_pydatetime().replace(tzinfo=None)
        sun.compute(o); moon.compute(o)
        out[i]=np.degrees(float(sun.az)),np.degrees(float(sun.alt)),np.degrees(float(moon.az)),np.degrees(float(moon.alt)),moon.phase/100.
    return out

def load_data(cache):
    p=pd.read_csv(cache/"rounded.csv")
    p["ts"]=pd.to_datetime(p.ts,utc=True)
    # At the materialized-view edge, replace the entire boundary bin with raw data.
    if (cache/"tail.csv").exists():
        r=pd.read_csv(cache/"tail.csv")
        r["ts"]=pd.to_datetime(r.ts,utc=True)
        p=pd.concat([p,r[["ts","watts"]]],ignore_index=True)
    p=p.drop_duplicates("ts",keep="last").dropna().sort_values("ts").reset_index(drop=True)
    p=p[np.isfinite(p.watts)].copy()
    if len(p)<1000: raise ValueError("Unexpectedly small production export")
    w=pd.read_csv(cache/"weather.csv")
    w["ts"]=pd.to_datetime(w.ts,utc=True)+pd.Timedelta(minutes=30)
    p=pd.merge_asof(p,w.sort_values("ts"),on="ts",direction="nearest",tolerance=pd.Timedelta(minutes=60))
    p[["sun_az","sun_alt","moon_az","moon_alt","illumination"]]=ephemerides(p.ts)
    local=p.ts.dt.tz_convert(TZ)
    p["night"]=(local-pd.Timedelta(hours=12)).dt.date
    p["year"]=local.dt.year
    p["month"]=local.dt.month
    p["hour"]=local.dt.hour+local.dt.minute/60
    p["midnight_hour"]=(p.hour+12)%24-12
    p["moon_up"]=p.moon_alt>0
    p["moon_proxy"]=p.illumination*np.maximum(0,np.sin(np.deg2rad(p.moon_alt)))
    return p

def night_pairs(df):
    if df.empty: return np.array([])
    g=df.groupby(["night","moon_up"]).watts.agg(["mean","size"]).unstack()
    if not {False,True}.issubset(g["mean"].columns):
        return np.array([])
    valid=(g["size"][False]>=3)&(g["size"][True]>=3)
    return (g["mean"][True]-g["mean"][False])[valid].to_numpy()

def mean_ci(a):
    if len(a)<2:return None
    m=float(np.mean(a)); se=float(np.std(a,ddof=1)/np.sqrt(len(a)))
    q=float(t.ppf(.975,len(a)-1))*se
    return {"estimate":m,"low":m-q,"high":m+q,"nights":len(a)}

def fixed_effect_model(df, exposure, controls):
    """Within-night OLS, cluster-robust sandwich standard error at night level."""
    f=df[["night","watts",exposure]+controls].dropna().copy()
    n=f.groupby("night").watts.transform("size")
    f=f[n>=6]
    if f.empty: return None
    cols=["watts",exposure]+controls
    z=f[cols]-f.groupby("night")[cols].transform("mean")
    y=z.watts.to_numpy(); x=z[[exposure]+controls].to_numpy()
    if np.linalg.matrix_rank(x)<x.shape[1]: return None
    beta=np.linalg.lstsq(x,y,rcond=None)[0]
    err=y-x@beta
    meat=(pd.DataFrame(x*err[:,None]).assign(night=f.night.to_numpy()).groupby("night").sum()).to_numpy()
    inv=np.linalg.pinv(x.T@x)
    G=len(meat); N=len(f); K=x.shape[1]
    if G<2 or N<=K+G: return None
    cov=inv@(meat.T@meat)@inv * G/(G-1)*(N-1)/(N-K-G)
    se=np.sqrt(max(0,cov[0,0])); q=float(t.ppf(.975,G-1))*se
    return {"estimate":float(beta[0]),"low":float(beta[0]-q),"high":float(beta[0]+q),"nights":G,"readings":N}

def angle_grid(ax,g,col,az_width,alt_width,**kwargs):
    az=np.arange(-180,180+az_width,az_width)
    alt=np.arange(0,90+alt_width,alt_width)
    grid=np.full((len(alt)-1,len(az)-1),np.nan)
    b=(g.azbin+180)%360-180
    aidx=np.floor(g.altbin/alt_width).astype(int)
    bidx=np.floor((b+180)/az_width).astype(int)
    grid[aidx,bidx]=g[col].to_numpy()
    return ax.pcolormesh(az,alt,grid,shading="flat",**kwargs)

def maps(p,out):
    day=p[(p.sun_alt>0)&(p.watts>=0)].copy()
    day["azbin"]=np.floor((day.sun_az%360)/5)*5+2.5
    day["altbin"]=np.floor(day.sun_alt/2)*2+1
    g=day.groupby(["altbin","azbin"]).watts.agg(n="size",median="median",p90=lambda x:x.quantile(.9))
    g=g[g.n>=10].reset_index()
    g["median_kw"]=g["median"]/1000;g["p90_kw"]=g["p90"]/1000
    dark="#101423"
    plt.rcParams.update({"font.family":"DejaVu Sans","font.size":12,"figure.facecolor":dark,"axes.facecolor":dark,"text.color":"#e9edf8","axes.labelcolor":"#e9edf8","xtick.color":"#d3dbec","ytick.color":"#d3dbec","axes.edgecolor":"#48536b"})
    fig,axes=plt.subplots(2,1,figsize=(10,8),layout="constrained")
    for ax,col,title in zip(axes,["median_kw","p90_kw"],["Typical observed generation • median","Upper observed envelope • 90th percentile"]):
        v=angle_grid(ax,g,col,5,2,cmap="inferno",vmin=0,vmax=max(.1,g.p90_kw.quantile(.99)))
        ax.set(xlim=(-135,135),ylim=(0,90),ylabel="Sun elevation (°)",xticks=[-120,-90,-60,0,60,90,120],xticklabels=["SW","W","NW","N","NE","E","SE"])
        ax.set_title(title,loc="left",fontsize=15,fontweight="bold")
        ax.grid(alpha=.12); fig.colorbar(v,ax=ax,label="Observed generation (kW)",pad=.02)
    fig.savefig(out/"paint-the-sky.png",dpi=125); plt.close(fig)
    # Low-output areas relative to envelope at the same solar elevation AND azimuth.
    g["ratio"]=g["median"]/g["p90"].where(g["p90"]>50)
    fig,ax=plt.subplots(figsize=(10,4.6),layout="constrained")
    v=angle_grid(ax,g,"ratio",5,2,cmap="viridis",vmin=0,vmax=1)
    ax.set(xlim=(-135,135),ylim=(0,90),ylabel="Sun elevation (°)",xticks=[-120,-90,-60,0,60,90,120],xticklabels=["SW","W","NW","N","NE","E","SE"])
    ax.set_title("Typical output relative to local upper envelope",loc="left",fontweight="bold")
    ax.grid(alpha=.12); fig.colorbar(v,ax=ax,label="Median / p90",pad=.02)
    fig.savefig(out/"sky-ratio.png",dpi=125);plt.close(fig)
    return len(day),len(g)

def phase_summary(df):
    # Each night receives equal weight; use only unambiguous phases based on
    # per-night mean fraction illuminated, not number of available readings.
    g=df.groupby("night").agg(watts=("watts","mean"),phase=("illumination","mean"),count=("watts","size"))
    g=g[g["count"]>=6]
    full=g[g.phase>=.9].watts.to_numpy()
    new=g[g.phase<=.1].watts.to_numpy()
    if min(len(full),len(new))<2:return None,full,new
    rng=np.random.default_rng(145)
    interval=np.quantile(rng.choice(full,(3000,len(full)),replace=True).mean(axis=1)-rng.choice(new,(3000,len(new)),replace=True).mean(axis=1),[.025,.975])
    phase_nights=g[(g.phase>=.9)|(g.phase<=.1)].copy()
    phase_nights["full"]=phase_nights.phase>=.9
    phase_nights["month"]=pd.to_datetime(phase_nights.index).to_period("M")
    grouped=phase_nights.groupby(["month","full"]).watts.mean().unstack()
    month_ci=None
    if {True,False}.issubset(grouped.columns):
        month_diff=(grouped[True]-grouped[False]).dropna().to_numpy()
        month_ci=mean_ci(month_diff)
        if month_ci: month_ci["months"]=month_ci.pop("nights")
    z={"within_month":month_ci,"full_nights":len(full),"new_nights":len(new),"full_mean":float(full.mean()),"new_mean":float(new.mean()),"estimate":float(full.mean()-new.mean()),"low":float(interval[0]),"high":float(interval[1]),"full_median":float(np.median(full)),"new_median":float(np.median(new))}
    return z,full,new

def lunar_plots(p,out):
    after=p[p.sun_alt<0].copy()
    deep=p[p.sun_alt<-18].copy()
    profiles=[]
    fig,axes=plt.subplots(2,1,figsize=(10,8),layout="constrained")
    for f,ax,title in [(after,axes[0],"After sunset • Geometric Sun below 0°"),(deep,axes[1],"Astronomical night • Sun below −18°")]:
        above=f[f.moon_alt>0].copy()
        above["azbin"]=np.floor((above.moon_az%360)/10)*10+5
        above["altbin"]=np.floor(above.moon_alt/5)*5+2.5
        g=above.groupby(["altbin","azbin"]).watts.agg(n="size",median="median").reset_index()
        g=g[g.n>=20]
        if g.empty: raise ValueError("No adequately sampled lunar angle bins")
        bounds=g["median"].quantile([.05,.95])
        vmin,vmax=float(bounds.iloc[0]),float(bounds.iloc[1])
        if vmax<=vmin:vmin-=.001;vmax+=.001
        v=angle_grid(ax,g,"median",10,5,cmap="coolwarm",vmin=vmin,vmax=vmax)
        ax.set(xlim=(-180,180),ylim=(0,90),ylabel="Moon elevation (°)",xticks=[-180,-90,0,90,180],xticklabels=["S","W","N","E","S"])
        ax.set_title(title,loc="left",fontweight="bold")
        ax.grid(alpha=.12);fig.colorbar(v,ax=ax,label="Median output (W)",extend="both",pad=.02)
        profiles.append({"samples":len(above),"bins":len(g),"nights":int(above.night.nunique()),"color_min":vmin,"color_max":vmax})
    fig.savefig(out/"lunar-sky.png",dpi=125);plt.close(fig)
    fig,axes=plt.subplots(2,1,figsize=(10,7),layout="constrained")
    stats=[]
    for f,ax,title in [(after,axes[0],"After sunset"),(deep,axes[1],"Deep night")]:
        z,full,new=phase_summary(f);stats.append(z)
        for values,lab,color in [(new,"New Moon · ≤10% illuminated","#8cbeff"),(full,"Full Moon · ≥90% illuminated","#ffd394")]:
            if len(values):
                v=np.sort(values)
                ax.step(v,np.arange(1,len(v)+1)/len(v),where="post",label=f"{lab} ({len(v)} nights)",color=color,lw=2)
        combined=np.r_[full,new]
        if len(combined):
            q=np.quantile(combined,[.01,.99]);pad=max((q[1]-q[0])*.03,.001)
            ax.set_xlim(q[0]-pad,q[1]+pad)
        ax.set(xlabel="Mean measured output per night (W)",ylabel="Fraction of nights")
        ax.set_title(title,loc="left",fontweight="bold")
        ax.grid(alpha=.15);ax.legend(loc="best",fontsize=9)
    fig.savefig(out/"moon-phase.png",dpi=125);plt.close(fig)
    return profiles,stats


def main():
    a=argparse.ArgumentParser()
    a.add_argument("--cache",type=Path,required=True);a.add_argument("--output",type=Path,required=True)
    args=a.parse_args();o=args.output;o.mkdir(parents=True,exist_ok=True)
    p=load_data(args.cache)
    night=p[(p.sun_alt<-18)&(p.midnight_hour.abs()<2)].copy()
    night["hour2"]=night.midnight_hour**2
    night["up"]=night.moon_up.astype(float)
    paired=mean_ci(night_pairs(night))
    base=fixed_effect_model(night,"up",["midnight_hour","hour2","sun_alt"])
    weather=fixed_effect_model(night,"moon_proxy",["midnight_hour","hour2","sun_alt","clouds","temperature"])
    weather_up=fixed_effect_model(night,"up",["midnight_hour","hour2","sun_alt","clouds","temperature"])
    history=mean_ci(night_pairs(night[night.ts<pd.Timestamp("2024-01-13",tz="UTC")]))
    newer=mean_ci(night_pairs(night[night.ts>=pd.Timestamp("2024-01-13",tz="UTC")]))
    annual=[]
    for year,g in p.groupby("year"):
        dn=night[night.year==year]
        annual.append({"year":int(year),"readings":len(g),"dark_nights":int(dn.night.nunique()),"dark_median_w":float(dn.watts.median()) if len(dn) else None,"paired":mean_ci(night_pairs(dn))})
    daytime,bins=maps(p,o)
    lunar,phase=lunar_plots(p,o)
    res={"source":"Merah power PostgreSQL (rounded production and live tail); weather hourly averages","start":p.ts.min().tz_convert(TZ).strftime("%Y-%m-%d"),"end":p.ts.max().tz_convert(TZ).strftime("%Y-%m-%d"),"date_timezone":TZ,"readings":len(p),"expected_bins":int((p.ts.max()-p.ts.min())/pd.Timedelta(minutes=5))+1,"dark_readings":len(night),"dark_nights":night.night.nunique(),"weather_fraction":float(night.clouds.notna().mean()),"raw_up_minus_down":float(night.loc[night.moon_up,"watts"].mean()-night.loc[~night.moon_up,"watts"].mean()),"paired":paired,"historical_pairs":history,"newer_pairs":newer,"fixed_effect":base,"weather_up":weather_up,"illumination_proxy":weather,"annual":annual,"lunar_sky":lunar,"phase_comparisons":phase,"daytime_readings":daytime,"daytime_bins":bins}
    (o/"results.json").write_text(json.dumps(res,indent=2,allow_nan=False)+"\n")
    print(json.dumps(res,indent=2),flush=True)
    make_html(res,o)

def make_html(r,o):
    def result(name,desc,unit="W"):
        z=r[name]
        if not z:return "<p>Insufficient data.</p>"
        return f'<div class="estimate"><strong>{z["estimate"]:+.4f} {unit}</strong><p>{desc}<br>95% interval [{z["low"]:+.4f}, {z["high"]:+.4f}] • {z["nights"]:,} nights</p></div>'
    def phase_result(z,desc):
        if not z:return "<p>Insufficient nights for comparison.</p>"
        m=z.get("within_month")
        matched=f'<br>Equal-weight within-month contrast: {m["estimate"]:+.4f} W [{m["low"]:+.4f}, {m["high"]:+.4f}], {m["months"]:,} months.' if m else ""
        return f'<div class="estimate"><strong>{z["estimate"]:+.4f} W</strong><p>{desc}: equal-weight full minus new Moon means.<br>Full {z["full_nights"]:,} nights; new {z["new_nights"]:,} nights. 95% night-bootstrap interval [{z["low"]:+.4f}, {z["high"]:+.4f}] W.{matched}</p></div>'
    annual_rows=""
    for a in r["annual"]:
        median=f'{a["dark_median_w"]:+.3f}' if a["dark_median_w"] is not None else "—"
        p=a["paired"]
        pair=f'{p["estimate"]:+.3f} [{p["low"]:+.3f}, {p["high"]:+.3f}] ({p["nights"]})' if p else "—"
        annual_rows+=f'<tr><td>{a["year"]}</td><td>{a["readings"]:,}</td><td>{a["dark_nights"]:,}</td><td>{median}</td><td>{pair}</td></tr>'
    text=f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Painting the sky | Symmachus</title><style>
    :root{{color-scheme:dark}}*{{box-sizing:border-box}}body{{margin:0;background:#101423;color:#e9edf8;font:17px/1.6 system-ui,sans-serif}}main{{max-width:1020px;margin:auto;padding:28px}}header{{padding:3rem 0 1.5rem;border-bottom:1px solid #45536c}}h1{{font-size:clamp(2.6rem,7vw,5rem);line-height:1;letter-spacing:-.06em;margin:.4em 0}}h2{{font-size:2rem;line-height:1.1;letter-spacing:-.04em;margin-top:2rem}}p{{max-width:75ch}}a{{color:#f6c171}}small,.muted{{color:#b0bdcd}}.kicker{{font-size:.8rem;letter-spacing:.16em;text-transform:uppercase;color:#f6c171}}.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;margin:18px 0}}.estimate{{border:1px solid #45536c;border-radius:14px;padding:16px;background:#171d2d}}.estimate strong{{font-size:1.6rem;color:#f6c171}}img{{max-width:100%;height:auto;border:1px solid #283953;border-radius:14px}}figure{{margin:1.2rem 0}}figcaption{{color:#b0bdcd;font-size:.9rem}}table{{border-collapse:collapse;width:100%;font-size:.92rem}}th,td{{text-align:left;border-bottom:1px solid #45536c;padding:10px}}.table-scroll{{overflow-x:auto}}footer{{border-top:1px solid #45536c;margin-top:3rem;padding:2rem 0}}</style></head><body><main>
    <header><a href="https://symmachus.org/">← Symmachus</a><p class="kicker">Solar-panel astronomy • Sydney, Australia</p><h1>Painting the sky</h1><p>Can an ordinary rooftop solar installation make an astronomical measurement? Six years of power readings show a distinctive imprint of the sun's path. At night, finding a lunar signal is a considerably harder problem.</p><p class="muted">Data {r["start"]} through {r["end"]} Sydney dates • {r["readings"]:,} five-minute samples • {r["readings"]/r["expected_bins"]:.1%} of possible observation slots</p></header>
    <section><h2>1. The sun's portrait</h2><p>Every point in the image is an aggregate of observations with a similar sun bearing and elevation (5° × 2° bins, at least ten readings). Color encodes measured generation. The lower plot shows a locally estimated upper envelope, which is a useful exploratory reference for spotting obstructions and seasonal differences.</p><figure><img src="/paint-the-sky.png" alt="Two solar elevation and bearing plots showing median and upper percentile generation"><figcaption>{r["daytime_readings"]:,} daylight readings; {r["daytime_bins"]:,} adequately sampled angle bins. Uncoloured areas have no supported data. Color is capped at the 99th percentile of the p90 bins, with the same scale in both panels.</figcaption></figure><figure><img src="/sky-ratio.png" alt="Median generation divided by local p90 for sun position"><figcaption>Ratio of median to 90th percentile in the same angle bin, where p90 exceeds 50 W. Lower values could reflect intermittent cloud, shading, seasonal changes, or equipment behaviour; this is not a measured shade map.</figcaption></figure></section>
    <section><h2>2. Painting the moonlit sky</h2><p>Here is the same experiment after sunset, using moon bearing and elevation instead of the sun. The two maps distinguish all below-horizon sun observations from astronomical night, when the sun is at least 18° below the horizon. The latter avoids almost all twilight contamination. Only observations with the moon above the horizon are plotted; each angle bin requires 20 samples. The color scales are independent and clipped at the 5th and 95th percentiles of bin medians to make small patterns visible.</p><figure><img src="/lunar-sky.png" alt="Moon bearing versus elevation in all night and deep night, colored by median panel output"><figcaption>After sunset: {r["lunar_sky"][0]["samples"]:,} moon-above-horizon readings, {r["lunar_sky"][0]["bins"]:,} supported angle bins; deep night: {r["lunar_sky"][1]["samples"]:,} readings, {r["lunar_sky"][1]["bins"]:,} bins. A bright patch is not necessarily moonlight: compare twilight, clouds, sensor baseline and seasonal coverage.</figcaption></figure>
    <h3>Full Moon versus new Moon</h3><p>For each night with at least six readings, average output once; categorize by mean illuminated fraction (≥90% for full Moon, ≤10% for new Moon). These empirical cumulative curves give each night the same weight, regardless of how many readings it contains. The x-axis shows the central 98% of per-night means; tail nights still contribute to all statistics below. Full and new phase groups can differ in weather, season, moon elevation, equipment offset and twilight. The additional within-month contrast accounts for slower calendar changes, with a t interval across months.</p><figure><img src="/moon-phase.png" alt="Cumulative distributions of mean nightly production for full and new moon, after sunset and deep night"></figure><div class="cards">{phase_result(r["phase_comparisons"][0],"After sunset")}{phase_result(r["phase_comparisons"][1],"Astronomical night")}</div></section>
    <section><h2>3. Is the moon visible in the power readings?</h2><p>We retain only observations with sun elevation below −18° and local civil time within two hours of midnight. The output of an inverter near zero can include rounding, internal consumption and measurement offsets. The question is whether a signal remains after controlling for these effects, not whether the sensor ever reports an unusual number.</p><p>{r["dark_readings"]:,} dark readings across {r["dark_nights"]:,} nights. Weather matched for {r["weather_fraction"]:.1%}. The naive difference (moon above minus below horizon) is {r["raw_up_minus_down"]:+.4f} W. That treats readings as independent and is descriptive only.</p><div class="cards">
    {result("paired","Equal-weight within-night difference, ≥3 readings on both sides of horizon")}
    {result("fixed_effect","Within-night moon-up coefficient, adjusted for time and sun elevation")}
    {result("weather_up","Within-night moon-up coefficient, additionally controlling for clouds and temperature")}
    {result("illumination_proxy","Within-night illumination × positive sine elevation coefficient, with weather")}
    </div><h3>Independent time periods</h3><div class="cards">{result("historical_pairs","Within-night difference, historic observations through 12 January 2024")}{result("newer_pairs","Within-night difference, subsequent observations")}</div><p><strong>Interpretation:</strong> These exploratory observational estimates do not establish detection of moonlight. Pairing and nightly fixed effects mitigate changes in baseline inverter offset, and clustered uncertainty avoids treating five-minute readings from the same night as independent. Remaining risks include sensor quantization, serial dependence across nights, weather measurement errors, local shading and unmodelled inverter thermal drift. Even a nonzero estimate requires replication or a calibrated independent dark sensor.</p></section>
    <section><h2>4. Coverage and instrument baseline</h2><p>Annual aggregates show how coverage and night-time instrument readings vary, together with the within-night lunar contrast. An apparent change in baseline is not automatically an astronomical effect.</p><div class="table-scroll"><table><thead><tr><th>Year</th><th>Five-minute samples</th><th>Dark-midnight nights</th><th>Median dark output (W)</th><th>Paired moon-up contrast (W), 95% interval (nights)</th></tr></thead><tbody>{annual_rows}</tbody></table></div></section>
    <section><h2>5. How it works</h2><p>Production is read from a local PostgreSQL materialized view and recent raw interval averages. Positions are recalculated with PyEphem at UTC timestamps using approximate local coordinates and no atmospheric refraction. Weather data is aggregated hourly and matched within one hour of the hour midpoint. A night is grouped by local noon-to-noon date. No individual household readings, precise installation coordinates or consumption data are published. Missing slots are not interpolated; unequally sampled angle bins are descriptive. These results are regenerated monthly.</p><p><a href="/results.json">Download aggregate results (JSON)</a> · <a href="https://github.com/solresol/solar-panel-astronomy">Code and methodology</a></p></section><footer>Solar-panel astronomy • Greg Baker • Symmachus</footer></main></body></html>"""
    (o/"index.html").write_text(text)
if __name__=="__main__":main()

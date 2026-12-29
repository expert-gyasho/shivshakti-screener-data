#!/usr/bin/env python3
"""Reproduce Equity Screener findZones() on the published screener OHLCV feed."""
import argparse, csv, gzip, json, math, re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/"screener.csv.gz"
OUT=ROOT/"gex/data/latest-equity-zones.json"
FRAMES={"75-minute":{"75minute","75m","75min"},"125-minute":{"125minute","125m","125min"},"275-minute":{"275minute","275m","275min"},"1-day":{"daily","day","1d"}}

def key(s): return "".join(c.lower() for c in str(s or "") if c.isalnum())

def valid_ohlcv(o, h, l, c, v):
    values=(o,h,l,c,v)
    return (all(map(math.isfinite, values)) and min(o,h,l,c)>0 and h>l
            and h>=max(o,c,l) and l<=min(o,c) and v>=0)

def valid_date(value):
    value=str(value or "").strip()
    if not re.fullmatch(r"\\d{4}-\\d{2}-\\d{2}(?:[ T].*)?", value):
        return False
    try:
        datetime.fromisoformat(value.replace("Z","+00:00"))
        return True
    except ValueError:
        return False

def find_zones(cs, side):
    zones=[]
    start=1
    while start<len(cs)-1:
        prev=cs[start-1]
        if prev["body"]<=50:
            start+=1; continue
        end=start
        while end<len(cs) and cs[end]["body"]<50: end+=1
        count=end-start
        if count<1 or end>=len(cs):
            start+=1; continue
        dep=cs[end]
        if dep["body"]<=50:
            start=end+1; continue
        demand=dep["close"]>dep["open"]
        if (side=="demand")!=demand:
            start+=1; continue
        if (demand and dep["close"]<=prev["close"]) or (not demand and dep["close"]>=prev["close"]):
            start+=1; continue
        base=cs[start:end]
        bodies=[(min(c["open"],c["close"]),max(c["open"],c["close"])) for c in base]
        proximal=max(b[1] for b in bodies) if demand else min(b[0] for b in bodies)
        distal=min(c["low"] for c in base) if demand else max(c["high"] for c in base)
        low,high=min(proximal,distal),max(proximal,distal)
        revisits=0; was_inside=False
        for c in cs[end+1:]:
            inside=c["low"]<=high and c["high"]>=low
            if inside and not was_inside: revisits+=1
            was_inside=inside
        nxt=cs[end+1] if end+1<len(cs) else None
        gap=dep["low"]>base[-1]["high"] if demand else dep["high"]<base[-1]["low"]
        second=bool(nxt and nxt["body"]>50 and ((nxt["close"]>nxt["open"]) if demand else (nxt["close"]<nxt["open"])))
        strength=2 if gap or second else 1
        freshness=3 if revisits==0 else 1.5 if revisits==1 else 0
        base_score=2 if count<=3 else 1 if count<=5 else 0
        overlap=any(z["high"]>=low and z["low"]<=high for z in zones)
        current=cs[-1]["close"]
        distance=(current-high)/current*100 if current>high else (low-current)/current*100 if current<low else 0
        state="In zone" if low<=current<=high else "Above zone" if current>high else "Below zone"
        if state!="In zone" and distance<=2: state="Near zone"
        zones.append({"side":side,"low":round(low,4),"high":round(high,4),
          "proximal":round(proximal,4),"distal":round(distal,4),
          "startDate":base[0]["date"],"departureDate":dep["date"],"baseCount":count,
          "revisits":revisits,"freshness":"Fresh" if revisits==0 else "Tested once" if revisits==1 else "Tested 2+ times",
          "freshnessScore":freshness,"strengthScore":strength,"baseScore":base_score,
          "score":freshness+strength+base_score,"pattern":("DBR" if prev["close"]<prev["open"] else "RBR") if demand else ("RBD" if prev["close"]>prev["open"] else "DBD"),
          "authentic":not overlap,"state":state,"edgeDistancePct":round(distance,4)})
        start=end+1
    return zones

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--trade-date",required=True); args=ap.parse_args()
    out={"schema_version":1,"trade_date":args.trade_date,"source":"screener.csv.gz",
         "method":"equity_screener_findZones_v1","generated_at_utc":datetime.now(timezone.utc).isoformat(),
         "status":"unavailable","message":None,"timeframes":list(FRAMES),"underlyings":{}}
    try:
        groups=defaultdict(list)
        with gzip.open(SOURCE,"rt",encoding="utf-8-sig",newline="") as f:
            reader=csv.DictReader(f)
            required={"symbol","date","timeframe","open","high","low","close","volume"}
            if not reader.fieldnames or not required.issubset(reader.fieldnames): raise ValueError("screener.csv.gz missing OHLCV columns")
            aliases={name:{key(x) for x in vals} for name,vals in FRAMES.items()}
            seen=set()
            for r in reader:
                sym=str(r.get("symbol","")).strip().upper(); tf=key(r.get("timeframe",""))
                frame=next((name for name,vals in aliases.items() if tf in vals),None)
                if not re.fullmatch(r"[A-Z0-9.&_-]{1,24}",sym) or not frame: continue
                if "series" in r and str(r.get("series","")).strip().upper()!="EQ": continue
                date=str(r.get("date","")).strip()
                if not valid_date(date): continue
                try:
                    o,h,l,c,v=map(float,(r["open"],r["high"],r["low"],r["close"],r["volume"]))
                    if not valid_ohlcv(o,h,l,c,v): continue
                    dedupe=(sym,frame,date)
                    if dedupe in seen: continue
                    seen.add(dedupe)
                    groups[(sym,frame)].append({"date":date,"open":o,"high":h,"low":l,"close":c,"body":abs(c-o)/(h-l)*100})
                except (ValueError,KeyError,TypeError): continue
        for candles in groups.values(): candles.sort(key=lambda c:c["date"])
        symbols=sorted({s for s,_ in groups})
        for sym in symbols:
            frames={}
            for frame in FRAMES:
                cs=groups.get((sym,frame),[])
                if len(cs)<3:
                    frames[frame]={"status":"insufficient","bars":len(cs),"as_of":cs[-1]["date"][:10] if cs else None,"demand":[],"supply":[]}
                else:
                    asof=cs[-1]["date"][:10]
                    frames[frame]={"status":"current" if asof==args.trade_date else "stale","bars":len(cs),"as_of":asof,
                                   "demand":find_zones(cs,"demand"),"supply":find_zones(cs,"supply")}
            out["underlyings"][sym]=frames
        current=sum(any(v["status"]=="current" for v in fs.values()) for fs in out["underlyings"].values())
        out["status"]="computed" if current else "stale"
        out["message"]=f"Equity Screener zones calculated for {len(symbols)} symbols; {current} have at least one timeframe matching {args.trade_date}."
    except Exception as e:
        out["status"]="unavailable"; out["message"]=f"{type(e).__name__}: {e}"
    OUT.parent.mkdir(parents=True,exist_ok=True)
    tmp=OUT.with_suffix(".json.tmp"); tmp.write_text(json.dumps(out,separators=(",",":")),encoding="utf-8"); tmp.replace(OUT)
    print(json.dumps({"status":out["status"],"symbols":len(out["underlyings"]),"message":out["message"]}))

if __name__=="__main__": main()

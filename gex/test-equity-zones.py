#!/usr/bin/env python3
import importlib.util
from pathlib import Path

path=Path(__file__).with_name("build_equity_zones.py")
spec=importlib.util.spec_from_file_location("zones",path)
mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)

def candle(date,o,h,l,c):
    return {"date":date,"open":o,"high":h,"low":l,"close":c,"body":abs(c-o)/(h-l)*100 if h>l else 0}

def main():
    # Match the main Equity Screener importer's strict OHLCV/date validation.
    assert mod.valid_ohlcv(100,110,95,105,1000)
    assert not mod.valid_ohlcv(100,100,100,100,1000)
    assert not mod.valid_ohlcv(100,105,95,111,1000)
    assert not mod.valid_ohlcv(100,110,105,104,1000)
    assert not mod.valid_ohlcv(100,110,95,105,-1)
    assert not mod.valid_ohlcv(float("nan"),110,95,105,1000)
    assert mod.valid_date("2026-12-29")
    assert mod.valid_date("2026-12-29 09:15:00")
    assert not mod.valid_date("2026-02-30")
    demand=[candle("2026-12-01",110,112,98,100),
            candle("2026-12-02",100,104,99,102),
            candle("2026-12-03",102,113,101,112)]
    zones=mod.find_zones(demand,"demand")
    assert zones and zones[-1]["low"]==99 and zones[-1]["high"]==102
    assert zones[-1]["pattern"]=="DBR" and zones[-1]["side"]=="demand"
    supply=[candle("2026-12-01",100,112,98,110),
            candle("2026-12-02",108,109,104,106),
            candle("2026-12-03",106,107,97,98)]
    zones=mod.find_zones(supply,"supply")
    assert zones and zones[-1]["side"]=="supply"
    # Regression: zone history must not be arbitrarily truncated at 30 entries.
    many=[]
    for i in range(36):
        base=100+i*20
        if i==0:
            many.append(candle(f"2026-01-{(i%28)+1:02d}",base+10,base+12,base-2,base))
        else:
            many.append(candle(f"2026-02-{(i%28)+1:02d}",base-10,base+2,base-12,base-8))
        many.append(candle(f"2026-03-{(i%28)+1:02d}",base,base+2,base-1,base+0.5))
        many.append(candle(f"2026-04-{(i%28)+1:02d}",base+0.5,base+12,base,base+11))
    many_zones=mod.find_zones(many,"demand")
    assert len(many_zones)>30, f"Expected >30 historical zones, got {len(many_zones)}"
    print("Equity zone parity smoke test passed.")
if __name__=="__main__": main()

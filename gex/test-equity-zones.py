#!/usr/bin/env python3
import importlib.util
from pathlib import Path

path=Path(__file__).with_name("build_equity_zones.py")
spec=importlib.util.spec_from_file_location("zones",path)
mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)

def candle(date,o,h,l,c):
    return {"date":date,"open":o,"high":h,"low":l,"close":c,"body":abs(c-o)/(h-l)*100 if h>l else 0}

def main():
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
    print("Equity zone parity smoke test passed.")
if __name__=="__main__": main()

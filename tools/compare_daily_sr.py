"""Compare the app's Daily major support/resistance with TradingView.
Run from the project folder:  python tools/compare_daily_sr.py  [support_ref resistance_ref]
Defaults to the levels you identified on TradingView: 67300 / 81125. Needs internet (Binance)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "logic"))
import support_resistance as sr

ref_s = float(sys.argv[1]) if len(sys.argv) > 1 else 67300.0
ref_r = float(sys.argv[2]) if len(sys.argv) > 2 else 81125.0
d = sr._daily_levels()
if not d:
    sys.exit("Could not load Binance daily candles.")
print(f"BTCUSDT last price: {d['price']:,.0f}   ({d['n_candles']} daily candles)")
print(f"App major support:    {d['major_support'] and round(d['major_support']):>8}   TradingView {ref_s:,.0f}")
print(f"App major resistance: {d['major_resistance'] and round(d['major_resistance']):>8}   TradingView {ref_r:,.0f}")
print("\nQualifying SUPPORT zones (high -> low):")
for z in d["support_zones"]:
    print(f"  {z['price']:>10,.0f}   score {z['score']}  touches {z['touches']}")
print("\nQualifying RESISTANCE zones (low -> high):")
for z in d["resistance_zones"]:
    print(f"  {z['price']:>10,.0f}   score {z['score']}  touches {z['touches']}")
print("\nTune in logic/support_resistance.py: STRONG_N, MEDIUM_N, PROM_STRONG, PROM_MEDIUM, CLUSTER_PCT, MIN_ZONE_SCORE.")

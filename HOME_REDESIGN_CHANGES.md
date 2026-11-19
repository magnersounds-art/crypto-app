# Home redesign — what changed

Overlay ZIP: extract into the project root (`/home/daniel/Documents/Crypto App`) and let it overwrite.
It contains only the files below; no data files, backups or other pages are included.

| File | Change |
|---|---|
| `0_home.py` | Market Overview rebuilt as seven categories; Market Movers rebuilt as three equal sections; trending loader returns market cap + 24h change; new CSS (tiles, narratives, mobile) |
| `logic/home_overview.py` | NEW. Pure logic: category content, written conclusions, price/volume interpretation, support/resistance, breadth, trending parsing |
| `market_data.py` | ADDITIVE only: raw market caps, TOTAL3, stablecoin mcap, BTC volume vs 7d, daily closes. `get_btc_price_at`, `is_btc_hist_rate_limited`, `reset_btc_hist_state` and their cache are untouched (byte-identical) |
| `test_home_sections.py`, `test_home_titles.py` | Rewritten for the new layout |
| `test_home_overview.py` | NEW. Logic and market_data tests |

Restart Streamlit after extracting. Clear the cache once (the page's Refresh button, or `C` in the browser) because
`fetch_market_data()` now returns extra keys and is cached for 5 minutes.

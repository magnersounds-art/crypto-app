# Notes: what things are, and traps

## Files
- 0_home.py (2000+ lines): loads data (load_*, lines ~399-523), builds HTML, draws Home.
- home_overview.py: Market Overview logic. logic/home_history.py and logic/alt_volume.py: saved history.
- Numbered files (0_ to 8_) are Streamlit screens. Leave them where they are.
- sr_*.py and support_resistance.py: support/resistance group, with tests.
- cg_gate.py, binance_gate.py, market_data.py, market_store.py, market_collect.py: data and API access.

## Traps
- Digit-first file names cannot be imported, so pydeps fails on 0_home.py.
- Colours: palette C at 0_home.py:93, SECTOR_COLOURS next to it. #39FF14 is typed directly in 16 files. Every screen has its own <style>.
- data/home_history.json and data/alt_volume_history.json are rewritten by the app, so git always shows them modified.
- Caches: most load_* use 5 minutes (ttl=300). RSI 1 hour, calendar sources 3-6 hours.
- Tests: conftest exits early (background threads), so no "passed" summary prints. Network is blocked in tests.
- Public repo: .env is ignored and was never committed. Never type keys into code.

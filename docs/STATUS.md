# Status (last updated 16 Dec 2026)

## Where we are
- Nothing has been restructured yet. Home data flow and an overview diagram exist.
- Branch sr-improvements is pushed to GitHub (public repo). main is 13 commits behind.
- Safety: checkpoint commit a9089cb. Tests: 678 collected. No failures seen.
- requirements.lock.txt holds exact versions. Placeholder package removed.

## Decision
- Not rewiring the whole app (about 25 hours). Test demand first. Tidy only what is touched.
- Before charging anyone: check data licences (CoinGecko etc.), fix data quality, add logging.

## Still open
1. Brett gainers/losers: tests/test_movers_validation.py exists, but root cause not confirmed.
2. Check 3_Coin_Scanner.py vs 4_Coin_Scanner.py (possible duplicate).
3. Read docs/PROJECT_MAP.md and docs/home_diagram.md.
4. Optional: theme.py for colours (1-3 hours), then DeFi component, then sr_* into one folder.
5. Five unpinned lines in requirements.txt (pytrends, beautifulsoup4, aiohttp, trendspy, pytest).
6. Find why one test touches the network (SocketBlockedError warning).
7. Merge sr-improvements into main when ready (public change).

## Update 17 Dec 2026
- Celestial Intel moved to its own app: ~/Documents/Celestial Intel/ (own git repo, one commit, runs on port 8502). Removed from the Crypto App menu and deleted from the project; it stays in git history.
- Kept in the Crypto App: Shill Tracker, YouTube Intel, Exchange Intel (to refine).
- Cline sign-off word in .clinerules/02-project.md changed to "LOve".
- Not pushed: 6+ local commits on sr-improvements (repo is public, review before pushing).

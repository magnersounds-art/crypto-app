"""
test_home_signals.py — logic/home_signals.py (no network).
"""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "logic"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import home_signals as hs  # noqa: E402

NOW = datetime(2026, 10, 28, 12, 0, tzinfo=timezone.utc)


def coin(cid, name, sym, chg=None):
    return {"id": cid, "name": name, "symbol": sym, "price_change_percentage_24h": chg}


def art(title, hours_ago, source="A"):
    return {"title": title, "pub_dt": NOW - timedelta(hours=hours_ago), "source": source, "link": f"https://x/{title[:6]}"}


# ── movers ────────────────────────────────────────────────────────────────────
def test_top5_gainers_and_losers_sorted_and_limited():
    coins = [coin(f"g{i}", f"Gain{i}", f"g{i}", i + 1.0) for i in range(8)] + \
            [coin(f"l{i}", f"Lose{i}", f"l{i}", -(i + 1.0)) for i in range(8)]
    g, l = hs.top_movers(coins, n=5)
    assert [r["change"] for r in g] == [8.0, 7.0, 6.0, 5.0, 4.0]
    assert [r["change"] for r in l] == [-8.0, -7.0, -6.0, -5.0, -4.0]
    assert g[0]["name"] == "Gain7" and g[0]["symbol"] == "G7" and g[0]["change"] == 8.0 and "mcap" in g[0]


def test_movers_ignore_missing_and_zero_and_never_overlap():
    g, l = hs.top_movers([coin("a", "A", "a", None), coin("b", "B", "b", 0.0), coin("c", "C", "c", 2.0)])
    assert [r["symbol"] for r in g] == ["C"] and l == []
    assert hs.top_movers(None) == ([], []) and hs.top_movers([]) == ([], [])


def test_movers_fewer_than_five():
    g, l = hs.top_movers([coin("a", "A", "a", 1), coin("b", "B", "b", -1)])
    assert len(g) == 1 and len(l) == 1


# ── news attention ────────────────────────────────────────────────────────────
SOL = coin("solana", "Solana", "sol")
DOGE = coin("dogecoin", "Dogecoin", "doge")


def test_rising_coverage_detected_with_supporting_numbers():
    arts = [art("Solana ETF approval nears", 1, "CoinDesk"), art("Solana network hits record", 3, "Decrypt"),
            art("Solana jumps", 5, "TheBlock"), art("Solana outage report", 12, "CoinDesk")]
    r = hs.news_attention([SOL, DOGE], arts, now=NOW)
    assert len(r) == 1 and r[0]["id"] == "solana"
    assert (r[0]["recent"], r[0]["baseline"], r[0]["sources"]) == (3, 1, 3)
    assert r[0]["ratio"] == round((3 / 6) / (1 / 18), 1)


def test_needs_two_outlets_and_two_headlines():
    one_outlet = [art("Solana news a", 1, "X"), art("Solana news b", 2, "X")]
    assert hs.news_attention([SOL], one_outlet, now=NOW) == []
    one_headline = [art("Solana news a", 1, "X")]
    assert hs.news_attention([SOL], one_headline, now=NOW) == []


def test_steady_coverage_is_not_flagged():
    arts = [art(f"Solana story {i}", h, f"S{i}") for i, h in enumerate([1, 4, 7, 9, 11, 13, 15, 17, 19, 21, 22, 23])]
    assert hs.news_attention([SOL], arts, now=NOW) == []               # ~2 recent vs ~10 earlier: not rising


def test_old_and_undated_articles_ignored():
    arts = [art("Solana old", 30, "A"), art("Solana older", 40, "B"), {"title": "Solana x", "pub_dt": None, "source": "C"}]
    assert hs.news_attention([SOL], arts, now=NOW) == []


def test_ticker_matches_only_uppercase_and_names_whole_word():
    arts = [art("SOL price rallies", 1, "A"), art("Solana outlook", 2, "B")]
    assert len(hs.news_attention([SOL], arts, now=NOW)) == 1
    lower = [art("sol is a type of fluid", 1, "A"), art("the sol day", 2, "B")]
    assert hs.news_attention([SOL], lower, now=NOW) == []
    assert hs.news_attention([DOGE], [art("Dogecoins everywhere", 1, "A"), art("Dogecoinx", 2, "B")], now=NOW) == []


def test_common_word_coin_names_do_not_false_match():
    dash = coin("dash", "Dash", "dash")
    ocean = coin("ocean-protocol", "Ocean Protocol", "ocean")
    sky = coin("sky", "Sky", "sky")
    arts = [art("Dash to the exit for traders", 1, "A"), art("Ocean freight rates jump", 2, "B"),
            art("Sky News reports on crypto", 1, "C"), art("A secret deal near the ocean", 2, "D")]
    assert hs.news_attention([dash, ocean, sky], arts, now=NOW) == []
    real = [art("Ocean Protocol launches data feed", 1, "A"), art("Ocean Protocol partners with X", 2, "B")]
    assert len(hs.news_attention([ocean], real, now=NOW)) == 1          # full multi-word name still matches


def test_generic_suffix_stripped_for_matching():
    akash = coin("akash-network", "Akash Network", "akt")
    arts = [art("Akash surges after GPU demand", 1, "A"), art("Akash Network upgrade", 2, "B")]
    assert len(hs.news_attention([akash], arts, now=NOW)) == 1


# ── Google Trends (read-only) ─────────────────────────────────────────────────
class FakeGuard:
    """Mimics TrendsGuard: lookup() is read-only; request() must never be called by Home."""
    def __init__(self, store):
        self.store, self.lookups, self.requests = store, [], 0

    def lookup(self, kw, gprop="", **k):
        self.lookups.append(kw)
        return self.store.get(kw.lower())

    def request(self, *a, **k):
        self.requests += 1
        raise AssertionError("Home must never trigger a live Trends request")


def entry(avg7, avg30, n7=7, state="ok", age=3600):
    return {"result": {"status": "ok", "sections": {"interest": {"state": state, "avg7": avg7, "avg_period": avg30,
                                                                  "n7": n7, "n_period": 30, "last_value": avg7}}},
            "age_s": age, "stale": False}


def test_trends_rising_detected_from_cache_only():
    g = FakeGuard({"solana": entry(60, 40), "dogecoin": entry(41, 40)})
    rows, checked = hs.trends_attention([SOL, DOGE], g)
    assert [r["id"] for r in rows] == ["solana"] and checked == 2
    assert rows[0]["change_pct"] == 50 and rows[0]["avg7"] == 60 and rows[0]["avg30"] == 40
    assert g.requests == 0


def test_trends_ignores_unusable_entries():
    g = FakeGuard({"solana": entry(60, 40, n7=2),                      # too few points
                   "dogecoin": entry(None, 40),                        # no 7-day average
                   "bitcoin": entry(60, 40, state="rate_limited"),     # not a real reading
                   "ethereum": entry(60, 40, age=9 * 86400)})          # too old
    coins = [SOL, DOGE, coin("bitcoin", "Bitcoin", "btc"), coin("ethereum", "Ethereum", "eth")]
    rows, checked = hs.trends_attention(coins, g)
    assert rows == [] and checked == 4


def test_trends_needs_meaningful_absolute_rise():
    g = FakeGuard({"solana": entry(4, 2)})                              # +100% but only 2 index points
    assert hs.trends_attention([SOL], g)[0] == []


def test_trends_missing_cache_and_missing_guard_are_graceful():
    assert hs.trends_attention([SOL], FakeGuard({})) == ([], 0)
    assert hs.trends_attention([SOL], None) == ([], 0)


def test_lookup_errors_do_not_break_the_page():
    class Bad(FakeGuard):
        def lookup(self, *a, **k):
            raise RuntimeError("corrupt state")
    assert hs.trends_attention([SOL], Bad({})) == ([], 0)


def test_real_trends_guard_lookup_sends_nothing(tmp_path):
    """The REAL TrendsGuard: Home's read path must not call the fetch function at all."""
    import trends_core as tc
    calls = []
    guard = tc.TrendsGuard(fetch_fn=lambda *a, **k: calls.append(a) or {}, state_path=tmp_path / "state.json")
    rows, checked = hs.trends_attention([SOL, DOGE], guard)
    assert rows == [] and checked == 0 and calls == [] and guard.live_calls == 0


# ── merged Early Attention ────────────────────────────────────────────────────
def test_early_attention_merges_and_ranks_both_signals_first():
    arts = [art("Solana ETF filing", 1, "A"), art("Solana record", 2, "B"),
            art("Dogecoin surges", 1, "A"), art("Dogecoin whales", 2, "B")]
    g = FakeGuard({"solana": entry(80, 40)})
    out = hs.early_attention([SOL, DOGE], arts, g, now=NOW)
    assert [r["id"] for r in out["rows"]] == ["solana", "dogecoin"]
    assert out["rows"][0]["news"] and out["rows"][0]["trends"]
    assert out["rows"][1]["trends"] is None and out["trends_checked"] == 1


def test_early_attention_empty_inputs():
    assert hs.early_attention([], [], None, now=NOW) == {"rows": [], "trends_checked": 0}

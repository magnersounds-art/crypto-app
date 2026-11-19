"""
Tests for the sorting added to 2_Sectors.py.

Streamlit is replaced by a tiny recording stub so the REAL page script can be executed
top-to-bottom (runpy) against mocked CoinGecko responses - no network, no browser.
Run with:   python -m unittest discover -s tests -v
"""
import math
import os
import re
import runpy
import sys
import types
import unittest
from contextlib import contextmanager
from unittest import mock

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(ROOT, "2_Sectors.py")
ORIG = os.environ.get("ORIGINAL_PAGE")          # optional: pristine copy for the "only order changed" test


class _Ctx:
    def __init__(self, on_enter=None):
        self.on_enter = on_enter
    def __enter__(self):
        if self.on_enter:
            self.on_enter()
        return self
    def __exit__(self, *a):
        return False


class StopApp(Exception):
    pass


def make_streamlit_stub(rec):
    st = types.ModuleType("streamlit")
    st.set_page_config = lambda **k: None
    st.cache_data = lambda *a, **k: (lambda f: f)          # no caching: every run = fresh data
    st.spinner = lambda *a, **k: _Ctx()
    st.error = lambda msg: rec["errors"].append(msg)
    def _stop():
        raise StopApp()
    st.stop = _stop

    def markdown(body, unsafe_allow_html=False):
        rec["markdown"].append((rec["col"], body))
    st.markdown = markdown

    def columns(n):
        def mk(i):
            return _Ctx(lambda: rec.__setitem__("col", i))
        return [mk(i) for i in range(n)]
    st.columns = columns

    def expander(label, *a, **k):
        rec["events"].append(("expander", label))
        return _Ctx()
    st.expander = expander

    def dataframe(styled, **k):
        rec["events"].append(("dataframe", styled))
    st.dataframe = dataframe
    return st


def run_page(path, pct_by_id, default=1.0):
    """Execute the page. pct_by_id maps coingecko id -> value for price_change_percentage_24h."""
    rec = {"markdown": [], "events": [], "errors": [], "col": None, "get_calls": 0}
    calls = {"n": 0}

    class Resp:
        def __init__(self, data): self._d = data
        def raise_for_status(self): pass
        def json(self): return self._d

    def fake_get(self, url, params=None, timeout=None):
        calls["n"] += 1
        out = []
        for cid in params["ids"].split(","):
            out.append({
                "id": cid, "name": cid.title(), "symbol": cid[:4],
                "current_price": 1.2345, "market_cap": 1_000_000, "total_volume": 50_000,
                "price_change_percentage_24h": pct_by_id.get(cid, default),
            })
        return Resp(out)

    saved = sys.modules.get("streamlit")
    sys.modules["streamlit"] = make_streamlit_stub(rec)
    try:
        with mock.patch.object(requests.Session, "get", fake_get), mock.patch("time.sleep"):
            g = runpy.run_path(path)
    finally:
        if saved is not None:
            sys.modules["streamlit"] = saved
        else:
            sys.modules.pop("streamlit", None)
    rec["get_calls"] = calls["n"]
    rec["globals"] = g
    return rec


def card_order(rec):
    """[(sector name, displayed avg %)] in left-to-right column order of the Overview cards."""
    cards = []
    for col, html in rec["markdown"]:
        if col is not None and "letter-spacing:0.10em" in html:
            name = re.search(r"letter-spacing:0\.10em;\s*margin-bottom:8px;[^>]*>\s*(.+?)\s*</div>", html, re.S).group(1)
            pct = float(re.search(r"font-size:16px[^>]*>\s*([+-]?\d+\.\d+)%", html).group(1))
            cards.append((col, name, pct))
    cards.sort()
    return [(n, p) for _, n, p in cards]


def expander_tables(rec):
    """[(label, DataFrame)] in page order."""
    out, label = [], None
    for kind, val in rec["events"]:
        if kind == "expander":
            label = val
        else:
            out.append((label, val.data))
    return out


def sector_ids():
    return run_page(PAGE, {})["globals"]["SECTORS"]


class SortingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.SECTORS = sector_ids()

    def distinct_data(self, shift=0):
        """Every coin gets a unique % so expected order is unambiguous."""
        data, k = {}, 0
        for ids in self.SECTORS.values():
            for cid in ids:
                data[cid] = ((k * 37 + shift) % 101) - 50 + k / 1000.0
                k += 1
        return data

    # 1 ── sector boxes ────────────────────────────────────────────────
    def test_nine_sector_boxes_sorted_high_to_low(self):
        rec = run_page(PAGE, self.distinct_data())
        cards = card_order(rec)
        self.assertEqual(len(cards), 9)
        pcts = [p for _, p in cards]
        self.assertEqual(pcts, sorted(pcts, reverse=True))

    def test_sector_order_matches_independently_computed_averages(self):
        data = self.distinct_data()
        expected = sorted(
            self.SECTORS,
            key=lambda s: -(sum(data[c] for c in self.SECTORS[s]) / len(self.SECTORS[s])),
        )
        got = [n for n, _ in card_order(run_page(PAGE, data))]
        self.assertEqual(got, [s.upper() for s in expected])

    def test_coin_breakdown_expanders_follow_same_sector_order(self):
        rec = run_page(PAGE, self.distinct_data())
        self.assertEqual([l for l, _ in expander_tables(rec)], [n for n, _ in card_order(rec)])

    # 2 ── coins inside each sector ───────────────────────────────────
    def test_coins_sorted_biggest_gainer_to_biggest_loser(self):
        rec = run_page(PAGE, self.distinct_data())
        tables = expander_tables(rec)
        self.assertEqual(len(tables), 9)
        for label, df in tables:
            vals = list(df["24h %"])
            self.assertEqual(vals, sorted(vals, reverse=True), label)

    def test_no_coins_lost_or_duplicated(self):
        rec = run_page(PAGE, self.distinct_data())
        for label, df in expander_tables(rec):
            sector = next(s for s in self.SECTORS if s.upper() == label)
            self.assertEqual(len(df), len(self.SECTORS[sector]))
            self.assertEqual(df["Coin"].nunique(), len(df))

    # 3 ── updates automatically with the data ────────────────────────
    def test_order_changes_when_market_data_changes(self):
        a = card_order(run_page(PAGE, self.distinct_data(shift=0)))
        b = card_order(run_page(PAGE, self.distinct_data(shift=23)))
        self.assertNotEqual([n for n, _ in a], [n for n, _ in b])
        for cards in (a, b):
            pcts = [p for _, p in cards]
            self.assertEqual(pcts, sorted(pcts, reverse=True))

    def test_flipping_one_sector_to_top_moves_it_to_first_box(self):
        data = {cid: 0.5 for ids in self.SECTORS.values() for cid in ids}
        for cid in self.SECTORS["Privacy"]:
            data[cid] = 40.0
        self.assertEqual(card_order(run_page(PAGE, data))[0][0], "PRIVACY")
        for cid in self.SECTORS["Privacy"]:
            data[cid] = -40.0
        self.assertEqual(card_order(run_page(PAGE, data))[-1][0], "PRIVACY")

    # 4 ── missing / bad values ───────────────────────────────────────
    def test_missing_values_sort_last_and_do_not_crash(self):
        data = self.distinct_data()
        ai = self.SECTORS["AI"]
        data[ai[0]] = None                 # missing
        data[ai[1]] = float("nan")         # NaN
        data[ai[2]] = "abc"                # garbage
        data[ai[3]] = float("inf")         # not finite
        rec = run_page(PAGE, data)
        self.assertEqual(rec["errors"], [])
        df = dict(expander_tables(rec))["AI"]
        vals = list(df["24h %"])
        valid = [v for v in vals if v == v]            # drop NaN
        self.assertEqual(valid, sorted(valid, reverse=True))
        self.assertEqual(sum(1 for v in vals if v != v), 4)
        self.assertTrue(all(v != v for v in vals[len(valid):]), "missing values must be at the bottom")
        # Table still renders (styler + 'N/A' for missing)
        html = [s for k, s in rec["events"] if k == "dataframe"][0].to_html()
        self.assertIsInstance(html, str)

    def test_missing_cell_displays_na_not_nan(self):
        data = {cid: 2.0 for ids in self.SECTORS.values() for cid in ids}
        data[self.SECTORS["AI"][0]] = None
        rec = run_page(PAGE, data)
        ai_styled = next(v for (k, v), (_, lab) in zip(
            [e for e in rec["events"] if e[0] == "dataframe"],
            [(0, l) for l, _ in expander_tables(rec)]) if lab == "AI")
        html = ai_styled.to_html()
        self.assertIn("N/A", html)
        self.assertNotIn("nan%", html.lower())

    def test_sector_with_no_valid_data_goes_last(self):
        data = self.distinct_data()
        for cid in self.SECTORS["Memes"]:
            data[cid] = None
        rec = run_page(PAGE, data)
        self.assertEqual(rec["errors"], [])
        self.assertEqual(card_order(rec)[-1][0], "MEMES")

    def test_missing_value_not_counted_as_zero_in_average(self):
        data = {cid: 10.0 for ids in self.SECTORS.values() for cid in ids}
        data[self.SECTORS["AI"][0]] = None
        g = run_page(PAGE, data)["globals"]
        res = g["summarize"]([{"id": "a", "name": "A", "symbol": "a", "price_change_percentage_24h": 10.0},
                              {"id": "b", "name": "B", "symbol": "b", "price_change_percentage_24h": None}])
        self.assertAlmostEqual(res["avg"], 10.0)

    def test_all_missing_everywhere_does_not_crash(self):
        rec = run_page(PAGE, {}, default=None)
        self.assertEqual(rec["errors"], [])
        self.assertEqual(len(card_order(rec)), 9)

    # 5 ── helpers ────────────────────────────────────────────────────
    def test_safe_pct(self):
        sp = run_page(PAGE, {})["globals"]["safe_pct"]
        self.assertEqual(sp(3), 3.0)
        self.assertEqual(sp("-2.5"), -2.5)
        self.assertEqual(sp(0), 0.0)                       # a real 0% stays 0, not "missing"
        for bad in (None, "", "abc", float("nan"), float("inf"), float("-inf"), [], {}):
            self.assertIsNone(sp(bad), repr(bad))

    def test_pct_sort_key_orders_and_is_stable_for_ties(self):
        g = run_page(PAGE, {})["globals"]
        key = g["pct_sort_key"]
        items = [("a", 1.0), ("b", None), ("c", 5.0), ("d", 1.0), ("e", -3.0), ("f", 0.0)]
        out = [n for n, _ in sorted(items, key=lambda t: key(t[1]))]
        self.assertEqual(out, ["c", "a", "d", "f", "e", "b"])

    # 6 ── scope: nothing else changed ────────────────────────────────
    def test_no_extra_api_calls_and_same_batching(self):
        rec = run_page(PAGE, self.distinct_data())
        n_ids = len({c for ids in self.SECTORS.values() for c in ids})
        self.assertEqual(rec["get_calls"], math.ceil(n_ids / 30))

    @unittest.skipUnless(ORIG and os.path.exists(ORIG), "set ORIGINAL_PAGE=<pristine copy> to run")
    def test_only_order_changed_vs_original_page(self):
        data = self.distinct_data()
        new, old = run_page(PAGE, data), run_page(ORIG, data)
        # identical API usage
        self.assertEqual(new["get_calls"], old["get_calls"])
        # every HTML/CSS block (cards, per-sector CSS, header minus clock, dividers) is identical as a set
        norm = lambda md: sorted(re.sub(r"\d\d:\d\d:\d\d", "HH:MM:SS", b) for _, b in md)
        self.assertEqual(norm(new["markdown"]), norm(old["markdown"]))
        # every sector table has exactly the same rows, just reordered
        n_t, o_t = dict(expander_tables(new)), dict(expander_tables(old))
        self.assertEqual(set(n_t), set(o_t))
        for k in n_t:
            a = n_t[k].sort_values("Coin").reset_index(drop=True)
            b = o_t[k].sort_values("Coin").reset_index(drop=True)
            self.assertTrue(a.equals(b), k)
        # styled-table CSS (colours, fonts) is unchanged
        n_s = [v for e, v in new["events"] if e == "dataframe"]
        o_s = [v for e, v in old["events"] if e == "dataframe"]
        self.assertEqual(sorted(s.table_styles.__repr__() for s in n_s),
                         sorted(s.table_styles.__repr__() for s in o_s))


if __name__ == "__main__":
    unittest.main(verbosity=2)

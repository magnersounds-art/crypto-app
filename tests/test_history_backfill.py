"""Market-cap history backfill: ETH + six stablecoins, rate limits, resume, no repeat downloads, shared gate,
error reporting, footnote wording. Uses a fake CoinGecko and a temp store; nothing real is touched."""
import sys, json, time, threading, logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "logic"):
    sys.path.insert(0, str(p))

import cg_gate, home_history as hh, alt_volume as av, home_overview


def _day(n): return (datetime.now(timezone.utc) - timedelta(days=n)).strftime("%Y-%m-%d")
def _ts(n): return int((datetime.now(timezone.utc) - timedelta(days=n)).replace(hour=0, minute=0, second=0).timestamp() * 1000)


class Resp:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code, self._p, self.headers = status, payload, headers or {}
    def json(self): return self._p


def mcap_payload(base):                       # 0..45 days back, like CoinGecko (today's point included)
    return {"market_caps": [[_ts(n), base * (1 - 0.002 * n)] for n in range(45, -1, -1)]}

def vol_payload(base):
    return {"total_volumes": [[_ts(n), base] for n in range(32, -1, -1)]}

def global_payload(base):
    return {"market_cap_chart": {"market_cap": [[_ts(n), base * (1 - 0.002 * n)] for n in range(45, -1, -1)]}}


class FakeCG:
    """Routes by path; `plan[path_fragment]` is a list of responses consumed in order (last one repeats)."""
    def __init__(self, plan):
        self.plan, self.calls = plan, []
        self.inflight = self.max_inflight = 0
        self.lock = threading.Lock()
    def __call__(self, url, params=None, headers=None, timeout=None):
        path = url.replace(cg_gate.CG, "")
        with self.lock:
            self.calls.append(path)
            self.inflight += 1
            self.max_inflight = max(self.max_inflight, self.inflight)
        time.sleep(0.002)
        try:
            for frag, seq in self.plan.items():
                if frag in path:
                    r = seq.pop(0) if len(seq) > 1 else seq[0]
                    return r() if callable(r) else r
            return Resp(404)
        finally:
            with self.lock:
                self.inflight -= 1
    def count(self, frag): return sum(frag in c for c in self.calls)


STABLE_PATHS = ["tether", "usd-coin", "dai", "first-digital-usd", "ethena-usde", "usds"]

def healthy_plan(**over):
    plan = {"/coins/bitcoin/": [Resp(200, mcap_payload(1.5e12))],
            "/coins/ethereum/": [Resp(200, mcap_payload(2.6e11))],
            "/global/market_cap_chart": [Resp(200, global_payload(2.6e12))]}
    for c in STABLE_PATHS:
        plan[f"/coins/{c}/"] = [Resp(200, mcap_payload(4e10))]
    plan.update(over)
    return plan


@pytest.fixture
def env(tmp_path):
    cg_gate.reset_for_tests()
    with mock.patch.object(hh, "STORE", tmp_path / "h.json"), mock.patch.object(av, "STORE", tmp_path / "a.json"), \
         mock.patch.object(cg_gate, "_sleep", lambda s: None):
        yield tmp_path
    cg_gate.reset_for_tests()


def run(plan):
    fake = FakeCG(plan)
    with mock.patch.object(cg_gate.requests, "get", fake):
        res = hh.backfill()
    return res, fake


def release(*keys):
    """Pretend the retry delay / rate-limit cool-down has passed."""
    d = hh._load()
    for k in keys or hh.KEYS:
        hh._meta(d, k)["next_try"] = 0
    hh._save(d)
    cg_gate.reset_for_tests()


def seed_btc():
    d = hh._load()
    for n in range(1, 40):
        d["days"].setdefault(_day(n), {})["btc_mcap"] = 1.5e12 + n   # distinctive "existing" values
        d["days"][_day(n)]["_src"] = {"btc_mcap": "cg"}
    hh._save(d)


# ---------- 1-3. downloads work and are stored ----------
def test_btc_history_is_intact_and_not_downloaded_again(env):
    seed_btc()
    before = {k: v["btc_mcap"] for k, v in hh._load()["days"].items()}
    res, fake = run(healthy_plan())
    assert fake.count("/coins/bitcoin/") == 0                       # already covered -> no request
    assert {k: v["btc_mcap"] for k, v in hh._load()["days"].items() if "btc_mcap" in v} == before
    assert "btc_mcap" not in res["downloaded"]

def test_eth_history_downloads_and_is_stored(env):
    res, fake = run(healthy_plan())
    assert "eth_mcap" in res["downloaded"]
    g7, g30 = hh.get_day(7), hh.get_day(30)
    assert g7["eth_mcap"] > 0 and g30["eth_mcap"] > 0 and g7["eth_mcap"] != g30["eth_mcap"]

def test_all_six_stablecoins_download_store_separately_and_sum(env):
    res, fake = run(healthy_plan())
    for c in STABLE_PATHS:
        assert fake.count(f"/coins/{c}/") == 1
    d = hh._load()
    assert set(d["parts"]["stable"]) == set(hh.STABLE_CG)             # six separate series kept
    expect = sum(4e10 * (1 - 0.002 * 7) for _ in range(6))
    assert abs(hh.get_day(7)["stable_mcap"] - expect) < 1.0           # sum of the SAME six coins
    assert hh.get_day(30)["stable_mcap"] > 0

def test_total_market_cap_downloads_when_endpoint_allows(env):
    res, _ = run(healthy_plan())
    assert "total_mcap" in res["downloaded"]
    g = hh.get_day(7)
    assert g["total_mcap"] > 0 and 0 < g["btc_dom"] < 100 and g["total3_mcap"] > 0


# ---------- 4. resume without restarting ----------
def test_rate_limit_defers_and_resume_skips_finished_metrics(env):
    plan = healthy_plan(**{"/coins/ethereum/": [Resp(429, headers={"Retry-After": "600"})]})
    res, fake = run(plan)
    assert "eth_mcap" in res["deferred"] and res["failed"] == {}      # a rate limit is not a failure
    assert fake.count("/coins/bitcoin/") == 1                         # BTC finished before ETH hit the limit
    assert fake.count("/coins/ethereum/") == 1                        # one attempt, no hammering
    assert fake.count("/coins/tether/") == 0                          # long cool-down: nothing else is requested
    assert hh._load()["meta"]["backfill"]["btc_mcap"]["status"] == "ok"
    assert hh.get_day(7)["btc_mcap"] > 0                              # BTC kept

    release()                                                         # cool-down over
    res2, fake2 = run(healthy_plan())
    assert fake2.count("/coins/bitcoin/") == 0                        # NOT restarted from BTC
    assert "eth_mcap" in res2["downloaded"]
    assert fake2.count("/coins/ethereum/") == 1
    assert set(res2["downloaded"]) >= {"eth_mcap", "total_mcap"} | set(hh.STABLE_KEYS)

def test_short_rate_limit_is_waited_out_and_retried_in_the_same_run(env):
    plan = healthy_plan(**{"/coins/ethereum/": [Resp(429, headers={"Retry-After": "30"}), Resp(200, mcap_payload(2.6e11))]})
    res, fake = run(plan)
    assert "eth_mcap" in res["downloaded"] and res["deferred"] == []
    assert fake.count("/coins/ethereum/") == 2

def test_one_failed_stablecoin_does_not_abandon_the_rest_and_resumes_alone(env):
    plan = healthy_plan(**{"/coins/dai/": [Resp(500)]})
    res, fake = run(plan)
    assert "stable:dai" in res["failed"]
    assert fake.count("/coins/dai/") == hh.MAX_ATTEMPTS               # bounded retries
    assert set(res["downloaded"]) >= {"eth_mcap", "stable:tether", "stable:usd-coin", "stable:first-digital-usd",
                                      "stable:ethena-usde", "stable:usds", "total_mcap"}     # others carried on
    assert hh.get_day(7).get("stable_mcap") is None                   # no partial sum shown
    release("stable:dai")
    res2, fake2 = run(healthy_plan())
    assert res2["downloaded"] == ["stable:dai"]                       # ONLY the failed coin is fetched again
    assert sum(len(fake2.calls) and 1 for _ in [0]) == 1 and len(fake2.calls) == 1
    assert hh.get_day(7)["stable_mcap"] > 0                           # now complete


# ---------- 5-6. no repeated downloads / sensible delays ----------
def test_second_run_downloads_nothing(env):
    run(healthy_plan())
    res, fake = run(healthy_plan())
    assert fake.calls == [] and res["skipped"] == "nothing due"

def test_failed_metric_waits_for_its_retry_time_and_delays_grow(env):
    plan = healthy_plan(**{"/coins/ethereum/": [Resp(500)]})
    run(plan)
    m = hh._load()["meta"]["backfill"]["eth_mcap"]
    assert m["status"] == "failed" and m["fails"] == 1 and m["next_try"] - time.time() > 200     # ~5 min
    res, fake = run(plan)                                              # immediately again: not due yet
    assert fake.count("/coins/ethereum/") == 0
    release("eth_mcap"); run(plan)
    assert hh._load()["meta"]["backfill"]["eth_mcap"]["fails"] == 2
    assert hh._load()["meta"]["backfill"]["eth_mcap"]["next_try"] - time.time() > 800            # ~15 min

def test_api_refusal_is_remembered_for_a_day(env):
    plan = healthy_plan(**{"/global/market_cap_chart": [Resp(403)]})
    res, fake = run(plan)
    assert res["unavailable"] == ["total_mcap"]
    m = hh._load()["meta"]["backfill"]["total_mcap"]
    assert m["status"] == "unavailable" and m["http"] == 403 and m["next_try"] - time.time() > 80000
    res2, fake2 = run(plan)
    assert fake2.count("/global/market_cap_chart") == 0               # not asked again today


# ---------- 5. shared gate: serialised, priority, shared cool-down ----------
def test_requests_are_serialised_and_share_the_rate_limit(env):
    fake = FakeCG({"/coins/": [Resp(200, vol_payload(5.0))]})
    with mock.patch.object(cg_gate.requests, "get", fake):
        ts = [threading.Thread(target=lambda i=i: cg_gate.request(f"/coins/c{i}/market_chart")) for i in range(6)]
        [t.start() for t in ts]; [t.join() for t in ts]
    assert fake.max_inflight == 1                                      # never two at once

    fake = FakeCG({"/coins/a/": [Resp(429, headers={"Retry-After": "600"})], "/coins/b/": [Resp(200, vol_payload(1.0))]})
    with mock.patch.object(cg_gate.requests, "get", fake):
        with pytest.raises(cg_gate.RateLimited):
            cg_gate.request("/coins/a/market_chart")
        with pytest.raises(cg_gate.RateLimited):                       # a DIFFERENT caller is held back too
            cg_gate.request("/coins/b/market_chart", low_priority=True)
    assert fake.count("/coins/b/") == 0                                # ...without sending a request

def test_alt_volume_yields_while_market_cap_history_runs(env):
    order = []
    fake = FakeCG({"/coins/": [Resp(200, vol_payload(1.0))]})
    real_get = fake.__call__
    def spy(url, **kw):
        order.append(("alt" if "alt-coin" in url else "hist", cg_gate.priority_active()))
        return real_get(url, **kw)
    ticks = {"n": 0}
    def sleeper(s):                                                    # the priority job finishes after a few polls
        ticks["n"] += 1
        if ticks["n"] == 3:
            cg_gate.set_priority(False)
    cg_gate.set_priority(True)
    with mock.patch.object(cg_gate.requests, "get", spy), mock.patch.object(cg_gate, "_sleep", sleeper):
        cg_gate.request("/coins/alt-coin/market_chart", low_priority=True)
    assert order == [("alt", False)]                                   # sent only after priority was released

def test_alt_volume_defers_instead_of_waiting_forever(env):
    cg_gate.set_priority(True)
    with mock.patch.object(cg_gate, "PRIORITY_POLLS_MAX", 3):
        with pytest.raises(cg_gate.Deferred):
            cg_gate.request("/coins/x/market_chart", low_priority=True)

def test_alt_backfill_pauses_on_rate_limit_and_stores_the_retry_time(env):
    coins = [{"id": f"c{i}", "total_volume": 1.0, "market_cap": 1.0} for i in range(4)]
    seen = []
    def fake(cid):
        seen.append(cid)
        raise cg_gate.RateLimited(time.time() + 900, 900)
    with mock.patch.object(av, "_fetch_coin", fake):
        av.backfill(coins)
        assert seen == ["c0"]
        assert av.backfill(coins).get("skipped") == "backing off"
    assert av._load()["meta"]["backoff_until"] > time.time() + 800


# ---------- 7-8. error reporting + footnote ----------
def test_failures_are_logged_and_visible(env, caplog):
    plan = healthy_plan(**{"/coins/ethereum/": [Resp(500)], "/global/market_cap_chart": [Resp(403)]})
    with caplog.at_level(logging.WARNING):
        run(plan)
    text = caplog.text
    assert "eth_mcap" in text and "HTTP 500" in text and "total_mcap" in text and "HTTP 403" in text
    st = hh.history_status()["fields"]
    assert st["eth_mcap"]["state"] == "failed" and "HTTP 500" in st["eth_mcap"]["reason"] and st["eth_mcap"]["retry_at"]
    assert st["total_mcap"]["state"] == "snapshots"                    # API refused -> needs snapshots
    assert st["btc_mcap"]["state"] == "ok"

def test_footnote_separates_failed_downloading_and_snapshot_cases(env):
    status = {"fields": {
        "eth_mcap": {"state": "failed", "reason": "HTTP 500", "retry_at": "14:05 UTC"},
        "stable_mcap": {"state": "downloading", "reason": "rate-limited (HTTP 429)", "retry_at": "14:20 UTC"},
        "total_mcap": {"state": "snapshots"},
        "total3_mcap": {"state": "snapshots"},
    }, "first_snapshot": "2026-11-09"}
    note = home_overview._history_note({"eth_mcap", "stable_mcap", "total_mcap", "total3_mcap"}, status)
    assert "ETH market cap: API download failed (HTTP 500) — will retry at 14:05 UTC" in note
    assert "Stablecoin market cap: history is still downloading from CoinGecko" in note
    assert "no history is available from the free API" in note and "7d values from 16 Nov, 30d from 09 Dec" in note
    assert "builds up daily" not in note
    assert home_overview._history_note(set(), status) == ""

def test_status_is_ok_once_everything_is_downloaded(env):
    run(healthy_plan())
    st = hh.history_status()["fields"]
    assert all(st[k]["state"] == "ok" for k in ("btc_mcap", "eth_mcap", "stable_mcap", "total_mcap", "total3_mcap", "btc_dom", "stable_dom"))


# ---------- existing behaviour preserved ----------
def test_daily_snapshot_still_works_and_never_touches_past_days(env):
    seed_btc()
    hh.record_snapshot({"btc_mcap": 9.9e11, "total_mcap": 2.6e12})
    d = hh._load()
    assert d["days"][_today if False else hh._today()]["btc_mcap"] == 9.9e11
    assert d["days"][_day(7)]["btc_mcap"] == 1.5e12 + 7

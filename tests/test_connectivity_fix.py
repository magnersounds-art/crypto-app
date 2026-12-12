"""
Connectivity fix: Binance host order + Fear & Greed stale-data strategy.

All network access is mocked. These tests prove ROUTING and FAILURE HANDLING; they cannot prove that a
real remote host is reachable — use tools/probe_connectivity.py on the machine that runs the app for that.
"""
import json
import time
from datetime import datetime, timedelta, timezone

import pytest
import requests

import binance_gate as gate
import fng_cache
import market_data
import market_collect
import period_metrics as pm
import sentiment_sources as src
import sentiment_score
import sr_analysis as sr
import support_resistance as sres

PRIMARY = "https://api.binance.com"
FALLBACK = "https://data-api.binance.vision"


class Resp:
    def __init__(self, data=None, status=200, headers=None):
        self._d, self.status_code, self.headers, self.text = data, status, headers or {}, json.dumps(data)

    def json(self):
        return self._d

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("HTTP %s" % self.status_code)


class Net:
    """Scripted fake for requests.get: per-host behaviour, records every call."""

    def __init__(self, plan):
        self.plan, self.calls = plan, []     # plan: {host_prefix: callable(url, kw) -> Resp | raises}

    def __call__(self, url, **kw):
        self.calls.append((url, kw))
        for prefix, fn in self.plan.items():
            if url.startswith(prefix):
                return fn(url, kw)
        raise AssertionError("unexpected host: " + url)

    def hosts(self):
        return [c[0].split("/api/")[0] for c in self.calls]


def timeout(url, kw):
    raise requests.Timeout("timed out (simulated)")


def conn_err(url, kw):
    raise requests.ConnectionError("unreachable (simulated)")


# --------------------------------------------------------------------------------------
# binance_gate
# --------------------------------------------------------------------------------------
@pytest.fixture
def gate_env(monkeypatch):
    gate.reset_for_tests()
    monkeypatch.setattr(gate, "_sleep", lambda s: None)
    monkeypatch.setattr(gate, "MIN_GAP", 0)
    yield
    gate.reset_for_tests()


def test_gate_host_priority_is_primary_first():
    assert gate.HOSTS == [PRIMARY, FALLBACK]


def test_gate_uses_primary_only_when_it_works(gate_env, monkeypatch):
    net = Net({PRIMARY: lambda u, k: Resp({}), FALLBACK: timeout})
    monkeypatch.setattr(gate.requests, "get", net)
    assert gate.request("/api/v3/ping") == {}
    assert net.hosts() == [PRIMARY]               # the failing host is never even tried


def test_gate_preserves_params_headers_and_timeout(gate_env, monkeypatch):
    net = Net({PRIMARY: lambda u, k: Resp([1])})
    monkeypatch.setattr(gate.requests, "get", net)
    gate.request("/api/v3/klines", {"symbol": "BTCUSDT", "interval": "1d", "limit": 5})
    url, kw = net.calls[0]
    assert url == PRIMARY + "/api/v3/klines"
    assert kw["params"] == {"symbol": "BTCUSDT", "interval": "1d", "limit": 5}
    assert kw["timeout"] == gate.TIMEOUT and kw["headers"] == gate.HEADERS


@pytest.mark.parametrize("path,params", [
    ("/api/v3/ping", {}),
    ("/api/v3/klines", {"symbol": "BTCUSDT", "interval": "4h", "limit": 10}),
    ("/api/v3/ticker/price", {"symbol": "BTCUSDT"}),
    ("/api/v3/ticker/24hr", {"symbol": "BTCUSDT"}),
    ("/api/v3/depth", {"symbol": "BTCUSDT", "limit": 100}),
    ("/api/v3/aggTrades", {"symbol": "BTCUSDT", "limit": 10}),
])
def test_gate_every_endpoint_type_goes_to_primary_first(gate_env, monkeypatch, path, params):
    net = Net({PRIMARY: lambda u, k: Resp({"ok": True}), FALLBACK: timeout})
    monkeypatch.setattr(gate.requests, "get", net)
    assert gate.request(path, params) == {"ok": True}
    assert net.calls[0][0] == PRIMARY + path and len(net.calls) == 1


def test_gate_falls_back_to_vision_when_primary_unreachable(gate_env, monkeypatch):
    net = Net({PRIMARY: timeout, FALLBACK: lambda u, k: Resp({"via": "vision"})})
    monkeypatch.setattr(gate.requests, "get", net)
    assert gate.request("/api/v3/ping") == {"via": "vision"}
    assert net.hosts() == [PRIMARY, FALLBACK]


def test_gate_both_hosts_down_raises_network_failure(gate_env, monkeypatch):
    monkeypatch.setattr(gate.requests, "get", Net({PRIMARY: timeout, FALLBACK: conn_err}))
    with pytest.raises(gate.NetworkFailure):
        gate.request("/api/v3/ping")


def test_gate_remembers_working_host_so_dead_host_is_not_retried_first(gate_env, monkeypatch):
    # Simulate the stuck state the old code could reach: preferring the dead secondary host.
    gate._state["host_idx"] = 1
    net = Net({PRIMARY: lambda u, k: Resp({"n": 1}), FALLBACK: timeout})
    monkeypatch.setattr(gate.requests, "get", net)
    gate.request("/api/v3/ping")
    assert net.hosts() == [FALLBACK, PRIMARY]     # one wasted attempt ...
    net.calls.clear()
    gate.request("/api/v3/ping")
    assert net.hosts() == [PRIMARY]               # ... and never again


def test_gate_429_handling_unchanged(gate_env, monkeypatch):
    monkeypatch.setattr(gate.requests, "get", Net({PRIMARY: lambda u, k: Resp({}, 429, {"Retry-After": "7"})}))
    with pytest.raises(gate.RateLimited):
        gate.request("/api/v3/ping")
    assert gate.blocked_until() > 0


def test_market_collect_depth_and_aggtrades_use_primary_first(gate_env, monkeypatch):
    """The depth / aggTrades requests behind the S/R analysis go through the gate (not sr_analysis constants)."""
    depth = {"lastUpdateId": 1, "bids": [["60000", "1"]], "asks": [["60010", "1"]]}
    net = Net({PRIMARY: lambda u, k: Resp(depth if "depth" in u else []), FALLBACK: timeout})
    monkeypatch.setattr(gate.requests, "get", net)
    for call in (lambda: market_collect.fetch_and_store_depth(), lambda: market_collect.fetch_and_store_agg_trades()):
        try:
            call()
        except Exception:
            pass                                  # storage side effects are irrelevant here; only routing is under test
    assert net.calls, "no request made"
    assert all(h == PRIMARY for h in net.hosts())


# --------------------------------------------------------------------------------------
# logic/period_metrics.py  (previously had NO fallback and used the failing host)
# --------------------------------------------------------------------------------------
def _daily_rows(n=35):
    now_ms = time.time() * 1000
    return [[0, "0", "0", "0", str(100 + i), "1", now_ms - (n - i) * 86_400_000, str(1000 + i)] for i in range(n)]


@pytest.fixture
def pm_env(monkeypatch):
    monkeypatch.setattr(pm, "_binance_first", 0)
    yield


def test_period_metrics_hosts_and_compat_constant():
    assert pm.BINANCE_HOSTS == (PRIMARY, FALLBACK)
    assert pm.BINANCE_KLINES == PRIMARY + "/api/v3/klines"


def test_period_klines_primary_first_with_unchanged_params(pm_env, monkeypatch):
    net = Net({PRIMARY: lambda u, k: Resp(_daily_rows()), FALLBACK: timeout})
    monkeypatch.setattr(pm.requests, "get", net)
    out = pm._chg_from_binance_klines("BTCUSDT")
    assert out["chg_24h"] is not None and out["chg_7d"] is not None and out["chg_30d"] is not None
    url, kw = net.calls[0]
    assert url == PRIMARY + "/api/v3/klines" and len(net.calls) == 1
    assert kw["params"] == {"symbol": "BTCUSDT", "interval": "1d", "limit": 35}
    assert kw["timeout"] == pm.TIMEOUT


def test_period_klines_fall_back_when_primary_times_out(pm_env, monkeypatch):
    net = Net({PRIMARY: timeout, FALLBACK: lambda u, k: Resp(_daily_rows())})
    monkeypatch.setattr(pm.requests, "get", net)
    assert pm._chg_from_binance_klines("BTCUSDT")["chg_24h"] is not None
    assert net.hosts() == [PRIMARY, FALLBACK]


def test_period_klines_fall_back_on_http_error_status(pm_env, monkeypatch):
    net = Net({PRIMARY: lambda u, k: Resp(None, 451), FALLBACK: lambda u, k: Resp(_daily_rows())})
    monkeypatch.setattr(pm.requests, "get", net)
    assert pm._chg_from_binance_klines("BTCUSDT")["chg_7d"] is not None


def test_period_klines_both_hosts_down_returns_safe_empty(pm_env, monkeypatch):
    monkeypatch.setattr(pm.requests, "get", Net({PRIMARY: timeout, FALLBACK: conn_err}))
    assert pm._chg_from_binance_klines("BTCUSDT") == {"chg_24h": None, "chg_7d": None, "chg_30d": None}


def test_period_ticker_price_primary_then_fallback(pm_env, monkeypatch):
    net = Net({PRIMARY: lambda u, k: Resp({"symbol": "BTCUSDT", "price": "61234.5"}), FALLBACK: timeout})
    monkeypatch.setattr(pm.requests, "get", net)
    assert pm._price_binance("BTCUSDT") == 61234.5
    assert net.calls[0][0] == PRIMARY + "/api/v3/ticker/price" and net.calls[0][1]["params"] == {"symbol": "BTCUSDT"}

    monkeypatch.setattr(pm, "_binance_first", 0)
    net2 = Net({PRIMARY: timeout, FALLBACK: lambda u, k: Resp({"price": "5.5"})})
    monkeypatch.setattr(pm.requests, "get", net2)
    assert pm._price_binance("BTCUSDT") == 5.5
    assert net2.hosts() == [PRIMARY, FALLBACK]


def test_period_ticker_price_both_down_is_none(pm_env, monkeypatch):
    monkeypatch.setattr(pm.requests, "get", Net({PRIMARY: timeout, FALLBACK: timeout}))
    assert pm._price_binance("BTCUSDT") is None


def test_period_volume_uses_klines_and_24hr_ticker_on_primary(pm_env, monkeypatch):
    def primary(url, kw):
        return Resp(_daily_rows(32)) if "klines" in url else Resp({"quoteVolume": "2000"})
    net = Net({PRIMARY: primary, FALLBACK: timeout})
    monkeypatch.setattr(pm.requests, "get", net)
    out = pm._binance_vol_vs_30d("BTCUSDT")
    assert out["current"] == 2000.0 and out["avg_30d"] is not None and out["pct_vs_avg"] is not None
    paths = [u.replace(PRIMARY, "") for u, _ in net.calls]
    assert paths == ["/api/v3/klines", "/api/v3/ticker/24hr"]
    assert net.calls[0][1]["params"] == {"symbol": "BTCUSDT", "interval": "1d", "limit": 32}
    assert net.calls[1][1]["params"] == {"symbol": "BTCUSDT"}


def test_period_24hr_ticker_alone_can_fall_back(pm_env, monkeypatch):
    def primary(url, kw):
        if "klines" in url:
            return Resp(_daily_rows(32))
        raise requests.Timeout("24hr down on primary")
    net = Net({PRIMARY: primary, FALLBACK: lambda u, k: Resp({"quoteVolume": "3000"})})
    monkeypatch.setattr(pm.requests, "get", net)
    assert pm._binance_vol_vs_30d("BTCUSDT")["current"] == 3000.0


def test_period_volume_both_down_gives_empty_not_exception(pm_env, monkeypatch):
    monkeypatch.setattr(pm.requests, "get", Net({PRIMARY: timeout, FALLBACK: timeout}))
    out = pm._binance_vol_vs_30d("BTCUSDT")
    assert out["current"] is None and out["avg_30d"] is None and out["ratio"] is None


def test_period_remembers_working_host(pm_env, monkeypatch):
    net = Net({PRIMARY: timeout, FALLBACK: lambda u, k: Resp({"price": "1"})})
    monkeypatch.setattr(pm.requests, "get", net)
    pm._price_binance("BTCUSDT")
    net.calls.clear()
    pm._price_binance("BTCUSDT")
    assert net.hosts() == [FALLBACK]              # not re-trying the host that just timed out


# --------------------------------------------------------------------------------------
# sr_analysis.py / support_resistance.py
# --------------------------------------------------------------------------------------
def test_sr_constants_primary_first():
    assert sr.BINANCE_KLINES.startswith(PRIMARY) and sr.BINANCE_KLINES_FALLBACK.startswith(FALLBACK)
    assert sr.BINANCE_DEPTH.startswith(PRIMARY) and sr.BINANCE_AGG_TRADES.startswith(PRIMARY)
    assert sres.BINANCE_KLINES.startswith(PRIMARY) and sres.BINANCE_KLINES_FALLBACK.startswith(FALLBACK)


def test_futures_endpoints_untouched():
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    text = "".join((root / f).read_text(encoding="utf-8") for f in
                   ("binance_gate.py", "sr_analysis.py", "support_resistance.py", "logic/period_metrics.py"))
    assert "fapi.binance.com" not in text      # these four files never touched futures; none was introduced


def _kl(n=60):
    base = 1_700_000_000_000
    return [[base + i * 86_400_000, "100", "110", "90", "100", "5"] for i in range(n)]


def test_sr_analysis_klines_try_primary_then_fallback(monkeypatch):
    seen = []

    def fake_get(url, **kw):
        seen.append(url)
        return Resp(None, 451) if url == sr.BINANCE_KLINES else Resp(_kl())
    monkeypatch.setattr(sr.requests, "get", fake_get)
    sr._CACHE.clear()
    rows = sr._fetch_binance_klines("1d", 60)
    assert rows and len(rows) == 60
    assert seen == [sr.BINANCE_KLINES, sr.BINANCE_KLINES_FALLBACK]
    assert seen[0].startswith(PRIMARY) and seen[1].startswith(FALLBACK)


def test_sr_analysis_klines_primary_ok_never_touches_fallback(monkeypatch):
    seen = []
    monkeypatch.setattr(sr.requests, "get", lambda url, **kw: (seen.append(url), Resp(_kl()))[1])
    sr._CACHE.clear()
    assert sr._fetch_binance_klines("4h", 60)
    assert seen == [sr.BINANCE_KLINES]


def test_support_resistance_fetch_primary_then_fallback(monkeypatch):
    seen = []

    def fake_get(url, **kw):
        seen.append(url)
        return Resp(None, 451) if url == sres.BINANCE_KLINES else Resp(_kl())
    monkeypatch.setattr(sres.requests, "get", fake_get)
    assert sres._fetch_ohlc("1d", 60) is not None
    assert seen == [sres.BINANCE_KLINES, sres.BINANCE_KLINES_FALLBACK]


# --------------------------------------------------------------------------------------
# Fear & Greed: shared last-known-good cache
# --------------------------------------------------------------------------------------
T0 = datetime(2026, 11, 27, 8, 0, tzinfo=timezone.utc)


def _series(first=55, label="Greed", n=8):
    ts0 = int(T0.timestamp())
    out = [{"value": str(first), "value_classification": label, "timestamp": str(ts0)}]
    out += [{"value": str(40 + i), "value_classification": "Neutral", "timestamp": str(ts0 - 86400 * (i + 1))}
            for i in range(n - 1)]
    return out


@pytest.fixture
def fng_path(tmp_path, monkeypatch):
    p = tmp_path / "fear_greed.json"
    monkeypatch.setattr(fng_cache, "CACHE_PATH", p)
    return p


def test_cache_roundtrip_preserves_original_retrieval_time(fng_path):
    assert fng_cache.save_last_good(_series(), now=T0)
    last = fng_cache.load_last_good(now=T0 + timedelta(hours=5))
    assert last["value"] == 55 and last["label"] == "Greed"
    assert last["stale"] is True
    assert last["retrieved_at"] == T0.isoformat()          # the ORIGINAL retrieval time, not "now"
    assert last["age_hours"] == 5.0
    assert last["reading_date"] == "2026-11-27"
    assert last["previous"] == 40 and last["week_ago"] == 46


def test_failed_fetch_never_refreshes_the_retrieval_time(fng_path):
    fng_cache.save_last_good(_series(), now=T0)
    first = fng_cache.load_last_good(now=T0 + timedelta(hours=1))["retrieved_at"]
    later = fng_cache.load_last_good(now=T0 + timedelta(hours=30))["retrieved_at"]
    assert first == later == T0.isoformat()


def test_cache_too_old_is_discarded(fng_path):
    fng_cache.save_last_good(_series(), now=T0)
    assert fng_cache.load_last_good(now=T0 + timedelta(hours=fng_cache.MAX_STALE_HOURS - 1)) is not None
    assert fng_cache.load_last_good(now=T0 + timedelta(hours=fng_cache.MAX_STALE_HOURS + 1)) is None


def test_cache_future_dated_or_naive_or_corrupt_is_ignored(fng_path):
    fng_cache.save_last_good(_series(), now=T0)
    assert fng_cache.load_last_good(now=T0 - timedelta(hours=3)) is None            # clock went backwards
    fng_path.write_text("{not json")
    assert fng_cache.load_last_good(now=T0) is None
    fng_path.write_text(json.dumps({"retrieved_at": "2026-11-27T08:00:00", "data": _series()}))   # no timezone
    assert fng_cache.load_last_good(now=T0) is None
    assert fng_cache.load_last_good(path=fng_path.parent / "missing.json") is None


@pytest.mark.parametrize("bad", [[], None, "x", [{"value": "150", "value_classification": "x"}],
                                 [{"value": "abc", "value_classification": "x"}], [{"value": "5"}],
                                 [{"value": "-1", "value_classification": "x"}]])
def test_invalid_series_is_never_cached(fng_path, bad):
    assert fng_cache.save_last_good(bad, now=T0) is False
    assert not fng_path.exists()


def test_cache_write_failure_never_raises(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert fng_cache.save_last_good(_series(), path=blocker / "sub" / "f.json") is False


def test_cache_write_is_atomic_and_leaves_no_temp_files(fng_path):
    fng_cache.save_last_good(_series(), now=T0)
    assert [p.name for p in fng_path.parent.iterdir()] == ["fear_greed.json"]


# ---- market_data.get_fear_greed ---------------------------------------------------------
def test_market_data_live_success_is_not_stale_and_updates_cache(fng_path, monkeypatch):
    net = Net({"https://api.alternative.me": lambda u, k: Resp({"data": _series(61, "Greed")})})
    monkeypatch.setattr(market_data.requests, "get", net)
    out = market_data.get_fear_greed()
    assert out["value"] == 61 and out["label"] == "Greed" and out["stale"] is False
    assert fng_cache.load_last_good()["value"] == 61
    assert net.calls[0][0].startswith("https://api.alternative.me/fng/") and "limit=8" in net.calls[0][0]
    assert net.calls[0][1]["timeout"] == market_data.TIMEOUT


def test_market_data_timeout_with_cache_never_presents_stale_as_live(fng_path, monkeypatch):
    fng_cache.save_last_good(_series(55, "Greed"), now=datetime.now(timezone.utc) - timedelta(hours=6))
    monkeypatch.setattr(market_data.requests, "get", Net({"https://api.alternative.me": timeout}))
    out = market_data.get_fear_greed()
    assert out["value"] is None                         # consumers still see "unavailable"
    assert out["label"] == "Unavailable" and out["colour"] == "#888888"
    assert out["stale"] is True
    assert out["last_known"]["value"] == 55 and out["last_known"]["stale"] is True
    assert abs(out["last_known"]["age_hours"] - 6.0) < 0.2
    assert "STALE" in out["note"] and "not a live reading" in out["note"]


def test_market_data_timeout_without_cache_is_plain_unavailable(fng_path, monkeypatch):
    monkeypatch.setattr(market_data.requests, "get", Net({"https://api.alternative.me": timeout}))
    out = market_data.get_fear_greed()
    assert out["value"] is None and out["stale"] is False and out["last_known"] is None and "note" not in out


def test_market_data_expired_cache_is_not_offered(fng_path, monkeypatch):
    fng_cache.save_last_good(_series(), now=datetime.now(timezone.utc) - timedelta(hours=100))
    monkeypatch.setattr(market_data.requests, "get", Net({"https://api.alternative.me": timeout}))
    out = market_data.get_fear_greed()
    assert out["value"] is None and out["stale"] is False and out["last_known"] is None


def test_market_data_malformed_response_handled(fng_path, monkeypatch):
    monkeypatch.setattr(market_data.requests, "get", Net({"https://api.alternative.me": lambda u, k: Resp({"oops": 1})}))
    assert market_data.get_fear_greed()["value"] is None
    assert not fng_path.exists()                         # garbage is never cached


# ---- sentiment_sources.fetch_fear_greed -----------------------------------------------------
def test_sentiment_live_success(fng_path, monkeypatch):
    monkeypatch.setattr(src.requests, "get", Net({"https://api.alternative.me": lambda u, k: Resp({"data": _series(20, "Extreme Fear")})}))
    ind = src.fetch_fear_greed()
    assert ind["available"] is True and ind["value"] == 20 and ind["detail"]["stale"] is False
    assert fng_cache.load_last_good()["value"] == 20


def test_sentiment_timeout_with_cache_is_unavailable_unscored_and_labelled_stale(fng_path, monkeypatch):
    fng_cache.save_last_good(_series(72, "Greed"), now=datetime.now(timezone.utc) - timedelta(hours=3))
    monkeypatch.setattr(src.requests, "get", Net({"https://api.alternative.me": timeout}))
    ind = src.fetch_fear_greed()
    assert ind["available"] is False and ind["value"] is None and ind.get("score") is None
    assert "STALE" in ind["interpretation"] and "Not scored" in ind["interpretation"] and "72" in ind["interpretation"]
    assert ind["detail"]["stale"] is True and ind["detail"]["last_known"]["value"] == 72
    assert ind["detail"]["last_known"]["retrieved_at"] < datetime.now(timezone.utc).isoformat()


def test_sentiment_timeout_without_cache(fng_path, monkeypatch):
    monkeypatch.setattr(src.requests, "get", Net({"https://api.alternative.me": timeout}))
    ind = src.fetch_fear_greed()
    assert ind["available"] is False and ind["value"] is None and "STALE" not in ind["interpretation"]


def test_stale_fear_greed_is_excluded_from_composite_not_treated_as_neutral(fng_path, monkeypatch):
    fng_cache.save_last_good(_series(95, "Extreme Greed"), now=datetime.now(timezone.utc) - timedelta(hours=2))
    monkeypatch.setattr(src.requests, "get", Net({"https://api.alternative.me": timeout}))
    ind = src.fetch_fear_greed()
    agg = sentiment_score.aggregate([ind])
    assert agg["score"] is None and agg["classification"] == "INSUFFICIENT DATA"


def test_both_call_paths_share_one_cache(fng_path, monkeypatch):
    monkeypatch.setattr(market_data.requests, "get", Net({"https://api.alternative.me": lambda u, k: Resp({"data": _series(33, "Fear")})}))
    market_data.get_fear_greed()                          # path 1 succeeds live and records the reading
    monkeypatch.setattr(src.requests, "get", Net({"https://api.alternative.me": timeout}))
    ind = src.fetch_fear_greed()                          # path 2 fails and can report path 1's last-known reading
    assert ind["available"] is False and ind["detail"]["last_known"]["value"] == 33

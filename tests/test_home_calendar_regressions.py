"""Regression tests for the calendar audit corrections (separate file: no existing test is modified).

1. Past events of the current week must still be FETCHED (Treasury, CoinMarketCal, Ethereum core-dev calls).
2. Multi-day timed events stay visible, and are not "past", while they are still running.
3. The legacy build_week_calendar() output can be rendered through an adapter (legacy function is untouched).
"""
import copy
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "logic"))
import home_calendar as hc  # noqa: E402

UTC = timezone.utc
PALETTE = {"bg": "#000", "card": "#0a0a0a", "border": "#222", "white": "#FFF", "muted": "#555", "green": "#39FF14",
           "cyan": "#00FFFF", "gold": "#FFD700", "red": "#FF3131", "pink": "#F0A", "purple": "#A855F7",
           "orange": "#FF5F1F", "blue": "#007FFF"}


@pytest.fixture(autouse=True)
def _clean_backoff():
    hc._fail_until.clear()
    yield
    hc._fail_until.clear()


class _Resp:
    def __init__(self, js=None, text=""):
        self._js, self.text = js, text

    def raise_for_status(self):
        pass

    def json(self):
        return self._js


def _freeze(monkeypatch, when):
    """Freeze hc.datetime.now() (the fetchers read the clock themselves)."""
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return when.astimezone(tz) if tz else when.replace(tzinfo=None)
    monkeypatch.setattr(hc, "datetime", Frozen)


# Wed 18 Nov 2026 12:00 UTC (GMT) -> week Mon 16 Nov; Sun 22 Nov 23:30 UTC; and the BST->GMT / GMT->BST edges.
CLOCKS = [
    (datetime(2026, 11, 18, 12, 0, tzinfo=UTC), date(2026, 11, 16)),
    (datetime(2026, 11, 22, 23, 30, tzinfo=UTC), date(2026, 11, 16)),       # Sunday evening: still last day of the week
    (datetime(2026, 11, 16, 0, 5, tzinfo=UTC), date(2026, 11, 16)),         # Monday just after midnight
    (datetime(2026, 3, 29, 23, 30, tzinfo=UTC), date(2026, 3, 30)),         # 00:30 BST Monday 30 Mar -> NEW week (UTC date is still Sunday)
    (datetime(2026, 10, 25, 23, 30, tzinfo=UTC), date(2026, 10, 19)),       # Sunday after the clocks went back
]


# ───────────────────────── 1a. Treasury: the request must reach back to Monday ─────────────────────────
@pytest.mark.parametrize("now,monday", CLOCKS)
def test_treasury_request_starts_on_monday_of_the_current_uk_week(monkeypatch, now, monday):
    _freeze(monkeypatch, now)
    seen = {}

    def get(url, **kw):
        seen.update(kw.get("params", {}))
        return _Resp({"data": []})
    hc.fetch_treasury_events(http_get=get)
    assert f"auction_date:gte:{monday.isoformat()}" in seen["filter"], seen["filter"]


def test_treasury_auction_earlier_in_the_week_is_returned_and_shown_as_past(monkeypatch):
    """End to end through the API-shaped payload: Monday's auction must survive on a Wednesday."""
    now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
    _freeze(monkeypatch, now)
    rows = [{"security_type": "Note", "security_term": "3-Year", "auction_date": "2026-11-16", "offering_amt": "58000000000"},
            {"security_type": "Note", "security_term": "10-Year", "auction_date": "2026-11-19", "offering_amt": "42000000000"}]

    def get(url, **kw):                         # behave like the API: honour the lower bound it was sent
        lo = next(p.split(":")[-1] for p in kw["params"]["filter"].split(",") if ":gte:" in p)
        return _Resp({"data": [r for r in rows if r["auction_date"] >= lo]})
    cal = hc.build_expanded_week_calendar(now, bls_fetch=lambda y: [], bea_fetch=lambda: [],
                                          extra_fetchers={"UST": lambda: hc.fetch_treasury_events(http_get=get)})
    assert [(e["title"], e["past"]) for e in cal["events"]] == [
        ("US Treasury 3-Year Note auction", True), ("US Treasury 10-Year Note auction", False)]


# ───────────────────────── 1b. CoinMarketCal: same defect ─────────────────────────
@pytest.mark.parametrize("now,monday", CLOCKS)
def test_coinmarketcal_request_starts_on_monday_of_the_current_uk_week(monkeypatch, now, monday):
    monkeypatch.setenv("COINMARKETCAL_API_KEY", "test-key")
    _freeze(monkeypatch, now)
    seen = {}

    def get(url, **kw):
        seen.update(kw.get("params", {}))
        return _Resp({"body": []})
    hc.fetch_coinmarketcal_events(http_get=get)
    assert seen["dateRangeStart"] == monday.isoformat()
    assert seen["dateRangeEnd"] >= (now.date().isoformat())             # still looks ahead


# ───────────────────────── 1c. Ethereum core-dev calls: closed issues are calls that already happened ─────────────────────────
def test_eth_core_dev_request_includes_closed_issues():
    """Evidence (ethereum/pm, 18 Nov 2026): 'All Core Devs - Testing (ACDT) #103, November 16, 2026' is CLOSED."""
    urls = []

    def get(url, **kw):
        urls.append(url)
        return _Resp([])
    hc.fetch_eth_pm_events(http_get=get)
    q = parse_qs(urlparse(urls[0]).query)
    assert q["state"] == ["all"], q


def test_closed_core_dev_call_earlier_in_the_week_is_kept_as_past():
    now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
    issues = [{"title": "All Core Devs - Testing (ACDT) #103, November 16, 2026", "state": "closed",
               "html_url": "https://github.com/ethereum/pm/issues/1", "body": ""},
              {"title": "All Core Devs - Execution (ACDE) #249, November 19, 2026", "state": "open",
               "html_url": "https://github.com/ethereum/pm/issues/2", "body": ""}]
    cal = hc.build_expanded_week_calendar(now, bls_fetch=lambda y: [], bea_fetch=lambda: [],
                                          extra_fetchers={"ETH_PM": lambda: hc.parse_eth_pm_issues(issues)})
    # guard: a closed (already held) call is kept and flagged past; the upcoming one is not
    assert [(e["title"].split(",")[0], e["past"]) for e in cal["events"]] == [
        ("All Core Devs - Testing (ACDT) #103", True), ("All Core Devs - Execution (ACDE) #249", False)]


# ───────────────────────── 2. multi-day events with a clock time ─────────────────────────
def _conf(start, end, title="Alpha Blockchain Week"):
    return hc._event("CONFERENCE", title, "", start, "Test", "https://example.org/e", category="CRYPTO", end_date=end)


def _run(events, now):
    return hc.build_expanded_week_calendar(now, bls_fetch=lambda y: [], bea_fetch=lambda: [], extra_fetchers={"X": lambda: events})


def test_timed_multiday_event_that_began_last_week_is_shown_under_today_and_not_past():
    ev = _conf(datetime(2026, 11, 12, 9, 0, tzinfo=UTC), date(2026, 11, 18))
    cal = _run([ev], datetime(2026, 11, 16, 12, 0, tzinfo=UTC))                # Monday, event runs to Wed
    assert [(e["title"], e["past"], e["uk_date"]) for e in cal["events"]] == [("Alpha Blockchain Week", False, date(2026, 11, 16))]


def test_timed_multiday_event_is_not_past_after_its_start_time_while_it_is_running():
    ev = _conf(datetime(2026, 11, 16, 9, 0, tzinfo=UTC), date(2026, 11, 18))
    for now, shown in [(datetime(2026, 11, 16, 15, 0, tzinfo=UTC), date(2026, 11, 16)),      # start day, after 09:00
                       (datetime(2026, 11, 17, 15, 0, tzinfo=UTC), date(2026, 11, 17)),      # middle day
                       (datetime(2026, 11, 18, 22, 0, tzinfo=UTC), date(2026, 11, 18))]:     # last day, evening
        e = _run([ev], now)["events"]
        assert [(x["past"], x["uk_date"]) for x in e] == [(False, shown)], now


def test_timed_multiday_event_becomes_past_only_after_its_end_date():
    ev = _conf(datetime(2026, 11, 16, 9, 0, tzinfo=UTC), date(2026, 11, 18))
    e = _run([ev], datetime(2026, 11, 19, 8, 0, tzinfo=UTC))["events"]
    assert [(x["past"], x["uk_date"]) for x in e] == [(True, date(2026, 11, 16))]            # stays on its own day


def test_past_timed_multiday_event_from_before_the_week_is_clamped_to_monday():
    ev = _conf(datetime(2026, 11, 12, 9, 0, tzinfo=UTC), date(2026, 11, 17))
    e = _run([ev], datetime(2026, 11, 19, 8, 0, tzinfo=UTC))["events"]
    assert [(x["past"], x["uk_date"]) for x in e] == [(True, date(2026, 11, 16))]


def test_timed_multiday_events_outside_the_week_are_still_excluded():
    before = _conf(datetime(2026, 11, 10, 9, 0, tzinfo=UTC), date(2026, 11, 15), "Ended Sunday Before")
    after = _conf(datetime(2026, 11, 23, 9, 0, tzinfo=UTC), date(2026, 11, 25), "Starts Next Monday")
    assert _run([before, after], datetime(2026, 11, 18, 12, 0, tzinfo=UTC))["events"] == []


def test_single_day_timed_events_are_unchanged():
    ev = hc._event("HOUSING", "Single", "", datetime(2026, 11, 16, 9, 0, tzinfo=UTC), "T", "https://example.org/x")
    assert [e["past"] for e in _run([ev], datetime(2026, 11, 16, 15, 0, tzinfo=UTC))["events"]] == [True]


def test_render_shows_the_date_range_of_a_timed_multiday_event():
    ev = _conf(datetime(2026, 11, 12, 9, 0, tzinfo=UTC), date(2026, 11, 18))
    now = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
    html = hc.render_week_html(_run([ev], now), PALETTE, "#A0A0A0", now, specs=[])
    assert "12–18 Nov" in html and ">PAST<" not in html


# ───────────────────────── 3. legacy output -> renderer adapter ─────────────────────────
_LEGACY_BLS = """<table>
<tr><td>Wednesday, October 28, 2026</td><td>08:30 AM</td><td>Consumer Price Index for September 2026</td></tr>
<tr><td>Friday, October 30, 2026</td><td>08:30 AM</td><td>Employment Situation for October 2026</td></tr></table>"""
_LEGACY_BEA = {"Gross Domestic Product": {"release_dates": ["2026-10-29T12:30:00+00:00"]}}
_LEGACY_NOW = datetime(2026, 10, 28, 10, 0, tzinfo=UTC)


def _legacy_cal():
    return hc.build_week_calendar(_LEGACY_NOW, bls_fetch=lambda y: hc.parse_bls_schedule(_LEGACY_BLS),
                                  bea_fetch=lambda: hc.parse_bea_json(_LEGACY_BEA))


def test_legacy_output_renders_through_the_adapter():
    cal = hc.adapt_legacy_week_calendar(_legacy_cal())
    html = hc.render_week_html(cal, PALETTE, "#A0A0A0", _LEGACY_NOW, specs=[])
    assert "US CPI inflation" in html and "US GDP" in html and "jobs report" in html
    assert {e["importance"] for e in cal["events"]} <= {hc.HIGH, hc.MEDIUM, hc.LOW}
    assert all(e["category"] == "US" and e["confirmed"] for e in cal["events"])


def test_adapter_does_not_modify_the_legacy_output_or_change_what_legacy_returns():
    legacy = _legacy_cal()
    snapshot = copy.deepcopy(legacy)
    adapted = hc.adapt_legacy_week_calendar(legacy)
    assert legacy == snapshot                                           # input untouched
    assert adapted is not legacy and adapted["events"] is not legacy["events"]
    assert _legacy_cal() == snapshot                                    # legacy function output identical afterwards
    assert set(legacy["events"][0]) == {"kind", "title", "detail", "start_utc", "source", "url", "uk_date", "weekday",
                                        "date_label", "uk_time", "uk_tz", "et_time", "et_tz", "past"}


def test_adapter_keeps_legacy_values_and_passes_through_already_rich_events():
    legacy = _legacy_cal()
    adapted = hc.adapt_legacy_week_calendar(legacy)
    for old, new in zip(legacy["events"], adapted["events"]):
        assert all(new[k] == v for k, v in old.items())                 # every legacy field kept as is
    again = hc.adapt_legacy_week_calendar(adapted)
    assert again["events"] == adapted["events"]                         # idempotent
    assert hc.adapt_legacy_week_calendar({**legacy, "errors": {"BLS": "down"}, "complete": False})["errors"] == {"BLS": "down"}

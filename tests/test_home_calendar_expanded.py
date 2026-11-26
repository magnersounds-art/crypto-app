"""Tests for logic/home_calendar.py. All network access is mocked; fixtures are small synthetic pages that
follow each publisher's documented structure (they are NOT captured live pages)."""
import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import home_calendar as hc

UTC = timezone.utc
UK = ZoneInfo("Europe/London")
NOW = datetime(2026, 11, 16, 9, 0, tzinfo=UTC)          # Monday; UK on GMT, US already back on EST


@pytest.fixture(autouse=True)
def _reset_backoff():
    hc._fail_until.clear()
    yield
    hc._fail_until.clear()


class Resp:
    def __init__(self, text="", data=None, status=200):
        self.text, self._data, self.status = text, data, status

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")


def getter(resp):
    return lambda url, **kw: resp


def ev(kind="CPI", title="T", start=None, d=None, **kw):
    kw.setdefault("source", "TEST")
    kw.setdefault("url", "https://example.org/x")
    return hc._event(kind, title, kw.pop("detail", ""), start, kw.pop("source"), kw.pop("url"), event_date=d, **kw)


def timed(h=13, m=30, day=17, **kw):
    return ev(start=datetime(2026, 11, day, h, m, tzinfo=UTC), **kw)


# ───────────────────────── existing sources: BLS + BEA (regression) ─────────────────────────
BLS_HTML = """<table>
<tr><td>Tuesday, November 17, 2026</td><td>08:30 AM</td><td>Consumer Price Index for October 2026</td></tr>
<tr><td>Wednesday, November 18, 2026</td><td>08:30 AM</td><td>Producer Price Index for October 2026</td></tr>
<tr><td>Friday, December 4, 2026</td><td>08:30 AM</td><td>Employment Situation for November 2026</td></tr>
<tr><td>Friday, December 4, 2026</td><td>08:30 AM</td><td>Employment Situation of Veterans for 2026</td></tr>
<tr><td>Thursday, November 26, 2026</td><td></td><td>Thanksgiving Day</td></tr>
<tr><td>Monday, November 23, 2026</td><td>08:30 AM</td><td>Employment Cost Index for Q3</td></tr>
<tr><td>Tuesday, November 17, 2026</td><td>08:30 AM</td><td>Consumer Price Index for October 2026</td></tr>
</table>"""


def test_bls_parses_cpi_ppi_nfp_and_ignores_lookalikes_and_duplicates():
    evs = hc.parse_bls_schedule_expanded(BLS_HTML)
    assert [(e["kind"], e["source"]) for e in evs] == [("CPI", "BLS"), ("PPI", "BLS"), ("EMPLOYMENT", "BLS")]
    cpi = evs[0]
    assert cpi["start_utc"] == datetime(2026, 11, 17, 13, 30, tzinfo=UTC)       # 08:30 EST
    assert cpi["detail"] == "for October 2026" and cpi["url"].startswith("https://www.bls.gov")
    assert cpi["category"] == "US" and cpi["confirmed"] is True


def test_bls_fetch_uses_year_url_and_raises_when_empty_or_failing():
    seen = {}

    def g(url, **kw):
        seen["url"] = url
        return Resp(BLS_HTML)
    assert hc.fetch_bls_events_expanded(2026, http_get=g)
    assert seen["url"].endswith("/schedule/2026/home.htm")
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_bls_events_expanded(2027, http_get=getter(Resp("<html></html>")))
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_bls_events_expanded(2028, http_get=getter(Resp(status=500)))


BEA_JSON = {"Gross Domestic Product": {"release_dates": ["2026-11-25T13:30:00+00:00", "bad", "2026-11-25T13:30:00+00:00"]},
            "Personal Income and Outlays": {"release_dates": ["2026-11-25T13:30:00+00:00"]},
            "Something Else": {"release_dates": ["2026-11-20T13:30:00+00:00"]}}


def test_bea_parses_gdp_and_pce_only_and_dedupes():
    evs = hc.parse_bea_json_expanded(BEA_JSON)
    assert sorted(e["kind"] for e in evs) == ["GDP", "PCE"]
    assert all(e["source"] == "BEA" and e["url"] == hc.BEA_PAGE_URL for e in evs)
    assert hc.parse_bea_json_expanded([]) == [] and hc.parse_bea_json_expanded({"Gross Domestic Product": {}}) == []


def test_bea_fetch_raises_on_empty_feed():
    assert hc.fetch_bea_events_expanded(http_get=getter(Resp(data=BEA_JSON)))
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_bea_events_expanded(http_get=getter(Resp(data={})))


def test_original_two_source_signature_still_works():
    """build_expanded_week_calendar(bls_fetch=, bea_fetch=) with no extra sources keeps the original return shape."""
    cal = hc.build_expanded_week_calendar(NOW, bls_fetch=lambda y: hc.parse_bls_schedule_expanded(BLS_HTML), bea_fetch=lambda: hc.parse_bea_json_expanded(BEA_JSON))
    assert {"week_start", "week_end", "events", "errors", "complete"} <= set(cal)
    assert [e["kind"] for e in cal["events"]] == ["CPI", "PPI"]          # Nov 17, 18 ; GDP/PCE are Nov 25
    assert cal["complete"] is True and cal["week_start"] == date(2026, 11, 16) and cal["week_end"] == date(2026, 11, 22)
    assert cal["events"][0]["uk_time"] == "13:30" and cal["events"][0]["et_time"] == "08:30"


# ───────────────────────── Federal Reserve ─────────────────────────
FOMC_HTML = """<div class="panel"><div class="panel-heading"><h4><a>2026 FOMC Meetings</a></h4></div>
<div class="fomc-meeting"><div class="fomc-meeting__month"><strong>January</strong></div><div class="fomc-meeting__date">27-28</div></div>
<div class="fomc-meeting"><div class="fomc-meeting__month"><strong>March</strong></div><div class="fomc-meeting__date">17-18*</div></div>
<div class="fomc-meeting"><div class="fomc-meeting__month"><strong>April/May</strong></div><div class="fomc-meeting__date">30-1</div></div>
<div class="fomc-meeting"><div class="fomc-meeting__month"><strong>December</strong></div><div class="fomc-meeting__date">8-9*</div></div>
<div class="fomc-meeting"><div class="fomc-meeting__month"><strong>Unscheduled</strong></div><div class="fomc-meeting__date">12 (notation vote)</div></div></div>
<div class="panel"><div class="panel-heading"><h4><a>2027 FOMC Meetings</a></h4></div>
<div class="fomc-meeting"><div class="fomc-meeting__month"><strong>January</strong></div><div class="fomc-meeting__date">26-27</div></div></div>"""


def test_fomc_decision_on_last_day_with_year_and_cross_month_handling():
    evs = hc.parse_fomc_calendar(FOMC_HTML)
    dates = [e["start_utc"].astimezone(hc.ET).date() for e in evs]
    assert dates == [date(2026, 1, 28), date(2026, 3, 18), date(2026, 5, 1), date(2026, 12, 9), date(2027, 1, 27)]
    dec = evs[3]
    assert dec["kind"] == "FOMC" and dec["importance"] == "HIGH" and dec["time_note"] == "standard"
    assert dec["start_utc"] == datetime(2026, 12, 9, 19, 0, tzinfo=UTC)            # 14:00 EST
    assert "Projections" in dec["detail"] and "Projections" not in evs[0]["detail"]


def test_fomc_empty_page_is_unavailable():
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_fomc_events(http_get=getter(Resp("<html>nothing</html>")))


FEDCAL = {"events": [
    {"title": "Speech by Chair Powell, Economic Outlook", "days": "19", "month": "2026-11", "time": "12:30 PM", "link": "/newsevents/speech/x.htm", "location": "New York"},
    {"title": "Chair Powell, Panel discussion", "days": "20", "month": "2026-11", "time": "", "link": ""},
    {"title": "FOMC Press Conference", "days": "9", "month": "2026-12", "time": "2:30 PM"},
    {"title": "Speech by Governor Cook", "days": "19", "month": "2026-11", "time": "1:00 PM"},
    {"title": "Chair Powell, bad date", "days": "", "month": "2026-11"}]}


def test_fed_speeches_chair_only_with_et_time_and_date_only_fallback():
    evs = hc.parse_fed_calendar_json(FEDCAL)
    assert [e["title"] for e in evs] == ["Speech by Chair Powell, Economic Outlook", "Chair Powell, panel discussion".replace("panel", "Panel")]
    timed_ev, dated = evs
    assert timed_ev["start_utc"] == datetime(2026, 11, 19, 17, 30, tzinfo=UTC)     # 12:30 EST
    assert timed_ev["url"] == "https://www.federalreserve.gov/newsevents/speech/x.htm" and timed_ev["location"] == "New York"
    assert dated["start_utc"] is None and dated["event_date"] == date(2026, 11, 20) and dated["url"] == hc.FED_CAL_PAGE_URL
    assert timed_ev["importance"] == "MEDIUM"


def test_fed_speeches_unexpected_format_is_unavailable():
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_fed_speech_events(http_get=getter(Resp(data={"nope": 1})))


# ───────────────────────── US Treasury ─────────────────────────
UST = {"data": [
    {"security_type": "Bill", "security_term": "4-Week", "auction_date": "2026-11-17", "offering_amt": "80000000000"},
    {"security_type": "Note", "security_term": "10-Year", "auction_date": "2026-11-18", "offering_amt": "42000000000", "reopening": "Yes"},
    {"security_type": "Bond", "security_term": "30-Year", "auction_date": "2026-11-19", "offering_amt": "25000000000", "reopening": "No"},
    {"security_type": "Note", "security_term": "5-Year", "auction_date": "2026-11-19", "offering_amt": "70000000000"},
    {"security_type": "Note", "security_term": "5-Year", "auction_date": "2026-11-19", "offering_amt": "70000000000"},
    {"security_type": "Note", "security_term": "2-Year", "auction_date": "not-a-date"}]}


def test_treasury_auctions_skip_bills_dedupe_and_rate():
    evs = hc.parse_treasury_auctions(UST)
    assert [e["title"] for e in evs] == ["US Treasury 10-Year Note auction", "US Treasury 30-Year Bond auction", "US Treasury 5-Year Note auction"]
    assert [e["importance"] for e in evs] == ["MEDIUM", "MEDIUM", "LOW"]
    assert evs[0]["detail"] == "offering $42B, reopening" and evs[1]["detail"] == "offering $25B"
    assert evs[0]["start_utc"] == datetime(2026, 11, 18, 18, 0, tzinfo=UTC) and evs[0]["time_note"] == "standard"
    assert evs[0]["markets"] == ["US yields", "USD"]


def test_treasury_fetch_sends_date_window_and_bad_format_unavailable():
    seen = {}

    def g(url, **kw):
        seen.update(kw)
        return Resp(data=UST)
    assert hc.fetch_treasury_events(http_get=g)
    assert "auction_date:gte:" in seen["params"]["filter"]
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_treasury_events(http_get=getter(Resp(data={"oops": []})))


# ───────────────────────── Census ─────────────────────────
CENSUS_HTML = """<table>
<tr><td>November 17, 2026</td><td>8:30 AM</td><td>Advance Monthly Sales for Retail and Food Services</td></tr>
<tr><td>November 18, 2026</td><td>8:30 AM</td><td>New Residential Construction</td></tr>
<tr><td>November 24, 2026</td><td>10:00 AM</td><td>New Residential Sales</td></tr>
<tr><td>November 19, 2026</td><td></td><td>U.S. International Trade in Goods and Services</td></tr>
<tr><td>November 20, 2026</td><td>8:30 AM</td><td>Quarterly Services Survey</td></tr></table>"""


def test_census_rows_with_and_without_time():
    evs = hc.parse_census_calendar(CENSUS_HTML)
    assert [e["kind"] for e in evs] == ["RETAIL", "HOUSING", "HOUSING", "TRADE"]
    assert evs[0]["start_utc"] == datetime(2026, 11, 17, 13, 30, tzinfo=UTC) and evs[0]["importance"] == "MEDIUM"
    assert evs[2]["start_utc"] == datetime(2026, 11, 24, 15, 0, tzinfo=UTC)
    assert evs[3]["start_utc"] is None and evs[3]["event_date"] == date(2026, 11, 19)      # no time -> date-only, not invented
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_census_events(http_get=getter(Resp("<table></table>")))


# ───────────────────────── ONS ─────────────────────────
ONS = {"result": {"results": [
    {"uri": "/releases/cpi", "description": {"title": "Consumer price inflation, UK: October 2026", "releaseDate": "2026-11-18T07:00:00.000Z", "finalised": True}},
    {"uri": "/releases/gdp", "description": {"title": "GDP monthly estimate, UK: September 2026", "releaseDate": "2026-11-19T07:00:00.000Z", "finalised": False, "provisionalDate": "November 2026"}},
    {"uri": "/releases/lm", "description": {"title": "Labour market overview, UK: November 2026", "releaseDate": "2026-11-17T07:00:00.000Z"}},
    {"uri": "/releases/rs", "description": {"title": "Retail sales, Great Britain: October 2026", "releaseDate": "2026-11-20T07:00:00.000Z", "cancelled": True}},
    {"uri": "/releases/other", "description": {"title": "Household finances", "releaseDate": "2026-11-20T07:00:00.000Z"}}]}}


def test_ons_confirmed_unconfirmed_cancelled_and_unrelated():
    evs = {e["kind"]: e for e in hc.parse_ons_json(ONS)}
    assert set(evs) == {"CPI", "GDP", "EMPLOYMENT"}
    assert evs["CPI"]["start_utc"] == datetime(2026, 11, 18, 7, 0, tzinfo=UTC) and evs["CPI"]["importance"] == "HIGH"
    assert evs["CPI"]["url"] == "https://www.ons.gov.uk/releases/cpi" and evs["CPI"]["category"] == "UK"
    assert evs["GDP"]["start_utc"] is None and evs["GDP"]["confirmed"] is False and evs["GDP"]["event_date"] == date(2026, 11, 19)
    assert evs["EMPLOYMENT"]["importance"] == "MEDIUM"          # UK labour market is MEDIUM; US NFP is HIGH
    with pytest.raises(hc.SourceUnavailable):
        hc.parse_ons_json({"unexpected": True})


# ───────────────────────── Bank of England ─────────────────────────
BOE_HTML = """<h2>2026 MPC dates</h2><ul><li>Thursday 5 February</li><li>Thursday 18 June</li><li>Thursday 17 December</li></ul>
<h2>Provisional MPC dates for 2027</h2><ul><li>Thursday 4 February</li></ul>"""


def test_boe_confirmed_with_standard_noon_and_provisional_dateonly():
    evs = hc.parse_boe_mpc_dates(BOE_HTML)
    assert len(evs) == 4
    feb, jun, dec, prov = evs
    assert feb["start_utc"] == datetime(2026, 2, 5, 12, 0, tzinfo=UTC) and feb["time_note"] == "standard"     # GMT
    assert jun["start_utc"] == datetime(2026, 6, 18, 11, 0, tzinfo=UTC)                                          # BST: 12:00 UK = 11:00 UTC
    assert prov["start_utc"] is None and prov["confirmed"] is False and prov["event_date"] == date(2027, 2, 4)
    assert all(e["importance"] == "HIGH" and e["category"] == "UK" for e in evs)
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_boe_events(http_get=getter(Resp("<p>no dates</p>")))


# ───────────────────────── ECB ─────────────────────────
ECB_HTML = """<dl><dt>29/30 July 2026</dt><dd>Monetary policy meeting of the Governing Council</dd>
<dt>16 September 2026</dt><dd>Non-monetary policy meeting of the Governing Council</dd>
<dt>9/10 December 2026</dt><dd>Monetary policy meeting of the Governing Council</dd></dl>"""


def test_ecb_range_uses_last_day_and_cet_cest_conversion():
    evs = hc.parse_ecb_calendar(ECB_HTML)
    assert [e["start_utc"] for e in evs] == [datetime(2026, 7, 30, 12, 15, tzinfo=UTC),       # 14:15 CEST
                                             datetime(2026, 12, 10, 13, 15, tzinfo=UTC)]      # 14:15 CET
    assert evs[0]["category"] == "EU" and evs[0]["importance"] == "HIGH" and evs[0]["markets"][0] == "EUR"
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_ecb_events(http_get=getter(Resp("<p></p>")))


# ───────────────────────── crypto: official pages (JSON-LD) ─────────────────────────
def ld(*nodes):
    return "".join(f'<script type="application/ld+json">{json.dumps(n)}</script>' for n in nodes)


CFG = {"project": "Solana", "source": "Solana", "symbols": ["SOL"], "url": "https://solana.com/breakpoint"}


def test_jsonld_timed_dateonly_naive_cancelled_and_graph():
    html = ld(
        {"@type": "Event", "name": "Solana Breakpoint 2026", "startDate": "2026-11-18", "endDate": "2026-11-20",
         "location": {"@type": "Place", "name": "ExCeL", "address": {"addressLocality": "London", "addressCountry": "GB"}}},
        {"@graph": [{"@type": "Event", "name": "Validator workshop", "startDate": "2026-11-19T14:00:00+00:00"},
                    {"@type": ["Thing", "BusinessEvent"], "name": "Naive time summit", "startDate": "2026-11-19T10:00:00"},
                    {"@type": "Event", "name": "Cancelled conf", "startDate": "2026-11-21", "eventStatus": "https://schema.org/EventCancelled"}]})
    evs = {e["title"]: e for e in hc.parse_jsonld_events(html, CFG)}
    assert set(evs) == {"Solana Breakpoint 2026", "Validator workshop", "Naive time summit"}
    bp = evs["Solana Breakpoint 2026"]
    assert bp["event_date"] == date(2026, 11, 18) and bp["end_date"] == date(2026, 11, 20) and bp["location"] == "ExCeL, London, GB"
    assert bp["kind"] == "CONFERENCE" and bp["importance"] == "HIGH" and bp["markets"] == ["SOL"] and bp["url"] == CFG["url"]
    assert evs["Validator workshop"]["start_utc"] == datetime(2026, 11, 19, 14, 0, tzinfo=UTC) and evs["Validator workshop"]["importance"] == "LOW"
    assert evs["Naive time summit"]["start_utc"] is None            # time without offset -> never guess a zone


def test_jsonld_postponed_is_unconfirmed_and_bad_json_ignored():
    html = "<script type='application/ld+json'>{not json</script>" + ld(
        {"@type": "Event", "name": "ETH Meetup", "startDate": "2026-11-20", "eventStatus": "EventPostponed"})
    (e,) = hc.parse_jsonld_events(html, {**CFG, "symbols": ["ETH"]})
    assert e["confirmed"] is False and e["importance"] == "LOW"


def test_crypto_pages_partial_failure_ok_but_all_fail_is_unavailable():
    pages = [CFG, {**CFG, "source": "Other", "url": "https://other.example/"}]

    def g(url, **kw):
        if "other" in url:
            raise ConnectionError("down")
        return Resp(ld({"@type": "Event", "name": "Solana Breakpoint", "startDate": "2026-11-18"}))
    assert len(hc.fetch_crypto_event_pages(http_get=g, pages=pages)) == 1
    hc._fail_until.clear()
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_crypto_event_pages(http_get=lambda *a, **k: (_ for _ in ()).throw(ConnectionError("down")), pages=pages)


# ───────────────────────── crypto: Ethereum, Bitcoin Core, aggregator ─────────────────────────
def atom(*entries):
    items = "".join(f"<entry><title>{t}</title><link href='{l}'/><id>{l}</id><updated>2026-11-01T00:00:00Z</updated>"
                    f"<summary>{s}</summary></entry>" for t, l, s in entries)
    return f"<?xml version='1.0'?><feed xmlns='http://www.w3.org/2005/Atom'>{items}</feed>"


def test_eth_blog_mainnet_date_not_confused_with_testnet_dates():
    xml = atom(
        ("Glamsterdam Mainnet Announcement", "https://blog.ethereum.org/2026/11/01/glam",
         "Holesky testnet forks on October 1, 2026 at 10:00:00 UTC. Mainnet will upgrade on December 3, 2026 at 21:49:11 UTC. Operators should update."),
        ("Glamsterdam Sepolia Announcement", "https://blog.ethereum.org/2026/10/01/sep", "Sepolia forks on October 14, 2026 at 07:00:00 UTC."),
        ("Weekly roundup", "https://blog.ethereum.org/2026/11/02/r", "Mainnet on December 4, 2026 at 01:00 UTC."),
        ("No date Mainnet Announcement", "https://blog.ethereum.org/2026/11/03/n", "Details soon."))
    evs = hc.parse_eth_blog_feed(xml)
    assert [(e["kind"], e["start_utc"]) for e in evs] == [("UPGRADE", datetime(2026, 12, 3, 21, 49, tzinfo=UTC)),
                                                           ("TESTNET", datetime(2026, 10, 14, 7, 0, tzinfo=UTC))]
    assert evs[0]["importance"] == "HIGH" and evs[1]["importance"] == "LOW" and evs[0]["markets"] == ["ETH"]
    assert evs[0]["url"].startswith("https://blog.ethereum.org/")


def test_eth_pm_issues_timed_dateonly_and_filters():
    data = [{"title": "All Core Devs - Execution (ACDE) #230, November 20, 2026", "html_url": "https://github.com/ethereum/pm/issues/1",
             "body": "Meeting Date/Time: Thursday 20 November 2026 14:00-15:30 UTC"},
            {"title": "All Core Devs - Consensus (ACDC) #170", "html_url": "https://github.com/ethereum/pm/issues/2", "body": "Date: 21 Nov 2026"},
            {"title": "Random issue", "html_url": "https://github.com/ethereum/pm/issues/3", "body": ""},
            {"title": "ACDE PR", "html_url": "https://github.com/ethereum/pm/pull/4", "pull_request": {}, "body": "20 November 2026"}]
    a, b = hc.parse_eth_pm_issues(data)
    assert a["start_utc"] == datetime(2026, 11, 20, 14, 0, tzinfo=UTC) and a["kind"] == "DEV_CALL" and a["importance"] == "LOW"
    assert b["start_utc"] is None and b["event_date"] == date(2026, 11, 21)
    with pytest.raises(hc.SourceUnavailable):
        hc.parse_eth_pm_issues({"message": "rate limited"})


def test_bitcoin_core_milestones_are_unconfirmed_targets():
    data = [{"title": "31.0", "due_on": "2026-11-20T00:00:00Z", "html_url": "https://github.com/bitcoin/bitcoin/milestone/1"},
            {"title": "Future", "due_on": None, "html_url": "https://github.com/bitcoin/bitcoin/milestone/2"},
            {"title": "32.0", "due_on": None, "html_url": "https://github.com/bitcoin/bitcoin/milestone/3"}]
    (e,) = hc.parse_github_milestones(data, "Bitcoin Core", "Bitcoin Core", "BTC")
    assert e["confirmed"] is False and e["event_date"] == date(2026, 11, 20) and e["importance"] == "MEDIUM" and e["markets"] == ["BTC"]


CMC = {"body": [
    {"title": {"en": "Solana Breakpoint Keynote"}, "date_event": "2026-11-18T00:00:00+00:00", "source": "https://solana.com/breakpoint",
     "coins": [{"symbol": "SOL"}], "can_occur_before": False},
    {"title": {"en": "XYZ token launch"}, "date_event": "2026-11-19T00:00:00+00:00", "source": "https://xyz.example/blog",
     "coins": [{"symbol": "xyz"}], "can_occur_before": True},
    {"title": {"en": "No source event"}, "date_event": "2026-11-19T00:00:00+00:00", "source": "", "coins": []}]}


def test_coinmarketcal_flags_estimates_and_missing_official_link(monkeypatch):
    evs = hc.parse_coinmarketcal(CMC)
    assert [e["source_type"] for e in evs] == ["aggregator"] * 3
    assert evs[1]["confirmed"] is False and evs[1]["markets"] == ["XYZ"] and evs[1]["importance"] == "LOW"
    assert hc.validate_event(evs[2], NOW) == "missing or invalid source link"       # no official link -> rejected
    monkeypatch.delenv("COINMARKETCAL_API_KEY", raising=False)
    assert hc.SOURCES_BY_KEY["CMC"] not in hc.enabled_sources()                     # optional: off without a key
    monkeypatch.setenv("COINMARKETCAL_API_KEY", "k")
    assert hc.SOURCES_BY_KEY["CMC"] in hc.enabled_sources()


# ───────────────────────── UK timezone conversion (GMT / BST) ─────────────────────────
@pytest.mark.parametrize("utc_dt,uk_time,uk_tz,et_time,et_tz", [
    (datetime(2026, 1, 15, 13, 30, tzinfo=UTC), "13:30", "GMT", "08:30", "EST"),     # winter: both standard time
    (datetime(2026, 7, 15, 12, 30, tzinfo=UTC), "13:30", "BST", "08:30", "EDT"),     # summer: both DST
    (datetime(2026, 3, 12, 12, 30, tzinfo=UTC), "12:30", "GMT", "08:30", "EDT"),     # US already on DST (8 Mar), UK not yet (29 Mar)
    (datetime(2026, 10, 28, 12, 30, tzinfo=UTC), "12:30", "GMT", "08:30", "EDT"),    # UK back on GMT (25 Oct), US not yet (1 Nov)
])
def test_uk_conversion_gmt_bst_and_us_dst_mismatch_weeks(utc_dt, uk_time, uk_tz, et_time, et_tz):
    d = hc.to_display_expanded(ev(start=utc_dt), utc_dt - timedelta(days=1))
    assert (d["uk_time"], d["uk_tz"], d["et_time"], d["et_tz"]) == (uk_time, uk_tz, et_time, et_tz)


def test_bls_release_converts_correctly_either_side_of_the_uk_clock_change():
    html = """<table><tr><td>Friday, March 27, 2026</td><td>08:30 AM</td><td>Consumer Price Index for February 2026</td></tr>
    <tr><td>Tuesday, March 31, 2026</td><td>08:30 AM</td><td>Producer Price Index for February 2026</td></tr></table>"""
    before, after = hc.parse_bls_schedule_expanded(html)
    assert hc.to_display_expanded(before, before["start_utc"] - timedelta(hours=1))["uk_time"] == "12:30"     # UK still GMT, US on EDT
    assert hc.to_display_expanded(after, after["start_utc"] - timedelta(hours=1))["uk_time"] == "13:30"      # UK now BST


def test_et_only_shown_for_us_events_and_dateonly_has_no_clock():
    uk_ev = hc.to_display_expanded(timed(category="UK"), NOW)
    assert uk_ev["et_time"] == "" and uk_ev["uk_time"] == "13:30"
    dated = hc.to_display_expanded(ev(kind="CONFERENCE", category="CRYPTO", d=date(2026, 11, 18)), NOW)
    assert dated["uk_time"] == "" and dated["time_label"] == "Time TBC"


# ───────────────────────── week window + past-event retention ─────────────────────────
def build(events, now=NOW):
    return hc.build_expanded_week_calendar(now, bls_fetch=lambda y: [], bea_fetch=lambda: events)


def test_past_timed_events_of_the_week_are_kept_and_flagged_past():
    k = dict(kind="HOUSING")                    # title-keyed kind: distinct same-day titles are NOT collapsed by dedupe
    cal = build([timed(day=16, h=8, m=30, title="earlier today", **k), timed(day=16, h=9, m=0, title="exactly now", **k),
                 timed(day=16, h=9, m=1, title="a minute away", **k), timed(day=15, title="yesterday (previous week)", **k)])
    # chronological; the Sunday of the PREVIOUS week is outside Mon-Sun and excluded
    assert [(e["title"], e["past"]) for e in cal["events"]] == [
        ("earlier today", True), ("exactly now", True), ("a minute away", False)]


def test_dateonly_events_from_before_this_week_excluded_but_today_and_ongoing_multiday_kept():
    cal = build([ev(kind="CONFERENCE", category="CRYPTO", title="yesterday", d=date(2026, 11, 15)),
                 ev(kind="CONFERENCE", category="CRYPTO", title="today", d=date(2026, 11, 16)),
                 ev(kind="CONFERENCE", category="CRYPTO", title="ongoing", d=date(2026, 11, 14), end_date=date(2026, 11, 17)),
                 ev(kind="CONFERENCE", category="CRYPTO", title="ended", d=date(2026, 11, 13), end_date=date(2026, 11, 15))])
    titles = [e["title"] for e in cal["events"]]
    assert sorted(titles) == ["ongoing", "today"]
    assert next(e for e in cal["events"] if e["title"] == "ongoing")["uk_date"] == date(2026, 11, 16)     # shown under today


def test_events_outside_the_monday_sunday_week_excluded():
    cal = build([timed(day=22, title="sun"), timed(day=23, title="next monday")])
    assert [e["title"] for e in cal["events"]] == ["sun"]


def test_event_stays_and_flips_to_past_as_time_passes():
    e = timed(day=17, h=13, m=30, title="CPI")
    before = build([e], datetime(2026, 11, 17, 13, 29, tzinfo=UTC))["events"]
    after = build([e], datetime(2026, 11, 17, 13, 31, tzinfo=UTC))["events"]
    assert [x["past"] for x in before] == [False] and [x["past"] for x in after] == [True]


# ───────────────────────── importance ─────────────────────────
@pytest.mark.parametrize("kw,expected", [
    (dict(kind="FOMC"), "HIGH"), (dict(kind="RATE_DECISION", category="UK"), "HIGH"), (dict(kind="RATE_DECISION", category="EU"), "HIGH"),
    (dict(kind="CPI", category="UK"), "HIGH"), (dict(kind="CPI"), "HIGH"), (dict(kind="EMPLOYMENT"), "HIGH"),
    (dict(kind="GDP"), "MEDIUM"), (dict(kind="PCE"), "MEDIUM"), (dict(kind="PPI"), "MEDIUM"), (dict(kind="RETAIL"), "MEDIUM"),
    (dict(kind="FED_SPEECH"), "MEDIUM"), (dict(kind="EMPLOYMENT", category="UK"), "MEDIUM"),
    (dict(kind="HOUSING"), "LOW"), (dict(kind="TRADE"), "LOW"),
    (dict(kind="TREASURY_AUCTION", title="US Treasury 10-Year Note auction"), "MEDIUM"),
    (dict(kind="TREASURY_AUCTION", title="US Treasury 5-Year Note auction"), "LOW"),
    (dict(kind="UPGRADE", category="CRYPTO", symbols=["ETH"]), "HIGH"),
    (dict(kind="UPGRADE", category="CRYPTO", symbols=["ETH"], confirmed=False), "MEDIUM"),
    (dict(kind="UPGRADE", category="CRYPTO", symbols=["ABC"]), "MEDIUM"),
    (dict(kind="CONFERENCE", category="CRYPTO", title="Solana Breakpoint 2026"), "HIGH"),
    (dict(kind="CONFERENCE", category="CRYPTO", title="Local Web3 forum"), "LOW"),
    (dict(kind="ANNOUNCEMENT", category="CRYPTO", symbols=["SOL"]), "MEDIUM"),
    (dict(kind="ANNOUNCEMENT", category="CRYPTO", symbols=["ABC"]), "LOW"),
    (dict(kind="COMMUNITY", category="CRYPTO", symbols=["BTC"]), "LOW"), (dict(kind="TESTNET", category="CRYPTO", symbols=["ETH"]), "LOW"),
    (dict(kind="DEV_CALL", category="CRYPTO", symbols=["ETH"]), "LOW"), (dict(kind="RELEASE", category="CRYPTO", symbols=["BTC"]), "MEDIUM"),
])
def test_importance_ratings(kw, expected):
    base = {"title": "x", "category": "US", "confirmed": True, **kw}
    assert hc.rate_importance(base) == expected


@pytest.mark.parametrize("title,kind", [
    ("Ethereum Fusaka mainnet upgrade", "UPGRADE"), ("Holesky testnet fork", "TESTNET"), ("Solana Breakpoint", "CONFERENCE"),
    ("Berlin Bitcoin meetup", "COMMUNITY"), ("Token launch", "ANNOUNCEMENT"), ("Bitcoin halving", "UPGRADE"), ("Something else", "EVENT")])
def test_crypto_kind_classification(title, kind):
    assert hc.classify_crypto_kind(title) == kind


def test_affected_markets():
    assert hc.affected_markets({"category": "US", "kind": "CPI"}) == ["USD", "US yields", "US equities", "BTC", "ETH"]
    assert hc.affected_markets({"category": "UK", "kind": "CPI"})[0] == "GBP"
    assert hc.affected_markets({"category": "CRYPTO", "kind": "CONFERENCE", "title": "Solana Breakpoint", "symbols": []}) == ["SOL"]


# ───────────────────────── deduplication ─────────────────────────
def disp(e):
    return hc.to_display_expanded(e, NOW)


def test_same_release_from_two_sources_collapses_keeping_official_and_timed():
    official = disp(timed(kind="CPI", title="US CPI inflation", source="BLS"))
    other = disp(ev(kind="CPI", title="CPI report", d=date(2026, 11, 17), source="Agg", source_type="aggregator"))
    out = hc.dedupe_events([other, official])
    assert len(out) == 1 and out[0]["source"] == "BLS" and out[0]["also_listed_by"] == ["Agg"]


def test_crypto_fuzzy_dedupe_prefers_official_over_aggregator_and_merges_markets():
    off = disp(ev(kind="CONFERENCE", category="CRYPTO", title="Solana Breakpoint 2026", d=date(2026, 11, 18), symbols=["SOL"], source="Solana"))
    agg = disp(ev(kind="CONFERENCE", category="CRYPTO", title="Breakpoint 2026 (Solana)", d=date(2026, 11, 19), symbols=["SOL", "JUP"],
                  source="CoinMarketCal", source_type="aggregator"))
    out = hc.dedupe_events([agg, off])
    assert len(out) == 1 and out[0]["source"] == "Solana" and out[0]["markets"] == ["SOL", "JUP"]


def test_distinct_events_are_not_merged():
    a = disp(ev(kind="CONFERENCE", category="CRYPTO", title="Solana Breakpoint", d=date(2026, 11, 18)))
    b = disp(ev(kind="CONFERENCE", category="CRYPTO", title="Bitcoin Conference", d=date(2026, 11, 18)))
    c = disp(ev(kind="CONFERENCE", category="CRYPTO", title="Solana Breakpoint", d=date(2026, 11, 25)))      # same name, a week later
    assert len(hc.dedupe_events([a, b, c])) == 3


def test_same_day_treasury_auctions_and_us_vs_uk_cpi_are_kept_separate():
    t1 = disp(timed(kind="TREASURY_AUCTION", title="US Treasury 5-Year Note auction"))
    t2 = disp(timed(kind="TREASURY_AUCTION", title="US Treasury 30-Year Bond auction"))
    us, uk = disp(timed(kind="CPI", title="US CPI")), disp(timed(kind="CPI", title="UK CPI", category="UK"))
    assert len(hc.dedupe_events([t1, t2, us, uk])) == 4


def test_dedupe_applies_inside_build_week_calendar():
    a = timed(kind="CPI", title="US CPI inflation", source="BLS")
    b = timed(kind="CPI", title="US CPI inflation", source="BLS-mirror")
    assert len(build([a, b])["events"]) == 1


# ───────────────────────── missing / unavailable sources ─────────────────────────
def test_failing_sources_do_not_break_the_calendar_and_are_reported():
    def boom():
        raise hc.SourceUnavailable("ONS schedule could not be loaded (ConnectionError)")

    good = timed(title="Good", category="UK", source="BOE", kind="RATE_DECISION")
    cal = hc.build_expanded_week_calendar(NOW, bls_fetch=lambda y: (_ for _ in ()).throw(RuntimeError("blocked")), bea_fetch=lambda: [],
                                 extra_fetchers={"ONS": boom, "BOE": lambda: [good], "ECB": lambda: (_ for _ in ()).throw(ValueError())})
    assert [e["title"] for e in cal["events"]] == ["Good"]
    assert set(cal["errors"]) == {"BLS", "ONS", "ECB"} and cal["complete"] is False
    assert "Bank of England" in cal["sources_ok"] and "BEA" in cal["sources_ok"]


def test_all_sources_down_returns_empty_incomplete_calendar_without_raising():
    def down(*a):
        raise RuntimeError("down")
    cal = hc.build_expanded_week_calendar(NOW, bls_fetch=down, bea_fetch=down, extra_fetchers={k: down for k in hc.SOURCES_BY_KEY})
    assert cal["events"] == [] and cal["complete"] is False and len(cal["errors"]) == 2 + len(hc.SOURCES_BY_KEY)
    html = hc.render_week_html(cal, PALETTE, "#A0A0A0", NOW)
    assert "Could not confirm" in html and "Unavailable right now" in html


def test_failed_fetch_backs_off_instead_of_hammering_the_source():
    calls = []

    def g(url, **kw):
        calls.append(url)
        raise ConnectionError("nope")
    for _ in range(3):
        with pytest.raises(hc.SourceUnavailable):
            hc.fetch_ecb_events(http_get=g)
    assert len(calls) == 1                         # 2nd/3rd attempts short-circuit during the back-off window


def test_http_error_status_is_unavailable_not_crash():
    for fn in (hc.fetch_ons_events, hc.fetch_boe_events, hc.fetch_census_events, hc.fetch_eth_blog_events, hc.fetch_bitcoin_core_events):
        hc._fail_until.clear()
        with pytest.raises(hc.SourceUnavailable):
            fn(http_get=getter(Resp(status=503)))


def test_empty_week_message_depends_on_whether_sources_loaded():
    ok = hc.render_week_html(build([]), PALETTE, "#A0A0A0", NOW)
    assert "No tracked economic or crypto events are scheduled this week" in ok and "Could not confirm" not in ok


# ───────────────────────── date / time validation ─────────────────────────
@pytest.mark.parametrize("mutate,reason", [
    (dict(title=" "), "missing title"), (dict(url=""), "missing or invalid source link"), (dict(url="javascript:alert(1)"), "missing or invalid source link"),
    (dict(category="MARS"), "unknown category"), (dict(importance="URGENT"), "invalid importance"),
    (dict(start_utc=datetime(2026, 11, 17, 13, 30)), "timestamp is not timezone-aware"),
    (dict(event_date=date(2026, 11, 17)), "needs exactly one of start_utc / event_date"),
    (dict(start_utc=datetime(1999, 1, 1, tzinfo=UTC)), "date out of range"),
    (dict(start_utc=NOW + timedelta(days=2000)), "date implausibly far in the future"),
])
def test_validate_rejects_bad_events(mutate, reason):
    e = {**timed(), **mutate}
    assert hc.validate_event(e, NOW) == reason


def test_validate_dateonly_rules_and_accepts_good_events():
    assert hc.validate_event(ev(kind="CONFERENCE", category="CRYPTO", d=date(2026, 11, 18)), NOW) is None
    assert hc.validate_event(timed(), NOW) is None
    assert hc.validate_event({**ev(kind="CONFERENCE", category="CRYPTO", d=date(2026, 11, 18)), "end_date": date(2026, 11, 17)}, NOW) == "end date before start date"
    assert hc.validate_event({**ev(kind="CONFERENCE", category="CRYPTO", d=date(2026, 11, 18)), "event_date": NOW}, NOW) == "event_date must be a date"
    assert hc.validate_event({**timed(), "start_utc": None, "event_date": None}, NOW) == "needs exactly one of start_utc / event_date"


def test_invalid_events_are_dropped_and_reported_by_build():
    cal = build([timed(title="ok"), {**timed(title="no link"), "url": ""}, {**timed(title="naive"), "start_utc": datetime(2026, 11, 18, 9, 0)}])
    assert [e["title"] for e in cal["events"]] == ["ok"]
    assert {t for t, _ in cal["dropped_invalid"]} == {"no link", "naive"}


def test_parse_iso_never_guesses_a_timezone():
    assert hc._parse_iso("2026-11-19T10:00:00") == ("date", date(2026, 11, 19))
    assert hc._parse_iso("2026-11-19T10:00:00+01:00") == ("dt", datetime(2026, 11, 19, 9, 0, tzinfo=UTC))
    assert hc._parse_iso("2026-11-19T10:00:00Z")[0] == "dt" and hc._parse_iso("garbage") is None and hc._parse_iso(None) is None


# ───────────────────────── confirmed vs unconfirmed, source links, rendering ─────────────────────────
PALETTE = {"bg": "#000", "card": "#0a0a0a", "border": "#222", "white": "#FFF", "muted": "#555", "green": "#39FF14", "cyan": "#00FFFF",
           "gold": "#FFD700", "red": "#FF3131", "pink": "#F0A", "purple": "#A855F7", "orange": "#FF5F1F", "blue": "#007FFF"}


def test_every_rendered_event_has_an_official_source_link_and_unconfirmed_is_flagged():
    cal = build([timed(title="Confirmed CPI", url="https://www.bls.gov/x"),
                 ev(kind="RELEASE", category="CRYPTO", title="Core 31 target", d=date(2026, 11, 20), confirmed=False, symbols=["BTC"], url="https://github.com/b/m")])
    html = hc.render_week_html(cal, PALETTE, "#A0A0A0", NOW, specs=[])
    assert html.count("Source:") == 2 and 'href="https://www.bls.gov/x"' in html and 'href="https://github.com/b/m"' in html
    assert "✔ CONFIRMED" in html and "UNCONFIRMED DATE" in html and "Time TBC" in html


def test_render_escapes_untrusted_text_and_blocks_non_http_links():
    bad = ev(kind="CONFERENCE", category="CRYPTO", title="<script>alert(1)</script>", d=date(2026, 11, 18),
             description="<img src=x onerror=1>", location="<b>x</b>", url="https://ok.example/?a=1&b=2")
    html = hc.render_week_html(build([bad]), PALETTE, "#A0A0A0", NOW, specs=[])
    assert "<script>" not in html and "<img" not in html and "&lt;script&gt;" in html and "a=1&amp;b=2" in html
    assert hc._safe_url("javascript:alert(1)") == "#"


def test_render_groups_by_day_marks_today_shows_et_brackets_and_bigger_fonts():
    cal = build([timed(day=16, h=14, m=0, title="Today CPI"), timed(day=17, title="Tomorrow PPI", kind="PPI")])
    html = hc.render_week_html(cal, PALETTE, "#A0A0A0", NOW, specs=[])
    assert "TODAY" in html and "Monday 16 Nov" in html and "Tuesday 17 Nov" in html
    assert "(08:30 EST)" in html or "(09:00 EST)" in html
    sizes = [int(s) for s in __import__("re").findall(r"font-size:(\d+)px", html)]
    assert max(sizes) >= 20 and min(sizes) >= 13 and 18 in sizes             # titles 20px, times 18px, body 16-17px
    assert "HIGH" in html and "Could affect" in html


def test_every_registered_source_has_an_official_link_and_label():
    assert {s.key for s in hc.EXTRA_SOURCES} == {"FOMC", "FEDCAL", "UST", "CENSUS", "ONS", "BOE", "ECB", "CRYPTO_PAGES", "ETH_BLOG", "ETH_PM", "BTC_CORE", "CMC", "IPO"}
    assert all(s.link.startswith("https://") and s.label and s.category in hc.CATEGORIES for s in hc.EXTRA_SOURCES)
    assert hc.SOURCE_LINKS["BLS"].startswith("https://www.bls.gov") and hc.SOURCE_LINKS["BEA"] == hc.BEA_PAGE_URL


def test_week_bounds_monday_to_sunday_in_uk_time():
    assert hc.week_bounds(datetime(2026, 11, 22, 23, 30, tzinfo=UTC)) == (date(2026, 11, 16), date(2026, 11, 22))
    assert hc.week_bounds(datetime(2026, 6, 28, 23, 30, tzinfo=UTC)) == (date(2026, 6, 29), date(2026, 7, 5))   # 00:30 BST Monday


# ───────────────────────── expanded vs legacy contract, Mon–Sun in UK time across DST, past date-only ─────────────────────────
def _h(title, start=None, d=None, **kw):
    """Title-keyed kind so distinct same-day events in a fixture are not collapsed by dedupe."""
    return ev(kind="HOUSING", title=title, start=start, d=d, **kw)


def _titles(cal):
    return [e["title"] for e in cal["events"]]


def test_legacy_build_week_calendar_is_untouched_by_the_expansion():
    """The original function keeps its original scope (CPI/jobs/GDP only, no PPI/PCE) and its original output keys."""
    legacy_bls = hc.parse_bls_schedule(BLS_HTML)
    legacy_bea = hc.parse_bea_json(BEA_JSON)
    assert {e["kind"] for e in legacy_bls} <= {"CPI", "EMPLOYMENT"}
    assert {e["kind"] for e in legacy_bea} == {"GDP"}                                   # no PCE in the legacy path
    cal = hc.build_week_calendar(NOW, bls_fetch=lambda y: legacy_bls, bea_fetch=lambda: legacy_bea)
    assert set(cal) == {"week_start", "week_end", "events", "errors", "complete"}       # original return shape
    assert set(cal["events"][0]) == {"kind", "title", "detail", "start_utc", "source", "url", "uk_date", "weekday",
                                     "date_label", "uk_time", "uk_tz", "et_time", "et_tz", "past"}


def test_expanded_is_additive_superset_of_legacy_for_the_same_week():
    legacy = hc.build_week_calendar(NOW, bls_fetch=lambda y: hc.parse_bls_schedule(BLS_HTML), bea_fetch=lambda: hc.parse_bea_json(BEA_JSON))
    expanded = hc.build_expanded_week_calendar(NOW, bls_fetch=lambda y: hc.parse_bls_schedule_expanded(BLS_HTML),
                                               bea_fetch=lambda: hc.parse_bea_json_expanded(BEA_JSON))
    key = lambda e: (e["kind"], e["start_utc"])
    assert {key(e) for e in legacy["events"]} <= {key(e) for e in expanded["events"]}
    assert {e["kind"] for e in expanded["events"]} - {e["kind"] for e in legacy["events"]} == {"PPI"}   # the addition


def test_legacy_and_expanded_fetchers_do_not_share_a_failure_back_off():
    def bad(url, **kw):
        raise ConnectionError("nope")
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_bls_events(2026, http_get=bad)                                          # legacy fails -> backs off
    assert hc.fetch_bls_events_expanded(2026, http_get=getter(Resp(BLS_HTML)))           # expanded unaffected


@pytest.mark.parametrize("now,inside,outside", [
    # Autumn: UK clocks go back Sun 25 Oct 2026 01:00 UTC. Week = Mon 19 – Sun 25 Oct.
    (datetime(2026, 10, 21, 10, 0, tzinfo=UTC),
     [datetime(2026, 10, 18, 23, 30, tzinfo=UTC),    # 00:30 BST Monday 19th -> first minute-ish of THIS week
      datetime(2026, 10, 25, 23, 30, tzinfo=UTC)],   # 23:30 GMT Sunday 25th  -> Sunday included
     [datetime(2026, 10, 18, 22, 30, tzinfo=UTC),    # 23:30 BST Sunday 18th  -> previous week
      datetime(2026, 10, 26, 0, 0, tzinfo=UTC)]),    # 00:00 GMT Monday 26th  -> following Monday excluded
    # Spring: UK clocks go forward Sun 29 Mar 2026 01:00 UTC. Week = Mon 23 – Sun 29 Mar.
    (datetime(2026, 3, 25, 10, 0, tzinfo=UTC),
     [datetime(2026, 3, 23, 0, 0, tzinfo=UTC),       # 00:00 GMT Monday 23rd
      datetime(2026, 3, 29, 22, 30, tzinfo=UTC)],    # 23:30 BST Sunday 29th  -> Sunday included
     [datetime(2026, 3, 29, 23, 30, tzinfo=UTC),     # 00:30 BST Monday 30th  -> following Monday excluded
      datetime(2026, 3, 22, 23, 30, tzinfo=UTC)]),   # 23:30 GMT Sunday 22nd  -> previous week
])
def test_monday_to_sunday_boundaries_use_uk_local_dates_across_both_clock_changes(now, inside, outside):
    cal = build([_h(f"in{i}", start=s) for i, s in enumerate(inside)] + [_h(f"out{i}", start=s) for i, s in enumerate(outside)], now)
    assert _titles(cal) == ["in0", "in1"]
    first, last = cal["events"][0]["uk_date"], cal["events"][-1]["uk_date"]
    assert first == cal["week_start"] and last == cal["week_end"] and cal["week_end"].weekday() == 6


def test_dateonly_events_past_ongoing_future_sunday_and_next_monday():
    now = datetime(2026, 11, 18, 10, 0, tzinfo=UTC)                                      # Wednesday; week 16–22 Nov
    cal = build([ev(kind="CONFERENCE", category="CRYPTO", title=t, d=d, **kw) for t, d, kw in [
        ("Alpha monday only", date(2026, 11, 16), {}),
        ("Bravo ended tuesday", date(2026, 11, 12), dict(end_date=date(2026, 11, 17))),   # began last week, over
        ("Charlie ongoing", date(2026, 11, 17), dict(end_date=date(2026, 11, 20))),
        ("Delta friday", date(2026, 11, 20), {}),
        ("Echo sunday", date(2026, 11, 22), {}),
        ("Foxtrot next monday", date(2026, 11, 23), {}),
        ("Golf last week", date(2026, 11, 13), dict(end_date=date(2026, 11, 15))),
    ]], now)
    got = {e["title"]: (e["uk_date"].isoformat(), e["past"]) for e in cal["events"]}
    assert got == {"Alpha monday only": ("2026-11-16", True),
                   "Bravo ended tuesday": ("2026-11-16", True),     # past: kept, clamped to Monday of this week
                   "Charlie ongoing": ("2026-11-18", False),        # ongoing: under today
                   "Delta friday": ("2026-11-20", False),
                   "Echo sunday": ("2026-11-22", False)}            # Sunday included; next Monday and last week excluded


def test_mixed_timed_dateonly_and_past_events_sort_chronologically():
    now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
    cal = build([_h("Fri 09:00", start=datetime(2026, 11, 20, 9, 0, tzinfo=UTC)),
                 _h("Mon date-only", d=date(2026, 11, 16)),
                 _h("Wed 08:00", start=datetime(2026, 11, 18, 8, 0, tzinfo=UTC)),
                 _h("Mon 13:30", start=datetime(2026, 11, 16, 13, 30, tzinfo=UTC)),
                 _h("Wed 15:00", start=datetime(2026, 11, 18, 15, 0, tzinfo=UTC)),
                 _h("Sun 22:00", start=datetime(2026, 11, 22, 22, 0, tzinfo=UTC))], now)
    assert _titles(cal) == ["Mon 13:30", "Mon date-only", "Wed 08:00", "Wed 15:00", "Fri 09:00", "Sun 22:00"]
    assert [e["past"] for e in cal["events"]] == [True, True, True, False, False, False]


def test_one_failing_source_keeps_the_others_and_is_reported_while_past_events_stay():
    now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
    good = [_h("Past release", start=datetime(2026, 11, 17, 13, 30, tzinfo=UTC)), _h("Coming release", start=datetime(2026, 11, 19, 13, 30, tzinfo=UTC))]

    def down():
        raise hc.SourceUnavailable("FOMC schedule could not be loaded (ConnectionError)")
    cal = hc.build_expanded_week_calendar(now, bls_fetch=lambda y: [], bea_fetch=lambda: good,
                                          extra_fetchers={"FOMC": down, "ECB": lambda: []})
    assert _titles(cal) == ["Past release", "Coming release"] and [e["past"] for e in cal["events"]] == [True, False]
    assert set(cal["errors"]) == {hc.SOURCES_BY_KEY["FOMC"].label} and cal["complete"] is False
    assert hc.SOURCES_BY_KEY["ECB"].label in cal["sources_ok"]


def test_render_marks_past_events_and_no_longer_claims_they_drop_off():
    now = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
    cal = build([_h("Past release", start=datetime(2026, 11, 17, 13, 30, tzinfo=UTC)),
                 _h("Coming release", start=datetime(2026, 11, 19, 13, 30, tzinfo=UTC))], now)
    html = hc.render_week_html(cal, PALETTE, "#A0A0A0", now, specs=[])
    assert html.count(">PAST<") == 1 and "opacity" not in html          # marked PAST, but no longer greyed out (white text)
    assert "drop off" not in html

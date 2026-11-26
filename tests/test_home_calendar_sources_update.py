"""Focused tests for: Fed BOM decoding, ONS replacement endpoint, ECB numeric-date page, IPO category,
removal of the Official-sources footer/legend, and white event title/date text.

Fixtures marked LIVE-DERIVED were taken from the real source on 2026-11-18/20:
  * ECB: the structure of https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.*.html (dd/mm/yyyy, then description)
  * ONS: field names from the ONS developer hub migration tables (api.beta.ons.gov.uk/v1/search/releases)
Fixtures marked MODELLED follow third-party descriptions of Nasdaq's IPO-calendar JSON and were NOT fetched live.
"""
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "logic"))
import home_calendar as hc  # noqa: E402

UTC = timezone.utc
PALETTE = {"bg": "#000", "card": "#0a0a0a", "border": "#222", "white": "#FFFFFF", "muted": "#555", "green": "#39FF14",
           "cyan": "#00FFFF", "gold": "#FFD700", "red": "#FF3131", "pink": "#FF1493", "purple": "#A855F7",
           "orange": "#FF5F1F", "blue": "#007FFF"}
NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)          # Wednesday; week Mon 16 – Sun 22 Nov 2026


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    hc._fail_until.clear()
    monkeypatch.delenv("CALENDAR_IPO", raising=False)
    yield
    hc._fail_until.clear()


def _freeze(monkeypatch, when):
    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return when.astimezone(tz) if tz else when.replace(tzinfo=None)
    monkeypatch.setattr(hc, "datetime", Frozen)


class _Resp:
    def __init__(self, js=None, text="", content=None):
        self._js, self.text = js, text
        self.content = content if content is not None else (text.encode("utf-8") if text else b"")

    def raise_for_status(self):
        pass

    def json(self):
        if self._js is None:
            return json.loads(self.text)                  # like requests: fails on a BOM
        return self._js


def _build(events, now=NOW, key="X"):
    return hc.build_expanded_week_calendar(now, bls_fetch=lambda y: [], bea_fetch=lambda: [], extra_fetchers={key: lambda: events})


# ───────────────────────── 1. Federal Reserve: UTF-8 BOM ─────────────────────────
FED_PAYLOAD = {"events": [{"title": "Speech by Chair Powell, Economic Outlook", "days": "19", "month": "2026-11",
                           "time": "12:30 PM", "link": "/newsevents/speech/x.htm", "location": "New York"}]}


def test_fed_json_with_utf8_bom_is_parsed():
    body = b"\xef\xbb\xbf" + json.dumps(FED_PAYLOAD).encode("utf-8")
    resp = _Resp(text=body.decode("utf-8"), content=body)
    with pytest.raises(json.JSONDecodeError):
        resp.json()                                        # reproduces the reported error: "Unexpected UTF-8 BOM"
    evs = hc.fetch_fed_speech_events(http_get=lambda url, **kw: resp)
    assert [e["title"] for e in evs] == ["Speech by Chair Powell, Economic Outlook"]
    assert evs[0]["start_utc"] == datetime(2026, 11, 19, 17, 30, tzinfo=UTC)       # 12:30 ET (EST) = 17:30 UTC, unchanged


def test_fed_json_without_bom_and_with_plain_json_mock_still_works():
    assert len(hc.fetch_fed_speech_events(http_get=lambda url, **kw: _Resp(js=FED_PAYLOAD))) == 1
    body = json.dumps(FED_PAYLOAD).encode("utf-8")
    hc._fail_until.clear()
    assert len(hc.fetch_fed_speech_events(http_get=lambda url, **kw: _Resp(text=body.decode(), content=body))) == 1


# ───────────────────────── 2. ONS: replacement endpoint (api.beta.ons.gov.uk/v1/search/releases) ─────────────────────────
# LIVE-DERIVED field names (ONS developer hub): releases[]; title / uri / release_date at the top level of each item;
# description.cancelled / description.finalised.
ONS_V1 = {"count": 5, "took": 3, "limit": 100, "offset": 0, "releases": [
    {"uri": "/releases/consumerpriceinflationoctober2026", "type": "release", "title": "Consumer price inflation, UK: October 2026",
     "release_date": "2026-11-18T07:00:00.000Z", "description": {"cancelled": False, "finalised": True, "published": False}},
    {"uri": "/releases/gdpmonthlyestimateukseptember2026", "title": "GDP monthly estimate, UK: September 2026",
     "release_date": "2026-11-19T07:00:00.000Z", "description": {"cancelled": False, "finalised": False, "published": False}},
    {"uri": "/releases/labourmarketoverviewukno2026", "title": "Labour market overview, UK: November 2026",
     "release_date": "2026-11-17T07:00:00.000Z", "description": {"cancelled": False, "finalised": True, "published": True}},
    {"uri": "/releases/retailsalesoct2026", "title": "Retail sales, Great Britain: October 2026",
     "release_date": "2026-11-20T07:00:00.000Z", "description": {"cancelled": True, "finalised": True}},
    {"uri": "/releases/household", "title": "Household finances", "release_date": "2026-11-20T07:00:00.000Z", "description": {}}]}


def test_ons_new_response_shape_is_parsed():
    evs = {e["kind"]: e for e in hc.parse_ons_json(ONS_V1)}
    assert set(evs) == {"CPI", "GDP", "EMPLOYMENT"}                                  # cancelled + unrelated excluded
    assert evs["CPI"]["start_utc"] == datetime(2026, 11, 18, 7, 0, tzinfo=UTC) and evs["CPI"]["confirmed"] is True
    assert evs["CPI"]["url"] == "https://www.ons.gov.uk/releases/consumerpriceinflationoctober2026"
    assert evs["GDP"]["start_utc"] is None and evs["GDP"]["confirmed"] is False and evs["GDP"]["event_date"] == date(2026, 11, 19)
    assert evs["EMPLOYMENT"]["importance"] == "MEDIUM" and evs["CPI"]["importance"] == "HIGH" and evs["CPI"]["category"] == "UK"


@pytest.mark.parametrize("now,monday", [(NOW, date(2026, 11, 16)), (datetime(2026, 3, 29, 23, 30, tzinfo=UTC), date(2026, 3, 30))])
def test_ons_is_fetched_from_the_replacement_endpoint_from_monday_of_the_week(monkeypatch, now, monday):
    _freeze(monkeypatch, now)
    seen = {}

    def get(url, **kw):
        seen.update(url=url, params=kw.get("params") or {})
        return _Resp(js=ONS_V1)
    evs = hc.fetch_ons_events(http_get=get)
    assert seen["url"] == "https://api.beta.ons.gov.uk/v1/search/releases" and "/releasecalendar/data" not in seen["url"]
    assert seen["params"]["fromDate"] == monday.isoformat()                          # released-earlier-this-week items included
    assert seen["params"]["toDate"] > seen["params"]["fromDate"] and int(seen["params"]["limit"]) >= 100
    assert {e["kind"] for e in evs} == {"CPI", "GDP", "EMPLOYMENT"}


def test_ons_unexpected_format_is_reported_not_swallowed():
    with pytest.raises(hc.SourceUnavailable):
        hc.parse_ons_json({"unexpected": True})


# ───────────────────────── 3. ECB: dd/mm/yyyy page (LIVE-DERIVED structure) ─────────────────────────
ECB_REAL = """<h1>Schedules for the meetings of the Governing Council and General Council of the ECB</h1>
<dl class="ecb-basicList">
<dt>30/09/2026</dt><dd><div class="title">Governing Council of the ECB: non-monetary policy meeting (in Frankfurt)</div></dd>
<dt>28/10/2026</dt><dd><div class="title">Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 1)</div></dd>
<dt>29/10/2026</dt><dd><div class="title">Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2), followed by press conference</div></dd>
<dt>25/11/2026</dt><dd><div class="title">Governing Council of the ECB: non-monetary policy meeting (in Frankfurt)</div></dd>
<dt>26/11/2026</dt><dd><div class="title">General Council meeting of the ECB in Frankfurt</div></dd>
<dt>16/12/2026</dt><dd><div class="title">Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 1)</div></dd>
<dt>17/12/2026</dt><dd><div class="title">Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2), followed by press conference</div></dd>
<dt>11/10/2028</dt><dd><div class="title">Governing Council of the ECB: monetary policy meeting in Frankfurt</div></dd>
<dt>12/10/2028</dt><dd><div class="title">Governing Council of the ECB: monetary policy meeting in Frankfurt (Day 2), followed by press conference</div></dd>
</dl>"""


def test_ecb_numeric_dates_give_one_decision_per_meeting_on_the_last_day():
    evs = hc.parse_ecb_calendar(ECB_REAL)
    assert [e["start_utc"].astimezone(hc.UK).date() for e in evs] == [date(2026, 10, 29), date(2026, 12, 17), date(2028, 10, 12)]
    e = evs[0]
    assert e["start_utc"] == datetime(2026, 10, 29, 13, 15, tzinfo=UTC)               # 14:15 CET = 13:15 UTC (CET, after 25 Oct)
    assert e["category"] == "EU" and e["kind"] == "RATE_DECISION" and e["importance"] == "HIGH"
    assert e["time_note"] == "standard" and e["confirmed"] is True and e["title"] == "ECB interest-rate decision"
    assert not any(x["start_utc"].astimezone(hc.UK).date() in (date(2026, 9, 30), date(2026, 11, 25), date(2026, 11, 26)) for x in evs)


def test_ecb_numeric_dates_do_not_depend_on_dl_markup():
    plain = re.sub(r"</?(dl|dt|dd)[^>]*>", "", ECB_REAL).replace('<div class="title">', "<p>").replace("</div>", "</p>")
    plain = re.sub(r"(\d\d/\d\d/20\d\d)", r"<p>\1</p>", plain)
    assert len(hc.parse_ecb_calendar(plain)) == 3


def test_ecb_single_day_meeting_without_day_marker_is_kept_when_no_day2_follows():
    html = ("<p>03/02/2029</p><p>Governing Council of the ECB: monetary policy meeting in Frankfurt</p>"
            "<p>24/02/2029</p><p>Governing Council of the ECB: non-monetary policy meeting (virtual)</p>")
    assert [e["start_utc"].astimezone(hc.UK).date() for e in hc.parse_ecb_calendar(html)] == [date(2029, 2, 3)]


def test_ecb_fetch_still_reports_when_the_page_has_no_meetings():
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_ecb_events(http_get=lambda url, **kw: _Resp(text="<html><p>nothing here</p></html>"))


# ───────────────────────── 4. IPO events (MODELLED on Nasdaq's JSON; see module docstring) ─────────────────────────
IPO_JSON = {"data": {
    "upcoming": {"upcomingTable": {"rows": [
        {"dealID": "1-1", "proposedTickerSymbol": "ACCV", "companyName": "Accelevation Holdings Corp.",
         "proposedExchange": "NASDAQ Global Select", "proposedSharePrice": "$20.00-$24.00", "sharesOffered": "30,000,000",
         "expectedPriceDate": "11/20/2026", "dollarValueOfSharesOffered": "$720,000,000"},
        {"dealID": "1-2", "proposedTickerSymbol": "MEGA", "companyName": "Megacorp Inc.", "proposedExchange": "NYSE",
         "proposedSharePrice": "$30.00", "sharesOffered": "50,000,000", "expectedPriceDate": "11/19/2026",
         "dollarValueOfSharesOffered": "$1,500,000,000"},
        {"dealID": "1-3", "proposedTickerSymbol": "TINY", "companyName": "Tiny Micro Ltd", "proposedExchange": "NASDAQ Capital",
         "proposedSharePrice": "$4.00", "sharesOffered": "2,000,000", "expectedPriceDate": "11/20/2026",
         "dollarValueOfSharesOffered": "$8,000,000"},
        {"dealID": "1-4", "proposedTickerSymbol": "NODT", "companyName": "No Date Co", "proposedExchange": "NYSE",
         "proposedSharePrice": "$10.00", "sharesOffered": "20,000,000", "expectedPriceDate": "",
         "dollarValueOfSharesOffered": "$200,000,000"},
        {"dealID": "1-5", "proposedTickerSymbol": "NOVL", "companyName": "No Value Co", "proposedExchange": "NYSE",
         "proposedSharePrice": "", "sharesOffered": "", "expectedPriceDate": "11/21/2026", "dollarValueOfSharesOffered": ""}]}},
    "priced": {"rows": [
        {"dealID": "2-1", "proposedTickerSymbol": "DONE", "companyName": "Done Therapeutics", "proposedExchange": "NASDAQ Global",
         "proposedSharePrice": "$18.00", "sharesOffered": "10,000,000", "pricedDate": "11/17/2026",
         "dollarValueOfSharesOffered": "$180,000,000", "dealStatus": "Priced"}]},
    "filed": {"rows": [{"companyName": "Only Filed Inc", "filedDate": "11/10/2026"}]},
    "withdrawn": {"rows": [{"companyName": "Pulled Inc", "withdrawDate": "11/12/2026"}]}}}


def _ipo():
    return {e["title"].split(" IPO")[0]: e for e in hc.parse_ipo_calendar(IPO_JSON)}


def test_ipo_events_have_company_exchange_dates_and_confirmation_status():
    evs = _ipo()
    assert set(evs) == {"Accelevation Holdings Corp.", "Megacorp Inc.", "Done Therapeutics"}   # small/no-date/no-value/filed/withdrawn omitted
    a = evs["Accelevation Holdings Corp."]
    assert a["category"] == "IPO" and a["kind"] == "IPO" and a["event_date"] == date(2026, 11, 20) and a["start_utc"] is None
    assert a["confirmed"] is False and "expected pricing" in a["title"].lower()               # estimated date, shown as unconfirmed
    assert "ACCV" in a["detail"] and "NASDAQ Global Select" in a["detail"]
    assert "first trade" in a["description"].lower() and "not" in a["description"].lower()     # pricing date is NOT the first trading day
    d = evs["Done Therapeutics"]
    assert d["event_date"] == date(2026, 11, 17) and d["confirmed"] is True and "priced" in d["title"].lower()
    assert evs["Megacorp Inc."]["importance"] == "HIGH" and a["importance"] == "MEDIUM" and d["importance"] == "LOW"


def test_ipo_never_invents_dates_or_shows_unknowns_as_confirmed():
    titles = " ".join(e["title"] for e in hc.parse_ipo_calendar(IPO_JSON))
    assert "No Date Co" not in titles and "No Value Co" not in titles and "Only Filed" not in titles and "Pulled" not in titles
    assert all(e["confirmed"] is (e["title"].lower().endswith("priced")) for e in hc.parse_ipo_calendar(IPO_JSON))


def test_ipo_unexpected_format_is_reported():
    with pytest.raises(hc.SourceUnavailable):
        hc.parse_ipo_calendar({"unexpected": 1})


def test_ipo_fetch_requests_current_and_following_month_and_survives_one_month_failing(monkeypatch):
    _freeze(monkeypatch, datetime(2026, 11, 26, 12, 0, tzinfo=UTC))               # Mon 23 Nov + 21 days reaches December
    urls = []

    def get(url, **kw):
        urls.append((url, kw.get("params") or {}))
        if (kw.get("params") or {}).get("date") == "2026-12":
            raise ConnectionError("down")
        return _Resp(js=IPO_JSON)
    evs = hc.fetch_ipo_events(http_get=get)
    assert [p["date"] for _, p in urls] == ["2026-11", "2026-12"] and all(u.startswith("https://api.nasdaq.com/api/ipo/calendar") for u, _ in urls)
    assert len(evs) == 3                                                         # November still returned
    hc._fail_until.clear()
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_ipo_events(http_get=lambda url, **kw: (_ for _ in ()).throw(ConnectionError("down")))


def test_ipo_source_is_registered_and_can_be_switched_off(monkeypatch):
    assert "IPO" in hc.CATEGORIES and hc.SOURCES_BY_KEY["IPO"].category == "IPO"
    assert hc.SOURCES_BY_KEY["IPO"].link.startswith("https://www.nasdaq.com/")
    assert "IPO" in {s.key for s in hc.enabled_sources()}
    monkeypatch.setenv("CALENDAR_IPO", "0")
    assert "IPO" not in {s.key for s in hc.enabled_sources()}


def test_ipo_events_flow_through_the_week_and_render_with_their_own_category():
    cal = _build(hc.parse_ipo_calendar(IPO_JSON), key="IPO")
    assert [(e["title"].split(" IPO")[0], e["past"]) for e in cal["events"]] == [
        ("Done Therapeutics", True), ("Megacorp Inc.", False), ("Accelevation Holdings Corp.", False)]
    html = hc.render_week_html(cal, PALETTE, "#A0A0A0", NOW)
    assert html.count("STOCK MARKET — IPOs &amp; Major Listings") == 3
    assert "UNCONFIRMED DATE" in html and "CONFIRMED" in html


# ───────────────────────── 5. presentation: footer removed, white title/date text ─────────────────────────
def _mixed_cal():
    past = hc._event("HOUSING", "All Core Devs - Testing (ACDT) #103, November 16, 2026", "", datetime(2026, 11, 16, 14, 0, tzinfo=UTC),
                     "Ethereum core-dev calls", "https://github.com/ethereum/pm/issues/1", category="CRYPTO")
    soon = hc._event("CPI", "US CPI inflation", "for October 2026", datetime(2026, 11, 19, 13, 30, tzinfo=UTC), "BLS", "https://www.bls.gov/x")
    dated = hc._dated_event("CONFERENCE", "Alpha Blockchain Week", date(2026, 11, 20), "Alpha", "https://example.org/a", category="CRYPTO")
    return _build([past, soon, dated])


def test_official_sources_footer_and_legend_are_completely_removed():
    html = hc.render_week_html(_mixed_cal(), PALETTE, "#A0A0A0", NOW)
    for gone in ("Official sources", "Times in UK local time", "US Eastern in brackets", "stay visible, dimmed", "std = publisher",
                 "● HIGH", "● MEDIUM", "● LOW", "✔ confirmed", "◌ unconfirmed date", "BLS release calendar", "see the official sources below"):
        assert gone not in html, gone
    assert "Source: BLS ↗" in html and 'href="https://www.bls.gov/x"' in html          # per-event source links remain
    assert hc.render_week_html(_build([]), PALETTE, "#A0A0A0", NOW).count("official sources") == 0
    assert "Could not confirm this week" in hc.render_week_html(hc.build_expanded_week_calendar(
        NOW, bls_fetch=lambda y: (_ for _ in ()).throw(RuntimeError()), bea_fetch=lambda: []), PALETTE, "#A0A0A0", NOW)


def test_event_title_and_date_text_are_white_for_past_and_upcoming_events():
    html = hc.render_week_html(_mixed_cal(), PALETTE, "#A0A0A0", NOW)
    assert "opacity" not in html                                                      # past events are no longer greyed out
    assert html.count(">PAST<") == 1                                                  # ...but are still marked PAST
    for text in ("All Core Devs - Testing (ACDT) #103, November 16, 2026", "US CPI inflation", "Alpha Blockchain Week"):
        m = re.search(r'<span style="([^"]*)">' + re.escape(text) + "</span>", html)
        assert m and "color:#FFFFFF" in m.group(1), text
    for date_text in ("14:00 GMT", "13:30 GMT", "Time TBC"):                          # event time text (timed + date-only cards)
        m = re.search(r'<span style="([^"]*)">' + re.escape(date_text), html)
        assert m and "color:#FFFFFF" in m.group(1), date_text
    for day in ("Monday 16 Nov", "Thursday 19 Nov", "Friday 20 Nov"):                 # day headings
        m = re.search(r'<div style="([^"]*)">' + day, html)
        assert m and "color:#FFFFFF" in m.group(1), day


def test_existing_visual_structure_is_unchanged():
    html = hc.render_week_html(_mixed_cal(), PALETTE, "#A0A0A0", NOW)
    assert html.count("border-left:") == 3                                            # one card per event, same card style
    assert ">HIGH<" in html and "✔ CONFIRMED" in html                                 # importance badge / status kept
    assert "max-height:760px" in html and "(08:30 EST)" in html                       # scroll area and US Eastern brackets kept

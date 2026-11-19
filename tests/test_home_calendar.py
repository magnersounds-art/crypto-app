"""
test_home_calendar.py — logic/home_calendar.py (no network).

Fixtures are copied from the real official pages (BLS 2026 release calendar, BEA release_dates.json).
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

pytest.importorskip("bs4")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "logic"))
import home_calendar as hc  # noqa: E402

BLS_HTML = """
<table>
<tr><th>Date</th><th>Time</th><th>Release</th></tr>
<tr><td>Wednesday, March 11, 2026</td><td>08:30 AM</td><td><strong>Consumer Price Index</strong> for February 2026</td></tr>
<tr><td>Tuesday, April 28, 2026</td><td>10:00 AM</td><td><strong>Employment Situation of Veterans</strong> for Annual 2025</td></tr>
<tr><td>Friday, October 2, 2026</td><td>08:30 AM</td><td><strong>Employment Situation</strong> for September 2026</td></tr>
<tr><td>Monday, October 12, 2026</td><td></td><td><strong>Columbus Day</strong></td></tr>
<tr><td>Wednesday, October 14, 2026</td><td>08:30 AM</td><td><strong>Consumer Price Index</strong> for September 2026</td></tr>
<tr><td>Wednesday, October 14, 2026</td><td>08:30 AM</td><td><strong>Real Earnings</strong> for September 2026</td></tr>
<tr><td>Wednesday, October 28, 2026</td><td>10:00 AM</td><td><strong>Metropolitan Area Employment and Unemployment (Monthly)</strong> for September 2026</td></tr>
<tr><td>Friday, October 30, 2026</td><td>08:30 AM</td><td><strong>Employment Cost Index</strong> for Third Quarter 2026</td></tr>
<tr><td>Friday, November 6, 2026</td><td>08:30 AM</td><td><strong>Employment Situation</strong> for October 2026</td></tr>
<tr><td>Tuesday, November 10, 2026</td><td>08:30 AM</td><td><strong>Consumer Price Index</strong> for October 2026</td></tr>
<tr><td>Tuesday, November 10, 2026</td><td>08:30 AM</td><td><strong>Consumer Price Index</strong> for October 2026</td></tr>
<tr><td>Wednesday, December 30, 2026</td><td>10:00 AM</td><td><strong>Metropolitan Area Employment and Unemployment (Monthly)</strong> for November 2026</td></tr>
</table>
"""

BEA_JSON = {
    "U.S. International Trade in Goods and Services": {"release_dates": ["2026-11-04T13:30:00+00:00"]},
    "Gross Domestic Product": {"release_dates": [
        "2026-09-30T12:30:00+00:00", "2026-10-29T12:30:00+00:00", "2026-10-29T12:30:00+00:00",
        "2026-11-25T13:30:00+00:00"]},
    "Personal Income and Outlays": {"release_dates": ["2026-10-29T12:30:00+00:00"]},
    "file_last_updated": "2026-10-22T12:48:27.656675",
}


def utc(y, m, d, h=0, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _reset_backoff():
    hc._fail_until.clear()
    yield
    hc._fail_until.clear()


def bls():
    return hc.parse_bls_schedule(BLS_HTML)


def bea():
    return hc.parse_bea_json(BEA_JSON)


# ── parsing ───────────────────────────────────────────────────────────────────
def test_bls_only_cpi_and_employment_situation():
    ev = bls()
    assert {e["kind"] for e in ev} == {"CPI", "EMPLOYMENT"}
    details = [(e["kind"], e["detail"]) for e in ev]
    assert ("EMPLOYMENT", "for September 2026") in details
    # excluded: Veterans, Real Earnings, ECI, metro area, holiday (no time)
    assert len(ev) == 5                                   # Mar CPI, Oct jobs, Oct CPI, Nov jobs, Nov CPI (dup removed)


def test_bls_duplicate_rows_collapse():
    assert sum(1 for e in bls() if e["kind"] == "CPI" and e["detail"] == "for October 2026") == 1


def test_bea_only_gdp_and_deduped():
    ev = bea()
    assert [e["start_utc"] for e in ev] == [utc(2026, 9, 30, 12, 30), utc(2026, 10, 29, 12, 30), utc(2026, 11, 25, 13, 30)]
    assert all(e["kind"] == "GDP" and e["source"] == "BEA" for e in ev)


def test_parsers_tolerate_garbage():
    assert hc.parse_bls_schedule("<html>nothing here</html>") == []
    assert hc.parse_bea_json({}) == []
    assert hc.parse_bea_json({"Gross Domestic Product": {"release_dates": ["not a date"]}}) == []
    assert hc.parse_bea_json(None) == []


# ── UK time conversion (daylight saving) ─────────────────────────────────────
def _disp(events, kind, detail=None):
    e = next(e for e in events if e["kind"] == kind and (detail is None or e["detail"] == detail))
    return hc.to_display(e, utc(2026, 1, 1))


def test_us_edt_uk_bst_both_summer_time():
    d = _disp(bls(), "EMPLOYMENT", "for September 2026")             # Fri 2 Oct: 08:30 EDT
    assert (d["uk_time"], d["uk_tz"], d["et_time"], d["et_tz"]) == ("13:30", "BST", "08:30", "EDT")


def test_us_edt_uk_gmt_mismatch_week_late_october():
    d = _disp(bea(), "GDP")                                           # Thu 29 Oct: UK on GMT, US still EDT
    assert hc.to_display(bea()[1], utc(2026, 1, 1))["uk_time"] == "12:30"
    assert hc.to_display(bea()[1], utc(2026, 1, 1))["uk_tz"] == "GMT"
    assert hc.to_display(bea()[1], utc(2026, 1, 1))["et_tz"] == "EDT"
    assert d["kind"] == "GDP"


def test_both_winter_time_after_us_clocks_change():
    d = _disp(bls(), "EMPLOYMENT", "for October 2026")                # Fri 6 Nov: 08:30 EST = 13:30 GMT
    assert (d["uk_time"], d["uk_tz"], d["et_tz"]) == ("13:30", "GMT", "EST")


def test_march_mismatch_us_dst_before_uk_dst():
    d = _disp(bls(), "CPI", "for February 2026")                      # Wed 11 Mar: US EDT, UK still GMT
    assert (d["uk_time"], d["uk_tz"], d["et_tz"]) == ("12:30", "GMT", "EDT")


# ── week logic ────────────────────────────────────────────────────────────────
def test_week_bounds_monday_to_sunday():
    s, e = hc.week_bounds(utc(2026, 10, 28, 10))                      # Wednesday
    assert (s.isoformat(), e.isoformat()) == ("2026-10-26", "2026-11-01")
    s, e = hc.week_bounds(utc(2026, 11, 1, 23, 0))                    # Sunday evening still same week
    assert s.isoformat() == "2026-10-26"
    s, e = hc.week_bounds(utc(2026, 11, 2, 0, 5))                     # Monday starts the next
    assert s.isoformat() == "2026-11-02"


def _cal(now):
    return hc.build_week_calendar(now, bls_fetch=lambda y: bls(), bea_fetch=lambda: bea())


def test_current_week_shows_only_gdp_this_week():
    cal = _cal(utc(2026, 10, 28, 10))
    assert [(e["kind"], e["weekday"], e["uk_time"], e["uk_tz"]) for e in cal["events"]] == [("GDP", "Thursday", "12:30", "GMT")]
    assert cal["complete"] and not cal["errors"]
    assert cal["events"][0]["past"] is False


def test_week_with_cpi():
    cal = _cal(utc(2026, 11, 9, 8))
    assert [(e["kind"], e["weekday"], e["uk_time"]) for e in cal["events"]] == [("CPI", "Tuesday", "13:30")]


def test_week_with_jobs_report_and_past_flag():
    cal = _cal(utc(2026, 11, 6, 15))                                   # Friday after the release
    assert [(e["kind"], e["weekday"]) for e in cal["events"]] == [("EMPLOYMENT", "Friday")]
    assert cal["events"][0]["past"] is True


def test_week_with_no_relevant_releases_is_complete_and_empty():
    cal = _cal(utc(2026, 10, 19, 9))                                   # 19-25 Oct: only metro/State releases etc.
    assert cal["events"] == [] and cal["complete"] is True


def test_sunday_included_monday_excluded():
    evs = [hc._event("GDP", "US GDP", "", utc(2026, 11, 1, 23, 0), "BEA", "u"),
           hc._event("GDP", "US GDP", "", utc(2026, 11, 2, 0, 0), "BEA", "u")]
    cal = hc.build_week_calendar(utc(2026, 10, 28, 10), bls_fetch=lambda y: [], bea_fetch=lambda: evs)
    assert [e["uk_date"].isoformat() for e in cal["events"]] == ["2026-11-01"]


def test_year_boundary_week_requests_both_years():
    seen = []
    hc.build_week_calendar(utc(2026, 12, 30, 9), bls_fetch=lambda y: seen.append(y) or [], bea_fetch=lambda: [])
    assert seen == [2026, 2027]


def test_rolls_over_with_the_week():
    assert _cal(utc(2026, 10, 28, 10))["events"][0]["kind"] == "GDP"
    assert _cal(utc(2026, 11, 3, 10))["events"][0]["kind"] == "EMPLOYMENT"     # next week, same raw data


# ── failures ──────────────────────────────────────────────────────────────────
def test_one_source_down_other_still_shown_and_not_complete():
    def boom(y):
        raise hc.SourceUnavailable("BLS schedule could not be loaded (ConnectionError)")
    cal = hc.build_week_calendar(utc(2026, 10, 28, 10), bls_fetch=boom, bea_fetch=lambda: bea())
    assert [e["kind"] for e in cal["events"]] == ["GDP"]
    assert set(cal["errors"]) == {"BLS"} and cal["complete"] is False


def test_both_down_reports_both_and_no_events():
    def boom(*a):
        raise RuntimeError("x")
    cal = hc.build_week_calendar(utc(2026, 10, 28, 10), bls_fetch=boom, bea_fetch=boom)
    assert cal["events"] == [] and set(cal["errors"]) == {"BLS", "BEA"} and cal["complete"] is False


class _Resp:
    def __init__(self, text="", data=None, status=200):
        self.text, self._d, self.status_code = text, data, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._d


def test_fetch_uses_official_urls_and_user_agent():
    calls = []

    def get(url, headers=None, timeout=None):
        calls.append((url, headers))
        return _Resp(text=BLS_HTML) if "bls.gov" in url else _Resp(data=BEA_JSON)
    assert hc.fetch_bls_events(2026, http_get=get)
    assert hc.fetch_bea_events(http_get=get)
    assert calls[0][0] == "https://www.bls.gov/schedule/2026/home.htm"
    assert calls[1][0] == "https://apps.bea.gov/API/signup/release_dates.json"
    assert all("User-Agent" in h for _, h in calls)


def test_failed_fetch_raises_then_backs_off_without_hammering():
    n = {"calls": 0}

    def get(url, headers=None, timeout=None):
        n["calls"] += 1
        return _Resp(status_code=403)
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_bls_events(2026, http_get=get)
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_bls_events(2026, http_get=get)
    assert n["calls"] == 1                                             # second call short-circuited by back-off


def test_unreadable_page_is_a_failure_not_an_empty_calendar():
    with pytest.raises(hc.SourceUnavailable):
        hc.fetch_bls_events(2026, http_get=lambda *a, **k: _Resp(text="<html>blocked</html>"))


# ── real published 2026 data (copied from the official BLS page and BEA feed on 28 Oct 2026) ──────────────
REAL_BLS_2026 = {
    "CPI": ["2026-01-13", "2026-02-13", "2026-03-11", "2026-04-10", "2026-05-12", "2026-06-10",
            "2026-07-14", "2026-08-12", "2026-09-11", "2026-10-14", "2026-11-10", "2026-12-10"],
    "EMPLOYMENT": ["2026-01-09", "2026-02-11", "2026-03-06", "2026-04-03", "2026-05-08", "2026-06-05",
                   "2026-07-02", "2026-08-07", "2026-09-04", "2026-10-02", "2026-11-06", "2026-12-04"],
}
REAL_BEA_GDP_2026 = ["2026-01-22T13:30:00+00:00", "2026-02-20T13:30:00+00:00", "2026-03-13T12:30:00+00:00",
                     "2026-04-09T12:30:00+00:00", "2026-04-30T12:30:00+00:00", "2026-05-28T12:30:00+00:00",
                     "2026-06-25T12:30:00+00:00", "2026-07-30T12:30:00+00:00", "2026-08-26T12:30:00+00:00",
                     "2026-09-30T12:30:00+00:00", "2026-10-29T12:30:00+00:00", "2026-11-25T13:30:00+00:00",
                     "2026-12-23T13:30:00+00:00"]


def _real_bls_html():
    rows = []
    for kind, label in (("CPI", "Consumer Price Index"), ("EMPLOYMENT", "Employment Situation")):
        for iso in REAL_BLS_2026[kind]:
            d = datetime.strptime(iso, "%Y-%m-%d")
            rows.append(f"<tr><td>{d.strftime('%A, %B')} {d.day}, {d.year}</td><td>08:30 AM</td>"
                        f"<td><strong>{label}</strong> for X</td></tr>")
    rows += ["<tr><td>Friday, October 30, 2026</td><td>08:30 AM</td><td><strong>Employment Cost Index</strong> for Q3</td></tr>",
             "<tr><td>Monday, May 25, 2026</td><td></td><td><strong>Memorial Day</strong></td></tr>"]
    return "<table>" + "".join(rows) + "</table>"


def test_all_real_2026_bls_cpi_and_jobs_dates_parse_at_0830_et():
    ev = hc.parse_bls_schedule(_real_bls_html())
    for kind in ("CPI", "EMPLOYMENT"):
        got = sorted(e["start_utc"].astimezone(hc.ET).strftime("%Y-%m-%d") for e in ev if e["kind"] == kind)
        assert got == REAL_BLS_2026[kind]
        assert all(e["start_utc"].astimezone(hc.ET).strftime("%H:%M") == "08:30" for e in ev if e["kind"] == kind)
    assert len(ev) == 24


def test_all_real_2026_bea_gdp_dates_parse_and_show_0830_et():
    ev = hc.parse_bea_json({"Gross Domestic Product": {"release_dates": REAL_BEA_GDP_2026}})
    assert len(ev) == 13
    assert all(e["start_utc"].astimezone(hc.ET).strftime("%H:%M") == "08:30" for e in ev)    # BEA: 8:30 AM ET all year


def test_real_data_week_of_5_to_11_oct_and_this_week():
    bls_ev = hc.parse_bls_schedule(_real_bls_html())
    gdp_ev = hc.parse_bea_json({"Gross Domestic Product": {"release_dates": REAL_BEA_GDP_2026}})
    cal = hc.build_week_calendar(utc(2026, 10, 14, 9), bls_fetch=lambda y: bls_ev, bea_fetch=lambda: gdp_ev)
    assert [(e["kind"], e["weekday"], e["uk_time"], e["uk_tz"]) for e in cal["events"]] == [("CPI", "Wednesday", "13:30", "BST")]
    cal = hc.build_week_calendar(utc(2026, 10, 28, 9), bls_fetch=lambda y: bls_ev, bea_fetch=lambda: gdp_ev)
    assert [(e["kind"], e["weekday"], e["uk_time"], e["uk_tz"]) for e in cal["events"]] == [("GDP", "Thursday", "12:30", "GMT")]

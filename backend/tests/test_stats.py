from datetime import date

from app import stats
from app.logic import with_computed

TODAY = date(2026, 11, 25)  # Wednesday; its Monday is 2026-11-23


def mk(code, status="Waiting for Reply", applied="2026-11-10", last=None, platform="LinkedIn"):
    return {"app_code": code, "status": status, "platform": platform, "date_applied": applied,
            "last_update_date": last or applied}


def comp(rows, days=21):
    return [with_computed(r, TODAY, days) for r in rows]


def test_overview_counts_and_rates():
    rows = comp([
        mk("1"), mk("2", applied="2026-11-24"),                      # waiting (2nd is this week)
        mk("3", "Rejected"), mk("4", "Under Review"),
        mk("5", "Interview Scheduled"), mk("6", "Offer"),
        mk("7", "Withdrawn"), mk("8", last="2026-11-01", applied="2026-10-20"),  # computed ghosted
    ])
    o = stats.overview(rows, TODAY)
    assert o["total"] == 8
    assert o["this_week"] == 1
    assert o["waiting"] == 2 and o["ghosted"] == 1
    assert o["replies"] == 4 and o["response_rate"] == 0.5  # rejected, review, interview, offer
    assert o["in_progress"] == 2 and o["rejected"] == 1 and o["offers"] == 1


def test_counts_partition_nothing_double_counted():
    rows = comp([mk("1"), mk("2", "Rejected"), mk("3", "Withdrawn"), mk("4", last="2026-10-01", applied="2026-10-01")])
    o = stats.overview(rows, TODAY)
    assert o["waiting"] + o["ghosted"] + o["replies"] + 1 == o["total"]  # +1 withdrawn


def test_empty_data_is_safe():
    assert stats.overview([], TODAY)["response_rate"] == 0.0
    assert stats.charts([], TODAY)["per_week"] == []
    assert stats.avg_days_to_first_reply([])["average"] is None


def test_per_week_is_monday_based_and_fills_gaps():
    rows = comp([mk("1", applied="2026-11-09"), mk("2", applied="2026-11-15"), mk("3", applied="2026-11-24")])
    w = stats.applications_per_week(rows, TODAY)
    assert w == [
        {"week_start": "2026-11-09", "count": 2},   # Mon 9th .. Sun 15th
        {"week_start": "2026-11-16", "count": 0},   # gap week still present
        {"week_start": "2026-11-23", "count": 1},
    ]


def test_funnel_is_monotonic_nonincreasing():
    rows = comp([mk("1"), mk("2", "Rejected"), mk("3", "Interview Scheduled"), mk("4", "Offer")])
    f = [s["count"] for s in stats.funnel(rows)]
    assert f == [4, 3, 2, 1]
    assert f == sorted(f, reverse=True)


def test_by_platform_rate_and_order():
    rows = comp([
        mk("1", platform="Indeed"), mk("2", "Rejected", platform="Indeed"),
        mk("3", "Offer", platform="Bayt"),
        mk("4", platform="LinkedIn"),
    ])
    p = stats.by_platform(rows)
    assert [x["platform"] for x in p] == ["Bayt", "Indeed", "LinkedIn"]
    assert p[1] == {"platform": "Indeed", "total": 2, "replied": 1, "rate": 0.5}


def test_status_breakdown_uses_computed_ghosted_and_skips_zeros():
    rows = comp([mk("1"), mk("2", last="2026-10-01", applied="2026-10-01")])
    assert stats.status_breakdown(rows) == [
        {"status": "Waiting for Reply", "count": 1}, {"status": "Ghosted", "count": 1}]


def test_days_to_first_reply_estimate():
    rows = comp([
        mk("1", "Rejected", applied="2026-11-10", last="2026-11-12"),   # 2
        mk("2", "Offer", applied="2026-11-10", last="2026-11-14"),      # 4
        mk("3", "Under Review", applied="2026-11-10", last="2026-11-13"),  # 3
        mk("4"),                                                           # waiting: ignored
    ])
    r = stats.avg_days_to_first_reply(rows)
    assert r == {"average": 3.0, "median": 3, "sample": 3, "source": "status_estimate"}

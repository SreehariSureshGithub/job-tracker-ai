from datetime import date

from app.logic import (
    build_timeline,
    filter_applications,
    find_duplicates,
    is_ghosted,
    sort_applications,
    with_computed,
)

TODAY = date(2026, 12, 15)


def row(code, status="Waiting for Reply", last="2026-12-10", **kw):
    base = {
        "app_code": code,
        "company": "Acme",
        "role": "AI Engineer",
        "platform": "LinkedIn",
        "status": status,
        "date_applied": "2026-12-01",
        "last_update_date": last,
        "location": None,
        "contact": None,
    }
    return {**base, **kw}


def comp(rows, days=21):
    return [with_computed(r, TODAY, days) for r in rows]


# ---- ghosted -------------------------------------------------------------------------------------------------


def test_ghosted_only_when_waiting_and_old_enough():
    assert is_ghosted(row("A", last="2026-11-24"), TODAY, 21)  # exactly 21 days
    assert not is_ghosted(row("A", last="2026-11-25"), TODAY, 21)  # 20 days
    assert not is_ghosted(row("A", status="Under Review", last="2026-01-01"), TODAY, 21)
    assert not is_ghosted(row("A", status="Rejected", last="2026-01-01"), TODAY, 21)


def test_explicit_ghosted_status_counts():
    assert is_ghosted(row("A", status="Ghosted", last="2026-12-14"), TODAY, 21)


def test_display_status_reflects_computed_ghost():
    r = with_computed(row("A", last="2026-11-01"), TODAY, 21)
    assert r["display_status"] == "Ghosted" and r["status"] == "Waiting for Reply"


# ---- filter / search -----------------------------------------------------------------------------------------


def test_status_filter_uses_computed_ghosted():
    rows = comp([row("A", last="2026-11-01"), row("B", last="2026-12-14")])
    assert [r["app_code"] for r in filter_applications(rows, statuses=["Ghosted"])] == ["A"]
    assert [r["app_code"] for r in filter_applications(rows, statuses=["Waiting for Reply"])] == ["B"]


def test_search_is_case_insensitive_and_all_tokens_must_match():
    rows = comp([row("A", company="Cortex Co.", role="ML Engineer"), row("B", company="Cortexy", role="Designer")])
    assert [r["app_code"] for r in filter_applications(rows, q="cortex ml")] == ["A"]
    assert [r["app_code"] for r in filter_applications(rows, q="CORTEX")] == ["A", "B"]


def test_search_matches_contact_and_app_code():
    rows = comp([row("APP-007", contact="jane@acme.ae")])
    assert filter_applications(rows, q="acme.ae")
    assert filter_applications(rows, q="app-007")


def test_platform_and_date_filters():
    rows = comp(
        [
            row("A", platform="Indeed", date_applied="2026-12-01"),
            row("B", platform="LinkedIn", date_applied="2026-12-05"),
        ]
    )
    assert [r["app_code"] for r in filter_applications(rows, platforms=["Indeed"])] == ["A"]
    assert [r["app_code"] for r in filter_applications(rows, date_from=date(2026, 12, 3))] == ["B"]
    assert [r["app_code"] for r in filter_applications(rows, date_to=date(2026, 12, 3))] == ["A"]


# ---- sort ----------------------------------------------------------------------------------------------------


def test_sort_by_company_is_case_insensitive():
    rows = comp([row("A", company="beta"), row("B", company="Alpha"), row("C", company="Zed")])
    assert [r["company"] for r in sort_applications(rows, "company", False)] == ["Alpha", "beta", "Zed"]
    assert [r["company"] for r in sort_applications(rows, "company", True)] == ["Zed", "beta", "Alpha"]


def test_sort_missing_values_last_in_both_directions():
    rows = comp([row("A", last_update_date=None), row("B", last="2026-12-01"), row("C", last="2026-12-09")])
    assert [r["app_code"] for r in sort_applications(rows, "last_update_date", False)] == ["B", "C", "A"]
    assert [r["app_code"] for r in sort_applications(rows, "last_update_date", True)] == ["C", "B", "A"]


def test_sort_status_follows_pipeline_order():
    rows = comp([row("A", status="Offer"), row("B"), row("C", status="Under Review")])
    assert [r["app_code"] for r in sort_applications(rows, "status", False)] == ["B", "C", "A"]


# ---- duplicates ----------------------------------------------------------------------------------------------


def test_duplicate_detected_ignoring_case_punctuation_and_legal_suffix():
    rows = [row("A", company="Altan", role="Generative AI Engineer")]
    assert find_duplicates(rows, "ALTAN Ltd.", "generative ai engineer")


def test_similar_role_is_duplicate_but_different_role_is_not():
    rows = [row("A", company="Altan", role="Generative AI Engineer")]
    assert find_duplicates(rows, "Altan", "Senior Generative AI Engineer")
    assert not find_duplicates(rows, "Altan", "Accountant")
    assert not find_duplicates(rows, "Other Co", "Generative AI Engineer")


# ---- timeline ------------------------------------------------------------------------------------------------


def test_timeline_hides_actor_only_changes_and_sorts_newest_first():
    activity = [
        {"action": "updated", "actor": "app", "created_at": "2026-11-26T09:00:00+00:00",
         "changes": {"updated_by": {"from": "claude", "to": "app"}}},
        {"action": "updated", "actor": "user", "created_at": "2026-11-27T09:00:00+00:00",
         "changes": {"status": {"from": "Waiting for Reply", "to": "Offer"}, "updated_by": {"from": "app", "to": "user"}}},
        {"action": "created", "actor": "claude", "created_at": "2026-11-25T10:00:00+00:00", "changes": {}},
    ]
    emails = [{"received_at": "2026-11-26T12:00:00+00:00", "classification": "Rejection", "summary": "no", "summary_source": "rules"}]
    tl = build_timeline(activity, emails)
    assert [e["kind"] for e in tl] == ["updated", "email", "created"]
    assert tl[-1]["source"] == "import"  # created by Claude = the initial tracker-sheet import
    assert tl[0]["changes"] == [{"field": "status", "from": "Waiting for Reply", "to": "Offer"}]

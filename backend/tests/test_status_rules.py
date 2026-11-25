import pytest

from app.status_rules import APPLY, REVIEW, SKIP, decide_status, needs_status_actor


def d(current, proposed, *, locked=False, by="app"):
    return decide_status(current, proposed, locked=locked, updated_by=by).action


@pytest.mark.parametrize(
    "current,proposed",
    [
        ("Waiting for Reply", "Under Review"),
        ("Waiting for Reply", "Interview Scheduled"),
        ("Under Review", "Moved to Next Stage"),
        ("Moved to Next Stage", "Interview Scheduled"),
        ("Interview Scheduled", "Offer"),
        ("Ghosted", "Under Review"),  # any real reply overrides Ghosted
    ],
)
def test_advancing_is_applied(current, proposed):
    assert d(current, proposed) == APPLY
    assert d(current, proposed, by="user") == APPLY  # advancing a human-set status is allowed


@pytest.mark.parametrize(
    "current,proposed",
    [
        ("Interview Scheduled", "Under Review"),
        ("Offer", "Moved to Next Stage"),
        ("Moved to Next Stage", "Under Review"),
        ("Under Review", "Under Review"),
    ],
)
def test_never_regresses_a_status(current, proposed):
    assert d(current, proposed, by="user") == SKIP
    assert d(current, proposed, by="claude") == SKIP


def test_no_proposal_is_a_noop():
    assert d("Waiting for Reply", None) == SKIP


def test_locked_rows_are_never_changed_only_suggested():
    assert d("Waiting for Reply", "Interview Scheduled", locked=True) == REVIEW
    assert d("Under Review", "Rejected", locked=True) == REVIEW
    # a stale/redundant suggestion on a locked row is not worth the user's attention
    assert d("Interview Scheduled", "Under Review", locked=True) == SKIP
    assert d("Interview Scheduled", None, locked=True) == SKIP


def test_rejection_applies_to_early_statuses():
    assert d("Waiting for Reply", "Rejected", by="user") == APPLY
    assert d("Under Review", "Rejected", by="claude") == APPLY
    assert d("Moved to Next Stage", "Rejected", by="claude") == APPLY


def test_rejection_after_an_advanced_human_set_status_asks_first():
    assert d("Interview Scheduled", "Rejected", by="user") == REVIEW
    assert d("Interview Scheduled", "Rejected", by="claude") == REVIEW
    assert d("Offer", "Rejected", by="app") == REVIEW  # a rescinded offer is always worth a look
    assert d("Interview Scheduled", "Rejected", by="app") == APPLY  # automation's own earlier call


def test_terminal_statuses_are_left_alone_unless_the_employer_re_engages():
    assert d("Rejected", "Rejected") == SKIP
    assert d("Rejected", "Under Review") == SKIP
    assert d("Withdrawn", "Rejected") == SKIP
    assert d("Rejected", "Interview Scheduled") == REVIEW
    assert d("Withdrawn", "Offer") == REVIEW


def test_needs_status_actor_only_for_rejections_on_advanced_statuses():
    assert needs_status_actor("Interview Scheduled", "Rejected")
    assert needs_status_actor("Offer", "Rejected")
    assert not needs_status_actor("Under Review", "Rejected")
    assert not needs_status_actor("Interview Scheduled", "Offer")

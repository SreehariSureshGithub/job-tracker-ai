"""Spec section 11 test plan, filling the gaps left by the feature tests:

- status precedence (spec 5.4-5.5) checked exhaustively over every status pair, lock and author;
- the Gemini rate limiter (spec 8) unit-tested directly: minute window, daily budget, Los Angeles midnight, DST;
- classifier accuracy on the labelled fixtures, per class (run with -s to see the report).
"""
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.ai_limiter import Limiter, day_start_utc, next_reset_utc
from app.classifier import classify
from app.constants import STATUSES
from app.mail_text import clean_body
from app.status_rules import APPLY, REVIEW, SKIP, TERMINAL, decide_status, rank

# ---- status precedence: every combination ---------------------------------------------------------------------------

PROPOSALS = [None, *STATUSES]
CASES = [(cur, new, locked, by) for cur in STATUSES for new in PROPOSALS for locked in (False, True) for by in ("app", "user", "claude")]


@pytest.mark.parametrize("current,proposed,locked,by", CASES)
def test_status_precedence_invariants(current, proposed, locked, by):
    d = decide_status(current, proposed, locked=locked, updated_by=by)
    assert d.action in (APPLY, REVIEW, SKIP) and d.reason
    if d.action != APPLY:
        return
    assert not locked, "a locked row is never changed by automation"
    assert current not in TERMINAL, "Rejected and Withdrawn are terminal"
    assert proposed != "Ghosted", "automation never writes Ghosted (it is computed)"
    if proposed != "Rejected":
        assert rank(proposed) > rank(current), "automation never moves a status backwards"
    else:
        assert current != "Offer", "an offer is never undone by an automated rejection"
        assert not (by in ("user", "claude") and current == "Interview Scheduled"), "a human-set interview is not overridden"


@pytest.mark.parametrize("reply", ["Under Review", "Moved to Next Stage", "Interview Scheduled", "Offer", "Rejected"])
def test_any_real_reply_overrides_ghosted(reply):
    assert decide_status("Ghosted", reply, locked=False, updated_by="user").action == APPLY


@pytest.mark.parametrize("proposed", [s for s in STATUSES if s != "Waiting for Reply"])
def test_a_locked_row_only_ever_gets_a_suggestion(proposed):
    assert decide_status("Waiting for Reply", proposed, locked=True, updated_by="app").action in (REVIEW, SKIP)


# ---- Gemini rate limiter --------------------------------------------------------------------------------------------


class Clock:
    def __init__(self, at: datetime):
        self.t = at.timestamp()

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


def test_the_minute_window_waits_for_the_oldest_call_to_age_out():
    clock = Clock(datetime(2026, 11, 25, 9, 0, tzinfo=timezone.utc))
    lim = Limiter(rpm=3, rpd=200, clock=clock)
    for _ in range(3):
        assert lim.minute_wait() == 0
        lim.record_call()
        clock.advance(10)
    assert lim.minute_wait() == pytest.approx(30.05)  # first call at t=0 frees up at t=60; now t=30
    clock.advance(30)
    assert lim.minute_wait() == 0


def test_the_daily_budget_counts_every_call_and_resets_at_los_angeles_midnight():
    clock = Clock(datetime(2026, 11, 25, 7, 30, tzinfo=timezone.utc))  # 23:30 the previous day in Los Angeles
    lim = Limiter(rpm=8, rpd=200, clock=clock)
    lim.load_today(199)  # from ai_usage
    assert lim.remaining_today() == 1 and not lim.daily_exhausted()
    lim.record_call()  # failed calls count too
    assert lim.daily_exhausted() and lim.remaining_today() == 0
    clock.advance(31 * 60)  # 00:01 in Los Angeles
    assert not lim.daily_exhausted() and lim.used_today() == 0


def test_a_zero_daily_limit_means_ai_is_off():
    assert Limiter(rpm=8, rpd=0).daily_exhausted()


def test_the_day_boundary_follows_daylight_saving_in_los_angeles():
    # 1 November 2026: clocks go back in Los Angeles, so that day lasts 25 hours.
    noon = datetime(2026, 11, 1, 19, 0, tzinfo=timezone.utc)
    assert day_start_utc(noon) == datetime(2026, 11, 1, 7, 0, tzinfo=timezone.utc)  # midnight PDT
    assert next_reset_utc(noon) == datetime(2026, 11, 2, 8, 0, tzinfo=timezone.utc)  # midnight PST
    summer = datetime(2026, 7, 1, 19, 0, tzinfo=timezone.utc)
    assert next_reset_utc(summer) == datetime(2026, 7, 2, 7, 0, tzinfo=timezone.utc)


# ---- classifier accuracy on the labelled fixtures --------------------------------------------------------------------

FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "emails.json").read_text(encoding="utf-8"))


def classifier_report() -> dict:
    """Rules-only results on the labelled set: what they decide alone must be right; the rest goes to the AI."""
    per = defaultdict(Counter)
    decided = correct = guess_correct = 0
    for fx in FIXTURES:
        r = classify(fx["subject"], clean_body(fx["body"], None), fx["from"])
        c = per[fx["expect"]]
        c["total"] += 1
        guess_correct += r.classification == fx["expect"]
        if r.confident:
            decided += 1
            c["decided"] += 1
            if r.classification == fx["expect"]:
                correct += 1
                c["correct"] += 1
    return {"total": len(FIXTURES), "decided": decided, "correct": correct, "guess_correct": guess_correct, "per_class": per}


def test_classifier_accuracy_report():
    rep = classifier_report()
    print(f"\nlabelled e-mails: {rep['total']}")
    print(f"decided by rules: {rep['decided']} ({rep['decided'] / rep['total']:.0%}), correct: {rep['correct']}/{rep['decided']}")
    print(f"rules' best guess on every e-mail: {rep['guess_correct']}/{rep['total']} ({rep['guess_correct'] / rep['total']:.0%})")
    for cls, c in sorted(rep["per_class"].items()):
        print(f"  {cls:<26} {c['total']:>3} labelled, {c['decided']:>3} decided by rules, {c['correct']:>3} correct")
    assert rep["correct"] == rep["decided"], "rules must never be confident and wrong"
    assert rep["decided"] / rep["total"] >= 0.8
    assert len(rep["per_class"]) >= 6  # the set covers the classes the sync acts on

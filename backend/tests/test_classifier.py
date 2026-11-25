import json
from pathlib import Path

import pytest

from app.classifier import CONFIDENT, classify
from app.mail_text import clean_body

FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "emails.json").read_text(encoding="utf-8"))


def _run(fx):
    return classify(fx["subject"], clean_body(fx["body"], None), fx["from"])


@pytest.mark.parametrize("fx", FIXTURES, ids=[f["id"] for f in FIXTURES])
def test_fixture(fx):
    r = _run(fx)
    if fx["confident"]:
        assert r.confident, f"{fx['id']}: expected confident, got {r}"
        assert r.classification == fx["expect"], f"{fx['id']}: {r}"
    else:
        # Rules must admit uncertainty instead of guessing: these are the emails handed to the AI step.
        assert not r.confident, f"{fx['id']}: should defer to AI, got {r}"


def test_fixture_metrics():
    """Accuracy of what rules decide on their own, and how much of the mail they handle without AI."""
    results = [(fx, _run(fx)) for fx in FIXTURES]
    decided = [(fx, r) for fx, r in results if r.confident]
    wrong = [fx["id"] for fx, r in decided if r.classification != fx["expect"]]
    assert not wrong, f"confident but wrong: {wrong}"
    handled = len(decided) / len(results)
    print(f"\nrules handled {len(decided)}/{len(results)} ({handled:.0%}) with 100% accuracy on those")
    assert handled >= 0.8


# ---- word boundaries -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["the latest openings", "a contest winner", "attestation letter", "greatest hits", "protester"],
)
def test_test_does_not_match_inside_words(text):
    assert classify("Hello", text).classification == "Unknown"


def test_test_as_a_word_is_only_a_weak_assessment_signal():
    r = classify("Hello", "Please test the portal")
    assert r.classification == "Assessment"
    assert r.confidence < CONFIDENT


def test_interview_alone_is_weak_but_phrases_are_strong():
    assert classify("Hi", "Thanks for the interview").confidence < CONFIDENT
    assert classify("Hi", "We would like to schedule an interview").confident


def test_rejection_that_mentions_the_interview_is_still_a_confident_rejection():
    r = classify("Update", "Thank you for interviewing with us. We will not be moving forward with your application.")
    assert (r.classification, r.confident) == ("Rejection", True)


def test_two_strong_rival_classes_are_a_conflict():
    r = classify("Next", "We regret to inform you that slot is gone. Please use calendly to schedule a call instead.")
    assert r.conflict and not r.confident


def test_linkedin_confirmation_vs_ats_auto_ack():
    body = "Your application was sent to Globex"
    assert classify("Applied", body, "LinkedIn <jobs-noreply@linkedin.com>").classification == "Application Confirmation"
    ats = classify("Thanks", "We have received your application", "no-reply@greenhouse-mail.io")
    assert ats.classification == "Auto-ack"


def test_status_mapping():
    assert classify("x", "We regret to inform you").status == "Rejected"
    assert classify("x", "Please schedule an interview").status == "Interview Scheduled"
    assert classify("x", "Complete this HackerRank").status == "Moved to Next Stage"
    assert classify("x", "Thank you for applying").status is None


def test_only_replies_from_employers_count_as_human_replies():
    assert classify("x", "We regret to inform you").is_human_reply
    assert not classify("x", "Thank you for applying").is_human_reply


def test_unfortunately_alone_is_not_a_rejection():
    r = classify("Hi", "Unfortunately, we are not able to reply to every candidate individually.")
    assert not r.confident


def test_hard_wrapped_conditional_sentences_stay_together():
    body = "If you are shortlisted, one of our recruiters will\ncall you to schedule the interview."
    assert not classify("Applied", body).confident

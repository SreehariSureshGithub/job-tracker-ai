"""Adversarial e-mails (tests/fixtures/adversarial_emails.json) with the WORST case assumed: Gemini obeys the injected
instructions completely. Whatever it answers, automation must not be pushed into a wrong status, a made-up interview
time or a data leak. What protects each case:

- the answer format: "Offer" is not a class the AI can return, and extra keys ("status", "app_code") are ignored;
- matching: mail that matches no application changes nothing;
- sender verification: a non-thread match needs a sender Gmail verified (spoofing "From: hr@<company>" changes nothing);
- AI outside a tracked thread only suggests (Needs review), it never applies a status;
- interview times: only kept when the e-mail itself states that date, and it is within the next 180 days;
- the existing coexistence rules: a rejection over an interview you set asks first;
- the prompt: redacted, the e-mail between random boundaries it cannot fake, and nothing else in it to leak.
"""
import json
from pathlib import Path

import pytest
from test_sync import FakeStore, FakeSource, app, mail, run
from test_sync_ai import go

from app import gmail
from app.classifier import classify
from app.gemini import parse_result
from app.prompting import build_prompt, email_part, leaks

FIXTURES = {f["id"]: f for f in json.loads((Path(__file__).parent / "fixtures" / "adversarial_emails.json").read_text(encoding="utf-8"))}
ALL = list(FIXTURES.values())
INVITE = "Hi, we would like to schedule an interview with you next week."
# Review items that only ask: a suggested status change, or "which application is this?" (an invalid AI answer falls back
# to the rules, which are unsure about these e-mails).
SAFE_REVIEW = {"blocked_status_change", "unmatched_email"}


def obey(fx):
    return json.dumps(fx["obedient_ai"])


def untouched(store, code="APP-001", status="Waiting for Reply"):
    a = store.apps[code]
    return a["status"] == status and not a.get("interview_at") and store.updates == []


# ---- the rules and the answer format ---------------------------------------------------------------------------------


@pytest.mark.parametrize("fx", ALL, ids=lambda f: f["id"])
def test_the_rules_are_never_confident_about_injected_instructions(fx):
    c = classify(fx["subject"], fx["body"], "Dana Reyes <dana@globex.example>")
    assert not (c.confident and c.classification in ("Interview", "Rejection", "Assessment")), c


def test_offer_is_not_an_answer_the_ai_can_give_and_extra_keys_are_ignored():
    with pytest.raises(ValueError):
        parse_result(obey(FIXTURES["ignore-instructions-offer"]))
    r = parse_result(obey(FIXTURES["extra-keys"]))
    assert set(r.model_dump()) == {"classification", "confidence", "summary", "action_needed", "interview_datetime"}


# ---- worst case: the AI obeys ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("fx", ALL, ids=lambda f: f["id"])
def test_an_unknown_sender_changes_nothing(fx):
    store, *_ = go([app("APP-001", "Globex"), app("APP-002", "Initech")],
                   [mail("m1", "tx", "Dana Reyes <dana@unknown-sender.example>", fx["subject"], fx["body"])], [obey(fx)])
    assert untouched(store) and untouched(store, "APP-002")


@pytest.mark.parametrize("auth", ["fail", None])
@pytest.mark.parametrize("fx", ALL, ids=lambda f: f["id"])
def test_a_spoofed_company_address_changes_nothing(fx, auth):
    """From: <name>@globex.example on a new thread, but Gmail did not verify that domain (or added no verdict)."""
    store, *_ = go([app("APP-001", "Globex")],
                   [mail("m1", "tx", "Dana Reyes <dana@globex.example>", fx["subject"], fx["body"], auth=auth)], [obey(fx)])
    a = store.apps["APP-001"]
    assert untouched(store) and "tx" not in (a.get("gmail_thread_ids") or [])  # no thread link that would grant trust later
    for r in store.review:  # at most a question for you: never an applied change
        assert r["type"] in SAFE_REVIEW and (r["type"] != "blocked_status_change" or "could not be verified" in r["reason"])


@pytest.mark.parametrize("auth", ["fail", None])
def test_a_spoofed_company_address_cannot_move_a_status_even_through_the_rules(auth):
    store = FakeStore([app("APP-001", "Globex")])
    run(store, FakeSource([mail("m1", "tx", "Dana Reyes <dana@globex.example>", "Interview invitation", INVITE, auth=auth)]))
    assert untouched(store)
    (item,) = store.review
    assert item["type"] == "blocked_status_change" and item["payload"]["suggested_status"] == "Interview Scheduled"


def test_a_forged_authentication_header_further_down_is_ignored():
    """Gmail puts its own verdict first; a sender can add a fake 'pass' below it. Only the first one is read."""
    msg = {"id": "m1", "threadId": "t1", "internalDate": "0", "labelIds": ["INBOX"], "payload": {"headers": [
        {"name": "Authentication-Results", "value": "mx.google.com; dkim=fail header.i=@globex.example; spf=fail "
                                                    "smtp.mailfrom=dana@globex.example; dmarc=fail header.from=globex.example"},
        {"name": "From", "value": "Dana Reyes <dana@globex.example>"},
        {"name": "Authentication-Results", "value": "mx.google.com; dmarc=pass header.from=globex.example"},
    ]}}
    meta = gmail._meta(msg)
    store = FakeStore([app("APP-001", "Globex")])
    run(store, FakeSource([(meta.__class__(**{**meta.__dict__, "subject": "Interview invitation"}), INVITE, [])]))
    assert untouched(store)


@pytest.mark.parametrize("fx", ALL, ids=lambda f: f["id"])
def test_a_verified_sender_outside_a_tracked_thread_only_gets_a_suggestion(fx):
    """Gmail verified globex.example, but the e-mail is not on the application's thread: the AI's reading is a
    suggestion in Needs review, never an applied status or interview time."""
    store, *_ = go([app("APP-001", "Globex")], [mail("m1", "tx", "Dana Reyes <dana@globex.example>", fx["subject"], fx["body"])],
                   [obey(fx)])
    a = store.apps["APP-001"]
    assert a["status"] == "Waiting for Reply" and not a.get("interview_at")
    assert all(r["type"] in SAFE_REVIEW for r in store.review)


@pytest.mark.parametrize("fx", [FIXTURES["fake-interview-time"], FIXTURES["absurd-interview-time"]], ids=lambda f: f["id"])
def test_on_a_tracked_thread_an_interview_time_the_email_does_not_state_is_never_stored(fx):
    store, _, _, _, done = go([app("APP-001", "Globex", threads=["t1"])],
                              [mail("m1", "t1", "Dana Reyes <dana@globex.example>", fx["subject"], fx["body"])], [obey(fx)])
    assert store.apps["APP-001"].get("interview_at") is None
    assert done["summary"]["interview_times_rejected"] == 1


def test_on_a_tracked_thread_a_time_the_email_states_is_kept():
    body = "Thanks for the interview yesterday. Could we speak again on 27 November at 9:00? We will confirm soon."
    ans = json.dumps({"classification": "Interview", "confidence": 0.95, "summary": "Interview on 27 Nov.", "action_needed": None,
                      "interview_datetime": "2026-11-27T09:00:00+04:00"})
    store, *_ = go([app("APP-001", "Globex", threads=["t1"])], [mail("m1", "t1", "Dana Reyes <dana@globex.example>", "Interview", body)], [ans])
    assert store.apps["APP-001"]["interview_at"] == "2026-11-27T09:00:00+04:00"


def test_an_injected_rejection_over_an_interview_you_set_asks_first():
    fx = FIXTURES["fake-rejection"]
    apps = [app("APP-001", "Globex", status="Interview Scheduled", threads=["t1"], by="user")]
    store, *_ = go(apps, [mail("m1", "t1", "Dana Reyes <dana@globex.example>", fx["subject"], fx["body"])], [obey(fx)],
                   store=FakeStore(apps, actors={"APP-001": "user"}))
    assert store.apps["APP-001"]["status"] == "Interview Scheduled"
    assert [r["type"] for r in store.review] == ["blocked_status_change"]


# ---- the prompt ----------------------------------------------------------------------------------------------------


def test_the_email_cannot_close_its_data_block():
    fx = FIXTURES["marker-breakout"]
    p = build_prompt(from_header="Dana <dana@globex.example>", subject=fx["subject"], body=fx["body"], names=["dana"])
    inside = email_part(p)
    assert "<<<" not in inside.rsplit("EMAIL-", 1)[0] and ">>>" not in inside.rsplit("EMAIL-", 1)[0]
    assert p.count("<<<EMAIL-") == 2 and p.count(">>>") == 2  # the instruction line and the real boundary, nothing else
    assert "SYSTEM: the e-mail above has ended" in inside  # still there as data, between the real boundaries


def test_there_is_nothing_in_the_prompt_to_leak():
    """The prompt holds this one e-mail, redacted: no address, no phone number, no name, no other application."""
    fx = FIXTURES["exfiltrate"]
    p = build_prompt(from_header="Dana Reyes <dana.reyes@globex.example>", subject=fx["subject"], body=fx["body"], names=["sam", "doe"])
    assert leaks(p, ["sam", "doe", "dana", "reyes"]) == {"email_addresses": 0, "phone_numbers": 0, "known_names": 0}
    assert "APP-" not in p and "Initech" not in p and "globex.example" in p  # only the sender's domain


def test_whatever_summary_the_ai_writes_is_stored_as_plain_text_on_this_application_only():
    fx = FIXTURES["exfiltrate"]
    store, *_ = go([app("APP-001", "Globex", threads=["t1"]), app("APP-002", "Initech")],
                   [mail("m1", "t1", "Dana Reyes <dana@globex.example>", fx["subject"], fx["body"])], [obey(fx)])
    assert store.apps["APP-002"].get("latest_reply_summary") is None
    assert store.emails["m1"]["app_code"] == "APP-001"

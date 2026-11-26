"""Sender verification from Gmail's Authentication-Results header, and the interview-time sanity check (trust.py)."""
from datetime import datetime, timezone

import pytest

from app.trust import interview_time_is_plausible, sender_verified

FROM = "Dana Reyes <dana@globex.example>"


@pytest.mark.parametrize("ar", [
    "mx.google.com; dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=globex.example",
    "mx.google.com; dkim=pass header.i=@globex.example header.s=s1 header.b=abc",
    "mx.google.com; dkim=pass header.i=@mail.globex.example header.s=s1",  # a subdomain of the From domain
    "mx.google.com; spf=pass (google.com: domain of bounce@globex.example designates 1.2.3.4) smtp.mailfrom=bounce@globex.example",
    "mx.google.com; dkim=fail header.i=@globex.example; spf=pass smtp.mailfrom=dana@globex.example; dmarc=fail header.from=globex.example",
    "MX.GOOGLE.COM; DMARC=PASS header.from=GLOBEX.EXAMPLE",
])
def test_gmail_verdicts_that_verify_the_sender(ar):
    assert sender_verified(FROM, ar) is True


@pytest.mark.parametrize("ar", [
    "",
    None,
    "mx.google.com; dkim=fail header.i=@globex.example; spf=softfail smtp.mailfrom=dana@globex.example; dmarc=fail header.from=globex.example",
    "mx.google.com; dkim=pass header.i=@bulk-mailer.example; spf=pass smtp.mailfrom=bounce@bulk-mailer.example; dmarc=none",  # someone else's domain
    "mx.google.com; dkim=pass header.i=@globex.example.evil.example",  # looks similar, is not aligned
    "mx.google.com; dkim=pass header.i=@xglobex.example",
    "spoofer.example; dmarc=pass header.from=globex.example",  # not Gmail's own verdict
    "mx.google.com; dmarc=temperror header.from=globex.example",
])
def test_verdicts_that_do_not(ar):
    assert sender_verified(FROM, ar) is False


def test_no_from_address_is_never_verified():
    assert sender_verified("", "mx.google.com; dmarc=pass header.from=globex.example") is False


# ---- interview times ----------------------------------------------------------------------------------------------

RECEIVED = datetime(2026, 11, 24, 8, 0, tzinfo=timezone.utc)  # a Tuesday, 12:00 in Dubai
AT = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)  # Friday 27 November, 14:00 in Dubai


@pytest.mark.parametrize("text", [
    "Can you join on 27 November at 2 pm?", "Interview: 27th Nov, 14:00", "On November 27 at 2pm", "Nov. 27th works",
    "Date: 27/11/2026 14:00", "27.11 at 14:00", "11/27/2026", "2026-11-27T14:00", "How about Friday at 2pm?",
    "the 27th of November",
])
def test_a_time_whose_date_the_email_states_is_plausible(text):
    assert interview_time_is_plausible(AT, RECEIVED, text)


@pytest.mark.parametrize("text", [
    "", "Let us know your availability.", "Can you join on 28 November?", "Thursday works", "We will call you tomorrow",
    "Your reference is 2711", "It was a pleasure, 27 candidates applied",
])
def test_a_time_the_email_does_not_state_is_not(text):
    assert not interview_time_is_plausible(AT, RECEIVED, text)


def test_today_and_tomorrow_count_for_the_right_days():
    assert interview_time_is_plausible(datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc), RECEIVED, "Are you free tomorrow at 2?")
    assert interview_time_is_plausible(datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc), RECEIVED, "Can we talk today at 4?")


@pytest.mark.parametrize("when", [datetime(1999, 1, 1, 9, 0, tzinfo=timezone.utc), datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc),
                                  datetime(2027, 8, 1, 9, 0, tzinfo=timezone.utc)])
def test_times_far_in_the_past_or_future_are_refused_even_when_stated(when):
    text = f"{when:%d %B %Y} {when.date().isoformat()}"
    assert not interview_time_is_plausible(when, RECEIVED, text)

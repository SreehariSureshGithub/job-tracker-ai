"""One-time codes are masked; job references, years, salaries and phone numbers are not. Invented text."""
from datetime import timezone

import pytest

from app import gmail
from app.mail_text import find_codes, mask_codes, redact_codes


@pytest.mark.parametrize(
    "text, code",
    [
        ("Your verification code is 482913.", "482913"),
        ("482913 is your Globex verification code", "482913"),
        ("Use the following one-time pass code to verify your identity:\n\n  482913\n\nIt expires in 10 minutes.", "482913"),
        ("Your code is 70215", "70215"),
        ("Enter this code to continue your application:\nQ7K2M9PX", "Q7K2M9PX"),
        ("Copy and paste this code into the security code field:\n\nkTqRzWmB\n\nThen submit.", "kTqRzWmB"),
        ("Your OTP is 123-456", "123-456"),
        ("Use 482913 to confirm your identity.", "482913"),
        ("Your one-time code:\n4 8 2 9 1 3", "4 8 2 9 1 3"),
        ("Your verification code is 2026", "2026"),
    ],
)
def test_codes_are_masked(text, code):
    out = mask_codes(text)
    assert code not in out and "******" in out


@pytest.mark.parametrize(
    "text",
    [
        "Your application for Engineer (Job ID 482913) was received.",
        "Requisition number: 482913. Please keep your reference for the security code step later.",
        "Please verify your identity before the interview on 12 March 2026.",
        "Salary 15000 AED. Call +971 50 123 4567 about the access code policy.",
        "Our postal code: 12345",
        "Confirm your identity for job Analyst - 48213 and check the status later.",
        "Analyst - 48213. Enter your one-time passcode from the next e-mail.",
        "Your verification code will follow. Role: Analyst (48213)",
        "Job code: 482913. Please quote the job code 482913 in your reply.",
        "We reviewed your application in 2026 and will be in touch.",
        "Enter the code of conduct module 101 before joining.",
        "Your verification code has been sent separately. Regards, LinkedIn",
    ],
)
def test_ordinary_numbers_survive(text):
    assert mask_codes(text) == text


def test_every_occurrence_of_a_found_code_is_replaced():
    codes = find_codes("Your verification code is 482913")
    assert redact_codes('<b>482913</b> <a href="https://x.example/v?c=482913">go</a> 14829135', codes) == (
        '<b>******</b> <a href="https://x.example/v?c=******">go</a> 14829135'
    )


def test_mask_handles_empty_text():
    assert mask_codes("") == ""


def test_snippet_comes_from_the_same_response():
    meta = gmail._meta({"id": "a", "threadId": "t", "internalDate": "0", "snippet": "We&#39;d like to talk",
                        "payload": {"headers": []}})
    assert meta.snippet == "We'd like to talk" and meta.received_at.tzinfo == timezone.utc
    assert gmail._meta({"id": "a", "threadId": "t", "payload": {}}).snippet == ""

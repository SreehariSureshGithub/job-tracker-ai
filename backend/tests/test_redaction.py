"""What is left in the text that goes to Gemini: codes, phone numbers, addresses, links and names are masked; what says
which job it is (numbers, dates, pay, postcodes, names of employers in prose) stays. Invented text throughout."""
import pytest

from app.mail_text import clean_body, delivers_a_code, mask_codes
from app.prompting import build_prompt, find_phones, known_names, leaks, redact


@pytest.mark.parametrize("text, code", [
    ("Please confirm your identity: G-482913", "G-482913"),
    ("Use OTP G-482913 to continue.", "G-482913"),
    ("G-482913 is your Globex verification code.", "G-482913"),
    ("Your interview PIN is 7391", "7391"),
    ("Log in to the portal.\nPassword: bR7kQ2mW", "bR7kQ2mW"),
    ("Your temporary password is Harbor-7731.", "Harbor-7731"),
    ("Sign in with this verification code: QXKMTR", "QXKMTR"),
    ("Your password is:\n\nbR7kQ2mW", "bR7kQ2mW"),
])
def test_more_codes_are_masked_and_make_it_a_code_mail(text, code):
    out = mask_codes(text)
    assert code not in out and "******" in out
    assert delivers_a_code(text)


@pytest.mark.parametrize("text", [
    "To reset your password, follow the link we sent.",
    "Forgot your password? Password: reset it from the sign-in page.",
    "Your password is case-sensitive and must be 8-16 characters.",
    "Password: REQUIRED",
    "Our office: 4th Floor, Sector 5, Bengaluru, PIN code: 560001. Please sign in at the desk.",
    "Deliver to PIN code 560001, Pune. Log in to track it.",
    "Job code: ENG-4821. Sign in to see your application.",
    "Access the role: R-48213. Sign in to your account.",
    "Your verification code will follow. Req: JR-48213",
    "Your interview is on 12-01-2026. Verification code: see the next mail.",
    "JR-48213 is your application reference code. Sign in to follow it.",
])
def test_what_is_no_code_stays(text):
    assert mask_codes(text) == text


@pytest.mark.parametrize("text", [
    "Call us on 04/4567890",
    "Mobile: 0501234567/0559876543",
    "M0501234567",
    "Message me: wa.me/971501234567",
    "Message me: https://wa.me/971501234567?text=hi",
    "WhatsApp #9876543210",
    "Call 800 4357",
    "Tel 456 7890",
    "Phone: 456-7890",
    "Reach Dana on ext. 204",
])
def test_more_phone_numbers_are_masked(text):
    out = redact(text, [])
    assert "[phone]" in out and not any(len(part) >= 3 and part.isdigit() for part in out.replace("/", " ").split()), out


@pytest.mark.parametrize("text", [
    "Job ID 4012345678 is closed.",
    "Requisition number: 20261234567",
    "Ref #4012345678",
    "Salary: 15000 - 18000 AED a month",
    "Salary AED 12000000 a year",
    "Experience 2019 - 2026 preferred.",
    "Interview on 2026-11-27 at 14:00, or 27/11/2026.",
    "Office: Sector 5, PIN code 560001",
    "We will call on 12 March 2026.",
    "Call 3 references; 2 rounds by phone in 2026.",
    "Your phone interview 2026 slot, 85% match, 90% score.",
    "Join us at Globex dot matrix printing works.",
    "Write from an @globex.example alias.",
    "Engineer @ Globex.io is hiring; meet @ 10.30",
    "Built with Node.js/React and ASP.NET/C# experience.",
    "Sent by Globex, see www.globex.example",
    "She worked at a dot com company before.",
])
def test_what_says_which_job_stays(text):
    assert redact(text, []) == text


@pytest.mark.parametrize("address", [
    "dana (at) globex (dot) example",
    "dana [at] globex [dot] com",
    "dana.reed at globex dot com",
    "dana%40globex.example",
    "dana @ globex.example",
    "dana@globex",
    "dana.o'reed@globex.example",
    "dana.o\u2019reed@globex.example",
    "dana\uff20globex.example",
])
def test_addresses_however_written(address):
    assert redact(f"Write to {address} today.", []) == "Write to [email] today."


@pytest.mark.parametrize("link", [
    "www.globex.example/a/Zx81kQpT90", "https://globex.example/a/Zx81kQpT90", "globex.example/a/Zx81kQpT90",
    "bit.ly/3xYz9Ab",
])
def test_links_and_their_tokens_are_dropped(link):
    out = redact(f"Open {link} today.", [])
    assert "Zx81" not in out and "3xYz" not in out and "globex.example/" not in out and out.startswith("Open") and out.endswith("today.")


def test_links_without_http_leave_the_cleaned_body_too():
    assert clean_body("Open www.globex.example/a/Zx81kQpT90 today.", None) == "Open today."


def test_nothing_is_left_for_the_leak_check():
    p = build_prompt(from_header="Dana <dana@globex.example>", names=[],
                     subject="Call 800 4357", body="dana (at) globex (dot) example, ext. 204, M0501234567")
    assert leaks(p, []) == {"email_addresses": 0, "phone_numbers": 0, "known_names": 0}
    assert find_phones("Tel 456 7890")


def test_an_address_is_no_display_name():
    to = '"x.dana@globex.example" <x.dana@globex.example>'
    names = known_names(["sam@globex.example"], "Priya Nair <pn@acme.example>", to)
    assert names == ["priya", "nair"] or sorted(names) == ["nair", "priya"]
    assert redact("Visit x.com today.", names) == "Visit x.com today."


def test_pay_talk_does_not_let_a_number_through():
    assert redact("About the salary, ring 9876543210.", []) == "About the salary, ring [phone]."


def test_a_greeting_ends_with_its_line():
    assert redact("Dear Alex\nThank you for applying.", []) == "Dear [name]\nThank you for applying."

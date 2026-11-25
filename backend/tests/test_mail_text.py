from app.mail_text import clean_body, html_to_text, summarize

QUOTED = """Hi Sam,

We would like to schedule a call next week.

Thanks,
Priya

On Tue, 3 Nov 2026 at 10:00, Sam Doe <sam@example.com> wrote:
> I am very interested in the role and my availability is wide open.
> Regards, Sam
"""


def test_quoted_reply_is_removed():
    out = clean_body(QUOTED, None)
    assert "schedule a call" in out
    assert "very interested" not in out
    assert "wrote:" not in out


def test_wrapped_on_wrote_header_is_removed():
    text = "Thanks, see you then.\n\nOn Tue, 3 Nov 2026 at 10:00, Sam Doe\n<sam@example.com> wrote:\nOriginal text here that must go"
    out = clean_body(text, None)
    assert "see you then" in out and "Original text" not in out


def test_outlook_original_message_block_is_removed():
    out = clean_body("Sure, Friday works.\n\n-----Original Message-----\nFrom: Sam\nSent: Monday\nOld stuff", None)
    assert out == "Sure, Friday works."


def test_signature_delimiter_and_mobile_footers_are_removed():
    assert clean_body("Confirmed.\n-- \nPriya Nair\nHead of Talent\n+971 50 000 0000", None) == "Confirmed."
    assert clean_body("Confirmed.\n\nSent from my iPhone", None) == "Confirmed."


def test_html_is_converted_and_gmail_quote_blocks_dropped():
    html = (
        "<html><head><style>p{color:red}</style></head><body><p>Unfortunately we are <b>not moving forward</b>.</p>"
        "<blockquote>my old message with availability</blockquote><script>alert(1)</script></body></html>"
    )
    out = clean_body(None, html)
    assert out == "Unfortunately we are not moving forward ." or "not moving forward" in out
    assert "old message" not in out and "alert" not in out and "color" not in out


def test_urls_and_unsubscribe_footers_are_dropped():
    text = "Line one.\nLine two.\nLine three.\nTo unsubscribe click https://x.example/u?id=1\nignored tail"
    out = clean_body(text, None)
    assert "http" not in out and "ignored tail" not in out


def test_html_to_text_survives_broken_markup():
    assert "hello" in html_to_text("<p>hello <b>world")


def test_summary_skips_greeting_and_takes_first_two_sentences():
    clean = "Hi Sam,\n\nThanks for your time on Tuesday. We have decided to move ahead with other candidates. Best of luck."
    assert summarize(clean) == "Thanks for your time on Tuesday. We have decided to move ahead with other candidates."


def test_summary_is_capped():
    s = summarize("This is a rather long sentence " + "word " * 100 + ".")
    assert len(s) <= 280 and s.endswith("…")


def test_summary_of_empty_body_is_empty():
    assert summarize("") == ""


def test_separator_lines_are_removed_from_body_and_summary():
    """Real case: a rejection whose summary began with a row of dashes."""
    raw = "-------------------------------------------------------------------------------\nThank you so much for your interest in the Forward Deployed Engineer role at Acme.\n=====\nWe will not be moving forward."
    out = clean_body(raw, None)
    assert "---" not in out and "===" not in out
    assert summarize(out).startswith("Thank you so much")
    assert summarize("-------------------------------------------------------------------------------") == ""

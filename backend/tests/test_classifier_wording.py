"""Rejection wording (brief fault 7): contractions, both apostrophes, and thanks for applying in the same mail."""
import pytest

from app.classifier import classify

THANKS = "Thank you for applying for the Data Engineer position. "


@pytest.mark.parametrize("sentence", [
    "We won't be moving forward with your application.", "We won’t be moving forward with your application.",
    "We wont be progressing with your application.", "We won't be progressing your application any further.",
    "We will not be moving your application forward.", "We aren't proceeding with your application.",
    "We have therefore decided not to pursue your application at this time.", "We've decided not to take your application further.",
    "Unfortunately, you have not been successful on this occasion.", "Your application was unsuccessful.",
    "We have chosen to go ahead with other applicants.", "You are no longer under consideration.",
    "We will not be able to offer you a place on the team.", "The role has now been filled.",
])
def test_a_refusal_beats_thank_you_for_applying(sentence):
    r = classify("Your application", THANKS + sentence, "talent@globex.example")
    assert (r.classification, r.confident) == ("Rejection", True)


@pytest.mark.parametrize("sentence", [
    "Unfortunately we cannot reply to every applicant, but we will contact you if you are shortlisted.",
    "We won't be able to share feedback before the closing date.",
    "If your application is not successful, we will keep your CV on file.",
    "If we won't be moving forward, you will hear from us within two weeks.",
    "We've received your application and will not take long to review it.",
    "See how you rank among other applicants.",
])
def test_an_acknowledgement_stays_an_acknowledgement(sentence):
    r = classify("Your application", THANKS + sentence, "talent@globex.example")
    assert (r.classification, r.confident) == ("Auto-ack", True)

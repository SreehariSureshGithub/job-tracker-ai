from app.matcher import (
    build_index,
    domain_label,
    is_platform_sender,
    match_email,
    norm_company,
    prefilter,
)


def app(code, company, role="AI Engineer", threads=(), contact=None, status="Waiting for Reply"):
    return {
        "app_code": code, "company": company, "role": role, "gmail_thread_ids": list(threads),
        "contact": contact, "status": status,
    }


APPS = [
    app("APP-001", "Careem", "Data Scientist", threads=["t-careem"], contact="Nour <nour@careem.com>"),
    app("APP-002", "Acme Robotics LLC", "ML Engineer", contact="talent@acme-robotics.example"),
    app("APP-003", "Globex", "AI Engineer"),
    app("APP-004", "Globex", "Data Analyst"),
    app("APP-005", "Initech FZ-LLC", "Backend Engineer", status="Rejected"),
]
IDX = build_index(APPS)


def test_normalisation_drops_legal_suffixes():
    assert norm_company("Acme Robotics LLC") == "acme robotics"
    assert norm_company("Initech FZ-LLC") == "initech"
    assert norm_company("The Globex Group Ltd.") == "globex"


def test_domain_label_handles_compound_tlds():
    assert domain_label("talent.careem.com") == "careem"
    assert domain_label("jobs.acme.co.uk") == "acme"
    assert domain_label("globex.ae") == "globex"


def test_platform_senders():
    for d in ("mail.linkedin.com", "indeed.com", "us.workablemail.com", "jobs.teamtailor.com", "x.myworkday.com", "bayt.com"):
        assert is_platform_sender(d), d
    assert not is_platform_sender("globex.example")
    assert not is_platform_sender("notlinkedin.com")


# ---- pre-filter ------------------------------------------------------------------------------------------------


def test_prefilter_keeps_tracked_threads_contacts_platforms_and_company_domains():
    assert prefilter(IDX, "t-careem", "random@elsewhere.example") == "thread"
    assert prefilter(IDX, "x", "Nour <nour@careem.com>") == "contact"
    assert prefilter(IDX, "x", "Someone <hr@careem.com>") == "contact"  # same domain as a tracked contact
    assert prefilter(IDX, "x", "jobs-noreply@linkedin.com") == "platform"
    assert prefilter(IDX, "x", "hr@globex.example") == "company-domain"


def test_prefilter_drops_everything_else():
    assert prefilter(IDX, "x", "deals@shop.example") is None
    assert prefilter(IDX, "x", "friend@gmail.com") is None
    assert prefilter(IDX, "x", "") is None


# ---- matching --------------------------------------------------------------------------------------------------


def test_thread_match_wins():
    m = match_email(IDX, "t-careem", "unknown@x.example", "Hello", "body")
    assert (m.app_code, m.method) == ("APP-001", "thread")


def test_contact_email_and_domain_match():
    assert match_email(IDX, "n", "nour@careem.com", "Hi", "b").method == "contact_email"
    assert match_email(IDX, "n", "other@careem.com", "Hi", "b").method == "contact_domain"


def test_company_from_sender_domain():
    m = match_email(IDX, "n", "HR <hr@acme-robotics.example>", "Hello", "b")
    assert (m.app_code, m.method) == ("APP-002", "contact_domain")  # contact on the same domain
    m = match_email(IDX, "n", "HR <hr@initech.example>", "Hello", "b")
    assert (m.app_code, m.method) == ("APP-005", "company_domain")


def test_company_in_subject_via_platform_mailer():
    m = match_email(IDX, "n", "jobs-noreply@linkedin.com", "Your application was sent to Acme Robotics", "b")
    assert (m.app_code, m.method) == ("APP-002", "company_text")


def test_company_in_subject_is_word_bounded_and_near_misses_are_only_weak():
    # "Careemo" is not Careem: at best a weak suggestion, never an exact match the sync would act on.
    m = match_email(IDX, "n", "x@mailer.example", "News from Careemo", "b")
    assert m.method == "company_fuzzy" and m.weak


def test_same_company_two_roles_is_disambiguated_by_role_words():
    m = match_email(IDX, "n", "hr@globex.example", "Interview for the Data Analyst position", "b")
    assert (m.app_code, m.method) == ("APP-004", "company_domain")


def test_same_company_two_roles_without_a_clue_is_ambiguous_not_guessed():
    m = match_email(IDX, "n", "hr@globex.example", "Next steps", "b")
    assert m.app_code is None and m.ambiguous and set(m.candidates) == {"APP-003", "APP-004"}


def test_an_open_application_beats_a_closed_one_at_the_same_company():
    apps = [app("A1", "Hooli", status="Rejected"), app("A2", "Hooli", role="Platform Lead")]
    m = match_email(build_index(apps), "n", "hr@hooli.example", "Hello", "b")
    assert m.app_code == "A2"


def test_company_named_only_in_body_is_a_weak_match():
    m = match_email(IDX, "n", "someone@mailer.example", "Hello", "I saw your application to Careem last week")
    assert (m.app_code, m.method, m.weak) == ("APP-001", "company_body", True)


def test_no_match():
    m = match_email(IDX, "n", "x@mailer.example", "Hello", "nothing relevant")
    assert (m.app_code, m.method) == (None, "none") and not m.ambiguous


def test_typo_in_company_name_is_a_weak_suggestion():
    m = match_email(IDX, "n", "x@mailer.example", "Update from Acme Robotcs", "b")
    assert (m.app_code, m.method, m.weak) == ("APP-002", "company_fuzzy", True)


# ---- noise pre-filter and role matching (real cases from the first live sync) ----------------------------------


def test_prefilter_drops_job_alert_and_marketing_senders_even_from_a_platform():
    for sender, subject in [
        ("jobalerts-noreply@linkedin.com", "Nimbus Staffing | Managed Services"),
        ("donotreply@jobalert.indeed.com", "AI Engineer - Junior at Datacore"),
        ("donotreply@match.indeed.com", "AI Integration Specialist at Action Builders"),
        ("meera@updates.careerhub.example", "have you registered for the hackathon"),
        ("jobs-noreply@linkedin.com", "Sam, apply now to 'AI Application Development Engineer'"),
        ("jobs-noreply@linkedin.com", "Globex is hiring"),
        ("jobs-noreply@linkedin.com", "Engineering jobs in Dubai"),
    ]:
        assert prefilter(IDX, "x", sender, subject) is None, (sender, subject)


def test_prefilter_still_keeps_genuine_platform_mail_and_tracked_threads():
    assert prefilter(IDX, "x", "jobs-noreply@linkedin.com", "Sam, your application was sent to Careem") == "platform"
    assert prefilter(IDX, "t-careem", "jobalerts-noreply@linkedin.com", "anything") == "thread"
    assert prefilter(IDX, "x", "Nour <nour@careem.com>", "we are hiring") == "contact"  # exact tracked contact


def test_role_matching():
    from app.matcher import role_matches

    assert role_matches("AI Engineer", "Your application to AI Engineer at AceNode")
    assert role_matches("Senior Data Scientist", "Application received: Data Scientist (Senior)")
    assert not role_matches("AI Engineer", "Your application to Head of Digital Marketing at Confidentiel")
    assert not role_matches("Machine Learning Engineer", "Backend Engineer opening")
    assert not role_matches("", "anything")  # nothing to verify against

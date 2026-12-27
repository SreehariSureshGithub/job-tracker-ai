"""The mail export against a fake Gmail, writing to tmp_path. Every company, person and address is invented."""
import base64
import csv
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.gmail import MailRef
from scripts import export_mail as ex

OWNER = "owner@example.com"
AT = datetime.fromisoformat("2026-11-20T09:00:00+04:00")


def b64(s):
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def raw(mid, frm, subject, text="", *, html=None, thread=None, to=OWNER, cc="", at=AT, labels=("INBOX",), files=(),
        snippet=None):
    parts = [{"mimeType": "text/plain", "body": {"data": b64(text)}}]
    if html is not None:
        parts.append({"mimeType": "text/html", "body": {"data": b64(html)}})
    parts += [{"mimeType": "application/pdf", "filename": f, "body": {"attachmentId": "x"}} for f in files]
    headers = [("From", frm), ("To", to), ("Cc", cc), ("Subject", subject), ("Authentication-Results", "mx; dkim=pass")]
    return {
        "id": mid, "threadId": thread or f"t-{mid}", "internalDate": str(int(at.timestamp() * 1000)),
        "labelIds": list(labels), "snippet": text[:100] if snippet is None else snippet,
        "payload": {"mimeType": "multipart/mixed", "headers": [{"name": n, "value": v} for n, v in headers if v],
                    "parts": parts},
    }


class FakeGmail:
    def __init__(self, *messages):
        self.messages = {m["id"]: m for m in messages}
        self.queries, self.fetched = [], []

    def list_refs(self, query):
        self.queries.append(query)
        if query.startswith("before:"):
            return []
        return [MailRef(m["id"], m["threadId"]) for m in self.messages.values()]

    def fetch_raw(self, ids):
        self.fetched += ids
        return {i: self.messages[i] for i in ids if i in self.messages}


def export(source, out):
    return ex.export(source, out, own_address=OWNER, log=lambda *_: None)


def saved(out):
    return {p.stem: (p.parent.name, json.loads(p.read_text(encoding="utf-8"))) for p in out.glob("*/*.json")}


def index(out):
    with (out / "index.csv").open(encoding="utf-8", newline="") as f:
        return {r["id"]: r for r in csv.DictReader(f)}


# ---- where it may write ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("inside", [ex.REPO, ex.REPO / "backend" / "mail", ex.REPO / "backend" / ".." / "x"])
def test_refuses_a_folder_inside_the_repository(inside):
    with pytest.raises(SystemExit):
        ex.safe_out_folder(str(inside))


def test_refuses_a_link_that_leads_into_the_repository(tmp_path):
    link = tmp_path / "innocent"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(ex.REPO / "backend"), str(link))
    else:
        link.symlink_to(ex.REPO / "backend", target_is_directory=True)
    try:
        with pytest.raises(SystemExit):
            ex.safe_out_folder(str(link / "mail"))
    finally:
        os.rmdir(link) if os.name == "nt" else link.unlink()


def test_accepts_a_folder_outside_and_dots_that_leave_the_repository(tmp_path):
    assert ex.safe_out_folder(str(tmp_path / "mail")) == (tmp_path / "mail").resolve()
    assert ex.safe_out_folder(str(ex.REPO / ".." / "elsewhere")) == (ex.REPO.parent / "elsewhere").resolve()


def test_the_command_refuses_before_touching_gmail(monkeypatch):
    monkeypatch.setattr(ex, "get_credentials", lambda *a: pytest.fail("Gmail was reached"))
    with pytest.raises(SystemExit):
        ex.main(["--out", str(ex.REPO / "mail")])


def test_out_is_required():
    with pytest.raises(SystemExit):
        ex.main([])


# ---- what is kept ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reason, frm, subject, text",
    [
        ("bank", "alerts@globexbank.example", "Transaction alert", "Your debit card was used."),
        ("bank", "noreply@globexbank.example", "Your credit card application", "Apply today."),
        ("payment", "billing@shop.example", "Your receipt from Shop", "Thank you."),
        ("payment", "messages-noreply@linkedin.com", "Your payment receipt", "Premium."),
        ("password_reset", "no-reply@globex.myworkday.com", "Reset your password", "Click to reset."),
        ("account_security", "no-reply@accounts.example", "Security alert", "New sign-in on your account."),
        ("account_security", "security-noreply@linkedin.com", "Your verification code", "Your code is 482913."),
        ("account_security", "no-reply@shop.example", "Your one-time code", "Your code is 482913."),
    ],
)
def test_bank_payment_password_and_security_mail_is_counted_and_never_written(tmp_path, reason, frm, subject, text):
    result = export(FakeGmail(raw("a", frm, subject, text)), tmp_path)
    assert result["skipped"] == {reason: 1} and saved(tmp_path) == {}
    assert subject not in (tmp_path / "skipped.json").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "frm, subject",
    [
        ("careers@globexbank.example", "Your application for Payments Analyst"),
        ("no-reply@globex.fa.ocs.oraclecloud.com", "Your application was received"),
        ("indeedapply@indeed.com", "Indeed Application: Accounts Payable Invoice Clerk"),
    ],
)
def test_job_mail_that_mentions_money_is_kept(tmp_path, frm, subject):
    export(FakeGmail(raw("a", frm, subject, "We received it.")), tmp_path)
    assert saved(tmp_path)["a"][0] != "other"


@pytest.mark.parametrize("sender", ["no-reply@globex.fa.ocs.oraclecloud.com", "careers@initech.example"])
def test_a_hiring_systems_one_time_code_is_job_mail_and_masked_everywhere(tmp_path, sender):
    msg = raw("a", sender, "482913 is your one-time pass code", "Use this code to verify your identity: 482913",
              html="<p>Your code</p><h1>482913</h1><a href='https://x.example/c?otp=482913'>continue</a>",
              snippet="482913 expires in 10 minutes")
    export(FakeGmail(msg), tmp_path)
    split, rec = saved(tmp_path)["a"]
    assert split in ("dev", "holdout")
    assert "482913" not in json.dumps(rec) and "******" in rec["headers"]["Subject"] and "******" in rec["html"]
    assert "482913" not in (tmp_path / "index.csv").read_text(encoding="utf-8")


def test_a_code_split_over_table_cells_does_not_survive_in_the_markup(tmp_path):
    cells = "".join(f"<td>{d}</td>\n" for d in "482913")
    msg = raw("a", "no-reply@globex.fa.ocs.oraclecloud.com", "Confirm your identity", "Your verification code: 482913",
              html=f"<p>Your verification code</p><table><tr>{cells}</tr></table>")
    export(FakeGmail(msg), tmp_path)
    html = saved(tmp_path)["a"][1]["html"]
    assert "<td>4</td>" not in html and "******" in html


def test_record_keeps_headers_snippet_bodies_and_attachment_names_only(tmp_path):
    msg = raw("a", "Priya <priya@initech.example>", "Interview", "Can we talk?", html="<p>Can we talk?</p>",
              cc="hr@initech.example", files=["offer.pdf"])
    export(FakeGmail(msg), tmp_path)
    rec = saved(tmp_path)["a"][1]
    assert rec["headers"] == {"From": "Priya <priya@initech.example>", "To": OWNER, "Cc": "hr@initech.example",
                              "Subject": "Interview", "Authentication-Results": "mx; dkim=pass"}
    assert rec["attachments"] == ["offer.pdf"] and rec["text"] == "Can we talk?" and rec["date"].endswith("+00:00")
    assert json.loads((tmp_path / "manifest.json").read_text())["owner_address"] == OWNER


def test_job_and_other_mail_are_separated_and_replies_follow_their_thread(tmp_path):
    export(FakeGmail(
        raw("app", f"Sam <{OWNER}>", "Application for Analyst", "Please find my CV attached.", thread="x",
            to="jane@initech.example", labels=("SENT",), files=["cv.pdf"]),
        raw("reply", "Jane Roe <jane@initech.example>", "Re: hello", "Thanks, will revert.", thread="x"),
        raw("friend", "A Friend <friend@gmail.com>", "Dinner on Friday?", "See you there."),
        raw("alert", "jobalerts-noreply@linkedin.com", "30 new jobs in Dubai", "Apply now."),
        raw("social", "updates-noreply@linkedin.com", "You have 3 profile views", "Look."),
        raw("ats", "no-reply@ashbyhq.com", "Thank you", "We got it."),
    ), tmp_path)
    where = {i: s for i, (s, _) in saved(tmp_path).items()}
    assert {i for i, s in where.items() if s == "other"} == {"friend", "alert", "social"}
    rows = index(tmp_path)
    assert rows["app"]["direction"] == "out" and rows["reply"]["job"] == "1" and rows["friend"]["job"] == "0"
    assert rows["app"]["has_text"] == "1" and rows["app"]["has_html"] == "0"


def test_split_is_stable_about_70_30_and_holdout_subjects_stay_out_of_the_index(tmp_path):
    share = sum(ex.split_of(f"m{i}") == "dev" for i in range(2000)) / 2000
    assert 0.65 < share < 0.75 and ex.split_of("m1") == ex.split_of("m1")
    export(FakeGmail(*[raw(f"m{i}", "no-reply@ashbyhq.com", f"Application {i}", "x") for i in range(20)]), tmp_path)
    rows = index(tmp_path).values()
    assert {r["split"] for r in rows} == {"dev", "holdout"}
    assert all((r["subject"] == "") == (r["split"] == "holdout") for r in rows)


@pytest.mark.parametrize(
    "job, frm, subject",
    [
        (True, "donotreply@indeed.com", "New Message from Initech - Analyst"),
        (True, "updates@naukrigulf.com", "Review your application summary in Naukrigulf"),
        (True, "notify@bayt.com", "Current Status of Your Job Applications"),
        (True, "jobs-noreply@linkedin.com", "Sam, your application was sent to Initech"),
        (True, "messaging-digest-noreply@linkedin.com", "Jane just messaged you"),
        (True, "noreply@hirevue-app.eu", "Video interview invitation"),
        (False, "notify@bayt.com", "More jobs like Application Lead at Initech"),
        (False, "noreply@glassdoor.com", "Analyst role at Initech: you would be a great fit!"),
        (False, "jobs-noreply@linkedin.com", "Initech is hiring for Remote"),
        (False, "messages-noreply@linkedin.com", "Data Analyst: Initech and Hooli hired roles near you"),
        (False, "recommendedjobs@naukrigulf.com", "Today's job picks - Analyst"),
    ],
)
def test_alerts_from_job_sites_are_not_job_mail(job, frm, subject):
    assert ex.is_job_mail(frm, subject, "A job you may like. Apply for this position today.") is job


def test_a_job_sites_preview_text_does_not_make_its_mail_job_mail():
    preview = "See Salaries, Interviews and Benefits. Track your application."
    assert not ex.is_job_mail("noreply@glassdoor.com", "Initech: What You Need to Know", preview)


def test_changed_rules_reach_mail_already_exported(tmp_path):
    export(FakeGmail(raw("a", "no-reply@ashbyhq.com", "Application", "x")), tmp_path)
    path = next(tmp_path.glob("*/a.json"))
    path.replace(tmp_path / "other" / "a.json")  # as an older version of the rules might have filed it
    result = export(FakeGmail(), tmp_path)
    assert result["moved"] == 1 and saved(tmp_path)["a"][0] == ex.split_of("a")


# ---- resuming ----------------------------------------------------------------------------------------------------


def test_a_second_run_fetches_only_what_is_missing(tmp_path):
    first = FakeGmail(raw("a", "no-reply@ashbyhq.com", "Application", "x"),
                      raw("s", "no-reply@shop.example", "Security alert", "x"))
    export(first, tmp_path)
    before = {p: p.stat().st_mtime_ns for p in tmp_path.glob("*/*.json")}
    again = FakeGmail(*first.messages.values(), raw("b", "no-reply@ashbyhq.com", "Application", "x"))
    result = export(again, tmp_path)
    assert again.fetched == ["b"] and result["written"] == 1 and result["skipped"] == {"account_security": 1}
    assert all(p.stat().st_mtime_ns == t for p, t in before.items())
    assert not list(tmp_path.rglob("*.tmp"))


def test_an_error_on_one_message_is_counted_and_retried_next_time(tmp_path):
    bad = raw("bad", "no-reply@ashbyhq.com", "Application", "x")
    bad["internalDate"] = "not-a-number"
    src = FakeGmail(bad, raw("a", "no-reply@ashbyhq.com", "Application", "x"))
    assert export(src, tmp_path)["errors"] == 1 and set(saved(tmp_path)) == {"a"}
    src.fetched.clear()
    export(src, tmp_path)
    assert src.fetched == ["bad"]


# ---- scope and what is printed -----------------------------------------------------------------------------------


def test_scope():
    recent, older = ex.queries(False)
    since = int(ex.SINCE.timestamp())
    assert recent.startswith(f"after:{since} ") and older.startswith(f"before:{since} from:(linkedin.com OR ")
    assert "teamtailor-mail.com" in older and "-in:drafts" in older
    assert ex.queries(True) == ["-in:chats -in:drafts -in:scheduled"]


def test_only_domains_and_platform_mailboxes_are_printed():
    assert ex.sender_key("jobs-noreply@linkedin.com") == "jobs-noreply@linkedin.com"
    assert ex.sender_key("no-reply@us.greenhouse-mail.io") == "no-reply@greenhouse-mail.io"
    assert ex.sender_key("initech@myworkday.com") == "*@myworkday.com"
    assert ex.sender_key("jane.roe@initech.example") == "initech.example"
    old = (ex.SINCE - timedelta(days=1)).isoformat()
    rows = [{"split": "dev", "direction": "in", "sender": "indeedapply@indeed.com", "date": d}
            for d in (old, ex.SINCE.isoformat())]
    assert ex.sender_table(rows) == [("indeedapply@indeed.com", 2, 1)]

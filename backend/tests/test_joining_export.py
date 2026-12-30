"""Download my data (brief, part 5): what is in the zip, and what must not be."""
import csv
import io
import json
import re
import zipfile
from datetime import timedelta

import pytest

import recorded
from accounts_support import ALEX, ANA, BEN, EVERYBODY, assert_nothing_of, code, three, w  # noqa: F401
from joining_support import answer, gemini_key, newcomer, pieces, save_key, sync, tracked_app, unclear, unsure, use_ai

FILES = {"README.txt", "applications.csv", "applications.json", "history.json", "mails.json", "questions.json", "settings.json"}


def download(tab):
    r = tab.http.get("/account/export")
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].split(";")[0] == "application/zip" and r.headers["cache-control"] == "no-store"
    assert re.fullmatch(r'attachment; ?filename="?appltrack-data-\d{4}-\d{2}-\d{2}\.zip"?', r.headers["content-disposition"]), r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert z.testzip() is None and set(z.namelist()) == FILES and len(z.namelist()) == len(FILES)
    return {n: z.read(n) for n in z.namelist()}


def table(files):
    return list(csv.DictReader(io.StringIO(files["applications.csv"].decode("utf-8-sig"), newline="")))


def read(files, name):
    return json.loads(files[name].decode("utf-8"))


def rows_in(data):
    """The rows of a file, whether it is a list or an object that holds one."""
    if isinstance(data, list):
        return data
    lists = [v for v in data.values() if isinstance(v, list)]
    assert len(lists) == 1, list(data)
    return lists[0]


def walk(v, path=""):
    if isinstance(v, dict):
        for k, x in v.items():
            yield f"{path}.{k}", k
            yield from walk(x, f"{path}.{k}")
    elif isinstance(v, list):
        for x in v:
            yield from walk(x, path + "[]")
    else:
        yield path, v


def texts(files):
    return "\n".join(b.decode("utf-8-sig") for b in files.values())


# ---- what is in it ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("person", EVERYBODY, ids=lambda p: p.key)
def test_all_of_ones_own_and_nothing_of_anybody_else(three, person):
    """The owner may download too. Every application, history entry, mail summary and question is there."""
    tab = three.enter(person)
    before = three.everything()
    with recorded.since() as made:
        files = download(tab)
    assert three.everything() == before, "a download changes something"
    assert {p for s in made if s.table in recorded.PERSONAL for p in s.people} == {person.id}
    apps = {r["app_code"]: r for r in three.place.rows("applications", user_id=person.id)}
    assert {r["app_code"] for r in rows_in(read(files, "applications.json"))} == set(apps) == {r["app_code"] for r in table(files)}
    for r in rows_in(read(files, "applications.json")):
        for k in ("company", "role", "status", "date_applied", "location", "platform", "notes", "contact", "job_ref"):
            assert r[k] == apps[r["app_code"]][k], (r["app_code"], k)
    for r in table(files):
        assert (r["company"], r["role"], r["status"]) == tuple(apps[r["app_code"]][k] for k in ("company", "role", "status"))
    assert len(rows_in(read(files, "history.json"))) == len(three.place.rows("activity_log", user_id=person.id))
    mails = three.place.rows("emails", user_id=person.id)
    assert {(m["subject"], m["summary"]) for m in rows_in(read(files, "mails.json"))} == {(m["subject"], m["summary"]) for m in mails}
    assert len(rows_in(read(files, "questions.json"))) == len(three.place.rows("review_items", user_id=person.id))
    settings = json.dumps(read(files, "settings.json"))
    assert person.email in settings and person.zone in settings
    low = texts(files).lower()
    for q in EVERYBODY:
        if q is not person:
            assert not [t for t in q.traces if t in low], q.key
    assert_nothing_of([q for q in EVERYBODY if q is not person], tab.http.get("/account/export"))


def test_no_ids_of_the_database_tokens_or_keys(three):
    """No user_id, no session, no token, no key (sealed or not), no number that says which row it is."""
    use_ai(three)
    ana = three.enter(ANA)
    key = gemini_key("ana")
    save_key(three, ana, key)
    files = download(ana)
    low = texts(files)
    for word in ("user_id", ANA.id, ANA.google_id, "google_id", "ciphertext", "id_hash", "refresh_token", "session", key):
        assert word not in low, word
    for row in three.place.rows("sync_state", user_id=ANA.id):
        sealed = row["value"].get("ciphertext") if isinstance(row["value"], dict) else None
        assert not sealed or not [p for p in pieces(sealed, 12) if p in low], row["key"]
    for p in pieces(key):
        assert p not in low
    raw = {str(r["id"]) for t in ("review_items", "activity_log", "ai_usage") for r in three.place.rows(t, user_id=ANA.id)}
    for name in FILES - {"README.txt", "applications.csv"}:
        for path, v in walk(read(files, name)):
            assert str(v) not in raw, f"{name}{path} is the number of a row"
            assert not re.fullmatch(r"(review|log):\d+", str(v)), f"{name}{path}"


def test_the_readme_says_what_the_files_are(three):
    text = download(three.enter(ANA))["README.txt"].decode("utf-8")
    for name in FILES - {"README.txt"}:
        assert name in text, name


def test_the_choices_made_in_this_phase_are_in_it(w):
    use_ai(w)
    tab = newcomer(w, ANA, tracked_app(ANA, 1, "Umber Works"))
    w.deliver(ANA, unclear(ANA, 1, at=w.clock.now - timedelta(days=3), thread="t-1"), unclear(ANA, 2, at=w.clock.now - timedelta(days=2)))
    sync(w, tab)
    answer(tab, unsure(tab)["m-1"], "rejection")
    files = download(tab)
    assert len(rows_in(read(files, "questions.json"))) == 2
    assert rows_in(read(files, "applications.json"))[0]["status"] == "Rejected"
    assert "Rejected" in json.dumps(read(files, "history.json"))


def test_an_empty_account(w):
    """Somebody who has done nothing yet gets a whole zip with empty lists, not an error."""
    files = download(newcomer(w, ANA, gmail=False))
    for name in ("applications.json", "history.json", "mails.json", "questions.json"):
        assert rows_in(read(files, name)) == [], name
    assert table(files) == [] and "company" in files["applications.csv"].decode("utf-8-sig").splitlines()[0]
    assert ANA.email in json.dumps(read(files, "settings.json"))


# ---- texts of every kind ---------------------------------------------------------------------------------------------

FORMULAS = ["=HYPERLINK(\"http://evil.example\",\"x\")", "+1+1", "-2+3", "@SUM(A1)", "\t=1+1", "\r=1+1", "=cmd|' /C calc'!A0"]
PLAIN = ["Müller & Söhne GmbH", "Größe 5 = gut", "東京 株式会社", "شركة", "O'Neil \"Works\", Ltd", "two\nlines", "a;b,c", "'quoted", "  spaced"]


def test_formulas_are_text_in_the_table_and_untouched_in_the_other_file(w):
    """A company that begins like a formula must not run when the table is opened."""
    values = FORMULAS + PLAIN
    tab = newcomer(w, ANA, *({**tracked_app(ANA, n, v), "notes": v, "role": v, "location": v} for n, v in enumerate(values, 1)))
    files = download(tab)
    whole = {r["app_code"]: r for r in rows_in(read(files, "applications.json"))}
    lines = {r["app_code"]: r for r in table(files)}
    assert len(lines) == len(values)
    for n, v in enumerate(values, 1):
        for column in ("company", "notes", "role", "location"):
            assert whole[code(n)][column] == v
            assert lines[code(n)][column] == ("'" + v if v in FORMULAS else v), (column, v)
    for r in csv.reader(io.StringIO(files["applications.csv"].decode("utf-8-sig"), newline="")):
        assert not [c for c in r if c[:1] in ("=", "+", "-", "@", "\t", "\r")], r


def test_the_table_opens_with_its_letters_right(w):
    """Excel takes a file without a mark for its own old alphabet: umlauts would be broken."""
    tab = newcomer(w, ANA, {**tracked_app(ANA, 1, "Müller"), "location": "Zürich"})
    files = download(tab)
    assert files["applications.csv"].startswith(b"\xef\xbb\xbf")
    assert table(files)[0]["company"] == "Müller" and "Zürich".encode() in files["applications.json"]


def test_more_rows_than_the_database_gives_at_once(w):
    """The database answers with a thousand rows at most and says nothing about the rest."""
    tab = newcomer(w, ANA, *(tracked_app(ANA, n, "Umber Works") for n in range(1, 4)))
    now = w.clock.now
    w.place.put({"activity_log": [{"id": 5000 + n, "user_id": ANA.id, "app_code": code(1 + n % 3), "actor": "app", "action": "updated", "changes": {"notes": {"from": None, "to": f"n{n}"}},
                                   "created_at": (now - timedelta(minutes=n)).isoformat()} for n in range(2300)],
                 "emails": [{"user_id": ANA.id, "gmail_message_id": f"b-{n}", "gmail_thread_id": f"t-{n}", "subject": f"S {n}", "received_at": (now - timedelta(minutes=n)).isoformat(),
                             "summary_source": "rules", "direction": "in", "needs_review": False, "processed_at": now.isoformat()} for n in range(1100)]})
    files = download(tab)
    assert len({json.dumps(r["changes"]) for r in rows_in(read(files, "history.json"))}) == 2300
    assert len({r["subject"] for r in rows_in(read(files, "mails.json"))}) == 1100


# ---- who gets it -----------------------------------------------------------------------------------------------------


def test_only_with_a_session_and_only_ones_own(three):
    r = three.stranger().http.get("/account/export")
    assert r.status_code == 401 and not r.content.startswith(b"PK")
    ben = three.enter(BEN)
    for query in (f"?user_id={ANA.id}", f"?id={ANA.id}", f"?person={ANA.email}"):
        r = ben.http.get(f"/account/export{query}")
        assert r.status_code == 200
        assert_nothing_of([ALEX, ANA], r)
    r = ben.call("GET", "/account/export", headers={"X-ApplTrack-User": ANA.id})
    assert r.status_code == 409 and not r.content.startswith(b"PK")


def test_blocked_or_deleted_people_get_nothing(three):
    ana, alex = three.enter(ANA), three.enter(ALEX)
    alex.post(f"/people/{ANA.id}/block")
    assert ana.http.get("/account/export").status_code == 401
    ben = three.enter(BEN)
    other = three.enter(BEN)
    ben.post("/account/delete", {"confirm": BEN.email})
    assert other.http.get("/account/export").status_code == 401

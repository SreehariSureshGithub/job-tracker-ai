"""What the numbers and ids in an answer tell: nothing about anybody else. Review items and history rows share one counter in the database, so
the gap between two of one's own would show how much the others do."""
import json
import re
from datetime import timedelta

import pytest

from accounts_support import ALEX, ANA, BEN, EVERYBODY, code, mail_id, seen_by, three, w  # noqa: F401
from app import config, public_ids
from joining_support import use_ai
from people_db import shown
from test_accounts_routes import CASES, DOORS, NEW, all_pages, furnish, send

NAMED = re.compile(r"\b(review|log):(\d+)|#item-(\d+)")
NOT_FOUND = {"detail": "Review item not found."}
NO_ROW = [0, 1, -1, -3001, 2**31, 2**52 - 1, 2**52, 2**53, 2**63 - 1, 2**63, -(2**63) - 1, 2**64, 10**40]


def numbers_in(answer):
    """(table, number) for every id of a review item or history row an answer carries, wherever it stands."""
    out = {("log" if kind == "log" else "review", int(n or item)) for kind, n, item in NAMED.findall(json.dumps(answer))}
    return out | {("review", i["id"]) for i in (answer.get("items") or []) if isinstance(i, dict) and isinstance(i.get("id"), int)}


def rows_with_ids(world, person):
    return {("review", r["id"]) for r in world.place.rows("review_items", user_id=person.id)} | {
        ("log", r["id"]) for r in world.place.rows("activity_log", user_id=person.id)}


# ---- the cipher ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", [public_ids.REVIEW, public_ids.LOG])
def test_an_id_comes_back_as_itself_and_no_two_are_alike(kind):
    ids = [0, 1, 2, 3, 2**26 - 1, 2**26, 2**31, 2**52 - 1, *range(1000, 3000)]
    sent = [public_ids.public(kind, BEN.id, n) for n in ids]
    assert [public_ids.raw(kind, BEN.id, n) for n in sent] == ids
    assert len(set(sent)) == len(ids) and all(0 <= n < 2**53 for n in sent), "JavaScript cannot hold it exactly"


def test_the_numbers_show_no_order_and_no_distance():
    sent = [shown(n, BEN.id) for n in range(3000, 3400)]
    gaps = [b - a for a, b in zip(sent, sent[1:])]
    assert len(set(gaps)) == len(gaps) and 140 < sum(g > 0 for g in gaps) < 260
    assert min(map(abs, gaps)) > 2**52 / 10**6, "neighbours stay neighbours"


def test_the_same_row_has_another_number_for_everybody_in_every_table_and_under_every_secret(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "one-invented-secret-of-some-length")
    config.get_settings.cache_clear()
    first = {(kind, p.key): public_ids.public(kind, p.id, 3001) for kind in ("review", "log") for p in EVERYBODY}
    monkeypatch.setenv("SESSION_SECRET", "another-invented-secret-of-some-length")
    config.get_settings.cache_clear()
    second = {k: public_ids.public(k[0], next(p.id for p in EVERYBODY if p.key == k[1]), 3001) for k in first}
    config.get_settings.cache_clear()
    assert len({*first.values(), *second.values(), 3001}) == 13


# ---- in the answers --------------------------------------------------------------------------------------------------


def test_no_page_carries_an_id_of_the_database(three):
    """Every such number on every page is one of the person's own rows, enciphered for them."""
    furnish(three)
    for p in EVERYBODY:
        there, seen = rows_with_ids(three, p), set()
        raw = {n for q in EVERYBODY for _, n in rows_with_ids(three, q)}
        for page, answer in all_pages(three.enter(p)).items():
            found = numbers_in(answer)
            assert not {n for _, n in found} & raw, page
            assert {(kind, public_ids.raw(kind, p.id, n)) for kind, n in found} <= there, page
            seen |= {kind for kind, _ in found}
        assert seen == {"review", "log"}, "the pages carry none, so this proves nothing"


def test_what_others_do_does_not_show_in_the_numbers(three):
    """The attack of the review: read the number of one's own new row, wait, do it again. The gap told what the others had done meanwhile."""
    ben, ana = three.enter(BEN), three.enter(ANA)

    def newest():
        three.clock.now += timedelta(seconds=1)
        ben.post("/applications", NEW, status=201)
        return ben.get("/activity", limit=1)["items"][0]["id"]
    quiet = [newest(), newest()]
    for _ in range(7):
        ana.post("/applications", NEW, status=201)
    rows = sorted(n for kind, n in rows_with_ids(three, BEN) if kind == "log")
    busy = newest()
    now = sorted(n for kind, n in rows_with_ids(three, BEN) if kind == "log")
    assert now[-1] - rows[-1] >= 8, "the counter in the database is shared: else there is nothing to hide"
    for sent in (*quiet, busy):
        assert min(abs(int(sent.split(":")[1]) - n) for n in now) > 10**6
    assert len({*quiet, busy}) == 3


@pytest.mark.parametrize("person", EVERYBODY, ids=lambda p: p.key)
def test_no_answer_says_whose_row_it_is(three, person):
    """Reads and writes: `user_id` is of no use to a page, and the person's id stands only where they ask who they are."""
    furnish(three)
    use_ai(three)
    tab = three.enter(person)
    not_for_the_owner = dict.fromkeys(("POST /import", "POST /ai/key"), 403)
    refusals = not_for_the_owner | {"POST /account/delete": 403} if person is ALEX else {"POST /import": 409}  # Gmail was disconnected some calls before
    for route in (k for k in CASES if DOORS[k] == "person" and "/auth/" not in k):
        for path, body, query in CASES[route](three).own:
            path = re.sub(r"/review/\d+/", f"/review/{shown(person.base + 1, person.id)}/", path)
            if route == "PATCH /applications/{}":
                body = {**body, "expected_updated_at": three.place.rows("applications", user_id=person.id, app_code=path.split("/")[-1])[0]["updated_at"]}
            if route == "POST /review/bulk":
                body = {**body, "ids": [shown(person.base + 2, person.id)]}
            if route == "POST /review/{}/answer":
                three.place.change("review_items", {"id": person.base + 1}, type="unsure_email", status="open", resolved_at=None)
            if route == "POST /account/delete":
                body = {"confirm": person.email}
            r = send(tab, route.split()[0], (path, body, query))
            assert r.status_code == refusals[route] if route in refusals else r.status_code < 300, (route, r.status_code, r.text)
            assert "user_id" not in seen_by(r) and person.id not in seen_by(r), route
        if route == "POST /sync":
            three.finish(tab)


# ---- and back --------------------------------------------------------------------------------------------------------


def test_the_numbers_of_the_list_open_and_settle_the_items(three):
    furnish(three)
    ben = three.enter(BEN)
    first, second = ben.get("/review")["items"]
    assert ben.get(f"/review/{first['id']}/email")["subject"]
    assert ben.post(f"/review/{first['id']}/resolve", {"action": "dismiss"})["item_id"] == first["id"]
    out = ben.post("/review/bulk", {"ids": [second["id"], second["id"], 5], "action": "dismiss"})
    assert [(r["id"], r["ok"]) for r in out["results"]] == [(second["id"], True), (5, False)] and (out["done"], out["failed"]) == (1, 1)
    assert ben.get("/review")["items"] == []


@pytest.mark.parametrize("number", NO_ROW)
def test_a_number_no_page_was_sent_is_simply_not_found(three, number):
    """Beyond 64 bits too: the database could not even be asked for that one."""
    ben = three.enter(BEN)
    with three.untouched(*EVERYBODY):
        for r in (ben.http.get(f"/review/{number}/email"), ben.http.post(f"/review/{number}/resolve", json={"action": "dismiss"})):
            assert (r.status_code, r.json()) == (404, NOT_FOUND)
        out = ben.post("/review/bulk", {"ids": [number, 7], "action": "dismiss"})
        assert [(r["id"], r["ok"]) for r in out["results"]] == [(number, False), (7, False)]
        assert len({r["error"] for r in out["results"]}) == 1


def test_a_notification_is_marked_read_under_the_number_it_was_sent_with(three):
    """The database keeps its own ids, so what was read before this change is still read, and a new SESSION_SECRET forgets nothing."""
    ben = three.enter(BEN)

    def reviews():
        return {n["id"]: n for n in ben.get("/notifications")["items"] if n["id"].startswith("review:")}
    a, b = reviews().values()
    assert not a["read"] and not b["read"]
    assert {n["href"] for n in (a, b)} == {f"/review#item-{i['id']}" for i in ben.get("/review")["items"]}
    unread = ben.get("/notifications")["unread"]
    with three.untouched(ALEX, ANA):
        ben.post("/notifications/read", {"ids": [a["id"]]})
    assert reviews()[a["id"]]["read"] and not reviews()[b["id"]]["read"] and ben.get("/notifications")["unread"] == unread - 1
    marks = three.state(BEN, "notifications_read")["ids"]
    row = public_ids.raw("review", BEN.id, int(a["id"].split(":")[1]))
    assert f"review:{row}" in marks and a["id"] not in marks and row in (BEN.base + 1, BEN.base + 2)

    other = next(i for i in (BEN.base + 1, BEN.base + 2) if i != row)  # as an older version of the app stored it
    three.place.change("sync_state", {"user_id": BEN.id, "key": "notifications_read"}, value={"ids": {**marks, f"review:{other}": marks[f"review:{row}"]}})
    assert reviews()[b["id"]]["read"]


@pytest.mark.parametrize("key", ["followups", f"email:{mail_id(1)}", "review:", "review:x", "review:-5", "log:1.5", "review:" + "9" * 190, "other:12", code(1), ""])
def test_any_other_key_of_a_notification_is_kept_as_it_is_or_means_nothing(three, key):
    ben = three.enter(BEN)
    with three.untouched(ALEX, ANA):
        assert ben.post("/notifications/read", {"ids": [key]})["ok"] is True
    marks = three.state(BEN, "notifications_read")["ids"]
    assert key in marks or key.startswith("review:9")
    assert not [k for k in marks if k in (f"review:{BEN.base + 1}", f"review:{BEN.base + 2}")]

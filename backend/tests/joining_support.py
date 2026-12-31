"""Shared by tests/test_joining_*.py: people who have only just joined, Gemini keys of their own, and mail the rules cannot read.

Written from prompts/06-joining-and-privacy.md and the contract of phase 3, not from the code. Everything is invented. The keys look like
Google's, are made here from a word, and are put together at run time so that no key stands in a public file.
"""
import base64
import gc
import hashlib
import json
import sys
from collections import deque
from collections.abc import Mapping
from datetime import timedelta
from types import BuiltinFunctionType, FunctionType, MethodType, ModuleType

import pytest

from accounts_support import Memory, Accounts, letter
from app import ai, ai_limiter, config, crypto
from disconnect_support import FRONT, TOKEN_KEY, hours_ago, until  # noqa: F401
from people_db import shown

UNSURE, REASON = "unsure_email", "We could not read this for sure"
KINDS = ("received", "rejection", "interview", "test", "reply", "not_job")
STEPS = ("about", "gmail", "import", "done")
OLD_STEP = "key"  # a step until the pop-up took its place; still understood, and means "done"
KEY_ROW, OFFER_ROW = "gemini_key", "key_offer"
# What a person's sync_state could hold before phase 3. Any other key is one this phase added.
OLD_STATE = {"last_sync_at", "last_history_id", "notifications_read", "away_digest", "sent_backfill_done", "followups_dirty", "weekly_insight", "gmail_connection",
             "gmail_caught_up", "gmail_refresh_token", "last_sync_error"}


def gemini_key(word):
    """Thirty-nine characters, as Google's are; the same word gives the same key."""
    return "AI" + "za" + "Sy" + base64.b64encode(hashlib.sha256(word.encode()).digest(), altchars=b"-_").decode()[:33]


# ---- people ----------------------------------------------------------------------------------------------------------


def newcomer(world, p, *apps, gmail=True, key=None, welcomed=False, enter=True, **over):
    """Somebody invited who has signed in and done nothing else. `apps`: rows of `tracked_app`. Returns their browser."""
    now = world.clock.now.isoformat()
    world.google.profiles[p.email.lower()] = {"sub": p.google_id, "name": p.name, "picture": None}
    world.google.boxes.setdefault(p.email.lower(), {})
    from accounts_support import account

    rows = {"users": [account(p, world.clock.now, **{"welcomed_at": now if welcomed else None, **over})]}
    if apps:
        rows["applications"] = [{**a, "user_id": p.id} for a in apps]
        rows["app_code_counters"] = [{"user_id": p.id, "last_number": len(apps)}]
    if gmail:
        token = world.google.issue(p.email)
        state = {"gmail_refresh_token": {"v": 2, "ciphertext": crypto.encrypt(token, TOKEN_KEY, 2)},
                 "gmail_connection": {"id": f"c-{p.key}", "email": p.email, "connected_at": now}}
        rows["sync_state"] = [{"key": k, "value": v, "updated_at": now, "user_id": p.id} for k, v in state.items()]
    world.place.put(rows)
    if not enter:
        return None
    tab = world.enter(p)
    if key:
        save_key(world, tab, key)
    return tab


def tracked_app(p, n, company, status="Waiting for Reply", days=20, **over):
    """An application on thread `t-<n>`, last heard of when it was sent."""
    from accounts_support import code

    day = f"2026-12-{29 - days:02d}" if days < 29 else "2026-11-20"
    at = f"{day}T08:00:00+00:00"
    return {"app_code": code(n), "date_applied": day, "company": company, "role": f"Analyst {p.word}", "location": None, "status": status, "platform": "Direct Email",
            "job_ref": None, "contact": None, "last_update_date": day, "latest_reply_summary": None, "notes": None, "gmail_thread_ids": [f"t-{n}"], "follow_up_count": 0,
            "last_follow_up_date": None, "status_locked": False, "updated_by": "app", "interview_at": None, "created_at": at, "updated_at": at, **over}


# ---- keys ------------------------------------------------------------------------------------------------------------


def use_ai(world, classification="Recruiter Reply", summary="They ask when you could start.", confidence=0.9):
    """Gemini answers anybody whose key is good. No waiting: the window of a minute is taken away, and a pause passes at once."""
    world.google.gemini = json.dumps({"classification": classification, "confidence": confidence, "summary": summary, "action_needed": None, "interview_datetime": None})
    world.mp.setattr(ai_limiter, "WINDOW_SECONDS", 0.0)
    world.mp.setitem(ai.AiService.__init__.__kwdefaults__, "sleep", lambda s: None)
    return world


def owner_has_a_key(world):
    """The server's own key, which is the owner's and must never be used for anybody else."""
    use_ai(world)
    world.mp.setenv("GEMINI_API_KEY", SERVER_KEY)
    config.get_settings.cache_clear()
    return SERVER_KEY


SERVER_KEY = gemini_key("the owner's, from the server's settings")


def ai_key(tab):
    return tab.get("/ai/key")


def key_body(tab, key, **over):
    return {"key": key, "agreed": True, "billing": True, "version": ai_key(tab)["consent"]["version"], **over}


def try_key(world, tab, key, **over):
    world.google.key_owner[key] = tab.person.email.lower()
    return tab.call("POST", "/ai/key", json=key_body(tab, key, **over))


def save_key(world, tab, key):
    r = try_key(world, tab, key)
    assert r.status_code == 200, (r.status_code, r.text)
    out = r.json()
    assert out["saved"] is True and out["last4"] == key[-4:], out
    return out


def asked_with(world, key):
    """What was sent to Gemini with this key."""
    return [text for k, text in world.google.ai_calls if k == key]


# ---- mail ------------------------------------------------------------------------------------------------------------


def unclear(p, n, *, at, thread=None, more="", company=None):
    """Mail about a job that the rules cannot read. On a thread that is tracked it belongs to that application; on any other it belongs to none."""
    who = f"Kim Lowe <kim.lowe@{(company or p.word).lower()}.example>"
    return letter(p, n, at=at, thread=thread or f"t-{n}", sender=who, subject=f"Re: Application {p.word}",
                  text=f"Hello, a quick note about your application from {p.word}. We are still looking at it together with the team here. {more}".strip())


def clear_rejection(p, n, *, at, thread):
    return letter(p, n, at=at, thread=thread, subject=f"Your application {p.word}",
                  text=f"Unfortunately we will not be moving forward with your application. {p.word}")


def sync(world, tab, *, calm=True):
    world.start(tab)
    st = world.finish(tab)
    if calm:
        assert st["job"]["error"] is None and st["last_error"] is None and st["job"]["summary"] and not st["job"]["summary"]["errors"], st["job"]
    return st


def review(tab):
    return tab.get("/review")["items"]


def unsure(tab):
    """The open questions about mail that could not be read, as the page shows them, by mail id."""
    return {i["gmail_message_id"]: i for i in review(tab) if i["type"] == UNSURE}


def answer(tab, item, kind, status=200):
    return tab.post(f"/review/{item['id'] if isinstance(item, dict) else item}/answer", {"kind": kind}, status=status)


def about(item):
    """Every mail a stored review item is about."""
    p = item.get("payload") or {}
    return {m for m in (item.get("gmail_message_id"), p.get("source_message_id"), *(r["id"] for r in p.get("related") or [])) if m}


def open_about(world, p, mid):
    return [i for i in world.place.rows("review_items", user_id=p.id, status="open") if mid in about(i)]


def unread(world, p):
    """Stored mail of this person that neither the rules nor an AI nor the person has read."""
    return {r["gmail_message_id"] for r in world.place.rows("emails", user_id=p.id, summary_source="pending") if (r["direction"] or "in") == "in"}


def nothing_waits_invisibly(world, p, answered=()):
    """Every unread mail that nobody answered has exactly one open question, and what was answered has none of that kind."""
    waiting = unread(world, p) - set(answered)
    for mid in waiting:
        assert len(open_about(world, p, mid)) == 1, (mid, open_about(world, p, mid))
    asked = [m for i in world.place.rows("review_items", user_id=p.id, status="open", type=UNSURE) for m in about(i)]
    assert len(asked) == len(set(asked)) and not set(asked) & set(answered), asked
    assert not set(asked) - unread(world, p), "a question about mail that has been read"
    return waiting


def app_row(world, p, app_code):
    return world.place.rows("applications", user_id=p.id, app_code=app_code)[0]


def mail_row(world, p, mid):
    return world.place.rows("emails", user_id=p.id, gmail_message_id=mid)[0]


# ---- what is left of somebody ----------------------------------------------------------------------------------------


def rows_naming(world, *needles):
    """Every row of every table that holds one of these texts, whoever's row it is."""
    low = [n.lower() for n in needles if n]
    return [(t, r) for t in world.place.tables() for r in world.place.rows(t) if any(n in json.dumps(r, ensure_ascii=False).lower() for n in low)]


def remembered(world, *needles):
    """Where the app's own memory still holds one of these texts: its modules, its state, and everything they lead to, caches included."""
    stack = [(f"{name}.{k}", v) for name, m in list(sys.modules.items()) if m and name.startswith("app.") for k, v in list(vars(m).items()) if not k.startswith("__")]
    stack.append(("app.state", dict(world.app.state._state)))
    seen, found, low = set(), [], [n.lower() for n in needles if n]
    while stack:
        where, v = stack.pop()
        if isinstance(v, (str, bytes)):
            text = (v if isinstance(v, str) else v.decode("latin-1")).lower()
            if any(n in text for n in low):
                found.append(where)
            continue
        if v is None or isinstance(v, (int, float, type, ModuleType)) or id(v) in seen:
            continue
        seen.add(id(v))
        if hasattr(v, "cache_info"):
            stack += [(f"{where} (cache)", x) for x in gc.get_referents(v) if isinstance(x, (dict, tuple, list))]
        elif isinstance(v, (FunctionType, MethodType, BuiltinFunctionType)):
            continue
        elif isinstance(v, Mapping):
            for k, x in list(v.items()):
                stack += [(f"{where} key", k), (f"{where}[{str(k)[:12]}]", x)]
        elif isinstance(v, (list, tuple, set, frozenset, deque)):
            stack += [(f"{where}[]", x) for x in list(v)]
        elif type(v).__module__.startswith("app."):
            stack += [(f"{where}.{k}", x) for k, x in vars(v).items()] if hasattr(v, "__dict__") else []
    return sorted(set(found))


def pieces(secret, size=8):
    """Every part of a secret of this many characters."""
    return {secret[i:i + size] for i in range(len(secret) - size + 1)}


def shapes(secret):
    """The parts of a secret in every form in which it could slip out: as it is, in capitals or small, and in base64 or hex."""
    raw = secret.encode()
    out = pieces(secret) | pieces(secret.lower()) | pieces(secret.upper()) | pieces(raw.hex(), 16) | pieces(secret[::-1])
    for skip in range(3):
        out |= pieces(base64.b64encode(raw[skip:]).decode().rstrip("=")[:-2], 12)
    return out


def assert_no_secret(text, *secrets, where=""):
    for s in secrets:
        got = [p for p in shapes(s) if p in text]
        assert not got, f"{where or 'the text'} holds {len(got)} parts of a secret, the first at {text.find(got[0])}"


# ---- the names the app gives its new rows ----------------------------------------------------------------------------


def new_state_rows(monkeypatch, p):
    """The rows of sync_state that a person has once they have gone through the welcome steps, imported and saved a key: {key: value}. The contract does
    not name them all, so the app is asked."""
    world = Accounts(monkeypatch, Memory())
    try:
        use_ai(world)
        tab = newcomer(world, p)
        for step in STEPS:
            tab.post("/welcome", {"step": step})
        assert tab.call("POST", "/import", json={"days": 30}).status_code == 202
        world.finish(tab)
        save_key(world, tab, gemini_key(p.key))
        return {r["key"]: r["value"] for r in world.place.rows("sync_state", user_id=p.id) if r["key"] not in OLD_STATE}
    finally:
        world.close()


@pytest.fixture
def ai_world(w):
    """The app without anybody in it, where Gemini answers."""
    return use_ai(w)


def ago(world, **kw):
    return world.clock.now - timedelta(**kw)


__all__ = [n for n in dir() if not n.startswith("_")]

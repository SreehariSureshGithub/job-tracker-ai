"""Authentication dependency: a server-side session (see auth_sessions) of an active person on the list (see people).

AUTH_DISABLED=true is a localhost-only development bypass (enforced in config.Settings): everybody is the owner.
"""
from fastapi import Depends, HTTPException, Request, status
from starlette.concurrency import run_in_threadpool

from . import auth_sessions, people, zone
from .config import get_settings

USER_HEADER = "X-ApplTrack-User"  # who the page believes it is showing
DEMO_ID = "demo"
OTHER_PERSON = {"code": "other_person", "message": "Somebody else is signed in on this browser now."}


def _demo_person() -> people.Person:
    from .demo.seed import DEMO_USER

    return people.Person(id=DEMO_ID, email=DEMO_USER["email"], name=DEMO_USER["name"], status=people.ACTIVE)


def current_person(request: Request) -> people.Person | None:
    """Who is asking, or None. Reads the database: call it from a worker thread, never on the event loop."""
    s = get_settings()
    if s.demo_mode:  # the public demo has one invented user and no sign-in
        return _demo_person()
    if s.auth_disabled:
        return people.owner()
    return auth_sessions.lookup(request.session.get("sid"))


async def require_user(request: Request) -> people.Person:
    """The person this request works for, or 401. Checked on the server for every request.

    Async so that the time zone it sets is seen by the endpoint: a context variable set in a sync dependency stays in
    that dependency's thread. The reads themselves happen in the thread pool.
    """
    person = await run_in_threadpool(current_person, request)
    if person is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    expected = request.headers.get(USER_HEADER)
    # An old tab of one person after another signed in: nothing is done for it.
    if expected is not None and expected != person.id and not get_settings().demo_mode:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=OTHER_PERSON)
    zone.use(person.time_zone)
    return person


def require_owner(person: people.Person = Depends(require_user)) -> people.Person:
    if not person.is_owner:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only the owner can do this.")
    return person

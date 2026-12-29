from fastapi import APIRouter, Depends

from .. import gmail, gmail_link
from ..auth import require_user
from ..config import get_settings
from ..db import user_db
from ..people import Person

router = APIRouter(prefix="/gmail", tags=["gmail"])


@router.get("/status")
def gmail_status(person: Person = Depends(require_user)) -> dict:
    """Is Gmail connected, and is the stored token usable? (`reconnect_required` drives the Reconnect Gmail prompt.)"""
    return gmail.status(user_db(person), get_settings(), person.email)


@router.post("/disconnect")
def disconnect(person: Person = Depends(require_user)) -> dict:
    """Stop reading Gmail and withdraw the permission. The session, the applications and their history stay."""
    client, s = user_db(person), get_settings()
    confirmed = gmail_link.disconnect(client, person.email, withdraw=lambda row: gmail_link.withdraw_at_google(row, s))
    answer = gmail.status(client, s, person.email)
    if confirmed and answer["state"] == gmail_link.DISCONNECTED:  # true even if it could not be noted
        answer["withdrawn"] = True
    return answer

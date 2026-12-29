from fastapi import APIRouter, Depends

from .. import gmail, gmail_link
from ..auth import require_user
from ..config import get_settings
from ..db import get_client

router = APIRouter(prefix="/gmail", tags=["gmail"])


@router.get("/status")
def gmail_status(user: str = Depends(require_user)) -> dict:
    """Is Gmail connected, and is the stored token usable? (`reconnect_required` drives the Reconnect Gmail prompt.)"""
    return gmail.status(get_client(), get_settings(), user)


@router.post("/disconnect")
def disconnect(user: str = Depends(require_user)) -> dict:
    """Stop reading Gmail and withdraw the permission. The session, the applications and their history stay."""
    client, s = get_client(), get_settings()
    gmail_link.disconnect(client, user, withdraw=lambda row: gmail_link.withdraw_at_google(row, s))
    return gmail.status(client, s, user)

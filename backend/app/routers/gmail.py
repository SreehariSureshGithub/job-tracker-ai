from fastapi import APIRouter, Depends

from .. import gmail
from ..auth import require_user
from ..config import get_settings
from ..db import get_client

router = APIRouter(prefix="/gmail", tags=["gmail"])


@router.get("/status")
def gmail_status(_user: str = Depends(require_user)) -> dict:
    """Is the stored Gmail token usable? `reconnect_required` drives the Reconnect Gmail prompt."""
    return gmail.status(get_client(), get_settings())

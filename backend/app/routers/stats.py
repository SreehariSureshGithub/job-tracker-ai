from fastapi import APIRouter, Depends

from .. import applications_repo as repo
from .. import stats
from ..auth import require_user
from ..config import get_settings
from ..db import get_client
from ..logic import today_local, with_computed

router = APIRouter(prefix="/stats", tags=["stats"])


def _rows() -> tuple[list[dict], object]:
    today = today_local()
    days = get_settings().ghosted_after_days
    return [with_computed(r, today, days) for r in repo.fetch_all_applications(get_client())], today


@router.get("/overview")
def overview(_user: str = Depends(require_user)) -> dict:
    rows, today = _rows()
    return {**stats.overview(rows, today), "ghosted_after_days": get_settings().ghosted_after_days}


@router.get("/charts")
def charts(_user: str = Depends(require_user)) -> dict:
    rows, today = _rows()
    return stats.charts(rows, today)

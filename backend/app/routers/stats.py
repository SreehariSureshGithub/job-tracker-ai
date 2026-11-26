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


@router.get("/actions")
def actions(_user: str = Depends(require_user)) -> dict:
    """Dashboard action panel: follow-ups due, upcoming interviews, open review items."""
    from .. import actions as act

    rows, today = _rows()
    s = get_settings()
    open_n = get_client().table("review_items").select("id", count="exact").eq("status", "open").limit(1).execute().count
    return {
        "follow_ups_due": act.follow_ups_due(rows, today, s.follow_up_after_days),
        "follow_up_after_days": s.follow_up_after_days,
        "interviews": act.upcoming_interviews(rows, act.utcnow()),
        "needs_review": int(open_n or 0),
    }


@router.get("/insight")
def insight(_user: str = Depends(require_user)) -> dict:
    """This week's one-line insight (cached per week). Built from aggregated numbers only."""
    return _insight(refresh=False)


@router.post("/insight/refresh")
def refresh_insight(_user: str = Depends(require_user)) -> dict:
    """A fresh insight (may spend one AI call): a POST, so a link on another site cannot trigger it."""
    return _insight(refresh=True)


def _insight(*, refresh: bool) -> dict:
    from .. import insights, state_repo
    from ..ai import AiService

    class _State:
        def __init__(self, c):
            self.c = c

        def get_state(self, k):
            return state_repo.get_state(self.c, k)

        def set_state(self, k, v):
            state_repo.set_state(self.c, k, v)

    rows, today = _rows()
    s = get_settings()
    client = get_client()
    ai = AiService.from_settings(client, s, [])
    ai.begin()
    return insights.get_insight(_State(client), rows, today, s.follow_up_after_days, ai, refresh=refresh)

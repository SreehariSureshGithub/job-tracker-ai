from datetime import date

from fastapi import APIRouter, Depends

from .. import applications_repo as repo
from .. import gmail_link, stats
from ..auth import require_user
from ..config import get_settings
from ..db import user_db
from ..logic import today_local
from ..people import Person
from .applications import computed

router = APIRouter(prefix="/stats", tags=["stats"])


def _rows(person: Person) -> tuple[list[dict], date, date]:
    """(rows, the day reminders stand at, today). Weekly numbers count to today; follow-ups to the reminder day."""
    client = user_db(person)
    day = gmail_link.reminder_day(client)
    return computed(client, repo.fetch_all_applications(client), day), day, today_local()


@router.get("/overview")
def overview(person: Person = Depends(require_user)) -> dict:
    rows, _, today = _rows(person)
    return {**stats.overview(rows, today), "ghosted_after_days": get_settings().ghosted_after_days}


@router.get("/charts")
def charts(person: Person = Depends(require_user)) -> dict:
    rows, _, today = _rows(person)
    return stats.charts(rows, today)


@router.get("/actions")
def actions(person: Person = Depends(require_user)) -> dict:
    """Dashboard action panel: follow-ups due, upcoming interviews, open review items."""
    from .. import actions as act

    rows, day, _ = _rows(person)
    s = get_settings()
    open_n = user_db(person).table("review_items").select("id", count="exact").eq("status", "open").limit(1).execute().count
    return {
        "follow_ups_due": act.follow_ups_due(rows, day, s.follow_up_after_days),
        "follow_up_after_days": s.follow_up_after_days,
        "interviews": act.upcoming_interviews(rows, act.utcnow()),
        "needs_review": int(open_n or 0),
    }


@router.get("/insight")
def insight(person: Person = Depends(require_user)) -> dict:
    """This week's one-line insight (cached per week). Built from aggregated numbers only."""
    return _insight(person, refresh=False)


@router.post("/insight/refresh")
def refresh_insight(person: Person = Depends(require_user)) -> dict:
    """A fresh insight (may spend one AI call): a POST, so a link on another site cannot trigger it."""
    return _insight(person, refresh=True)


def _insight(person: Person, *, refresh: bool) -> dict:
    from .. import insights, state_repo
    from ..ai import AiService

    class _State:
        def __init__(self, c):
            self.c = c

        def get_state(self, k):
            return state_repo.get_state(self.c, k)

        def set_state(self, k, v):
            state_repo.set_state(self.c, k, v)

    rows, day, today = _rows(person)
    s = get_settings()
    client = user_db(person)
    ai = AiService.from_settings(client, s, [], person)
    ai.begin()
    return insights.get_insight(_State(client), rows, today, s.follow_up_after_days, ai, refresh=refresh, due_day=day)

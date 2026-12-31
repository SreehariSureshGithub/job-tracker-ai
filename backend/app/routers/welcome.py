"""The first steps after an invitation, and the import that Settings offers too. Not mounted in the demo."""
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from .. import gmail_link, sync, sync_gate, welcome
from ..auth import require_user
from ..db import user_db
from ..people import Person
from ..sync_job import JOBS
from .sync import start_job

router = APIRouter(tags=["welcome"])

BUSY = "Your mail is being read right now. Wait until that is done, then try again."
_opening = sync_gate.KeyedLocks()  # one press of a person after the other: the second must not undo the first


@router.get("/welcome")
def show(person: Person = Depends(require_user)) -> dict[str, Any]:
    return welcome.view(user_db(person), person)


class StepIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    step: Literal[(*welcome.STEPS, *welcome.OLD_STEPS, welcome.FINISHED)]  # type: ignore[valid-type]


@router.post("/welcome")
def go(body: StepIn, person: Person = Depends(require_user)) -> dict[str, Any]:
    client = user_db(person)
    return welcome.view(client, welcome.go_to(client, person, body.step))


class ImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: int | None = None
    since: date | None = None


@router.post("/import", status_code=202)
def start_import(body: ImportIn, person: Person = Depends(require_user)) -> dict[str, Any]:
    """Read mail from a day on, in the background. Cut short, it goes on with the next sync."""
    if person.is_owner:
        raise HTTPException(403, "The first import is for people who were invited.")
    try:
        since = welcome.chosen_day(body.days, body.since)
    except welcome.BadDate as e:
        raise HTTPException(422, str(e)) from e
    client = user_db(person)
    if gmail_link.state(client)[0] != gmail_link.CONNECTED:
        raise HTTPException(409, "Connect Gmail first.")
    with _opening.get(person.id):
        job = JOBS.get(person.id)
        if (job and job.running) or sync.is_running(person.id):
            raise HTTPException(409, BUSY)
        before = welcome.stored_import(client)
        chosen = welcome.open_import(client, since)
        job, started = start_job(person)
        if not started:  # a sync of another tab was faster, and may not know of the day
            welcome.put_back(client, before)
            raise HTTPException(409, BUSY)
    return {"started": True, "job": job.public(), "import": chosen}

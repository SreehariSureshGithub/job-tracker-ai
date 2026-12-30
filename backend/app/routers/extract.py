from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .. import extract as ex
from ..ai import AiService
from ..auth import require_user
from ..config import get_settings
from ..db import user_db
from ..people import Person
from ..ratelimit import Limiter

router = APIRouter(tags=["extract"])
_asked = Limiter()
OFTEN = ("extract", 20, 60)  # per person: job posts read in a minute


class ExtractIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    url: str | None = Field(default=None, max_length=2000)
    text: str | None = Field(default=None, max_length=50_000)


@router.post("/extract-job")
def extract_job(body: ExtractIn, person: Person = Depends(require_user)) -> dict[str, Any]:
    """Paste a job link or the posting text -> prefill fields. Nothing is saved."""
    if _asked.allow(person.id, *OFTEN) is not None:
        raise HTTPException(429, "That was a lot of job posts at once. Wait a minute, then try again.")
    s = get_settings()
    client = user_db(person)
    ai = AiService.from_settings(client, s, [s.own_name if person.is_owner else "", person.name or ""], person)
    ai.begin()
    try:
        return ex.extract(url=body.url or None, text=body.text or None, ai=ai)
    except ex.ExtractError as e:
        raise HTTPException(422, str(e)) from e

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .. import extract as ex
from ..ai import AiService
from ..auth import require_user
from ..config import get_settings
from ..db import user_db
from ..people import Person

router = APIRouter(tags=["extract"])


class ExtractIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    url: str | None = Field(default=None, max_length=2000)
    text: str | None = Field(default=None, max_length=50_000)


@router.post("/extract-job")
def extract_job(body: ExtractIn, person: Person = Depends(require_user)) -> dict[str, Any]:
    """Paste a job link or the posting text -> prefill fields. Nothing is saved."""
    s = get_settings()
    client = user_db(person)
    ai = AiService.from_settings(client, s, [s.own_name] if person.is_owner else [], person)
    ai.begin()
    try:
        return ex.extract(url=body.url or None, text=body.text or None, ai=ai)
    except ex.ExtractError as e:
        raise HTTPException(422, str(e)) from e

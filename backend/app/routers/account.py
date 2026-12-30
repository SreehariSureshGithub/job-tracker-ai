"""Your own data and account: download it, delete it. Not mounted in the demo."""
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .. import leaving, my_data, people, zone
from ..auth import require_user
from ..db import user_db
from ..people import Person

router = APIRouter(prefix="/account", tags=["account"])


@router.get("/export")
def export(person: Person = Depends(require_user)) -> Response:
    day = datetime.now(timezone.utc).astimezone(zone.current()).date().isoformat()
    content = my_data.archive(user_db(person), person, people.listed(person.id))
    return Response(content, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="appltrack-data-{day}.zip"', "Cache-Control": "no-store"})


class Confirmed(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: str = Field(max_length=300)


@router.post("/delete")
def delete(body: Confirmed, request: Request, person: Person = Depends(require_user)) -> dict[str, Any]:
    if person.role == people.OWNER:
        raise HTTPException(403, "The owner's account cannot be deleted here.")
    if not people.same_text(body.confirm, person.email):
        raise HTTPException(400, "That is not the address of this account. Nothing was deleted.")
    try:
        withdrawn = leaving.delete(person)
    except leaving.NotDeleted:
        request.session.clear()
        raise HTTPException(503, "Your account could not be deleted just now, and your data is still there. You are signed "
                                 "out, and Gmail may be disconnected. Sign in again and try once more.") from None
    request.session.clear()
    return {"deleted": True, "permission_withdrawn": withdrawn}

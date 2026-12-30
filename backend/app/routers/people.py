"""Settings, People: who is invited. Owner only, and nothing about what anybody tracks. Not mounted in the demo."""
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .. import leaving, people
from ..auth import require_owner

router = APIRouter(prefix="/people", tags=["people"], dependencies=[Depends(require_owner)])


class InviteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str  # length and shape are checked by people.invite, so that the answer is a sentence


def _made(change, *args: str) -> Any:
    try:
        return change(*args)
    except people.Refused as e:
        raise HTTPException(e.status, str(e)) from e


@router.get("")
def list_people() -> dict[str, Any]:
    return {"people": people.listing()}


@router.post("", status_code=201)
def invite(body: InviteIn) -> dict[str, Any]:
    """Puts the address on the list. No e-mail is sent: the owner sends the link."""
    return _made(people.invite, body.email)


@router.post("/{person_id}/block")
def block(person_id: str) -> dict[str, Any]:
    return _made(people.block, person_id)


@router.post("/{person_id}/unblock")
def unblock(person_id: str) -> dict[str, Any]:
    return _made(people.unblock, person_id)


class RemoveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: str = Field(max_length=300)


@router.post("/{person_id}/remove")
def remove(person_id: str, body: RemoveIn) -> dict[str, Any]:
    """The person and everything about them. The answer says nothing of what there was, except that a Gmail permission
    may be left at Google: only that person can take it away there, and somebody has to tell them."""
    person = _made(people.to_remove, person_id, body.confirm)
    try:
        withdrawn = leaving.delete(person)
    except leaving.NotDeleted:
        raise HTTPException(503, "This person could not be removed just now. Their data is still there; they are signed "
                                 "out, and Gmail may be disconnected. Try again.") from None
    return {"removed": True, **({"permission_may_remain": True} if withdrawn is False else {})}

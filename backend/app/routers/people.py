"""Settings, People: who is invited. Owner only, and nothing about what anybody tracks. Not mounted in the demo."""
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from .. import people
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

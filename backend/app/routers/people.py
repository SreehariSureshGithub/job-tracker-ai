"""Settings, People: who is invited. Owner only, and nothing about what anybody tracks. Not mounted in the demo."""
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .. import invitations, invite_sender, leaving, people
from ..auth import require_owner
from ..config import get_settings
from ..people import Person

router = APIRouter(prefix="/people", tags=["people"], dependencies=[Depends(require_owner)])


class InviteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str  # length and shape are checked by people.invite, so that the answer is a sentence


def _made(change, *args: Any) -> Any:
    try:
        return change(*args)
    except people.Refused as e:
        raise HTTPException(e.status, str(e)) from e


@router.get("")
def list_people(owner: Person = Depends(require_owner)) -> dict[str, Any]:
    s = get_settings()
    return {"people": invitations.shown(owner, people.listing()), "sending": invite_sender.status(owner, s),
            "invitation_text": invitations.text(s.frontend_url)}


@router.post("", status_code=201)
def invite(body: InviteIn, owner: Person = Depends(require_owner)) -> dict[str, Any]:
    """Puts the address on the list, then sends the invitation e-mail if a sending address is connected. The person stays
    on the list whatever becomes of the e-mail; `invitation` in the answer says it."""
    return invitations.after_adding(owner, _made(people.invite, body.email))


@router.post("/{person_id}/invitation")
def send_invitation(person_id: str, owner: Person = Depends(require_owner)) -> dict[str, Any]:
    """Send again, or for the first time."""
    return _made(invitations.send_again, owner, person_id)


@router.post("/sending/test")
def send_test(owner: Person = Depends(require_owner)) -> dict[str, Any]:
    note = _made(invitations.send_test, owner)
    return {"invitation": note, "sending": invite_sender.status(owner, get_settings())}


@router.post("/sending/disconnect")
def disconnect_sending(owner: Person = Depends(require_owner)) -> dict[str, Any]:
    s = get_settings()
    withdrawn = invite_sender.disconnect(owner, s)
    return {"sending": invite_sender.status(owner, s), "withdrawn": withdrawn}


@router.post("/{person_id}/block")
def block(person_id: str, owner: Person = Depends(require_owner)) -> dict[str, Any]:
    return invitations.shown_after(owner, _made(people.block, person_id))


@router.post("/{person_id}/unblock")
def unblock(person_id: str, owner: Person = Depends(require_owner)) -> dict[str, Any]:
    return invitations.shown_after(owner, _made(people.unblock, person_id))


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

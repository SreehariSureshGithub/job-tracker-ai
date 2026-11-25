"""Coexistence rules for AUTOMATED status changes (spec section 5, rules 4-5). Pure functions, no I/O.

Automation never overwrites what a human (you, or Claude via the connector) decided, never touches a locked row,
and never regresses a status. When it is not allowed to apply something that looks meaningful, it asks instead
(a `blocked_status_change` review item); when the suggestion is merely stale or redundant, it stays silent.
"""
from dataclasses import dataclass

# Progression, lowest to highest. Ghosted is the floor: any real reply overrides it.
PROGRESSION = ["Ghosted", "Waiting for Reply", "Under Review", "Moved to Next Stage", "Interview Scheduled", "Offer"]
_RANK = {s: i for i, s in enumerate(PROGRESSION)}
TERMINAL = {"Rejected", "Withdrawn"}

APPLY = "apply"
SKIP = "skip"
REVIEW = "review"


@dataclass(frozen=True)
class Decision:
    action: str  # apply | skip | review
    reason: str = ""


def rank(status: str) -> int | None:
    return _RANK.get(status)


def needs_status_actor(current: str, proposed: str | None) -> bool:
    """Only a rejection landing on an advanced status depends on who set that status (saves a DB lookup)."""
    return proposed == "Rejected" and current in ("Interview Scheduled", "Offer")


def decide_status(current: str, proposed: str | None, *, locked: bool, updated_by: str) -> Decision:
    """Should automation change `current` to `proposed`?

    `updated_by` is who last wrote the row: 'app' (automation may keep moving it), or 'user' / 'claude'
    (a human decision it must respect).
    """
    d = _decide(current, proposed, updated_by)
    if locked and d.action in (APPLY, REVIEW):
        # Only worth asking about if the change would otherwise have happened (or been flagged).
        return Decision(REVIEW, "Status is locked; automation only suggests.")
    return d


def _decide(current: str, proposed: str | None, updated_by: str) -> Decision:
    if not proposed or proposed == current:
        return Decision(SKIP, "no change")

    if current in TERMINAL:
        # Employer re-engaging after a rejection/withdrawal is worth a human look; anything else is noise.
        if proposed in ("Moved to Next Stage", "Interview Scheduled", "Offer"):
            return Decision(REVIEW, f"Application is {current}, but a reply suggests {proposed}.")
        return Decision(SKIP, f"Already {current}")

    human_set = updated_by in ("user", "claude")

    if proposed == "Rejected":
        cur_rank = rank(current)
        if current == "Offer" or (human_set and cur_rank is not None and cur_rank >= rank("Interview Scheduled")):
            who = "you" if updated_by == "user" else "Claude" if updated_by == "claude" else "the app"
            return Decision(REVIEW, f"Looks like a rejection, but status {current} was set by {who}.")
        return Decision(APPLY, "rejection")

    cur_rank, new_rank = rank(current), rank(proposed)
    if cur_rank is None or new_rank is None:
        return Decision(SKIP, f"Unknown transition {current} -> {proposed}")
    if new_rank > cur_rank:
        return Decision(APPLY, "advance")
    return Decision(SKIP, f"{proposed} is less advanced than {current}")

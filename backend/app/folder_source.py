"""The exported mail (scripts/export_mail.py) as a mail source, so the whole sync can be replayed offline.

Same methods as GmailSource, read-only, and the same answer every time: no network, no clock.
"""
import json
import re
from datetime import datetime
from pathlib import Path

from .gmail import MailBody, MailMeta, MailRef

_AFTER = re.compile(r"^after:(\d+)$")
# The sync never asks for chats, drafts or scheduled mail; the export holds none, the labels are checked all the same.
_EXCLUDED = {"-in:chats": "CHAT", "-in:drafts": "DRAFT", "-in:scheduled": "SCHEDULED"}


class FolderSource:
    """Holdout mail belongs to the tester: it is left out unless asked for."""

    def __init__(self, folder: str | Path, *, include_holdout: bool = False):
        self.folder = Path(folder)
        splits = ("dev", "other", "holdout") if include_holdout else ("dev", "other")
        manifest = self.folder / "manifest.json"
        if not manifest.is_file():
            raise FileNotFoundError(f"No mail export in {self.folder} (manifest.json is missing)")
        self.own_address: str = json.loads(manifest.read_text(encoding="utf-8")).get("owner_address", "")
        self._paths: dict[str, Path] = {}
        self._meta: dict[str, MailMeta] = {}
        for split in splits:
            for path in sorted((self.folder / split).glob("*.json")):
                rec = json.loads(path.read_text(encoding="utf-8"))
                self._paths[rec["id"]] = path
                self._meta[rec["id"]] = _meta(rec)

    def profile_history_id(self) -> str | None:
        return None  # a folder has no mailbox history, and the sync then stores none

    def list_refs(self, query: str) -> list[MailRef]:
        """Newest first, like Gmail. Only the terms the sync uses; anything else is an error, not silently ignored."""
        found = list(self._meta.values())
        for term in query.split():
            if m := _AFTER.match(term):
                found = [x for x in found if x.received_at.timestamp() >= int(m.group(1))]
            elif term == "in:sent":
                found = [x for x in found if x.is_sent]
            elif term in _EXCLUDED:
                found = [x for x in found if _EXCLUDED[term] not in x.labels]
            else:
                raise ValueError(f"FolderSource does not support the query term {term!r}")
        found.sort(key=lambda x: (x.received_at, x.id), reverse=True)
        return [MailRef(x.id, x.thread_id) for x in found]

    def metadata(self, ids: list[str]) -> dict[str, MailMeta]:
        return {i: self._meta[i] for i in ids if i in self._meta}  # unknown ids are skipped, like a Gmail 404

    def fetch_full(self, ids: list[str]) -> dict[str, tuple[MailMeta, MailBody]]:
        out: dict[str, tuple[MailMeta, MailBody]] = {}
        for i in ids:
            if i not in self._paths:
                continue
            rec = json.loads(self._paths[i].read_text(encoding="utf-8"))
            out[i] = (self._meta[i], MailBody(text=rec["text"], html=rec["html"], attachments=list(rec["attachments"])))
        return out


def _meta(rec: dict) -> MailMeta:
    h = rec["headers"]
    return MailMeta(
        id=rec["id"],
        thread_id=rec["thread_id"],
        from_header=h.get("From", ""),
        subject=h.get("Subject", ""),
        received_at=datetime.fromisoformat(rec["date"]),
        labels=list(rec["labels"]),
        to_header=", ".join(v for v in (h.get("To"), h.get("Cc")) if v),
        auth_results=h.get("Authentication-Results", ""),
        snippet=rec.get("snippet", ""),
    )

"""Request models for user-facing writes."""
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .constants import PLATFORMS, STATUSES

Status = Literal[tuple(STATUSES)]  # type: ignore[valid-type]
Platform = Literal[tuple(PLATFORMS)]  # type: ignore[valid-type]

# Generous limits (the longest real values are well under a third of these); they keep one request, and one demo
# copy, from growing without bound.
SHORT_TEXT = 300
SUMMARY_TEXT = 2000
NOTES_TEXT = 5000

_NULLABLE_TEXT = ("location", "job_ref", "contact", "latest_reply_summary", "notes")
_NOT_NULL = (
    "date_applied",
    "company",
    "role",
    "platform",
    "status",
    "last_update_date",
    "follow_up_count",
    "status_locked",
)


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator(*_NULLABLE_TEXT, mode="before", check_fields=False)
    @classmethod
    def _blank_to_none(cls, v):
        if isinstance(v, str) and not v.strip():
            return None
        return v


class ApplicationCreate(_Base):
    company: str = Field(min_length=1, max_length=SHORT_TEXT)
    role: str = Field(min_length=1, max_length=SHORT_TEXT)
    date_applied: date | None = None  # DB default: today
    location: str | None = Field(default=None, max_length=SHORT_TEXT)
    platform: Platform = "Other"
    job_ref: str | None = Field(default=None, max_length=SHORT_TEXT)
    contact: str | None = Field(default=None, max_length=SHORT_TEXT)
    status: Status = "Waiting for Reply"
    last_update_date: date | None = None
    latest_reply_summary: str | None = Field(default=None, max_length=SUMMARY_TEXT)
    notes: str | None = Field(default=None, max_length=NOTES_TEXT)
    follow_up_count: int = Field(0, ge=0, le=1000)
    last_follow_up_date: date | None = None
    status_locked: bool = False
    interview_at: datetime | None = None


class ApplicationUpdate(_Base):
    """Partial update. Only fields present in the request body are written."""

    expected_updated_at: str = Field(min_length=1, max_length=64)

    company: str | None = Field(default=None, min_length=1, max_length=SHORT_TEXT)
    role: str | None = Field(default=None, min_length=1, max_length=SHORT_TEXT)
    date_applied: date | None = None
    location: str | None = Field(default=None, max_length=SHORT_TEXT)
    platform: Platform | None = None
    job_ref: str | None = Field(default=None, max_length=SHORT_TEXT)
    contact: str | None = Field(default=None, max_length=SHORT_TEXT)
    status: Status | None = None
    last_update_date: date | None = None
    latest_reply_summary: str | None = Field(default=None, max_length=SUMMARY_TEXT)
    notes: str | None = Field(default=None, max_length=NOTES_TEXT)
    follow_up_count: int | None = Field(default=None, ge=0, le=1000)
    last_follow_up_date: date | None = None
    status_locked: bool | None = None
    interview_at: datetime | None = None

    @model_validator(mode="after")
    def _no_null_for_required_columns(self):
        for f in _NOT_NULL:
            if f in self.model_fields_set and getattr(self, f) is None:
                raise ValueError(f"{f} cannot be null")
        return self

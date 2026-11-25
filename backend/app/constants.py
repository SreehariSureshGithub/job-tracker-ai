"""Enumerations that mirror the database CHECK constraints."""

STATUSES = [
    "Waiting for Reply",
    "Under Review",
    "Moved to Next Stage",
    "Interview Scheduled",
    "Offer",
    "Rejected",
    "Withdrawn",
    "Ghosted",
]

PLATFORMS = [
    "LinkedIn",
    "Indeed",
    "Direct Email",
    "Bayt",
    "Naukrigulf",
    "Company Website",
    "Referral",
    "Other",
]

# Writers this app is allowed to act as. 'claude' is reserved for the Supabase connector.
APP_ACTORS = ("app", "user")

# Display/sort order of the pipeline (section 5 of the spec).
STATUS_RANK = {
    "Waiting for Reply": 0,
    "Under Review": 1,
    "Moved to Next Stage": 2,
    "Interview Scheduled": 3,
    "Offer": 4,
    "Rejected": 5,
    "Withdrawn": 6,
    "Ghosted": 7,
}

DISPLAY_TZ = "Asia/Dubai"

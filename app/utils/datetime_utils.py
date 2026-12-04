"""
Timezone-aware UTC datetime helpers.
"""

from datetime import datetime, timezone


def utcnow_aware() -> datetime:
    """Return the current UTC time as a timezone-aware datetime."""
    return datetime.now(timezone.utc)


def ensure_aware(dt: datetime | None) -> datetime | None:
    """Ensure a datetime loaded from MongoDB/mongomock is UTC-aware."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt

"""
Audit logging service for recording business and security actions.
"""

from typing import Any, Optional

from app.models.audit import AuditLog
from app.utils.datetime_utils import utcnow_aware


def log(
    actor,
    action: str,
    entity_type: str,
    entity_id: Any = None,
    summary: str = "",
    meta: Optional[dict] = None,
) -> AuditLog:
    """Create and persist an AuditLog entry."""
    actor_id = getattr(actor, "id", actor) if actor is not None else None
    entry = AuditLog(
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        summary=summary[:255],
        meta_data=meta or {},
        created_at=utcnow_aware(),
    )
    entry.save()
    return entry

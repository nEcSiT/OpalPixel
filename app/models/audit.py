"""
AuditLog document model.
"""

import mongoengine as me

from app.utils.datetime_utils import utcnow_aware


class AuditLog(me.Document):
    """Immutable audit trail for security and business events."""

    meta = {
        "collection": "audit_logs",
        "indexes": ["entity_type", "entity_id", "actor_id", "-created_at"],
    }

    actor_id = me.ObjectIdField()
    action = me.StringField(required=True, max_length=60)
    entity_type = me.StringField(required=True, max_length=40)
    entity_id = me.ObjectIdField()
    summary = me.StringField(required=True, max_length=255)
    meta_data = me.DictField(default=dict)
    created_at = me.DateTimeField(default=utcnow_aware)

    @property
    def actor(self):
        if self.actor_id:
            from app.models.user import User
            return User.objects(id=self.actor_id).first()
        return None

    @property
    def actor_name(self) -> str:
        act = self.actor
        return act.full_name if act else "System"

    def __repr__(self) -> str:
        return f"<AuditLog {self.action} {self.entity_type}>"

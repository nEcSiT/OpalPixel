"""
PasswordResetRequest document model.
"""

import mongoengine as me

from app.utils.datetime_utils import utcnow_aware


class PasswordResetRequest(me.Document):
    """Employee password reset request for system admin action."""

    meta = {
        "collection": "password_resets",
        "indexes": ["worker_id", "status", "-date_requested"],
    }

    user_id = me.ObjectIdField(required=True)
    worker_id = me.StringField(required=True, max_length=50)
    full_name = me.StringField(max_length=100)
    otp_code = me.StringField(max_length=10)  # deprecated; never store plaintext codes
    status = me.StringField(default="pending", max_length=20)
    date_requested = me.DateTimeField(default=utcnow_aware)
    date_approved = me.DateTimeField()
    date_used = me.DateTimeField()

    @property
    def user(self):
        """Resolve user_id to User document."""
        from app.models.user import User
        return User.objects(id=self.user_id).first()

    def __repr__(self) -> str:
        return f"<PasswordResetRequest {self.worker_id} ({self.status})>"

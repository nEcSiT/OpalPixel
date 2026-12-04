"""
User document model.
"""

import mongoengine as me
from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app.utils.datetime_utils import utcnow_aware


class User(UserMixin, me.Document):
    """Application user — admin or worker."""

    meta = {"collection": "users", "indexes": ["worker_id", "status"]}

    full_name = me.StringField(required=True, max_length=100)
    worker_id = me.StringField(required=True, unique=True, max_length=50)
    position = me.StringField(max_length=50)
    nationality = me.StringField(max_length=80)
    location = me.StringField(max_length=150)
    address = me.StringField(max_length=255)
    image_path = me.StringField(max_length=512)
    image_file_id = me.StringField(max_length=100)
    role = me.StringField(default="worker", required=True, max_length=20)
    status = me.StringField(
        choices=("invited", "active", "deactivated"),
        default="active",
        required=True,
    )
    password_hash = me.StringField(max_length=256)
    activation_code_hash = me.StringField(max_length=256)
    activation_expires_at = me.DateTimeField()
    activation_attempts = me.IntField(default=0)
    activation_code_kind = me.StringField(max_length=20)  # "activation" | "reset"
    activation_verified_until = me.DateTimeField()
    last_login_at = me.DateTimeField()
    reset_otp = me.StringField(max_length=10)  # deprecated legacy field
    must_reset_password = me.BooleanField(default=False)
    date_created = me.DateTimeField(default=utcnow_aware)

    @property
    def is_active(self) -> bool:
        """Flask-Login active flag derived from account status."""
        return getattr(self, "status", "active") == "active"

    @property
    def invoices(self):
        """Invoices created by this user."""
        from app.models.invoice import Invoice
        return Invoice.objects(user_id=self.id)

    @property
    def created_at(self):
        """Alias for date_created."""
        return self.date_created

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        if self.password_hash and password:
            return check_password_hash(self.password_hash, password)
        return False

    def set_activation_code(self, code: str, expires_at, kind: str = "activation") -> None:
        """Store a hashed single-use 6-digit activation or reset code."""
        self.activation_code_hash = generate_password_hash(code)
        self.activation_expires_at = expires_at
        self.activation_attempts = 0
        self.activation_code_kind = kind
        self.activation_verified_until = None
        self.reset_otp = None

    def clear_activation_code(self) -> None:
        """Remove activation/reset code fields after use or expiry."""
        self.activation_code_hash = None
        self.activation_expires_at = None
        self.activation_attempts = 0
        self.activation_code_kind = None
        self.activation_verified_until = None
        self.reset_otp = None

    def check_activation_code(self, code: str) -> bool:
        if self.activation_code_hash and code:
            return check_password_hash(self.activation_code_hash, code)
        return False

    def __repr__(self) -> str:
        return f"<User {self.worker_id}>"

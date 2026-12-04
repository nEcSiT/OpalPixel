"""
Customer CRM document model and embedded subdocuments.
"""

import re
import mongoengine as me

from app.utils.datetime_utils import utcnow_aware


def normalize_phone(phone: str | None) -> str | None:
    """Normalize Ghana / international phone numbers to E.164-like form."""
    if not phone:
        return None
    cleaned = re.sub(r"[\s\-()]+", "", phone.strip())
    if not cleaned:
        return None
    if cleaned.startswith("00") and len(cleaned) > 4:
        cleaned = "+" + cleaned[2:]
    elif cleaned.startswith("0") and len(cleaned) == 10 and cleaned[1:].isdigit():
        cleaned = "+233" + cleaned[1:]
    elif cleaned.startswith("233") and len(cleaned) == 12 and cleaned.isdigit():
        cleaned = "+" + cleaned
    return cleaned


def normalize_name(name: str | None) -> str:
    """Lowercase, strip punctuation, and collapse whitespace for matching."""
    if not name:
        return ""
    cleaned = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
    return re.sub(r"\s+", " ", cleaned)


class CustomerContact(me.EmbeddedDocument):
    """Additional contact person for a customer."""

    name = me.StringField(required=True, max_length=100)
    role = me.StringField(max_length=60)
    email = me.StringField(max_length=120)
    phone = me.StringField(max_length=30)


class CustomerNote(me.EmbeddedDocument):
    """Dated note recorded on a customer profile."""

    text = me.StringField(required=True, max_length=1000)
    author_id = me.ObjectIdField()
    author_name = me.StringField(max_length=100)
    created_at = me.DateTimeField(default=utcnow_aware)


class Customer(me.Document):
    """CRM customer record."""

    meta = {
        "collection": "customers",
        "indexes": [
            "customer_number",
            "normalized_name",
            "email",
            "phone_e164",
            "status",
            "tags",
            "-updated_at",
        ],
    }

    customer_number = me.StringField(unique=True, max_length=30)
    kind = me.StringField(choices=("business", "individual"), default="business")
    display_name = me.StringField(required=True, max_length=120)
    company_name = me.StringField(max_length=120)
    contact_person = me.StringField(max_length=100)
    email = me.StringField(max_length=120)
    phone = me.StringField(max_length=30)
    phone_e164 = me.StringField(max_length=20)
    whatsapp = me.StringField(max_length=30)
    address_line = me.StringField(max_length=255)
    city = me.StringField(max_length=80)
    region = me.StringField(max_length=80)
    country = me.StringField(default="Ghana", max_length=60)
    tin = me.StringField(max_length=40)

    contacts = me.EmbeddedDocumentListField(CustomerContact)
    tags = me.ListField(me.StringField(max_length=30))
    notes = me.EmbeddedDocumentListField(CustomerNote)

    default_tax_rate_bp = me.IntField()
    default_payment_plan = me.StringField(max_length=30)
    default_due_in_days = me.IntField()

    status = me.StringField(choices=("active", "archived"), default="active")
    merged_into = me.ReferenceField("self")
    created_by = me.ObjectIdField(required=True)
    created_at = me.DateTimeField(default=utcnow_aware)
    updated_at = me.DateTimeField(default=utcnow_aware)
    normalized_name = me.StringField(max_length=140)

    def clean(self):
        self.display_name = (self.display_name or "").strip()
        self.normalized_name = normalize_name(self.display_name)
        if self.email is not None:
            em = self.email.strip().lower()
            self.email = em or None
        self.phone_e164 = normalize_phone(self.phone)
        if self.tags:
            self.tags = sorted({t.strip().lower() for t in self.tags if t and t.strip()})
        self.updated_at = utcnow_aware()

    @property
    def full_address(self) -> str:
        parts = [p for p in (self.address_line, self.city, self.region) if p]
        if self.country and self.country.lower() != "ghana":
            parts.append(self.country)
        return ", ".join(parts)

    def to_snapshot_dict(self) -> dict:
        return {
            "name": self.display_name,
            "company": self.company_name or "",
            "email": self.email or "",
            "phone": self.phone or "",
            "address": self.full_address,
            "tin": self.tin or "",
        }

    def __repr__(self) -> str:
        return f"<Customer {self.customer_number} {self.display_name}>"

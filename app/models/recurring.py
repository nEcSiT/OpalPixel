"""
RecurringSchedule model for monthly/yearly automated invoice generation.
"""

import mongoengine as me

from app.models.invoice import InvoiceItem
from app.utils.datetime_utils import utcnow_aware


class RecurringSchedule(me.Document):
    """Defines a monthly or yearly recurring invoice schedule for a customer."""

    meta = {
        "collection": "recurring_schedules",
        "indexes": ["active", "next_run_date", "customer_id"],
    }

    title = me.StringField(required=True, max_length=120)
    customer_id = me.ObjectIdField(required=True)
    created_by = me.ObjectIdField(required=True)

    frequency = me.StringField(choices=("monthly", "yearly"), default="monthly")
    next_run_date = me.DateTimeField(required=True)
    auto_send = me.BooleanField(default=False)  # False -> draft, True -> sent

    payment_plan = me.StringField(default="70/30", max_length=30)
    tax_rate_bp = me.IntField(default=0)
    discount_minor = me.IntField(default=0)
    notes = me.StringField(max_length=1000)

    items = me.EmbeddedDocumentListField(InvoiceItem)
    active = me.BooleanField(default=True)
    last_run_at = me.DateTimeField()
    created_at = me.DateTimeField(default=utcnow_aware)

    def __repr__(self) -> str:
        return f"<RecurringSchedule {self.title} ({self.frequency})>"

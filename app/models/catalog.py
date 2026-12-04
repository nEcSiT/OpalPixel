"""
ServiceItem catalog model for reusable invoice line items.
"""

import mongoengine as me

from app.utils.datetime_utils import utcnow_aware


class ServiceItem(me.Document):
    """Reusable service/product item for quick selection in the invoice builder."""

    meta = {
        "collection": "service_items",
        "indexes": ["active", "name"],
    }

    name = me.StringField(required=True, max_length=120)
    description = me.StringField(max_length=255)
    default_unit_price_minor = me.IntField(default=0)
    unit = me.StringField(default="item", max_length=40)
    active = me.BooleanField(default=True)
    created_by = me.ObjectIdField()
    created_at = me.DateTimeField(default=utcnow_aware)
    updated_at = me.DateTimeField(default=utcnow_aware)

    def __repr__(self) -> str:
        return f"<ServiceItem {self.name}>"

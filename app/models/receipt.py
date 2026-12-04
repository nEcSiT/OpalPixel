"""
Receipt (payment record) document model.
"""

import mongoengine as me

from app.utils.datetime_utils import utcnow_aware
from app.utils.money import from_minor, to_minor


class Receipt(me.Document):
    """Payment receipt linked to an invoice (many receipts per invoice supported)."""

    meta = {
        "collection": "receipts",
        "indexes": ["invoice_id", "customer_id", "receipt_number", "-payment_date"],
    }

    invoice_id = me.ObjectIdField(required=True)
    customer_id = me.ObjectIdField()
    recorded_by = me.ObjectIdField()
    payment_date = me.DateTimeField(default=utcnow_aware)

    amount_minor = me.IntField(default=0)
    amount_paid = me.FloatField(default=0.0)

    method = me.StringField(choices=("momo", "bank", "cash", "other"), default="momo")
    reference = me.StringField(max_length=120)
    kind = me.StringField(choices=("deposit", "balance", "payment"), default="payment")
    receipt_number = me.StringField(unique=True, required=True, max_length=50)

    def clean(self):
        if not self.amount_minor and self.amount_paid:
            self.amount_minor = to_minor(self.amount_paid)
        self.amount_minor = max(0, int(self.amount_minor or 0))
        self.amount_paid = float(from_minor(self.amount_minor))

    @property
    def invoice(self):
        """Resolve invoice_id to the Invoice document."""
        if self.invoice_id:
            from app.models.invoice import Invoice
            return Invoice.objects(id=self.invoice_id).first()
        return None

    @property
    def recorder(self):
        """Resolve recorded_by to the User who recorded this payment."""
        if self.recorded_by:
            from app.models.user import User
            return User.objects(id=self.recorded_by).first()
        return None

    def __repr__(self) -> str:
        return f"<Receipt {self.receipt_number}>"

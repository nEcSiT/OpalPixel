"""
Invoice, InvoiceItem, and CustomerSnapshot document models.
"""

from decimal import Decimal, ROUND_HALF_UP

import mongoengine as me

from app.utils.datetime_utils import ensure_aware, utcnow_aware
from app.utils.money import from_minor, to_minor


class CustomerSnapshot(me.EmbeddedDocument):
    """Frozen customer details captured at invoice issue time."""

    name = me.StringField(max_length=120)
    company = me.StringField(max_length=120)
    email = me.StringField(max_length=120)
    phone = me.StringField(max_length=30)
    address = me.StringField(max_length=255)
    tin = me.StringField(max_length=40)


class InvoiceItem(me.EmbeddedDocument):
    """A single line item on an invoice (quantities as Decimal, money in minor units)."""

    description = me.StringField(required=True, max_length=200)
    quantity = me.DecimalField(required=True, precision=2, default=Decimal("1.00"))
    unit_price_minor = me.IntField(default=0)
    line_total_minor = me.IntField(default=0)

    # Legacy float fields kept synchronized for migration/back-compat
    unit_price = me.FloatField(default=0.0)
    total = me.FloatField(default=0.0)

    def clean(self):
        qty = Decimal(str(self.quantity if self.quantity is not None else "1"))
        if qty < Decimal("0.01"):
            qty = Decimal("0.01")
        self.quantity = qty.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        if not self.unit_price_minor and self.unit_price:
            self.unit_price_minor = to_minor(self.unit_price)
        self.unit_price_minor = max(0, int(self.unit_price_minor or 0))

        self.line_total_minor = int(
            (self.quantity * Decimal(self.unit_price_minor)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        )
        self.unit_price = float(from_minor(self.unit_price_minor))
        self.total = float(from_minor(self.line_total_minor))

    def __repr__(self) -> str:
        return f"<InvoiceItem {self.description[:30]}>"


class Invoice(me.Document):
    """Client invoice with embedded line items, CRM link, and minor-unit money fields."""

    meta = {
        "collection": "invoices",
        "indexes": ["invoice_number", "user_id", "customer_id", "status", "-date_created"],
    }

    invoice_number = me.StringField(unique=True, max_length=30)
    customer_id = me.ObjectIdField()
    customer_snapshot = me.EmbeddedDocumentField(CustomerSnapshot)

    # Legacy/cached client fields (kept in sync with snapshot for backwards compat)
    client_name = me.StringField(required=True, max_length=120)
    client_email = me.StringField(max_length=120)
    client_phone = me.StringField(max_length=30)
    client_address = me.StringField(max_length=255)

    # Minor-unit money fields (1 GH₵ = 100 pesewas)
    subtotal_minor = me.IntField(default=0)
    tax_rate_bp = me.IntField(default=0)       # basis points (1250 = 12.50%)
    tax_amount_minor = me.IntField(default=0)
    discount_minor = me.IntField(default=0)
    total_minor = me.IntField(default=0)
    paid_minor = me.IntField(default=0)

    # Legacy float fields kept synchronized for back-compat until float removal
    amount = me.FloatField(default=0.0)
    tax_rate = me.FloatField(default=0.0)
    tax_amount = me.FloatField(default=0.0)

    status = me.StringField(default="sent", required=True, max_length=20)
    payment_plan = me.StringField(default="70/30", max_length=30)
    notes = me.StringField(max_length=1000)

    issue_date = me.DateTimeField(default=utcnow_aware)
    date_created = me.DateTimeField(default=utcnow_aware)
    due_date = me.DateTimeField()
    sent_at = me.DateTimeField()

    void_reason = me.StringField(max_length=300)
    voided_by = me.ObjectIdField()
    voided_at = me.DateTimeField()
    public_token = me.StringField(max_length=128)

    user_id = me.ObjectIdField(required=True)
    items = me.EmbeddedDocumentListField(InvoiceItem)

    def clean(self):
        if not self.total_minor and self.amount:
            self.total_minor = to_minor(self.amount)
        if not self.tax_rate_bp and self.tax_rate:
            self.tax_rate_bp = max(0, int(round(float(self.tax_rate) * 100)))
        if not self.tax_amount_minor and self.tax_amount:
            self.tax_amount_minor = to_minor(self.tax_amount)

        self.total_minor = max(0, int(self.total_minor or 0))
        self.tax_rate_bp = max(0, int(self.tax_rate_bp or 0))
        self.tax_amount_minor = max(0, int(self.tax_amount_minor or 0))
        self.discount_minor = max(0, int(self.discount_minor or 0))
        self.paid_minor = max(0, int(self.paid_minor or 0))

        if not self.subtotal_minor:
            if self.items:
                for item in self.items:
                    item.clean()
                self.subtotal_minor = sum(item.line_total_minor for item in self.items)
            elif self.total_minor:
                self.subtotal_minor = max(0, self.total_minor - self.tax_amount_minor + self.discount_minor)

        if (self.status or "").lower() == "paid" and self.paid_minor == 0 and self.total_minor > 0:
            self.paid_minor = self.total_minor

        self.amount = float(from_minor(self.total_minor))
        self.tax_amount = float(from_minor(self.tax_amount_minor))
        self.tax_rate = round(self.tax_rate_bp / 100.0, 2)

    @property
    def balance_minor(self) -> int:
        return max(0, int(self.total_minor or 0) - int(self.paid_minor or 0))

    @property
    def deposit_pct(self) -> int:
        plan = (self.payment_plan or "70/30").strip().lower()
        if plan == "full":
            return 100
        if plan.startswith("custom:"):
            try:
                pct = int(plan.split(":", 1)[1])
                return max(1, min(100, pct))
            except (ValueError, IndexError):
                return 70
        return 70

    @property
    def deposit_minor(self) -> int:
        return int(
            (Decimal(self.total_minor or 0) * Decimal(self.deposit_pct) / Decimal(100)).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )

    @property
    def deposit_due_minor(self) -> int:
        return max(0, self.deposit_minor - int(self.paid_minor or 0))

    @property
    def is_overdue(self) -> bool:
        status = (self.status or "").lower()
        if status not in ("sent", "partial", "pending"):
            return False
        if not self.due_date:
            return False
        return ensure_aware(self.due_date).date() < utcnow_aware().date()

    @property
    def receipts(self):
        from app.models.receipt import Receipt
        return list(Receipt.objects(invoice_id=self.id).order_by("-payment_date"))

    @property
    def creator(self):
        """Resolve user_id to the User who created this invoice."""
        if self.user_id:
            from app.models.user import User
            return User.objects(id=self.user_id).first()
        return None

    @property
    def customer(self):
        """Resolve customer_id to the Customer document."""
        if self.customer_id:
            from app.models.customer import Customer
            return Customer.objects(id=self.customer_id).first()
        return None

    @property
    def bill_to(self) -> dict:
        """
        Return customer details for display/printing.
        Drafts read live Customer data; issued invoices read the frozen snapshot.
        """
        is_draft = (self.status or "").lower() == "draft"
        if is_draft and self.customer_id:
            cust = self.customer
            if cust:
                return cust.to_snapshot_dict()

        if self.customer_snapshot and (self.customer_snapshot.name or self.client_name):
            snap = self.customer_snapshot
            return {
                "name": snap.name or self.client_name or "",
                "company": snap.company or "",
                "email": snap.email or self.client_email or "",
                "phone": snap.phone or self.client_phone or "",
                "address": snap.address or self.client_address or "",
                "tin": snap.tin or "",
            }

        return {
            "name": self.client_name or "",
            "company": "",
            "email": self.client_email or "",
            "phone": self.client_phone or "",
            "address": self.client_address or "",
            "tin": "",
        }

    def snapshot_from_customer(self, customer) -> None:
        """Copy customer fields onto the invoice snapshot and legacy cache fields."""
        snap_data = customer.to_snapshot_dict()
        self.customer_id = customer.id
        self.customer_snapshot = CustomerSnapshot(**snap_data)
        self.client_name = snap_data["name"]
        self.client_email = snap_data["email"] or None
        self.client_phone = snap_data["phone"] or None
        self.client_address = snap_data["address"] or None

    def __repr__(self) -> str:
        return f"<Invoice {self.invoice_number}>"

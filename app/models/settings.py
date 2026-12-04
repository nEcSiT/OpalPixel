"""
Application Settings singleton model (replaces hard-coded COMPANY_DETAILS).
"""

import mongoengine as me

from app.utils.datetime_utils import utcnow_aware


class PaymentAccount(me.EmbeddedDocument):
    """Bank or Mobile Money account displayed on invoices and receipts."""

    kind = me.StringField(choices=("bank", "momo"), default="bank", required=True)
    label = me.StringField(required=True, max_length=80)       # e.g. "UBA" or "MTN MoMo"
    number = me.StringField(required=True, max_length=80)      # account or phone number
    account_name = me.StringField(max_length=120)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "label": self.label,
            "number": self.number,
            "account_name": self.account_name or "",
        }


class Settings(me.Document):
    """Singleton business, payment, invoicing, and CRM configuration."""

    meta = {"collection": "settings"}

    key = me.StringField(primary_key=True, default="default")
    business_name = me.StringField(default="OpalPixel", max_length=120)
    tagline = me.StringField(default="Creative Branding", max_length=120)
    logo_url = me.StringField(max_length=512)
    address = me.StringField(default="", max_length=255)
    phones = me.StringField(default="", max_length=120)
    email = me.StringField(default="", max_length=120)

    payment_accounts = me.EmbeddedDocumentListField(PaymentAccount)

    terms = me.ListField(
        me.StringField(max_length=300),
        default=lambda: [
            "70% upfront payment required to commence work.",
            "30% balance due before final delivery.",
            "All payments are non-refundable.",
            "Late payments attract a 10% fee.",
            "Work and final files may be withheld until full payment is received.",
        ],
    )
    default_payment_plan = me.StringField(default="70/30", max_length=30)
    late_fee_text = me.StringField(default="Late payments attract a 10% fee.", max_length=200)
    default_due_in_days = me.IntField(default=14)
    default_tax_rate_bp = me.IntField(default=0)
    currency_symbol = me.StringField(default="GH₵", max_length=10)
    invoice_prefix = me.StringField(default="OPL", max_length=12)

    customers_shared = me.BooleanField(default=True)
    require_customer_contact = me.BooleanField(default=True)

    updated_at = me.DateTimeField(default=utcnow_aware)

    def to_company_dict(self) -> dict:
        """Return template-friendly dictionary compatible with legacy `company` global."""
        banks = [a for a in self.payment_accounts if a.kind == "bank"]
        momos = [a for a in self.payment_accounts if a.kind == "momo"]
        first_bank = banks[0] if banks else None
        first_momo = momos[0] if momos else None
        return {
            "name": self.business_name or "OpalPixel",
            "tagline": self.tagline or "Creative Branding",
            "logo_url": self.logo_url or "",
            "address": self.address or "",
            "phones": self.phones or "",
            "email": self.email or "",
            "payment_accounts": [a.to_dict() for a in self.payment_accounts],
            "bank_name": first_bank.label if first_bank else "",
            "account_number": first_bank.number if first_bank else "",
            "account_name": first_bank.account_name if first_bank else "",
            "momo_number": first_momo.number if first_momo else "",
            "momo_name": first_momo.account_name if first_momo else "",
            "terms": list(self.terms or []),
            "default_payment_plan": self.default_payment_plan or "70/30",
            "late_fee_text": self.late_fee_text or "",
            "default_due_in_days": self.default_due_in_days if self.default_due_in_days is not None else 14,
            "default_tax_rate_bp": self.default_tax_rate_bp or 0,
            "currency_symbol": self.currency_symbol or "GH₵",
            "invoice_prefix": self.invoice_prefix or "OPL",
            "customers_shared": bool(self.customers_shared),
            "require_customer_contact": bool(self.require_customer_contact),
        }

    def __repr__(self) -> str:
        return f"<Settings {self.business_name}>"

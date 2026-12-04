"""
Singleton Settings management service.
"""

from app.models.settings import PaymentAccount, Settings
from app.utils.datetime_utils import utcnow_aware

DEFAULT_TERMS = [
    "70% upfront payment required to commence work.",
    "30% balance due before final delivery.",
    "All payments are non-refundable.",
    "Late payments attract a 10% fee.",
    "Work and final files may be withheld until full payment is received.",
]


def get_settings() -> Settings:
    """Return the singleton Settings document, creating it with defaults if missing."""
    doc = Settings.objects(key="default").first()
    if doc:
        return doc

    doc = Settings(
        key="default",
        business_name="OpalPixel",
        tagline="Creative Branding",
        terms=list(DEFAULT_TERMS),
        default_payment_plan="70/30",
        late_fee_text="Late payments attract a 10% fee.",
        default_due_in_days=14,
        default_tax_rate_bp=0,
        currency_symbol="GH₵",
        invoice_prefix="OPL",
        customers_shared=True,
        require_customer_contact=True,
    )
    doc.save()
    return doc


def get_company_context() -> dict:
    """Return Settings as a dict for templates and services."""
    try:
        return get_settings().to_company_dict()
    except Exception:
        return {
            "name": "OpalPixel",
            "tagline": "Creative Branding",
            "logo_url": "",
            "address": "",
            "phones": "",
            "email": "",
            "payment_accounts": [],
            "bank_name": "",
            "account_number": "",
            "account_name": "",
            "momo_number": "",
            "momo_name": "",
            "terms": list(DEFAULT_TERMS),
            "default_payment_plan": "70/30",
            "late_fee_text": "Late payments attract a 10% fee.",
            "default_due_in_days": 14,
            "default_tax_rate_bp": 0,
            "currency_symbol": "GH₵",
            "invoice_prefix": "OPL",
            "customers_shared": True,
            "require_customer_contact": True,
        }


def update_settings_from_form(form, files=None) -> Settings:
    """Persist Settings changes submitted from the admin Settings UI."""
    settings_doc = get_settings()

    section = (form.get("section") or "all").strip()

    if section in ("all", "business"):
        settings_doc.business_name = (form.get("business_name") or settings_doc.business_name or "OpalPixel").strip()
        settings_doc.tagline = (form.get("tagline") or "").strip()
        settings_doc.address = (form.get("address") or "").strip()
        settings_doc.phones = (form.get("phones") or "").strip()
        settings_doc.email = (form.get("email") or "").strip()
        if files and "logo" in files:
            logo_file = files["logo"]
            if logo_file and logo_file.filename:
                from app.services.storage_service import upload_profile_image
                logo_url, _ = upload_profile_image(logo_file, "company_logo")
                if logo_url:
                    settings_doc.logo_url = logo_url

    if section in ("all", "payment_accounts"):
        kinds = form.getlist("account_kind[]")
        labels = form.getlist("account_label[]")
        numbers = form.getlist("account_number[]")
        names = form.getlist("account_name[]")
        accounts: list[PaymentAccount] = []
        for i in range(max(len(labels), len(numbers))):
            label = (labels[i] if i < len(labels) else "").strip()
            number = (numbers[i] if i < len(numbers) else "").strip()
            name = (names[i] if i < len(names) else "").strip()
            kind = (kinds[i] if i < len(kinds) else "bank").strip()
            if kind not in ("bank", "momo"):
                kind = "bank"
            if label and number:
                accounts.append(
                    PaymentAccount(kind=kind, label=label, number=number, account_name=name)
                )
        settings_doc.payment_accounts = accounts

    if section in ("all", "invoicing"):
        prefix = (form.get("invoice_prefix") or "OPL").strip().upper()
        if prefix:
            settings_doc.invoice_prefix = prefix[:12]
        plan = (form.get("default_payment_plan") or "70/30").strip()
        settings_doc.default_payment_plan = plan
        try:
            settings_doc.default_due_in_days = max(0, int(form.get("default_due_in_days") or 14))
        except (ValueError, TypeError):
            pass
        try:
            tax_pct = float(form.get("default_tax_pct") or 0)
            settings_doc.default_tax_rate_bp = max(0, int(round(tax_pct * 100)))
        except (ValueError, TypeError):
            pass
        sym = (form.get("currency_symbol") or "GH₵").strip()
        if sym:
            settings_doc.currency_symbol = sym[:10]
        late_fee = (form.get("late_fee_text") or "").strip()
        settings_doc.late_fee_text = late_fee
        terms_raw = form.get("terms_text")
        if terms_raw is not None:
            settings_doc.terms = [line.strip() for line in terms_raw.splitlines() if line.strip()]

    if section in ("all", "customers"):
        settings_doc.customers_shared = bool(form.get("customers_shared"))
        settings_doc.require_customer_contact = bool(form.get("require_customer_contact"))

    settings_doc.updated_at = utcnow_aware()
    settings_doc.save()
    return settings_doc

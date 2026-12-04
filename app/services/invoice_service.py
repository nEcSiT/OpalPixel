"""
Invoice business logic — shared build/totals/issue/payment/void/duplicate service.
Used by both web routes and /api/v1.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Optional

from flask import current_app

from app.models.customer import Customer
from app.models.invoice import Invoice, InvoiceItem
from app.models.receipt import Receipt
from app.services import customer_service
from app.services.audit_service import log as audit_log
from app.services.numbering import (
    next_invoice_number,
    next_receipt_number,
    peek_next_invoice_number,
)
from app.services.settings_service import get_company_context
from app.utils.datetime_utils import ensure_aware, utcnow_aware
from app.utils.money import from_minor, to_minor


class InvoiceValidationError(ValueError):
    """Raised when invoice or payment input fails validation."""


def format_invoice_number(sequence: int, target_date: Optional[datetime] = None, prefix: str = "OPL") -> str:
    """Return an invoice number like ``OPL-0001-26`` (YY suffix)."""
    target_date = target_date or utcnow_aware()
    year_suffix = target_date.strftime("%y")
    return f"{prefix}-{sequence:04d}-{year_suffix}"


def generate_invoice_number(target_date: Optional[datetime] = None) -> str:
    """Generate the next atomic sequential invoice number for *target_date*'s year."""
    return next_invoice_number(issue_date=target_date)


def preview_next_invoice_number(target_date: Optional[datetime] = None) -> str:
    """Preview the next invoice number without consuming a sequence number."""
    return peek_next_invoice_number(issue_date=target_date)


def parse_payment_plan(raw_plan: str | None, custom_pct: str | int | None = None) -> str:
    plan = (raw_plan or "70/30").strip().lower()
    if plan == "full":
        return "full"
    if plan.startswith("custom"):
        val = custom_pct
        if ":" in plan and not val:
            val = plan.split(":", 1)[1]
        try:
            pct = max(1, min(99, int(float(val or 50))))
        except (ValueError, TypeError):
            pct = 50
        return f"custom:{pct}"
    return "70/30"


def calculate_totals_minor(
    raw_items: list[dict],
    tax_rate_bp: int = 0,
    discount_minor: int = 0,
) -> tuple[list[InvoiceItem], int, int, int]:
    """
    Validate line items and compute exact integer minor-unit totals using Decimal
    with ROUND_HALF_UP.

    Returns ``(items, subtotal_minor, tax_amount_minor, total_minor)``.
    """
    items: list[InvoiceItem] = []
    subtotal_minor = 0

    for entry in raw_items or []:
        desc = (entry.get("description") or "").strip()
        if not desc:
            continue
        try:
            qty_raw = str(entry.get("quantity") if entry.get("quantity") is not None else "0").strip()
            qty = Decimal(qty_raw).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError) as exc:
            raise InvoiceValidationError("Invalid line item quantity.") from exc

        if qty <= Decimal("0"):
            continue

        if entry.get("unit_price_minor") is not None:
            try:
                unit_minor = int(entry["unit_price_minor"])
            except (ValueError, TypeError) as exc:
                raise InvoiceValidationError("Invalid unit price.") from exc
        else:
            try:
                unit_minor = to_minor(entry.get("unit_price") or 0)
            except ValueError as exc:
                raise InvoiceValidationError("Invalid unit price.") from exc

        if unit_minor < 0:
            raise InvoiceValidationError("Unit price cannot be negative.")

        line_minor = int((qty * Decimal(unit_minor)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        subtotal_minor += line_minor
        items.append(
            InvoiceItem(
                description=desc[:200],
                quantity=qty,
                unit_price_minor=unit_minor,
                line_total_minor=line_minor,
                unit_price=float(from_minor(unit_minor)),
                total=float(from_minor(line_minor)),
            )
        )

    if not items:
        raise InvoiceValidationError("At least one valid line item is required.")

    clean_discount = max(0, min(subtotal_minor, int(discount_minor or 0)))
    taxable_base = max(0, subtotal_minor - clean_discount)
    clean_bp = max(0, int(tax_rate_bp or 0))
    tax_amount_minor = int(
        (Decimal(taxable_base) * Decimal(clean_bp) / Decimal(10000)).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )
    total_minor = taxable_base + tax_amount_minor
    return items, subtotal_minor, tax_amount_minor, total_minor


def build_items_and_totals(raw_items: list[dict], tax_rate: float = 0.0) -> tuple[list[InvoiceItem], float, float, float]:
    """Compatibility wrapper returning major-unit floats alongside minor-unit items."""
    bp = max(0, int(round(float(tax_rate or 0) * 100)))
    items, sub_m, tax_m, tot_m = calculate_totals_minor(raw_items, tax_rate_bp=bp)
    return items, float(from_minor(sub_m)), float(from_minor(tax_m)), float(from_minor(tot_m))


def _resolve_customer(data: dict, actor) -> Customer:
    customer_id = (str(data.get("customer_id") or "")).strip()
    if customer_id:
        try:
            cust = Customer.objects(id=customer_id).first()
        except Exception:
            cust = None
        if not cust:
            raise InvoiceValidationError("Selected customer could not be found.")
        return cust

    client_name = (data.get("client_name") or "").strip()
    if not client_name:
        raise InvoiceValidationError("customer_id or client_name is required.")
    return customer_service.find_or_create_for_legacy_payload(
        name=client_name,
        email=data.get("client_email"),
        phone=data.get("client_phone"),
        address=data.get("client_address"),
        actor=actor,
    )


def build_invoice(
    data: dict,
    actor,
    *,
    invoice: Invoice | None = None,
    issue: bool = True,
) -> Invoice:
    """
    Create or update an Invoice from normalized payload *data*.
    Shared by both web routes and `/api/v1`.
    """
    is_new = invoice is None

    if invoice is not None:
        status_lower = (invoice.status or "").lower()
        if status_lower in ("paid", "partial", "void") or (invoice.paid_minor or 0) > 0:
            raise InvoiceValidationError("Cannot edit an invoice that has payments or is voided.")

    # Resolve customer
    if is_new or data.get("customer_id"):
        customer = _resolve_customer(data, actor)
    else:
        customer = invoice.customer

    # Parse dates
    issue_date_str = (data.get("issue_date") or "").strip()
    if issue_date_str:
        try:
            issue_date = datetime.strptime(issue_date_str, "%Y-%m-%d")
        except ValueError as exc:
            raise InvoiceValidationError("issue_date must be YYYY-MM-DD format.") from exc
    else:
        issue_date = invoice.issue_date if (invoice and invoice.issue_date) else utcnow_aware()

    due_date_str = (data.get("due_date") or "").strip()
    if due_date_str:
        try:
            due_date = datetime.strptime(due_date_str, "%Y-%m-%d")
        except ValueError as exc:
            raise InvoiceValidationError("due_date must be YYYY-MM-DD format.") from exc
    else:
        due_date = invoice.due_date if (invoice and invoice.due_date) else utcnow_aware()

    # Tax rate (basis points)
    if data.get("tax_rate_bp") is not None:
        try:
            tax_rate_bp = max(0, int(data["tax_rate_bp"]))
        except (ValueError, TypeError) as exc:
            raise InvoiceValidationError("Invalid tax rate.") from exc
    else:
        try:
            tax_rate = float(data.get("tax_rate") if data.get("tax_rate") is not None else (invoice.tax_rate if invoice else 0))
            tax_rate_bp = max(0, int(round(tax_rate * 100)))
        except (ValueError, TypeError) as exc:
            raise InvoiceValidationError("Invalid tax rate.") from exc

    # Discount (minor units)
    if data.get("discount_minor") is not None:
        try:
            discount_minor = max(0, int(data["discount_minor"]))
        except (ValueError, TypeError) as exc:
            raise InvoiceValidationError("Invalid discount.") from exc
    elif data.get("discount") is not None and str(data.get("discount")).strip() != "":
        try:
            discount_minor = to_minor(data.get("discount"))
        except ValueError as exc:
            raise InvoiceValidationError("Invalid discount.") from exc
    else:
        discount_minor = invoice.discount_minor if invoice else 0

    raw_items = data.get("items")
    if raw_items is None and invoice is not None:
        raw_items = [
            {
                "description": it.description,
                "quantity": it.quantity,
                "unit_price_minor": it.unit_price_minor,
            }
            for it in invoice.items
        ]
    items, subtotal_minor, tax_amount_minor, total_minor = calculate_totals_minor(
        raw_items or [],
        tax_rate_bp=tax_rate_bp,
        discount_minor=discount_minor,
    )

    plan = parse_payment_plan(
        data.get("payment_plan") or (invoice.payment_plan if invoice else "70/30"),
        data.get("custom_deposit_pct"),
    )
    notes = (data.get("notes") if "notes" in data else (invoice.notes if invoice else None))
    if notes is not None:
        notes = notes.strip()[:1000] or None

    if is_new:
        status = "sent" if issue else "draft"
        invoice = Invoice(
            invoice_number=generate_invoice_number(issue_date),
            client_name=customer.display_name if customer else (data.get("client_name") or ""),
            user_id=actor.id,
            status=status,
            issue_date=issue_date,
            date_created=utcnow_aware(),
            due_date=due_date,
            sent_at=utcnow_aware() if issue else None,
        )
    else:
        invoice.issue_date = issue_date
        invoice.due_date = due_date
        if (invoice.status or "").lower() == "draft" and issue:
            invoice.status = "sent"
            invoice.sent_at = utcnow_aware()

    invoice.items = items
    invoice.subtotal_minor = subtotal_minor
    invoice.tax_rate_bp = tax_rate_bp
    invoice.tax_amount_minor = tax_amount_minor
    invoice.discount_minor = min(subtotal_minor, discount_minor)
    invoice.total_minor = total_minor
    invoice.payment_plan = plan
    invoice.notes = notes

    if customer:
        invoice.snapshot_from_customer(customer)
    elif invoice is not None and not is_new:
        if "client_name" in data and (data.get("client_name") or "").strip():
            invoice.client_name = data["client_name"].strip()
        if "client_email" in data:
            invoice.client_email = (data.get("client_email") or "").strip() or None
        if "client_phone" in data:
            invoice.client_phone = (data.get("client_phone") or "").strip() or None
        if "client_address" in data:
            invoice.client_address = (data.get("client_address") or "").strip() or None

    invoice.save()

    audit_log(
        actor,
        "invoice.created" if is_new else "invoice.updated",
        "invoice",
        invoice.id,
        f"{'Created' if is_new else 'Updated'} {'draft ' if invoice.status == 'draft' else ''}invoice {invoice.invoice_number} for {invoice.bill_to.get('name')}",
    )
    return invoice


def issue_invoice(invoice: Invoice, actor) -> Invoice:
    """Transition a draft invoice to sent and freeze its customer snapshot."""
    if (invoice.status or "").lower() == "void":
        raise InvoiceValidationError("Cannot send a voided invoice.")
    if (invoice.status or "").lower() == "draft":
        if invoice.customer:
            invoice.snapshot_from_customer(invoice.customer)
        invoice.status = "sent"
    if not invoice.sent_at:
        invoice.sent_at = utcnow_aware()
    invoice.save()
    audit_log(
        actor,
        "invoice.sent",
        "invoice",
        invoice.id,
        f"Marked invoice {invoice.invoice_number} as sent",
    )
    return invoice


def record_payment(
    invoice: Invoice,
    amount_minor: int,
    method: str,
    reference: str | None,
    actor,
    *,
    payment_date: datetime | None = None,
) -> Receipt:
    """
    The single authoritative place that records a payment against an invoice,
    creates a Receipt, recomputes `paid_minor`, updates status (`partial`/`paid`),
    and writes an AuditLog entry.
    """
    status_lower = (invoice.status or "").lower()
    if status_lower == "void":
        raise InvoiceValidationError("Cannot record payment on a voided invoice.")
    if status_lower == "paid":
        raise InvoiceValidationError("Invoice is already fully paid.")

    try:
        amt = int(amount_minor)
    except (ValueError, TypeError) as exc:
        raise InvoiceValidationError("Invalid payment amount.") from exc

    if amt <= 0:
        raise InvoiceValidationError("Payment amount must be greater than zero.")

    balance = invoice.balance_minor
    if amt > balance:
        raise InvoiceValidationError("Payment amount cannot exceed remaining balance.")

    clean_method = (method or "momo").strip().lower()
    if clean_method not in ("momo", "bank", "cash", "other"):
        clean_method = "other"

    prior_paid = int(invoice.paid_minor or 0)
    if prior_paid == 0 and amt < balance:
        kind = "deposit"
    elif prior_paid > 0 and amt == balance:
        kind = "balance"
    else:
        kind = "payment"

    # Freeze snapshot if paying a draft directly
    if status_lower == "draft" and invoice.customer:
        invoice.snapshot_from_customer(invoice.customer)

    pay_dt = payment_date or utcnow_aware()
    receipt = Receipt(
        invoice_id=invoice.id,
        customer_id=invoice.customer_id,
        recorded_by=actor.id,
        payment_date=pay_dt,
        amount_minor=amt,
        amount_paid=float(from_minor(amt)),
        method=clean_method,
        reference=(reference or "").strip()[:120] or None,
        kind=kind,
        receipt_number=next_receipt_number(pay_dt),
    )
    receipt.save()

    # Recompute paid_minor from persisted receipts
    total_paid = sum(
        int(r.amount_minor if r.amount_minor else to_minor(r.amount_paid))
        for r in Receipt.objects(invoice_id=invoice.id)
    )
    invoice.paid_minor = total_paid
    invoice.status = "paid" if total_paid >= int(invoice.total_minor or 0) else "partial"
    if not invoice.sent_at:
        invoice.sent_at = pay_dt
    invoice.save()

    audit_log(
        actor,
        "invoice.payment_recorded",
        "invoice",
        invoice.id,
        f"Recorded {clean_method} payment of {from_minor(amt)} on {invoice.invoice_number} ({receipt.receipt_number})",
        meta={"receipt_id": str(receipt.id), "amount_minor": amt, "method": clean_method},
    )
    return receipt


def void_invoice(invoice: Invoice, reason: str, actor) -> Invoice:
    """Void an invoice (admin-only at route/API layer) with audit trail."""
    if (invoice.status or "").lower() == "void":
        raise InvoiceValidationError("Invoice is already voided.")
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise InvoiceValidationError("A reason is required to void an invoice.")

    invoice.status = "void"
    invoice.void_reason = clean_reason[:300]
    invoice.voided_by = actor.id
    invoice.voided_at = utcnow_aware()
    invoice.save()

    audit_log(
        actor,
        "invoice.voided",
        "invoice",
        invoice.id,
        f"Voided invoice {invoice.invoice_number} (reason: {clean_reason[:120]})",
    )
    return invoice


def duplicate_invoice(invoice: Invoice, actor) -> Invoice:
    """Create a new draft invoice copying customer, line items, tax, discount, and plan."""
    items = [
        InvoiceItem(
            description=it.description,
            quantity=it.quantity,
            unit_price_minor=it.unit_price_minor,
            line_total_minor=it.line_total_minor,
        )
        for it in (invoice.items or [])
    ]
    now = utcnow_aware()
    company = get_company_context()
    cust = invoice.customer
    due_days = (cust.default_due_in_days if cust and cust.default_due_in_days is not None else company.get("default_due_in_days")) or 14
    due_dt = invoice.due_date
    if due_dt is None or ensure_aware(due_dt) < now:
        due_dt = now + timedelta(days=int(due_days))
    dup = Invoice(
        invoice_number=generate_invoice_number(now),
        customer_id=invoice.customer_id,
        customer_snapshot=invoice.customer_snapshot,
        client_name=invoice.client_name,
        client_email=invoice.client_email,
        client_phone=invoice.client_phone,
        client_address=invoice.client_address,
        subtotal_minor=invoice.subtotal_minor,
        tax_rate_bp=invoice.tax_rate_bp,
        tax_amount_minor=invoice.tax_amount_minor,
        discount_minor=invoice.discount_minor,
        total_minor=invoice.total_minor,
        paid_minor=0,
        payment_plan=invoice.payment_plan or "70/30",
        notes=invoice.notes,
        status="draft",
        issue_date=now,
        due_date=due_dt,
        user_id=actor.id,
        items=items,
    )
    if cust:
        dup.snapshot_from_customer(cust)
    dup.save()

    audit_log(
        actor,
        "invoice.duplicated",
        "invoice",
        dup.id,
        f"Duplicated {invoice.invoice_number} as draft {dup.invoice_number}",
    )
    return dup


def _sign_public_nonce(invoice_id: str, nonce: str) -> str:
    secret = str(current_app.config.get("SECRET_KEY") or "dev-secret").encode("utf-8")
    msg = f"{invoice_id}:{nonce}".encode("utf-8")
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()[:32]


def generate_public_link_token(invoice: Invoice, actor=None) -> str:
    """Create or return a revocable HMAC-signed public read-only token for *invoice*."""
    if not invoice.public_token:
        invoice.public_token = secrets.token_urlsafe(16)
        invoice.save()
        if actor is not None:
            audit_log(
                actor,
                "invoice.public_link_created",
                "invoice",
                invoice.id,
                f"Enabled public read-only link for {invoice.invoice_number}",
            )
    sig = _sign_public_nonce(str(invoice.id), invoice.public_token)
    return f"{invoice.id}.{sig}"


def revoke_public_link(invoice: Invoice, actor=None) -> None:
    """Revoke the public link for *invoice* so existing tokens stop working immediately."""
    invoice.public_token = None
    invoice.save()
    if actor is not None:
        audit_log(
            actor,
            "invoice.public_link_revoked",
            "invoice",
            invoice.id,
            f"Revoked public link for {invoice.invoice_number}",
        )


def verify_public_link_token(token: str) -> Invoice | None:
    """Verify an HMAC public token and return the matching Invoice if still active."""
    raw = (token or "").strip()
    if "." not in raw:
        return None
    inv_id, sig = raw.split(".", 1)
    try:
        invoice = Invoice.objects(id=inv_id).first()
    except Exception:
        return None
    if not invoice or not invoice.public_token:
        return None
    expected = _sign_public_nonce(str(invoice.id), invoice.public_token)
    if not hmac.compare_digest(sig, expected):
        return None
    return invoice

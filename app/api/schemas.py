"""
Model serialization helpers for API responses.
Returns both major-unit back-compat values and integer minor-unit fields.
"""

from __future__ import annotations

from app.models import Customer, Invoice, InvoiceItem, Receipt, User


def serialize_user(user: User, *, brief: bool = False) -> dict:
    """Return a JSON-safe dict for a User."""
    data = {
        "id": str(user.id),
        "full_name": user.full_name,
        "worker_id": user.worker_id,
        "role": user.role,
        "status": getattr(user, "status", "active"),
    }
    if not brief:
        data.update({
            "position": user.position,
            "nationality": user.nationality,
            "location": user.location,
            "address": user.address,
            "image_path": user.image_path,
        })
    return data


def serialize_customer(customer: Customer) -> dict:
    """Return a JSON-safe dict for a Customer."""
    return {
        "id": str(customer.id),
        "customer_number": customer.customer_number,
        "kind": customer.kind,
        "display_name": customer.display_name,
        "company_name": customer.company_name,
        "contact_person": customer.contact_person,
        "email": customer.email,
        "phone": customer.phone,
        "phone_e164": customer.phone_e164,
        "whatsapp": customer.whatsapp,
        "address_line": customer.address_line,
        "city": customer.city,
        "region": customer.region,
        "country": customer.country,
        "tin": customer.tin,
        "tags": list(customer.tags or []),
        "default_tax_rate_bp": customer.default_tax_rate_bp,
        "default_payment_plan": customer.default_payment_plan,
        "default_due_in_days": customer.default_due_in_days,
        "status": customer.status,
        "created_at": customer.created_at.isoformat() if customer.created_at else None,
        "updated_at": customer.updated_at.isoformat() if customer.updated_at else None,
    }


def serialize_invoice_item(item: InvoiceItem) -> dict:
    return {
        "description": item.description,
        "quantity": float(item.quantity or 0),
        "unit_price": item.unit_price,
        "unit_price_minor": item.unit_price_minor,
        "total": item.total,
        "line_total_minor": item.line_total_minor,
    }


def serialize_invoice(invoice: Invoice, *, include_items: bool = False) -> dict:
    """Return a JSON-safe dict for an Invoice."""
    bill_to = invoice.bill_to
    data = {
        "id": str(invoice.id),
        "invoice_number": invoice.invoice_number,
        "customer_id": str(invoice.customer_id) if invoice.customer_id else None,
        "bill_to": bill_to,
        "client_name": bill_to.get("name") or invoice.client_name,
        "client_email": bill_to.get("email") or invoice.client_email,
        "client_phone": bill_to.get("phone") or invoice.client_phone,
        "client_address": bill_to.get("address") or invoice.client_address,
        "amount": invoice.amount,
        "amount_minor": invoice.total_minor,
        "subtotal_minor": invoice.subtotal_minor,
        "tax_rate": invoice.tax_rate,
        "tax_rate_bp": invoice.tax_rate_bp,
        "tax_amount": invoice.tax_amount,
        "tax_amount_minor": invoice.tax_amount_minor,
        "discount_minor": invoice.discount_minor,
        "total_minor": invoice.total_minor,
        "paid_minor": invoice.paid_minor,
        "balance_minor": invoice.balance_minor,
        "deposit_minor": invoice.deposit_minor,
        "payment_plan": invoice.payment_plan,
        "status": invoice.status,
        "is_overdue": invoice.is_overdue,
        "issue_date": invoice.issue_date.isoformat() if invoice.issue_date else None,
        "date_created": invoice.date_created.isoformat() if invoice.date_created else None,
        "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
        "user_id": str(invoice.user_id),
    }
    if include_items:
        data["items"] = [serialize_invoice_item(i) for i in invoice.items]
        data["receipts"] = [serialize_receipt(r) for r in invoice.receipts]
    return data


def serialize_receipt(receipt: Receipt) -> dict:
    return {
        "id": str(receipt.id),
        "invoice_id": str(receipt.invoice_id),
        "customer_id": str(receipt.customer_id) if receipt.customer_id else None,
        "receipt_number": receipt.receipt_number,
        "amount_paid": receipt.amount_paid,
        "amount_minor": receipt.amount_minor,
        "method": receipt.method,
        "reference": receipt.reference,
        "kind": receipt.kind,
        "payment_date": receipt.payment_date.isoformat() if receipt.payment_date else None,
    }

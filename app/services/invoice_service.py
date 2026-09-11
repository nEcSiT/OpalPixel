"""
Invoice business logic — number generation, calculations.
"""

from datetime import datetime
from typing import Optional

from app.models import Invoice


def format_invoice_number(sequence: int, target_date: Optional[datetime] = None) -> str:
    """Return an invoice number like ``OPL-0001-26`` (YY suffix)."""
    target_date = target_date or datetime.utcnow()
    year_suffix = target_date.strftime("%y")
    return f"OPL-{sequence:04d}-{year_suffix}"


def generate_invoice_number(target_date: Optional[datetime] = None) -> str:
    """Generate the next sequential invoice number for *target_date*'s year, avoiding collisions."""
    target_date = target_date or datetime.utcnow()
    year_suffix = target_date.strftime("%y")

    invoices = Invoice.objects(invoice_number__regex=f"^OPL-\\d{{4}}-{year_suffix}$").only("invoice_number")
    max_seq = 0
    for inv in invoices:
        try:
            parts = inv.invoice_number.split("-")
            seq = int(parts[1])
            if seq > max_seq:
                max_seq = seq
        except (IndexError, ValueError):
            continue

    next_seq = max(max_seq + 1, 1)
    candidate = format_invoice_number(next_seq, target_date)
    while Invoice.objects(invoice_number=candidate).first():
        next_seq += 1
        candidate = format_invoice_number(next_seq, target_date)

    return candidate

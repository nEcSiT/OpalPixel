"""
Atomic sequential numbering service backed by MongoDB Counter documents.
"""

from datetime import datetime
import threading
from typing import Optional

from app.models.counter import Counter
from app.utils.datetime_utils import utcnow_aware

_seq_lock = threading.Lock()


def next_seq(key: str) -> int:
    """Atomically increment and return the next sequence integer for *key*."""
    with _seq_lock:
        doc = Counter.objects(key=key).modify(upsert=True, new=True, inc__seq=1)
        return doc.seq


def seed_counter_min(key: str, min_val: int) -> None:
    """Ensure Counter(key).seq is at least *min_val* (used during migrations or collision guard)."""
    if min_val <= 0:
        return
    with _seq_lock:
        existing = Counter.objects(key=key).first()
        if not existing:
            Counter.objects(key=key).modify(upsert=True, new=True, set_on_insert__seq=min_val)
        elif (existing.seq or 0) < min_val:
            Counter.objects(key=key, seq__lt=min_val).update_one(set__seq=min_val)


def _max_existing_invoice_seq(prefix: str, year_suffix: str) -> int:
    from app.models.invoice import Invoice

    pattern = f"^{prefix}-\\d+-{year_suffix}$"
    max_seq = 0
    for inv in Invoice.objects(invoice_number__regex=pattern).only("invoice_number"):
        try:
            seq = int(inv.invoice_number.split("-")[1])
            if seq > max_seq:
                max_seq = seq
        except (IndexError, ValueError):
            continue
    return max_seq


def _max_existing_receipt_seq(year_suffix: str) -> int:
    from app.models.receipt import Receipt

    pattern = f"^REC-\\d+-{year_suffix}$"
    max_seq = 0
    for rec in Receipt.objects(receipt_number__regex=pattern).only("receipt_number"):
        try:
            seq = int(rec.receipt_number.split("-")[1])
            if seq > max_seq:
                max_seq = seq
        except (IndexError, ValueError):
            continue
    return max_seq


def next_invoice_number(
    issue_date: Optional[datetime] = None,
    prefix: Optional[str] = None,
) -> str:
    """Generate the next atomic invoice number `{prefix}-{seq:04d}-{YY}` using issue_date."""
    from app.models.invoice import Invoice

    target_date = issue_date or utcnow_aware()
    year_suffix = target_date.strftime("%y")
    if not prefix:
        try:
            from app.services.settings_service import get_company_context
            prefix = get_company_context().get("invoice_prefix", "OPL") or "OPL"
        except Exception:
            prefix = "OPL"

    key = f"invoice-{year_suffix}"
    # Guard against pre-existing legacy invoices created before Counter existed
    existing_max = _max_existing_invoice_seq(prefix, year_suffix)
    if existing_max:
        seed_counter_min(key, existing_max)

    seq = next_seq(key)
    candidate = f"{prefix}-{seq:04d}-{year_suffix}"
    while Invoice.objects(invoice_number=candidate).first():
        seq = next_seq(key)
        candidate = f"{prefix}-{seq:04d}-{year_suffix}"
    return candidate


def peek_next_invoice_number(
    issue_date: Optional[datetime] = None,
    prefix: Optional[str] = None,
) -> str:
    """Preview the next invoice number without advancing the counter."""
    target_date = issue_date or utcnow_aware()
    year_suffix = target_date.strftime("%y")
    if not prefix:
        try:
            from app.services.settings_service import get_company_context
            prefix = get_company_context().get("invoice_prefix", "OPL") or "OPL"
        except Exception:
            prefix = "OPL"

    key = f"invoice-{year_suffix}"
    counter = Counter.objects(key=key).first()
    cur = counter.seq if counter else 0
    existing_max = _max_existing_invoice_seq(prefix, year_suffix)
    next_val = max(cur, existing_max) + 1
    return f"{prefix}-{next_val:04d}-{year_suffix}"


def next_receipt_number(payment_date: Optional[datetime] = None) -> str:
    """Generate the next atomic receipt number `REC-{seq:04d}-{YY}`."""
    from app.models.receipt import Receipt

    target_date = payment_date or utcnow_aware()
    year_suffix = target_date.strftime("%y")
    key = f"receipt-{year_suffix}"
    existing_max = _max_existing_receipt_seq(year_suffix)
    if existing_max:
        seed_counter_min(key, existing_max)

    seq = next_seq(key)
    candidate = f"REC-{seq:04d}-{year_suffix}"
    while Receipt.objects(receipt_number=candidate).first():
        seq = next_seq(key)
        candidate = f"REC-{seq:04d}-{year_suffix}"
    return candidate


def next_customer_number() -> str:
    """Generate the next atomic customer number `CUS-{seq:04d}`."""
    seq = next_seq("customer")
    return f"CUS-{seq:04d}"
